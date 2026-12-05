"""Local synthetic-only demonstration UI."""

import asyncio
import json
import logging
import os
import time
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlsplit

import httpx
from azure.core.exceptions import AzureError
from azure.identity import DefaultAzureCredential
from azure.search.documents import SearchClient
from azure.storage.blob import BlobServiceClient
from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .config import Settings
from .conversation import Content
from .credentials import CachedCredential
from .decision import (
    DEFAULT_INTENT_MODEL,
    intent_client_factory,
    parse_intent_model,
)
from .retrieval import VectorRetriever
from .runtime import run_frames, run_recording
from .warmup import warmup
from .sop import SopDecisionClient, SopQuery, SopService, SopSettings


@asynccontextmanager
async def lifespan(app):
    settings = Settings.from_env()
    source = os.environ.get("DATA_SOURCE", "blob")
    if source not in ("blob", "local"):
        raise ValueError("DATA_SOURCE must be 'blob' or 'local'.")
    credential = CachedCredential(DefaultAzureCredential())
    http = httpx.AsyncClient(timeout=10)
    app.state.settings = settings
    app.state.live_lock = asyncio.Lock()
    app.state.live_active = False
    app.state.credential = credential
    app.state.source = source
    app.state.directory = Path(os.environ.get("GENERATED_DIR", "generated"))
    app.state.container = BlobServiceClient(settings.storage_endpoint, credential).get_container_client(
        settings.storage_container
    )
    app.state.intent_client_factory = intent_client_factory(
        settings.foundry_endpoint,
        settings.decision_deployment,
        settings.gpt_deployment,
        credential,
        client=http,
    )
    app.state.decision = app.state.intent_client_factory(DEFAULT_INTENT_MODEL)
    app.state.retriever = VectorRetriever(
        settings.foundry_endpoint, settings.embedding_deployment, credential,
        SearchClient(settings.search_endpoint, settings.search_index, credential),
        minimum_score=settings.minimum_score, http=http,
        resolve_content=load_blob_content if source == "blob" else None,
    )
    sop_settings = SopSettings.from_env()
    sop_decision = SopDecisionClient(settings.foundry_endpoint, settings.decision_deployment,
                                     credential, usefulness_threshold=0.8, client=http)
    app.state.sop = (SopService(sop_settings, settings.storage_endpoint, credential,
                                app.state.retriever.embed, sop_decision.is_useful, sop_decision.resolve)
                     if sop_settings else None)
    app.state.sop_slots = asyncio.Semaphore(2)
    try:
        for scope in ("https://ai.azure.com/.default", "https://cognitiveservices.azure.com/.default",
                      "https://search.azure.com/.default"):
            await asyncio.to_thread(credential.get_token, scope)
        await warmup(app.state.decision, app.state.retriever)
        if app.state.sop is not None:
            catalog = await asyncio.wait_for(app.state.sop.catalog(), timeout=30)
            logging.getLogger("uvicorn.error").info("SOP catalog ready revision=%s procedures=%d",
                                                   catalog.revision, len(catalog.procedures))
        yield
    finally:
        if app.state.sop is not None:
            app.state.sop.close()
        await http.aclose()
        credential.close()


app = FastAPI(lifespan=lifespan)
app.mount("/static", StaticFiles(directory=Path(__file__).parent / "static"), name="static")


async def load_blob(name):
    def load():
        if app.state.source == "local":
            return (app.state.directory / name).read_bytes()
        return app.state.container.download_blob(name).readall()
    return await asyncio.to_thread(load)


def content_from_record(record, content_id: str, category: str) -> Content:
    if (
        not isinstance(record, dict)
        or record.get("id") != content_id
        or record.get("category") != category
        or not all(isinstance(record.get(key), str) and record[key].strip() for key in ("title", "content"))
    ):
        raise ValueError("Source content does not match the expected ID and category.")
    return Content(content_id, record["title"], record["content"])


async def load_blob_content(content_id: str, category: str) -> Content:
    if not content_id or any(ch not in "abcdefghijklmnopqrstuvwxyz0123456789-_" for ch in content_id):
        raise ValueError("Invalid content ID returned by Search.")
    record = json.loads(await load_blob(f"content/{content_id}.json"))
    return content_from_record(record, content_id, category)


async def manifest():
    raw = await load_blob("manifest.json")
    records = json.loads(raw)
    if not isinstance(records, list):
        raise ValueError("Synthetic manifest is invalid.")
    return records


async def manifest_record(recording_id):
    records = await manifest()
    record = next((item for item in records if item.get("id") == recording_id), None)
    if record is None:
        raise HTTPException(status_code=404, detail="Unknown synthetic recording.")
    # IDs come from the manifest, but must still be safe as local and blob paths.
    if not recording_id or any(ch not in "abcdefghijklmnopqrstuvwxyz0123456789-_" for ch in recording_id):
        raise HTTPException(status_code=400, detail="Invalid recording ID.")
    return record


