import json
import unittest
from unittest.mock import patch

from transcription_demo.transcription import TranscriptionError, TranscriptionSession


class Credential:
    def get_token(self, *_):
        return type("Token", (), {"token": "test"})()


class FakeConnection:
    def __init__(self, events):
        self.messages = [json.dumps(event) for event in events]
        self.sent = []
        self.closed = False

    async def send(self, message):
        self.sent.append(json.loads(message))

    async def recv(self):
        return self.messages.pop(0)

    def __aiter__(self):
        return self

    async def __anext__(self):
        if not self.messages:
            raise StopAsyncIteration
        return self.messages.pop(0)

    async def close(self):
        self.closed = True


class TranscriptionTests(unittest.IsolatedAsyncioTestCase):
    async def test_configures_sends_and_receives(self):
        connection = FakeConnection([
            {"type": "session.created"},
            {"type": "session.updated"},
            {"type": "conversation.item.input_audio_transcription.completed", "transcript": "Hello"},
        ])
        async def connect(*args, **kwargs):
            self.assertIn("intent=transcription", args[0])
            self.assertEqual(kwargs["additional_headers"]["Authorization"], "Bearer test")
            return connection

        with patch("transcription_demo.transcription.websockets.connect", connect):
            async with TranscriptionSession("https://example.test", "live", Credential()) as session:
                await session.append(b"\x00\x00")
                await session.commit()
                await session.clear()
                events = [event async for event in session.events()]
        self.assertEqual(events[0]["transcript"], "Hello")
        self.assertEqual(connection.sent[0]["session"]["audio"]["input"]["transcription"]["model"], "live")
        self.assertEqual(connection.sent[1]["audio"], "AAA=")
        self.assertEqual(connection.sent[2]["type"], "input_audio_buffer.commit")
        self.assertEqual(connection.sent[3]["type"], "input_audio_buffer.clear")
        self.assertTrue(connection.closed)

    async def test_setup_errors_close_connection(self):
        connection = FakeConnection([{"type": "error", "error": {"message": "bad model"}}])
        async def connect(*_, **__):
            return connection

        with patch("transcription_demo.transcription.websockets.connect", connect):
            with self.assertRaises(TranscriptionError):
                async with TranscriptionSession("https://example.test", "live", Credential()):
                    pass
        self.assertTrue(connection.closed)
