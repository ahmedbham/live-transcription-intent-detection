import json
import tempfile
import unittest
from contextlib import asynccontextmanager
from pathlib import Path
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

from transcription_demo.app import app, load_blob_content
from transcription_demo.conversation import Content


class AppTests(unittest.TestCase):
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