async def recording(recording_id):
    await manifest_record(recording_id)
    name = f"{recording_id}.wav" if app.state.source == "local" else f"audio/{recording_id}.wav"
    return await load_blob(name)


@app.get("/")
async def index():
    return FileResponse(Path(__file__).parent / "static" / "index.html")


@app.get("/sop/status")
async def sop_status():
    return {"enabled": getattr(app.state, "sop", None) is not None, "synthetic_only": True}


def sop_service():
    service = getattr(app.state, "sop", None)
    if service is None:
        raise HTTPException(404, "SOP experiment is not enabled.")
    return service


@app.post("/sop/query")
async def sop_query(request: SopQuery):
    service = sop_service()
    try:
        async with asyncio.timeout(30):
            async with app.state.sop_slots:
                return await service.query(request)
    except (TimeoutError, httpx.HTTPError, AzureError, ValueError) as exc:
        logging.getLogger("uvicorn.error").error("SOP retrieval failed (%s).", type(exc).__name__)
        raise HTTPException(503, "SOP retrieval did not complete; no procedure was selected.") from exc


@app.get("/sop/sources/{document_id}")
async def sop_source(document_id: str):
    service = sop_service()
    try:
        data = await service.pdf(document_id)
    except (ValueError, AzureError) as exc:
        logging.getLogger("uvicorn.error").error("SOP source verification failed (%s).", type(exc).__name__)
        raise HTTPException(503, "The original source could not be verified.") from exc
    if data is None:
        raise HTTPException(404, "Source unavailable.")
    return Response(data, media_type="application/pdf",
                    headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})


def selected_intent_client(model: str):
    factory = getattr(app.state, "intent_client_factory", None)
    if factory is not None:
        return factory(model)
    if model == DEFAULT_INTENT_MODEL and hasattr(app.state, "decision"):
        return app.state.decision
    raise ValueError("Unsupported intent model.")


@app.get("/recordings")
async def recordings():
    return [{"id": item["id"], "category": item["category"], "topic": item["topic"]} for item in await manifest()]


@app.get("/audio/{recording_id}")
async def playback(recording_id: str):
    return Response(await recording(recording_id), media_type="audio/wav", headers={"Cache-Control": "no-store"})


@app.get("/sources/{content_id}")
async def source(content_id: str):
    record = await manifest_record(content_id)
    if app.state.source == "blob":
        content = await load_blob_content(content_id, record["category"])
    else:
        document = await asyncio.to_thread(
            app.state.retriever.search.get_document, key=content_id,
            selected_fields=["id", "category", "title", "content"],
        )
        content = content_from_record(document, content_id, record["category"])
    return {"id": content.id, "title": content.title, "content": content.text}


class RunRequest(BaseModel):
    model: str = Field(default=DEFAULT_INTENT_MODEL, max_length=32)


@app.post("/run/{recording_id}")
async def run(recording_id: str, request: RunRequest | None = None):
    try:
        model = parse_intent_model(request.model if request is not None else None)
        evaluator = selected_intent_client(model)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    audio = await recording(recording_id)

    async def stream():
        queue = asyncio.Queue()
        async def emit(event):
            await queue.put(event)

        async def process():
            try:
                async def emit_result(event):
                    if event["type"] == "match":
                        event = {**event, "model": model}
                    await emit(event)

                await run_recording(
                    audio, app.state.settings, app.state.credential,
                    evaluator.classify, app.state.retriever.retrieve, emit_result,
                    prepare_query=app.state.retriever.embed,
                    retrieve_prepared=app.state.retriever.retrieve_vector,
                    is_useful=evaluator.is_useful,
                )
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                await emit({"type": "error", "message": str(exc)})
            finally:
                await queue.put(None)

        task = asyncio.create_task(process())
        try:
            while True:
                event = await queue.get()
                if event is None:
                    break
                yield json.dumps(event) + "\n"
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    return StreamingResponse(stream(), media_type="application/x-ndjson", headers={"Cache-Control": "no-store"})


LIVE_DURATION = 120
LIVE_FRAME_BYTES = 960
LIVE_SEND_TIMEOUT = 5


class LiveProtocolError(ValueError):
    pass


def valid_live_origin(websocket: WebSocket) -> bool:
    origin = websocket.headers.get("origin", "")
    host = websocket.headers.get("host", "")
    try:
        parts = urlsplit(origin)
        if (parts.scheme not in ("http", "https") or not parts.hostname or parts.path
                or parts.query or parts.fragment or parts.username or parts.password
                or parts.netloc.lower() != host.lower()):
            return False
        if parts.scheme == "http" and parts.hostname not in ("localhost", "127.0.0.1", "::1"):
            return False
        return True
    except ValueError:
        return False


