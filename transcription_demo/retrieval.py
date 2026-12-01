"""Embedding-backed Azure AI Search retrieval."""

import asyncio
import logging
import math
from typing import Awaitable, Callable

import httpx
from azure.search.documents import SearchClient
from azure.search.documents.models import VectorizedQuery

from .conversation import Content
from .decision import INTENTS, Intent, TokenCredential

logger = logging.getLogger("uvicorn.error")


def retrieval_query(transcript: str) -> str:
    lines = transcript.splitlines()
    customer = [line.removeprefix("customer: ").strip() for line in lines if line.startswith("customer: ")]
    if not customer:
        raise ValueError("The transcript has no customer speech.")
    if len(customer[-1].split()) <= 3:
        return transcript
    return "\n".join(customer)


class VectorRetriever:
    def __init__(
        self,
        endpoint: str,
        deployment: str,
        credential: TokenCredential,
        search: SearchClient,
        *,
        minimum_score: float,
        http: httpx.AsyncClient | None = None,
        resolve_content: Callable[[str, str], Awaitable[Content]] | None = None,
    ) -> None:
        if not endpoint.startswith("https://") or not deployment:
            raise ValueError("An HTTPS Foundry endpoint and embedding deployment are required.")
        if not math.isfinite(minimum_score) or not 0 <= minimum_score <= 1:
            raise ValueError("A calibrated minimum vector score between 0 and 1 is required.")
        self.endpoint = endpoint.rstrip("/")
        self.deployment = deployment
        self.credential = credential
        self.search = search
        self.minimum_score = minimum_score
        self.http = http
        self.resolve_content = resolve_content

    async def retrieve(self, intent: Intent, transcript: str) -> Content | None:
        if intent.category not in INTENTS or intent.category == "none":
            raise ValueError("Invalid intent category.")
        embedding = await self.embed(transcript)
        return await self.retrieve_vector(intent, embedding)

    async def embed(self, transcript: str) -> list[float]:
        if not transcript.strip():
            raise ValueError("A nonempty transcript is required.")
        token = await asyncio.to_thread(self.credential.get_token, "https://cognitiveservices.azure.com/.default")
        headers = {"Authorization": f"Bearer {token.token}"}
        body = {"model": self.deployment, "input": retrieval_query(transcript)}
        url = f"{self.endpoint}/openai/v1/embeddings"
        if self.http is None:
            async with httpx.AsyncClient(timeout=10) as client:
                response = await client.post(url, headers=headers, json=body)
        else:
            response = await self.http.post(url, headers=headers, json=body)
        response.raise_for_status()
        try:
            embedding = response.json()["data"][0]["embedding"]
            if not isinstance(embedding, list) or not embedding or any(
                isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value)
                for value in embedding
            ):
                raise ValueError("Invalid vector")
        except (KeyError, IndexError, TypeError, ValueError) as exc:
            raise ValueError("Invalid embedding response") from exc
        return embedding

    async def retrieve_vector(self, intent: Intent, embedding: list[float]) -> Content | None:
        if intent.category not in INTENTS or intent.category == "none":
            raise ValueError("Invalid intent category.")

        def search():
            results = self.search.search(
                search_text=None,
                vector_queries=[VectorizedQuery(vector=embedding, fields="contentVector")],
                filter=f"category eq '{intent.category}'",
                vector_filter_mode="preFilter",
                select=["id", "title", "content", "category"],
                top=1,
            )
            return next(iter(results), None)

        result = await asyncio.to_thread(search)
        if result is None:
            logger.info("stage=search found=false")
            return None
        try:
            score = result["@search.score"]
            if isinstance(score, bool) or not isinstance(score, (int, float)) or not math.isfinite(score):
                raise ValueError("Invalid score")
            if result["category"] != intent.category:
                raise ValueError("Unexpected category")
            if not all(isinstance(result[key], str) and result[key].strip() for key in ("id", "title", "content")):
                raise ValueError("Invalid content")
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError("Invalid Search result") from exc
        logger.info("stage=search score=%.3f accepted=%s", score, score >= self.minimum_score)
        if score < self.minimum_score:
            return None
        if self.resolve_content is not None:
            return await self.resolve_content(result["id"], intent.category)
        return Content(result["id"], result["title"], result["content"])
