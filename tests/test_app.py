import json
import asyncio
import tempfile
import unittest
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from transcription_demo.app import app, load_blob_content
from transcription_demo.conversation import Content


class AppTests(unittest.TestCase):
    def test_live_origin_protocol_admission_stop_and_cleanup(self):
        @asynccontextmanager
        async def lifespan(app):
            app.state.live_lock = asyncio.Lock()
            app.state.live_active = False
            app.state.settings = object()
            app.state.credential = object()
            app.state.decision = type("Decision", (), {"classify": None, "is_useful": None})()
            app.state.retriever = type("Retriever", (), {
                "retrieve": None, "embed": None, "retrieve_vector": None,
            })()
            yield

        received = []

        async def run(frames, _settings, _credential, _classify, _retrieve, emit, **_kwargs):
            await emit({"type": "ready"})
            async for frame in frames:
                received.append(frame)
            await emit({"type": "finished", "matched": False})

        with patch.object(app.router, "lifespan_context", lifespan), \
             patch("transcription_demo.app.run_frames", run), TestClient(app, base_url="http://localhost") as client:
            with self.assertRaises(WebSocketDisconnect):
                with client.websocket_connect("ws://localhost/live", headers={"origin": "http://evil.test"},
                                              subprotocols=["live-pcm-v2"]):
                    pass
            with self.assertRaises(WebSocketDisconnect):
                with client.websocket_connect("ws://localhost/live", headers={"origin": "http://localhost"}):
                    pass
            with self.assertRaises(WebSocketDisconnect):
                with client.websocket_connect("ws://localhost/live", headers={"origin": "http://localhost"},
                                              subprotocols=["live-pcm-v1"]):
                    pass
            headers = {"origin": "http://localhost"}
            with client.websocket_connect("ws://localhost/live", headers=headers, subprotocols=["live-pcm-v2"]) as first:
                self.assertEqual(first.receive_json()["type"], "ready")
                with self.assertRaises(WebSocketDisconnect):
                    with client.websocket_connect("ws://localhost/live", headers=headers, subprotocols=["live-pcm-v2"]):
                        pass
                first.send_json({"type": "speaker", "speaker": "customer"})
                first.send_bytes(b"\0" + bytes(960))
                first.send_json({"type": "speaker", "speaker": "representative"})
                first.send_bytes(b"\1" + bytes(960))
                first.send_text('{"type":"stop"}')
                self.assertEqual(first.receive_json(), {"type": "stopping", "reason": "requested"})
                self.assertEqual(first.receive_json(), {"type": "finished", "matched": False})
            self.assertEqual(received, [("customer", bytes(960)), ("customer", None),
                                        ("representative", bytes(960))])
            with client.websocket_connect("ws://localhost/live", headers=headers, subprotocols=["live-pcm-v2"]) as later:
                self.assertEqual(later.receive_json()["type"], "ready")
                later.send_bytes(b"\2" + bytes(960))
                self.assertEqual(later.receive_json()["type"], "error")
            with client.websocket_connect("ws://localhost/live", headers=headers, subprotocols=["live-pcm-v2"]) as wrong:
                self.assertEqual(wrong.receive_json()["type"], "ready")
                wrong.send_json({"type": "speaker", "speaker": "customer"})
                wrong.send_bytes(b"\1" + bytes(960))
                self.assertIn("selected speaker", wrong.receive_json()["message"])
            with client.websocket_connect("ws://localhost/live", headers=headers, subprotocols=["live-pcm-v2"]) as missing:
                self.assertEqual(missing.receive_json()["type"], "ready")
                missing.send_bytes(b"\0" + bytes(960))
                self.assertIn("selected speaker", missing.receive_json()["message"])
            with client.websocket_connect("ws://localhost/live", headers=headers, subprotocols=["live-pcm-v2"]) as duplicate:
                self.assertEqual(duplicate.receive_json()["type"], "ready")
                duplicate.send_json({"type": "speaker", "speaker": "customer"})
                duplicate.send_json({"type": "speaker", "speaker": "customer"})
                self.assertIn("speaker selection", duplicate.receive_json()["message"])
            with client.websocket_connect("ws://localhost/live", headers=headers, subprotocols=["live-pcm-v2"]) as invalid:
                self.assertEqual(invalid.receive_json()["type"], "ready")
                invalid.send_json({"type": "speaker", "speaker": "other"})
                self.assertIn("speaker selection", invalid.receive_json()["message"])
            with patch("transcription_demo.app.time", SimpleNamespace(monotonic=lambda: 0)):
                with client.websocket_connect("ws://localhost/live", headers=headers,
                                              subprotocols=["live-pcm-v2"]) as fast:
                    self.assertEqual(fast.receive_json()["type"], "ready")
                    fast.send_json({"type": "speaker", "speaker": "customer"})
                    for _ in range(51):
                        fast.send_bytes(b"\0" + bytes(960))
                    self.assertEqual(fast.receive_json(), {"type": "audio_received", "frames": 50})
                    self.assertIn("too quickly", fast.receive_json()["message"])
            with client.websocket_connect("ws://localhost/live", headers=headers,
                                          subprotocols=["live-pcm-v2"]) as disconnected:
                self.assertEqual(disconnected.receive_json()["type"], "ready")
            with client.websocket_connect("ws://localhost/live", headers=headers,
                                          subprotocols=["live-pcm-v2"]) as recovered:
                self.assertEqual(recovered.receive_json()["type"], "ready")
                recovered.send_text('{"type":"stop"}')
                self.assertEqual(recovered.receive_json()["type"], "stopping")
                self.assertEqual(recovered.receive_json()["type"], "finished")

    def test_live_deadline_stops_capture(self):
        @asynccontextmanager
        async def lifespan(app):
            app.state.live_lock = asyncio.Lock()
            app.state.live_active = False
            app.state.settings = app.state.credential = object()
            app.state.decision = type("Decision", (), {"classify": None, "is_useful": None})()
            app.state.retriever = type("Retriever", (), {
                "retrieve": None, "embed": None, "retrieve_vector": None,
            })()
            yield

        async def run(frames, _settings, _credential, _classify, _retrieve, emit, **_kwargs):
            await emit({"type": "ready"})
            async for _ in frames:
                self.fail("No frames expected")
            await emit({"type": "finished", "matched": False})

        with patch.object(app.router, "lifespan_context", lifespan), \
             patch("transcription_demo.app.run_frames", run), \
             patch("transcription_demo.app.LIVE_DURATION", 0.05), TestClient(app, base_url="http://localhost") as client:
            with client.websocket_connect("ws://localhost/live", headers={"origin": "http://localhost"},
                                          subprotocols=["live-pcm-v2"]) as socket:
                self.assertEqual(socket.receive_json()["type"], "ready")
                self.assertEqual(socket.receive_json(), {"type": "stopping", "reason": "time_limit"})
                self.assertEqual(socket.receive_json()["type"], "finished")

    def test_recording_routes_and_stream(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            (path / "manifest.json").write_text(json.dumps([
                {"id": "test-01", "category": "address_change", "topic": "moving"}
            ]), encoding="utf-8")
            (path / "test-01.wav").write_bytes(b"synthetic audio")

            @asynccontextmanager
            async def lifespan(app):
                app.state.source = "local"
                app.state.directory = path
                app.state.settings = object()
                app.state.credential = object()
                class Decision:
                    classify = None
                    is_useful = None
                class Retriever:
                    retrieve = None
                    embed = None
                    retrieve_vector = None
                    class Search:
                        def get_document(self, key, selected_fields):
                            return {"id": key, "category": "address_change",
                                    "title": "Index title", "content": "Index content"}
                    search = Search()
                app.state.decision = Decision()
                app.state.retriever = Retriever()
                yield

            async def run(*args, **_kwargs):
                emit = args[5]
                await emit({"type": "ready"})
                await emit({"type": "finished", "matched": False})

            with patch.object(app.router, "lifespan_context", lifespan), \
                 patch("transcription_demo.app.run_recording", run):
                with TestClient(app) as client:
                    self.assertEqual(client.get("/").status_code, 200)
                    self.assertEqual(client.get("/recordings").json()[0]["id"], "test-01")
                    self.assertEqual(client.get("/audio/test-01").content, b"synthetic audio")
                    self.assertEqual(client.get("/audio/unknown").status_code, 404)
                    self.assertEqual(client.get("/static/client.js").status_code, 200)
                    self.assertEqual(client.get("/sources/test-01").json(), {
                        "id": "test-01", "title": "Index title", "content": "Index content",
                    })
                    self.assertEqual(client.get("/sources/unknown").status_code, 404)
                    response = client.post("/run/test-01")
                    self.assertEqual([json.loads(line)["type"] for line in response.text.splitlines()],
                                     ["ready", "finished"])

    def test_recording_uses_selected_model_and_rejects_unknown_models(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            (path / "manifest.json").write_text(json.dumps([
                {"id": "test-01", "category": "address_change", "topic": "moving"}
            ]), encoding="utf-8")
            (path / "test-01.wav").write_bytes(b"synthetic audio")
            used = []

            class Evaluator:
                def __init__(self, model):
                    self.model = model

                async def classify(self, _):
                    pass

                async def is_useful(self, *_):
                    pass

            @asynccontextmanager
            async def lifespan(app):
                app.state.source = "local"
                app.state.directory = path
                app.state.settings = object()
                app.state.credential = object()
                app.state.intent_client_factory = Evaluator
                app.state.retriever = type("Retriever", (), {
                    "retrieve": None, "embed": None, "retrieve_vector": None,
                })()
                yield

            async def run(*args, **_kwargs):
                evaluator = args[3].__self__
                used.append(evaluator.model)
                emit = args[5]
                await emit({
                    "type": "match", "category": "address_change", "probability": 0.9,
                    "content_id": "test-01", "title": "Title", "content": "Content",
                    "endpoint_to_result_ms": 1,
                })
                await emit({"type": "finished", "matched": True})

            with patch.object(app.router, "lifespan_context", lifespan), \
                 patch("transcription_demo.app.run_recording", run):
                with TestClient(app) as client:
                    response = client.post("/run/test-01", json={"model": "gpt-6-luna"})
                    events = [json.loads(line) for line in response.text.splitlines()]
                    self.assertEqual(used, ["gpt-6-luna"])
                    self.assertEqual(events[0]["model"], "gpt-6-luna")
                    self.assertEqual(
                        client.post("/run/test-01", json={"model": "unknown"}).status_code,
                        400,
                    )

    def test_live_uses_query_model_and_rejects_unknown_models(self):
        used = []

        class Evaluator:
            def __init__(self, model):
                self.model = model

            async def classify(self, _):
                pass

            async def is_useful(self, *_):
                pass

        @asynccontextmanager
        async def lifespan(app):
            app.state.live_lock = asyncio.Lock()
            app.state.live_active = False
            app.state.settings = app.state.credential = object()
            app.state.intent_client_factory = Evaluator
            app.state.retriever = type("Retriever", (), {
                "retrieve": None, "embed": None, "retrieve_vector": None,
            })()
            yield

        async def run(frames, _settings, _credential, classify, _retrieve, emit, **_kwargs):
            used.append(classify.__self__.model)
            await emit({"type": "ready"})
            async for _ in frames:
                pass
            await emit({"type": "finished", "matched": False})

        with patch.object(app.router, "lifespan_context", lifespan), \
             patch("transcription_demo.app.run_frames", run), TestClient(app, base_url="http://localhost") as client:
            headers = {"origin": "http://localhost"}
            with self.assertRaises(WebSocketDisconnect):
                with client.websocket_connect(
                    "ws://localhost/live?model=unknown", headers=headers, subprotocols=["live-pcm-v2"]
                ):
                    pass
            with client.websocket_connect(
                "ws://localhost/live?model=gpt-6-luna", headers=headers, subprotocols=["live-pcm-v2"]
            ) as socket:
                self.assertEqual(socket.receive_json()["type"], "ready")
                socket.send_text('{"type":"stop"}')
                self.assertEqual(socket.receive_json()["type"], "stopping")
                self.assertEqual(socket.receive_json()["type"], "finished")
            self.assertEqual(used, ["gpt-6-luna"])


class BlobContentTests(unittest.IsolatedAsyncioTestCase):
    async def test_validates_blob_content_matches_the_search_hit(self):
        raw = json.dumps({"id": "test-01", "category": "address_change",
                          "title": "Blob title", "content": "Blob content"}).encode()
        with patch("transcription_demo.app.load_blob", new_callable=AsyncMock, return_value=raw) as load:
            self.assertEqual(await load_blob_content("test-01", "address_change"),
                             Content("test-01", "Blob title", "Blob content"))
            load.assert_awaited_once_with("content/test-01.json")
            with self.assertRaisesRegex(ValueError, "does not match"):
                await load_blob_content("test-01", "acupuncture_benefit")
            with self.assertRaisesRegex(ValueError, "Invalid content ID"):
                await load_blob_content("../other", "address_change")

    async def test_source_endpoint_reads_the_blob_content(self):
        from transcription_demo.app import source

        with patch("transcription_demo.app.manifest_record", new_callable=AsyncMock,
                   return_value={"category": "address_change"}), \
             patch("transcription_demo.app.load_blob_content", new_callable=AsyncMock,
                   return_value=Content("test-01", "Blob title", "Blob content")) as load:
            app.state.source = "blob"
            self.assertEqual(await source("test-01"),
                             {"id": "test-01", "title": "Blob title", "content": "Blob content"})
            load.assert_awaited_once_with("test-01", "address_change")
