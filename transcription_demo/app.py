"""Local synthetic-only demonstration UI."""

import asyncio
import json
import os
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
from azure.identity import DefaultAzureCredential
from azure.search.documents import SearchClient
from azure.storage.blob import BlobServiceClient
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles

from .config import Settings
from .conversation import Content
from .credentials import CachedCredential
from .decision import DecisionClient
from .retrieval import VectorRetriever
from .runtime import run_recording
from .warmup import warmup


@asynccontextmanager
async def lifespan(app):
    settings = Settings.from_env()
    source = os.environ.get("DATA_SOURCE", "blob")
    if source not in ("blob", "local"):
        raise ValueError("DATA_SOURCE must be 'blob' or 'local'.")
    credential = CachedCredential(DefaultAzureCredential())
    http = httpx.AsyncClient(timeout=10)
    app.state.settings = settings
    app.state.credential = credential
    app.state.source = source
    app.state.directory = Path(os.environ.get("GENERATED_DIR", "generated"))
    app.state.container = BlobServiceClient(settings.storage_endpoint, credential).get_container_client(
        settings.storage_container
    )
    app.state.decision = DecisionClient(settings.foundry_endpoint, settings.decision_deployment, credential, client=http)
    app.state.retriever = VectorRetriever(
        settings.foundry_endpoint, settings.embedding_deployment, credential,
        SearchClient(settings.search_endpoint, settings.search_index, credential),
        minimum_score=settings.minimum_score, http=http,
        resolve_content=load_blob_content if source == "blob" else None,
    )
    try:
        for scope in ("https://ai.azure.com/.default", "https://cognitiveservices.azure.com/.default",
                      "https://search.azure.com/.default"):
            await asyncio.to_thread(credential.get_token, scope)
        await warmup(app.state.decision, app.state.retriever)
        yield
    finally:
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


@app.post("/run/{recording_id}")
async def run(recording_id: str):
    audio = await recording(recording_id)

    async def stream():
        queue = asyncio.Queue()
        async def emit(event):
            await queue.put(event)

        async def process():
            try:
                await run_recording(
                    audio, app.state.settings, app.state.credential,
                    app.state.decision.classify, app.state.retriever.retrieve, emit,
                    prepare_query=app.state.retriever.embed,
                    retrieve_prepared=app.state.retriever.retrieve_vector,
                    is_useful=app.state.decision.is_useful,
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
