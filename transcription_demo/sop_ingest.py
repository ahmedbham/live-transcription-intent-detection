"""Offline CU extraction and isolated publication of reviewed fictional SOPs."""

import argparse
import asyncio
import hashlib
import json
import os
import re
import time
from pathlib import Path
from urllib.parse import urlsplit

import httpx
from azure.identity import DefaultAzureCredential
from azure.search.documents import SearchClient
from azure.search.documents.indexes import SearchIndexClient
from azure.search.documents.indexes.models import (
    HnswAlgorithmConfiguration, SearchField, SearchFieldDataType, SearchIndex,
    SearchableField, SimpleField, VectorSearch, VectorSearchProfile,
)
from azure.storage.blob import BlobServiceClient

from .config import Settings
from .sop import Catalog, Procedure, SourceDocument, source_pages

CU_API = "2025-11-01"


async def analyze_pdf(http, endpoint, credential, data, timeout=480):
    endpoint = endpoint.rstrip("/")
    token = await asyncio.to_thread(credential.get_token, "https://cognitiveservices.azure.com/.default")
    headers = {"Authorization": f"Bearer {token.token}"}
    response = await http.post(
        f"{endpoint}/contentunderstanding/analyzers/prebuilt-layout:analyzeBinary",
        params={"api-version": CU_API, "stringEncoding": "codePoint"},
        headers={**headers, "Content-Type": "application/pdf"}, content=data)
    response.raise_for_status()
    location = response.headers["Operation-Location"]
    if urlsplit(location).netloc != urlsplit(endpoint).netloc or urlsplit(location).scheme != "https":
        raise ValueError("CU returned an untrusted polling destination.")
    started = time.monotonic()
    while time.monotonic() - started < timeout:
        response = await http.get(location, headers=headers)
        response.raise_for_status()
        result = response.json()
        status = result.get("status", "").lower()
        if status == "succeeded":
            return result
        if status in ("failed", "canceled", "cancelled"):
            raise RuntimeError(f"CU analysis {status}: {result.get('error', {}).get('code', 'unknown')}")
        await asyncio.sleep(2)
    raise TimeoutError("CU analysis did not finish in the configured polling window.")


def procedure_chunks(proc, maximum=2500):
    # Keep tables intact: oversized blocks are allowed as a single retrieval unit.
    blocks = proc.markdown.split("\n\n")
    chunks, current = [], ""
    in_table = False
    for block in blocks:
        if current and len(current) + len(block) > maximum and not in_table:
            chunks.append(current)
            current = ""
        current += ("\n\n" if current else "") + block
        if "<table" in block:
            in_table = True
        if "</table>" in block:
            in_table = False
    if current:
        chunks.append(current)
    return [f"{proc.heading}\n{text}" for text in chunks]


async def embed_texts(http, settings, credential, texts):
    token = await asyncio.to_thread(credential.get_token, "https://cognitiveservices.azure.com/.default")
    response = await http.post(settings.foundry_endpoint.rstrip("/") + "/openai/v1/embeddings",
                               headers={"Authorization": f"Bearer {token.token}"},
                               json={"model": settings.embedding_deployment, "input": texts})
    response.raise_for_status()
    data = sorted(response.json()["data"], key=lambda item: item["index"])
    if [row["index"] for row in data] != list(range(len(texts))):
        raise ValueError("Incomplete embedding batch.")
    return [row["embedding"] for row in data]


def index_definition(name, dimensions):
    return SearchIndex(
        name=name, fields=[
            SimpleField(name="id", type=SearchFieldDataType.String, key=True),
            SimpleField(name="procedure_id", type=SearchFieldDataType.String, filterable=True),
            SimpleField(name="revision", type=SearchFieldDataType.String, filterable=True),
            SimpleField(name="eligible", type=SearchFieldDataType.Boolean, filterable=True),
            SearchableField(name="title"), SearchableField(name="content"),
            SearchField(name="contentVector", type=SearchFieldDataType.Collection(SearchFieldDataType.Single),
                        searchable=True, vector_search_dimensions=dimensions,
                        vector_search_profile_name="sop-vectors")],
        vector_search=VectorSearch(algorithms=[HnswAlgorithmConfiguration(name="sop-hnsw")],
                                   profiles=[VectorSearchProfile(name="sop-vectors",
                                                                 algorithm_configuration_name="sop-hnsw")]))


