"""Bounded transcript and one-result intent/retrieval state."""

import asyncio
import logging
import time
from collections import deque
from dataclasses import dataclass
from typing import Awaitable, Callable, Literal

from .decision import Intent

Speaker = Literal["customer", "representative"]
logger = logging.getLogger("uvicorn.error")


@dataclass(frozen=True)
class Turn:
    speaker: Speaker
    text: str
    timestamp: float


@dataclass(frozen=True)
class Content:
    id: str
    title: str
    text: str


@dataclass(frozen=True)
class Match:
    intent: Intent
    content: Content


class Conversation:
    def __init__(
        self,
        classify: Callable[[str], Awaitable[Intent | None]],
        retrieve: Callable[[Intent, str], Awaitable[Content | None]],
        *,
        prepare_query: Callable[[str], Awaitable[list[float]]] | None = None,
        retrieve_prepared: Callable[[Intent, list[float]], Awaitable[Content | None]] | None = None,
        is_useful: Callable[[str, str], Awaitable[bool]] | None = None,
        window_seconds: float = 60,
        max_characters: int = 12000,
    ) -> None:
        if window_seconds <= 0 or max_characters <= 0:
            raise ValueError("Transcript limits must be positive.")
        if (prepare_query is None) != (retrieve_prepared is None):
            raise ValueError("Both prefetch callbacks must be provided together.")
        self.classify = classify
        self.retrieve = retrieve
        self.prepare_query = prepare_query
        self.retrieve_prepared = retrieve_prepared
        self.is_useful = is_useful
        self.window_seconds = window_seconds
        self.max_characters = max_characters
        self.turns: deque[Turn] = deque()
        self.match: Match | None = None
        self._lock = asyncio.Lock()
        self._last_timestamp = float("-inf")

    def add_turn(self, speaker: Speaker, text: str, timestamp: float) -> None:
        if speaker not in ("customer", "representative"):
            raise ValueError("Unknown speaker.")
        if timestamp < self._last_timestamp:
            raise ValueError("Turn timestamps must be nondecreasing.")
        self._last_timestamp = timestamp
        self._prune(timestamp)
        if text.strip():
            self.turns.append(Turn(speaker, text.strip(), timestamp))
            self._prune(timestamp)

    def _prune(self, now: float) -> None:
        while self.turns and self.turns[0].timestamp < now - self.window_seconds:
            self.turns.popleft()
        while len(self.turns) > 1 and sum(len(turn.text) for turn in self.turns) > self.max_characters:
            self.turns.popleft()
        if self.turns and len(self.turns[0].text) > self.max_characters:
            turn = self.turns[0]
            self.turns[0] = Turn(turn.speaker, turn.text[-self.max_characters :], turn.timestamp)

    def transcript(self, now: float) -> str:
        self._prune(now)
        return "\n".join(f"{turn.speaker}: {turn.text}" for turn in self.turns)

    async def evaluate(self, now: float) -> Match | None:
        async with self._lock:
            if self.match is not None:
                return self.match
            transcript = self.transcript(now)
            if not transcript or not any(turn.speaker == "customer" for turn in self.turns):
                return None
            task = asyncio.create_task(self.prepare_query(transcript)) if self.prepare_query else None
            started = time.monotonic()
            try:
                try:
                    intent = await self.classify(transcript)
                finally:
                    logger.info("stage=decision duration_ms=%.0f", (time.monotonic() - started) * 1000)
                if intent is None:
                    return None
                started = time.monotonic()
                try:
                    if task is not None and self.retrieve_prepared is not None:
                        content = await self.retrieve_prepared(intent, await task)
                    else:
                        content = await self.retrieve(intent, transcript)
                finally:
                    logger.info("stage=retrieval duration_ms=%.0f", (time.monotonic() - started) * 1000)
            finally:
                if task is not None:
                    if not task.done():
                        task.cancel()
                    result = (await asyncio.gather(task, return_exceptions=True))[0]
                    if isinstance(result, Exception):
                        logger.warning("stage=embedding_prefetch failed: %s", result)
            if content is None:
                return None
            if self.is_useful is not None:
                started = time.monotonic()
                try:
                    useful = await self.is_useful(transcript, content.text)
                finally:
                    logger.info("stage=relevance duration_ms=%.0f", (time.monotonic() - started) * 1000)
                if not useful:
                    return None
            self.match = Match(intent, content)
            self.turns.clear()
            return self.match
