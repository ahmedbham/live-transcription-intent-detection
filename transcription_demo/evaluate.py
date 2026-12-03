"""Evaluate synthetic recordings against their scenario labels."""

import argparse
import array
import asyncio
import json
import math
import statistics
import sys
import time
import wave
from io import BytesIO
from pathlib import Path

import httpx
from azure.identity import DefaultAzureCredential
from azure.search.documents import SearchClient

from .config import Settings
from .credentials import CachedCredential
from .decision import DEFAULT_INTENT_MODEL, INTENT_MODELS, intent_client_factory
from .retrieval import VectorRetriever
from .runtime import run_recording
from .warmup import warmup


def synthetic_question_end_seconds(audio: bytes) -> float:
    """Estimate the end of the single customer question in a generated fixture."""
    with wave.open(BytesIO(audio), "rb") as recording:
        if (recording.getnchannels(), recording.getsampwidth(), recording.getframerate()) != (2, 2, 24000):
            raise ValueError("Expected 24 kHz stereo PCM16 fixture audio.")
        samples = array.array("h")
        samples.frombytes(recording.readframes(recording.getnframes()))
    if sys.byteorder != "little":
        samples.byteswap()
    for index in range(len(samples) - 2, -1, -2):
        if abs(samples[index]) > 64:
            return (index // 2 + 1) / 24000
    raise ValueError("Fixture has no audible customer question.")


async def evaluate(directory: Path, concurrency: int, model: str = DEFAULT_INTENT_MODEL):
    if concurrency < 1:
        raise ValueError("Concurrency must be at least one.")
    records = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
    settings = Settings.from_env()
    credential = CachedCredential(DefaultAzureCredential())
    semaphore = asyncio.Semaphore(concurrency)
    try:
        for scope in ("https://ai.azure.com/.default", "https://cognitiveservices.azure.com/.default",
                      "https://search.azure.com/.default"):
            await asyncio.to_thread(credential.get_token, scope)
        async with httpx.AsyncClient(timeout=10) as http:
            create_intent_client = intent_client_factory(
                settings.foundry_endpoint,
                settings.decision_deployment,
                settings.gpt_deployment,
                credential,
                client=http,
            )
            decision = create_intent_client(model)
            retriever = VectorRetriever(
                settings.foundry_endpoint, settings.embedding_deployment, credential,
                SearchClient(settings.search_endpoint, settings.search_index, credential),
                minimum_score=settings.minimum_score, http=http,
            )
            await warmup(decision, retriever)

            async def run(record):
                async with semaphore:
                    events = []
                    ready_time = None
                    match_time = None
                    async def emit(event):
                        nonlocal ready_time, match_time
                        if event["type"] == "ready":
                            ready_time = time.monotonic()
                        elif event["type"] == "match":
                            match_time = time.monotonic()
                        events.append(event)
                    try:
                        audio = await asyncio.to_thread((directory / f"{record['id']}.wav").read_bytes)
                        question_end = await asyncio.to_thread(synthetic_question_end_seconds, audio)
                        await run_recording(audio, settings, credential, decision.classify, retriever.retrieve, emit,
                                            prepare_query=retriever.embed, retrieve_prepared=retriever.retrieve_vector,
                                            is_useful=decision.is_useful)
                        matches = [event for event in events if event["type"] == "match"]
                        result = matches[0] if len(matches) == 1 else None
                        outcome = {
                            "id": record["id"],
                            "category_correct": bool(result and result["category"] == record["category"]),
                            "topic_correct": bool(result and result["content_id"] == record["id"]),
                            "endpoint_to_result_ms": result["endpoint_to_result_ms"] if result else None,
                            "question_end_to_result_ms": (
                                round((match_time - ready_time - question_end) * 1000)
                                if match_time is not None and ready_time is not None else None
                            ),
                            "warnings": [event["message"] for event in events if event["type"] == "warning"],
                        }
                    except Exception as exc:
                        outcome = {"id": record["id"], "category_correct": False, "topic_correct": False,
                                   "endpoint_to_result_ms": None, "warnings": [str(exc)]}
                    print(json.dumps(outcome), flush=True)
                    return outcome

            results = await asyncio.gather(*(run(record) for record in records))
    finally:
        credential.close()
    times = sorted(result["endpoint_to_result_ms"] for result in results if result["endpoint_to_result_ms"] is not None)
    question_times = sorted(
        result["question_end_to_result_ms"] for result in results
        if result.get("question_end_to_result_ms") is not None
    )
    summary = {
        "recordings": len(results),
        "category_correct": sum(result["category_correct"] for result in results),
        "topic_correct": sum(result["topic_correct"] for result in results),
        "with_warnings": sum(bool(result["warnings"]) for result in results),
        "latency_samples": len(times),
        "endpoint_to_result_p50_ms": statistics.median(times) if times else None,
        "endpoint_to_result_p95_ms": times[math.ceil(len(times) * 0.95) - 1] if times else None,
        "question_end_to_result_p50_ms": statistics.median(question_times) if question_times else None,
        "question_end_to_result_p95_ms": (
            question_times[math.ceil(len(question_times) * 0.95) - 1] if question_times else None
        ),
    }
    print(json.dumps({"summary": summary}), flush=True)
    return all(result["category_correct"] and result["topic_correct"] and not result["warnings"] for result in results)


def main():
    parser = argparse.ArgumentParser(description="Evaluate locally generated synthetic audio.")
    parser.add_argument("--directory", type=Path, default=Path("generated"))
    parser.add_argument("--concurrency", type=int, default=1)
    parser.add_argument("--model", choices=INTENT_MODELS, default=DEFAULT_INTENT_MODEL)
    args = parser.parse_args()
    if not asyncio.run(evaluate(args.directory, args.concurrency, args.model)):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
