"""Foundry real-time transcription session for one mono channel."""

import asyncio
import base64
import json
from urllib.parse import urlsplit, urlunsplit

import websockets

from .decision import TokenCredential


class TranscriptionError(RuntimeError):
    pass


class TranscriptionSession:
    def __init__(self, endpoint: str, deployment: str, credential: TokenCredential) -> None:
        parts = urlsplit(endpoint)
        if parts.scheme != "https" or not parts.netloc or parts.query or parts.fragment:
            raise ValueError("A valid HTTPS Foundry resource endpoint is required.")
        if not deployment:
            raise ValueError("A transcription deployment is required.")
        self.url = urlunsplit(("wss", parts.netloc, "/openai/v1/realtime", "intent=transcription", ""))
        self.deployment = deployment
        self.credential = credential
        self.connection = None

    async def __aenter__(self):
        token = await asyncio.to_thread(self.credential.get_token, "https://ai.azure.com/.default")
        connection = await websockets.connect(
            self.url, additional_headers={"Authorization": f"Bearer {token.token}"}, open_timeout=15
        )
        self.connection = connection
        try:
            await connection.send(json.dumps({
                "type": "session.update",
                "session": {
                    "type": "transcription",
                    "audio": {
                        "input": {
                            "format": {"type": "audio/pcm", "rate": 24000},
                            "turn_detection": None,
                            "transcription": {"model": self.deployment},
                        }
                    },
                },
            }))
            async with asyncio.timeout(15):
                while True:
                    event = json.loads(await connection.recv())
                    if event.get("type") == "session.updated":
                        break
                    if event.get("type") == "error":
                        raise TranscriptionError(f"Transcription setup failed: {event.get('error')}")
        except BaseException:
            await connection.close()
            self.connection = None
            raise
        return self

    async def __aexit__(self, *_):
        if self.connection is not None:
            await self.connection.close()
            self.connection = None

    async def append(self, pcm: bytes) -> None:
        if not pcm or len(pcm) % 2:
            raise ValueError("Expected nonempty PCM16 mono audio.")
        if self.connection is None:
            raise RuntimeError("Transcription session is not open.")
        await self.connection.send(json.dumps({
            "type": "input_audio_buffer.append",
            "audio": base64.b64encode(pcm).decode("ascii"),
        }))

    async def commit(self) -> None:
        if self.connection is None:
            raise RuntimeError("Transcription session is not open.")
        await self.connection.send(json.dumps({"type": "input_audio_buffer.commit"}))

    async def clear(self) -> None:
        if self.connection is None:
            raise RuntimeError("Transcription session is not open.")
        await self.connection.send(json.dumps({"type": "input_audio_buffer.clear"}))

    async def events(self):
        if self.connection is None:
            raise RuntimeError("Transcription session is not open.")
        async for message in self.connection:
            event = json.loads(message)
            if event.get("type") in ("error", "conversation.item.input_audio_transcription.failed"):
                raise TranscriptionError(f"Transcription failed: {event.get('error')}")
            if event.get("type") in (
                "input_audio_buffer.committed",
                "conversation.item.input_audio_transcription.delta",
                "conversation.item.input_audio_transcription.completed",
            ):
                yield event
