"""Compare direct hybrid, semantic reranking, and managed CU child retrieval."""

import argparse
import asyncio
import json
import time
from pathlib import Path

import httpx
from azure.identity import DefaultAzureCredential

from .config import Settings
from .sop import Catalog, SopSettings
from .sop_ingest import embed_texts


async def benchmark(manifest_path, catalog_path, managed_index, output):
    settings, sop = Settings.from_env(), SopSettings.from_env()
    if sop is None or not sop.index.startswith("sop-") or not managed_index.startswith("sop-"):
        raise ValueError("Benchmark requires dedicated SOP indexes and activation settings.")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    catalog = Catalog.model_validate_json(catalog_path.read_text(encoding="utf-8"))
    cases = [case for case in manifest["gold_queries"] if case["expected"]]
    credential = DefaultAzureCredential()
    rows = []
    try:
        token = await asyncio.to_thread(credential.get_token, "https://search.azure.com/.default")
        async with httpx.AsyncClient(timeout=60) as http:
            headers = {"Authorization": f"Bearer {token.token}"}
            params = {"api-version": "2026-10-01"}
            url = settings.search_endpoint.rstrip("/")
            response = await http.get(f"{url}/indexes/{sop.index}", params=params, headers=headers)
            response.raise_for_status()
            index = {key: value for key, value in response.json().items() if not key.startswith("@")}
            index["semantic"] = {"configurations": [{"name": "sop-semantic", "prioritizedFields": {
                "titleField": {"fieldName": "title"}, "prioritizedContentFields": [{"fieldName": "content"}]}}]}
            response = await http.put(f"{url}/indexes/{sop.index}", params=params, headers=headers, json=index)
            response.raise_for_status()
            vectors = await embed_texts(http, settings, credential, [case["query"] for case in cases])
            for case, vector in zip(cases, vectors, strict=True):
                row = {"id": case["id"]}
                for arm in ("hybrid", "reranked", "managed"):
                    managed = arm == "managed"
                    body = {
                        "search": case["query"], "top": 20,
                        "select": "title,chunk,page_from,page_to" if managed else "procedure_id",
                        "vectorQueries": [{"kind": "vector", "vector": vector, "k": 50,
                                           "fields": "vector" if managed else "contentVector"}],
                    }
                    if not managed:
                        body["filter"] = f"eligible eq true and revision eq '{catalog.revision}'"
                        body["vectorFilterMode"] = "preFilter"
                    if arm == "reranked":
                        body.update(queryType="semantic", semanticConfiguration="sop-semantic")
                    started = time.monotonic()
                    response = await http.post(
                        f"{url}/indexes/{managed_index if managed else sop.index}/docs/search",
                        params=params, headers=headers, json=body)
                    response.raise_for_status()
                    ids = []
                    for hit in response.json()["value"]:
                        if managed:
                            matches = [proc.id for proc in catalog.procedures if catalog.eligible(proc)
                                       and catalog.source(proc).blob.split("/")[-1] == hit["title"]
                                       and proc.pages[0] <= hit["page_to"] and proc.pages[-1] >= hit["page_from"]]
                        else:
                            matches = [hit["procedure_id"]]
                        ids.extend(item for item in matches if item not in ids)
                    row[arm] = {"ids": ids[:5], "hit": bool(set(ids[:5]) & set(case["expected"])),
                                "seconds": round(time.monotonic() - started, 3)}
                rows.append(row)
    finally:
        credential.close()
    report = {
        "positive_cases": len(cases),
        "recall_at_5": {arm: sum(row[arm]["hit"] for row in rows) / len(rows)
                        for arm in ("hybrid", "reranked", "managed")},
        "mapping_note": "Managed chunks are mapped to reviewed parent procedures by document and overlapping pages. "
                        "This measures candidate discovery, not procedural completeness or online safety.",
        "results": rows,
    }
    output.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps({key: value for key, value in report.items() if key != "results"}, indent=2))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--catalog", type=Path, required=True)
    parser.add_argument("--managed-index", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    asyncio.run(benchmark(args.manifest, args.catalog, args.managed_index, args.output))


if __name__ == "__main__":
    main()