async def ingest(directory, output, index_name, container_name, approve):
    settings = Settings.from_env()
    if index_name == settings.search_index or container_name == settings.storage_container:
        raise ValueError("SOP publication cannot overwrite existing demo resources.")
    if not index_name.startswith("sop-") or not container_name.startswith("sop-"):
        raise ValueError("Use dedicated sop- prefixed index/container names.")
    manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
    if manifest.get("synthetic_only") is not True:
        raise ValueError("This command accepts the fictional proof-of-concept corpus only.")
    output.mkdir(parents=True, exist_ok=True)
    credential = DefaultAzureCredential()
    proxy = os.environ.get("SOP_PROXY_URL")
    container = BlobServiceClient(settings.storage_endpoint, credential,
                                  proxies={"https": proxy} if proxy else None
                                  ).get_container_client(container_name)
    documents, procedures, timings = [], [], []
    try:
        async with httpx.AsyncClient(timeout=120) as http:
            for record in manifest["documents"]:
                path = directory / record["filename"]
                if path.resolve().parent != directory.resolve():
                    raise ValueError("Source filename must stay in the corpus directory.")
                data = path.read_bytes()
                digest = hashlib.sha256(data).hexdigest()
                if not re.fullmatch(r"[a-z0-9_-]+", record["id"]):
                    raise ValueError("Unsafe document identity.")
                cache = output / f"{record['id']}-{digest[:16]}-{CU_API}-layout-codepoint.json"
                started = time.monotonic()
                if cache.exists():
                    analysis = json.loads(cache.read_text(encoding="utf-8"))
                    cached = True
                else:
                    analysis = await analyze_pdf(http, settings.foundry_endpoint, credential, data)
                    cache.write_text(json.dumps(analysis), encoding="utf-8")
                    cached = False
                timings.append({"document": record["id"], "cached": cached,
                                "seconds": round(time.monotonic() - started, 3),
                                "usage": analysis.get("usage"), "api": CU_API,
                                "analyzer": "prebuilt-layout", "string_encoding": "codePoint"})
                doc = SourceDocument(
                    id=record["id"], version=record["version"], title=record["title"],
                    blob=f"sources/{record['id']}-{digest[:16]}.pdf", sha256=digest,
                    effective_date=record["effective_date"], retired=record.get("retired", False),
                    scope=record.get("scope", "demo"), approved=approve,
                    extraction_blob=f"extractions/{cache.name}")
                documents.append(doc)
                for spec in manifest["procedures"]:
                    if spec["document_id"] != doc.id:
                        continue
                    markdown, spans = source_pages(analysis, spec["pages"])
                    if spec["heading"].casefold() not in markdown.casefold():
                        raise ValueError(f"Required source heading missing: {spec['id']}")
                    procedures.append(Procedure(
                        id=spec["id"], document_id=doc.id, title=spec["title"], heading=spec["heading"],
                        pages=spec["pages"], markdown=markdown, spans=spans,
                        requires=spec.get("requires", {}), references=spec.get("references", [])))
            payload = {"synthetic_only": True, "documents": [d.model_dump(mode="json") for d in documents],
                       "procedures": [p.model_dump(mode="json") for p in procedures]}
            revision = hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()[:16]
            catalog = Catalog(revision=revision, **payload)
            (output / "catalog.json").write_text(catalog.model_dump_json(indent=2), encoding="utf-8")
            (output / "ingestion-report.json").write_text(json.dumps(timings, indent=2), encoding="utf-8")
            if not approve:
                print("Extraction staged for review. Review source spans/tables, then rerun with --approve-fictional.")
                return
            # Revision-specific index: activation is a separate app-setting change after successful publication.
            index = SearchIndexClient(settings.search_endpoint, credential)
            chunks = [(proc, text) for proc in procedures for text in procedure_chunks(proc)]
            vectors = await embed_texts(http, settings, credential, [text for _, text in chunks])
            existing = list(index.list_index_names())
            if index_name in existing:
                raise ValueError("Use a new SOP index name for each publication; existing index not overwritten.")
            index.create_index(index_definition(index_name, len(vectors[0])))
            docs = [{"id": f"{revision}-{n}", "procedure_id": proc.id, "revision": revision,
                     "eligible": catalog.eligible(proc), "title": proc.title, "content": text,
                     "contentVector": vector}
                    for n, ((proc, text), vector) in enumerate(zip(chunks, vectors, strict=True))]
            results = SearchClient(settings.search_endpoint, index_name, credential).upload_documents(docs)
            if any(not result.succeeded for result in results):
                raise RuntimeError("SOP Search publication failed; catalog not activated.")
            if not container.exists():
                container.create_container()
            for record, doc in zip(manifest["documents"], documents, strict=True):
                container.upload_blob(doc.blob, (directory / record["filename"]).read_bytes(), overwrite=False)
                cache = output / doc.extraction_blob.split("/")[-1]
                container.upload_blob(doc.extraction_blob, cache.read_bytes(), overwrite=False)
            container.upload_blob(f"catalogs/{revision}.json", catalog.model_dump_json(), overwrite=False)
            print(json.dumps({"index": index_name, "container": container_name,
                              "catalog_blob": f"catalogs/{revision}.json", "revision": revision,
                              "procedures": len(procedures), "chunks": len(chunks)}))
    finally:
        credential.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--index", required=True)
    parser.add_argument("--container", required=True)
    parser.add_argument("--approve-fictional", action="store_true")
    args = parser.parse_args()
    asyncio.run(ingest(args.directory, args.output, args.index, args.container, args.approve_fictional))


if __name__ == "__main__":
    main()
