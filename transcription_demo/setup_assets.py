"""Upload synthetic fixtures and create their dedicated vector index."""

import argparse
import json
from pathlib import Path

import httpx
from azure.core.exceptions import ResourceExistsError, ResourceNotFoundError
from azure.identity import DefaultAzureCredential
from azure.search.documents import SearchClient
from azure.search.documents.indexes import SearchIndexClient
from azure.search.documents.indexes.models import (
    HnswAlgorithmConfiguration, SearchField, SearchFieldDataType, SearchIndex,
    SearchableField, SimpleField, VectorSearch, VectorSearchProfile,
)
from azure.storage.blob import BlobServiceClient

from .config import Settings


def upload_blobs(settings, credential, directory, records):
    service = BlobServiceClient(settings.storage_endpoint, credential=credential)
    container = service.get_container_client(settings.storage_container)
    try:
        container.create_container()
    except ResourceExistsError:
        pass
    for record in records:
        with (directory / f"{record['id']}.wav").open("rb") as audio:
            container.upload_blob(f"audio/{record['id']}.wav", audio, overwrite=True)
        container.upload_blob(f"content/{record['id']}.json", json.dumps(record), overwrite=True)
    container.upload_blob("manifest.json", json.dumps(records, indent=2), overwrite=True)


def upload_index(settings, credential, records):
    token = credential.get_token("https://cognitiveservices.azure.com/.default").token
    response = httpx.post(
        settings.foundry_endpoint.rstrip("/") + "/openai/v1/embeddings",
        headers={"Authorization": f"Bearer {token}"},
        json={"model": settings.embedding_deployment, "input": [record["content"] for record in records]},
        timeout=120,
    )
    response.raise_for_status()
    vectors = sorted(response.json()["data"], key=lambda item: item["index"])
    if len(vectors) != len(records) or [item["index"] for item in vectors] != list(range(len(records))):
        raise ValueError("The embedding response does not match the input records.")
    dimensions = len(vectors[0]["embedding"])
    if dimensions == 0 or any(len(item["embedding"]) != dimensions for item in vectors):
        raise ValueError("Inconsistent embedding dimensions.")
    index = SearchIndex(
        name=settings.search_index,
        fields=[
            SimpleField(name="id", type=SearchFieldDataType.String, key=True),
            SimpleField(name="category", type=SearchFieldDataType.String, filterable=True),
            SearchableField(name="title"),
            SearchableField(name="content"),
            SearchField(name="contentVector", type=SearchFieldDataType.Collection(SearchFieldDataType.Single),
                        searchable=True, vector_search_dimensions=dimensions,
                        vector_search_profile_name="vector-profile"),
        ],
        vector_search=VectorSearch(
            algorithms=[HnswAlgorithmConfiguration(name="hnsw")],
            profiles=[VectorSearchProfile(name="vector-profile", algorithm_configuration_name="hnsw")],
        ),
    )
    indexes = SearchIndexClient(settings.search_endpoint, credential)
    try:
        existing = indexes.get_index(settings.search_index)
    except ResourceNotFoundError:
        indexes.create_index(index)
    else:
        fields = {field.name: field for field in existing.fields}
        if not {"id", "category", "title", "content", "contentVector"} <= fields.keys() or (
            fields["contentVector"].vector_search_dimensions != dimensions
        ):
            raise ValueError("The existing index has an incompatible schema; choose a different index name.")
    docs = [
        {"id": record["id"], "category": record["category"], "title": record["title"],
         "content": record["content"], "contentVector": vector["embedding"]}
        for record, vector in zip(records, vectors, strict=True)
    ]
    results = SearchClient(settings.search_endpoint, settings.search_index, credential).upload_documents(docs)
    failures = [result.key for result in results if not result.succeeded]
    if failures:
        raise RuntimeError(f"Search indexing failed for: {', '.join(failures)}")


def main():
    parser = argparse.ArgumentParser(description="Publish generated synthetic assets.")
    parser.add_argument("--directory", type=Path, default=Path("generated"))
    parser.add_argument("--only", choices=["blob", "search", "all"], default="all")
    args = parser.parse_args()
    records = json.loads((args.directory / "manifest.json").read_text(encoding="utf-8"))
    if not records:
        raise ValueError("The manifest has no records.")
    settings = Settings.from_env()
    credential = DefaultAzureCredential()
    try:
        if args.only in ("blob", "all"):
            upload_blobs(settings, credential, args.directory, records)
            print(f"Uploaded {len(records)} synthetic recordings and content items.")
        if args.only in ("search", "all"):
            upload_index(settings, credential, records)
            print(f"Indexed {len(records)} synthetic content items.")
    finally:
        credential.close()


if __name__ == "__main__":
    main()
