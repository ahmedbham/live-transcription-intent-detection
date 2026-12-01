"""Warm shared service connections before processing recordings."""

import asyncio
import logging

logger = logging.getLogger("uvicorn.error")


async def warmup(decision, retriever):
    def search():
        return next(iter(retriever.search.search(search_text=None, select=["id"], top=1)), None)

    checks = (
        ("decision", decision.classify("customer: Hello.")),
        ("embedding", retriever.embed("customer: Hello.")),
        ("search", asyncio.to_thread(search)),
    )
    results = await asyncio.gather(*(check for _, check in checks), return_exceptions=True)
    for (name, _), result in zip(checks, results, strict=True):
        if isinstance(result, Exception):
            logger.warning("stage=warmup service=%s failed: %s", name, result)
