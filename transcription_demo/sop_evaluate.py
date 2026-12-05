"""Evaluate source fidelity and fixed fictional SOP retrieval cases."""

import argparse
import asyncio
import json
import os
import statistics
import time
from pathlib import Path

import httpx
from azure.identity import DefaultAzureCredential
from azure.storage.blob import BlobServiceClient

from .config import Settings
from .retrieval import VectorRetriever
from .sop import Catalog, SopDecisionClient, SopQuery, SopService, SopSettings


def fidelity(catalog):
    required = {
        "residential-address-update": ["Street", "City", "State", "ZIP", "Effective date",
                                       "Footnote 1", "identity-verification", "mailing address"],
        "marriage-name-change": ["marriage document", "legal name", "identity-verification"],
        "identity-verification": ["second matching account detail", "stop", "do not record sensitive details"],
        "acupuncture-benefits": ["12 per calendar year", "20 per visit", "USD", "Not required", "Footnote 1"],
    }
    by_id = {proc.id: proc for proc in catalog.procedures}
    return [{"procedure": key, "missing": [text for text in values
                                           if text.casefold() not in by_id[key].markdown.casefold()]}
            for key, values in required.items()]


async def evaluate(manifest_path, catalog_path, output):
    settings = Settings.from_env()
    config = SopSettings.from_env()
    if config is None:
        raise ValueError("Evaluation requires explicit SOP activation settings.")
    catalog = Catalog.model_validate_json(catalog_path.read_text(encoding="utf-8"))
    cases = json.loads(manifest_path.read_text(encoding="utf-8"))["gold_queries"]
    credential = DefaultAzureCredential()
    results = []
    try:
        async with httpx.AsyncClient(timeout=30) as http:
            retriever = VectorRetriever(settings.foundry_endpoint, settings.embedding_deployment,
                                        credential, None, minimum_score=settings.minimum_score, http=http)
            decision = SopDecisionClient(settings.foundry_endpoint, settings.decision_deployment,
                                         credential, usefulness_threshold=0.8, client=http)
            service = SopService(config, settings.storage_endpoint, credential, retriever.embed,
                                 decision.is_useful, decision.resolve)
            proxy = os.environ.get("SOP_PROXY_URL")
            service.container = BlobServiceClient(settings.storage_endpoint, credential,
                                                  proxies={"https": proxy} if proxy else None
                                                  ).get_container_client(config.container)
            # Use the published catalog, not a local success-shaped substitute.
            actual = await service.catalog()
            if actual != catalog:
                raise ValueError("Published catalog differs from evaluated source.")
            for case in cases:
                started = time.monotonic()
                result = await service.query(SopQuery(query=case["query"], context=case["context"]))
                ids = ([result["primary"]["procedure_id"]] if result["primary"] else []) + [
                    item["procedure_id"] for item in result["alternatives"]]
                results.append({"id": case["id"], "expected": case["expected"],
                                "expected_status": case["expected_status"], "actual_ids": ids,
                                "actual_status": result["status"],
                                "primary": result["primary"]["procedure_id"] if result["primary"] else None,
                                "recall_hit": bool(set(ids[:5]) & set(case["expected"])) if case["expected"] else None,
                                "retrieval_hit": bool(set(result["candidate_ids"]) & set(case["expected"]))
                                                 if case["expected"] else None,
                                "status_correct": result["status"] == case["expected_status"],
                                "seconds": round(time.monotonic() - started, 3), "response": result})
                output.with_suffix(".partial.json").write_text(json.dumps(results, indent=2), encoding="utf-8")
            # Verify originals through the same eligibility/integrity path as the hosted API.
            verified = []
            for doc in catalog.documents:
                data = await service.pdf(doc.id)
                verified.append({"document": doc.id, "available": data is not None})
    finally:
        credential.close()
    latency = sorted(row["seconds"] for row in results)
    positive = [row for row in results if row["expected"]]
    source_checks = fidelity(catalog)
    report = {
        "synthetic_only": True, "revision": catalog.revision, "cases": len(results),
        "recall_at_5": sum(row["retrieval_hit"] for row in positive) / len(positive),
        "returned_recall_at_5": sum(row["recall_hit"] for row in positive) / len(positive),
        "primary_accuracy": sum(row["primary"] in row["expected"] for row in positive) / len(positive),
        "status_accuracy": sum(row["status_correct"] for row in results) / len(results),
        "latency_seconds": {"p50": statistics.median(latency), "p95": latency[int(.95 * (len(latency) - 1))]},
        "source_fidelity": source_checks, "pdf_checks": verified, "results": results,
        "cost": "Billing not yet reconciled; request/page counts are not actual monetary charges.",
        "limitations": ["Fictional narrow corpus with reviewed page boundaries, not automated general PDF segmentation.",
                       "Gold annotations and implementation share authorship; domain review is required.",
                       "Critical text checks do not prove visual table geometry or full semantic completeness."],
    }
    output.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps({key: value for key, value in report.items() if key != "results"}, indent=2))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--catalog", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    asyncio.run(evaluate(args.manifest, args.catalog, args.output))


if __name__ == "__main__":
    main()
