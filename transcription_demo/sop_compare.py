"""Run an isolated managed CU/Search semantic-chunking comparison."""

import argparse
import asyncio
import json
import time
from pathlib import Path

import httpx
from azure.identity import DefaultAzureCredential

from .config import Settings

SEARCH_API = "2026-10-01"


def definitions(name, container, storage_id, settings):
    fields = [
        {"name": "chunk_id", "type": "Edm.String", "key": True, "searchable": True, "analyzer": "keyword"},
        {"name": "parent_id", "type": "Edm.String", "filterable": True},
        {"name": "title", "type": "Edm.String", "searchable": True},
        {"name": "chunk", "type": "Edm.String", "searchable": True},
        {"name": "page_from", "type": "Edm.Int32", "filterable": True},
        {"name": "page_to", "type": "Edm.Int32", "filterable": True},
        {"name": "vector", "type": "Collection(Edm.Single)", "searchable": True,
         "dimensions": 1536, "vectorSearchProfile": "profile"},
    ]
    index = {"name": name, "fields": fields, "vectorSearch": {
        "profiles": [{"name": "profile", "algorithm": "hnsw"}],
        "algorithms": [{"name": "hnsw", "kind": "hnsw"}]}}
    skillset = {
        "name": name,
        "skills": [
            {"@odata.type": "#Microsoft.Skills.Util.ContentUnderstandingSkill",
             "name": "layout", "context": "/document",
             "chunkingProperties": {"method": "semantic", "unit": "tokens", "maximumLength": 500},
             "extractionOptions": ["locationMetadata"],
             "inputs": [{"name": "file_data", "source": "/document/file_data"}],
             "outputs": [{"name": "text_sections", "targetName": "text_sections"}]},
            {"@odata.type": "#Microsoft.Skills.Text.AzureOpenAIEmbeddingSkill",
             "name": "embedding", "context": "/document/text_sections/*",
             "resourceUri": settings.foundry_endpoint, "deploymentId": settings.embedding_deployment,
             "modelName": "text-embedding-3-small", "dimensions": 1536,
             "inputs": [{"name": "text", "source": "/document/text_sections/*/content"}],
             "outputs": [{"name": "embedding", "targetName": "vector"}]},
        ],
        "cognitiveServices": {"@odata.type": "#Microsoft.Azure.Search.AIServicesByIdentity",
                              "subdomainUrl": settings.foundry_endpoint, "identity": None},
        "indexProjections": {
            "selectors": [{"targetIndexName": name, "parentKeyFieldName": "parent_id",
                           "sourceContext": "/document/text_sections/*", "mappings": [
                               {"name": "chunk", "source": "/document/text_sections/*/content"},
                               {"name": "vector", "source": "/document/text_sections/*/vector"},
                               {"name": "title", "source": "/document/metadata_storage_name"},
                               {"name": "page_from", "source": "/document/text_sections/*/locationMetadata/pageNumberFrom"},
                               {"name": "page_to", "source": "/document/text_sections/*/locationMetadata/pageNumberTo"},
                           ]}],
            "parameters": {"projectionMode": "skipIndexingParentDocuments"},
        },
    }
    datasource = {"name": name, "type": "azureblob",
                  "credentials": {"connectionString": f"ResourceId={storage_id};"},
                  "container": {"name": container, "query": "sources/"}}
    indexer = {"name": name, "dataSourceName": name, "targetIndexName": name, "skillsetName": name,
               "parameters": {"maxFailedItems": 0, "maxFailedItemsPerBatch": 0,
                              "configuration": {"allowSkillsetToReadFileData": True,
                                                "parsingMode": "default",
                                                "executionEnvironment": "private"}}}
    return [("indexes", index), ("datasources", datasource), ("skillsets", skillset), ("indexers", indexer)]


async def compare(name, container, storage_id, output):
    if not name.startswith("sop-") or not container.startswith("sop-"):
        raise ValueError("Managed comparison requires dedicated sop- names.")
    settings = Settings.from_env()
    credential = DefaultAzureCredential()
    started = time.monotonic()
    report = {"api": SEARCH_API, "name": name, "status": "in_progress"}
    output.mkdir(parents=True, exist_ok=True)
    objects = definitions(name, container, storage_id, settings)
    (output / "managed-definitions.json").write_text(json.dumps(objects, indent=2), encoding="utf-8")
    try:
        token = await asyncio.to_thread(credential.get_token, "https://search.azure.com/.default")
        async with httpx.AsyncClient(
                base_url=settings.search_endpoint, headers={"Authorization": f"Bearer {token.token}"},
                params={"api-version": SEARCH_API}, timeout=120) as http:
            for kind, body in objects:
                # Never replace objects belonging to another experiment.
                existing = await http.get(f"/{kind}/{name}")
                if existing.status_code != 404:
                    existing.raise_for_status()
                    raise ValueError(f"{kind}/{name} exists; choose a fresh namespace.")
                response = await http.put(f"/{kind}/{name}", json=body)
                response.raise_for_status()
            while time.monotonic() - started < 900:
                response = await http.get(f"/indexers/{name}/status")
                response.raise_for_status()
                state = response.json()
                (output / "managed-status.json").write_text(json.dumps(state, indent=2), encoding="utf-8")
                last = state.get("lastResult") or {}
                if last.get("status") in ("success", "transientFailure", "persistentFailure"):
                    report.update(status=last["status"], result=last)
                    if last["status"] != "success":
                        raise RuntimeError("Managed indexing failed; see saved status/error evidence.")
                    break
                await asyncio.sleep(10)
            else:
                raise TimeoutError("Managed indexing exceeded the 15-minute comparison window.")
            response = await http.post(f"/indexes/{name}/docs/search",
                                       json={"search": "*", "top": 1000, "select": "title,chunk,page_from,page_to"})
            response.raise_for_status()
            (output / "managed-chunks.json").write_text(json.dumps(response.json(), indent=2), encoding="utf-8")
    except httpx.HTTPStatusError as exc:
        report.update(status="blocked", http_status=exc.response.status_code,
                      error=exc.response.json().get("error", {}))
        raise
    finally:
        report["elapsed_seconds"] = round(time.monotonic() - started, 3)
        (output / "managed-report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
        credential.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--name", required=True)
    parser.add_argument("--container", required=True)
    parser.add_argument("--storage-resource-id", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    asyncio.run(compare(args.name, args.container, args.storage_resource_id, args.output))


if __name__ == "__main__":
    main()