@app.websocket("/live")
async def live(websocket: WebSocket):
    model_values = websocket.query_params.getlist("model")
    try:
        if len(model_values) > 1:
            raise ValueError("Only one intent model may be selected.")
        model = parse_intent_model(model_values[0] if model_values else None)
        evaluator = selected_intent_client(model)
    except ValueError as exc:
        await websocket.close(code=1008, reason=str(exc))
        return
    if not valid_live_origin(websocket) or "live-pcm-v2" not in websocket.scope.get("subprotocols", []):
        await websocket.close(code=1008, reason="Invalid origin or protocol.")
        return
    async with app.state.live_lock:
        if app.state.live_active:
            await websocket.close(code=1008, reason="Another live session is active.")
            return
        app.state.live_active = True

    accepted = False
    send_lock = asyncio.Lock()
    started = None

    async def emit(event):
        nonlocal started
        if event["type"] == "match":
            event = {**event, "model": model}
        if event["type"] == "warning":
            event = {"type": "warning", "message": "Intent or retrieval failed; listening continues."}
        async with send_lock:
            async with asyncio.timeout(LIVE_SEND_TIMEOUT):
                await websocket.send_json(event)
        if event["type"] == "ready":
            started = time.monotonic()

    async def frames():
        active_speaker = None
        count = 0
        switches = 0
        while True:
            remaining = LIVE_DURATION - (time.monotonic() - started)
            if remaining <= 0:
                await emit({"type": "stopping", "reason": "time_limit"})
                return
            try:
                message = await asyncio.wait_for(websocket.receive(), remaining)
            except TimeoutError:
                await emit({"type": "stopping", "reason": "time_limit"})
                return
            if message["type"] == "websocket.disconnect":
                raise WebSocketDisconnect(message.get("code", 1000))
            if message.get("text") is not None:
                text = message["text"]
                if len(text) > 128:
                    raise LiveProtocolError("Invalid live control message.")
                try:
                    control = json.loads(text)
                except json.JSONDecodeError as exc:
                    raise LiveProtocolError("Invalid live control message.") from exc
                if control == {"type": "stop"}:
                    await emit({"type": "stopping", "reason": "requested"})
                    return
                if (not isinstance(control, dict) or set(control) != {"type", "speaker"}
                        or control.get("type") != "speaker"
                        or control.get("speaker") not in ("customer", "representative")
                        or control["speaker"] == active_speaker):
                    raise LiveProtocolError("Invalid live speaker selection.")
                switches += 1
                if switches > 4 * (time.monotonic() - started + 1):
                    raise LiveProtocolError("Speaker selections arrived too quickly.")
                if active_speaker is not None:
                    yield active_speaker, None
                active_speaker = control["speaker"]
                continue
            frame = message.get("bytes")
            if frame is None or len(frame) != LIVE_FRAME_BYTES + 1 or frame[0] not in (0, 1):
                raise LiveProtocolError("Invalid live audio frame.")
            speaker = ("customer", "representative")[frame[0]]
            if speaker != active_speaker:
                raise LiveProtocolError("Audio does not match the selected speaker.")
            count += 1
            if count > 50 * (time.monotonic() - started + 1):
                raise LiveProtocolError("Live audio frames arrived too quickly.")
            if count % 50 == 0:
                await emit({"type": "audio_received", "frames": count})
            yield speaker, frame[1:]

    try:
        await websocket.accept(subprotocol="live-pcm-v2")
        accepted = True
        await run_frames(
            frames(), app.state.settings, app.state.credential,
            evaluator.classify, app.state.retriever.retrieve, emit,
            prepare_query=app.state.retriever.embed,
            retrieve_prepared=app.state.retriever.retrieve_vector,
            is_useful=evaluator.is_useful,
            drain_timeout=10, send_timeout=LIVE_SEND_TIMEOUT,
        )
    except WebSocketDisconnect:
        pass
    except Exception as exc:
        if accepted:
            if isinstance(exc, TimeoutError):
                message = "Live processing timed out; pending results may be incomplete."
            elif isinstance(exc, LiveProtocolError):
                message = str(exc)
            else:
                message = "Live processing failed. Check service availability and try again."
            try:
                await emit({"type": "error", "message": message})
            except (WebSocketDisconnect, RuntimeError, TimeoutError, OSError):
                pass
    finally:
        if accepted:
            try:
                await websocket.close()
            except (WebSocketDisconnect, RuntimeError, OSError):
                pass
        async with app.state.live_lock:
            app.state.live_active = False
