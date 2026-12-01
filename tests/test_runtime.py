import asyncio
import time
import unittest
from unittest.mock import patch

from transcription_demo.conversation import Content
from transcription_demo.decision import Intent
from transcription_demo.runtime import run_recording


class FakeSession:
    count = 0

    def __init__(self, *_):
        self.speaker = ("customer", "representative")[FakeSession.count]
        FakeSession.count += 1
        self.queue = asyncio.Queue()
        self.count = 0

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        pass

    async def append(self, _):
        pass

    async def commit(self):
        self.count += 1
        item = str(self.count)
        await self.queue.put({"type": "input_audio_buffer.committed", "item_id": item})
        await self.queue.put({
            "type": "conversation.item.input_audio_transcription.completed",
            "item_id": item,
            "transcript": f"{self.speaker} {item}",
        })

    async def events(self):
        while True:
            yield await self.queue.get()


class Detector:
    def add(self, _):
        return True

    def finish(self):
        return False


class RuntimeTests(unittest.IsolatedAsyncioTestCase):
    async def test_first_audio_frame_is_not_sent_ahead_of_playback(self):
        FakeSession.count = 0
        times = {}

        class TimedSession(FakeSession):
            async def append(self, pcm):
                times.setdefault("first_append", time.monotonic())
                await super().append(pcm)

        async def classify(_):
            return None

        async def retrieve(_, __):
            self.fail("No intent should not trigger retrieval")

        async def emit(event):
            if event["type"] == "ready":
                times["ready"] = time.monotonic()

        class Settings:
            foundry_endpoint = "https://example.test"
            transcription_deployment = "test"

        with patch("transcription_demo.runtime.TranscriptionSession", TimedSession), \
             patch("transcription_demo.runtime.EndpointDetector", Detector), \
             patch("transcription_demo.runtime.stereo_frames", return_value=[(bytes(4800), bytes(4800))]):
            await run_recording(b"unused", Settings(), object(), classify, retrieve, emit)
        self.assertGreaterEqual(times["first_append"] - times["ready"], 0.09)

    async def test_transcription_continues_while_intent_detection_is_running(self):
        FakeSession.count = 0
        second_received = asyncio.Event()
        transcripts = []
        events = []

        async def classify(transcript):
            transcripts.append(transcript)
            if len(transcripts) == 1:
                await asyncio.wait_for(second_received.wait(), 1)
                return None
            return Intent("address_change", 0.99)

        async def retrieve(_, __):
            return Content("1", "Title", "Synthetic content")

        async def emit(event):
            events.append(event)
            if event.get("speaker") == "customer" and event.get("text") == "customer 2":
                second_received.set()

        class Settings:
            foundry_endpoint = "https://example.test"
            transcription_deployment = "test"

        with patch("transcription_demo.runtime.TranscriptionSession", FakeSession), \
             patch("transcription_demo.runtime.EndpointDetector", Detector), \
             patch("transcription_demo.runtime.stereo_frames", return_value=[(b"\0\0", b"\0\0")] * 2):
            await run_recording(b"unused", Settings(), object(), classify, retrieve, emit)
        self.assertIn("customer 2", transcripts[-1])
        self.assertEqual(sum(event["type"] == "match" for event in events), 1)
        self.assertFalse(any(event["type"] == "warning" for event in events))

    async def test_streams_both_channels_and_retries_until_content(self):
        FakeSession.count = 0
        calls = 0
        events = []

        async def classify(_):
            return Intent("address_change", 0.99)

        async def retrieve(_, __):
            nonlocal calls
            calls += 1
            return None if calls == 1 else Content("1", "Title", "Synthetic content")

        async def emit(event):
            events.append(event)

        class Settings:
            foundry_endpoint = "https://example.test"
            transcription_deployment = "test"

        with patch("transcription_demo.runtime.TranscriptionSession", FakeSession), \
             patch("transcription_demo.runtime.EndpointDetector", Detector), \
             patch("transcription_demo.runtime.stereo_frames", return_value=[(b"\0\0", b"\0\0")] * 2):
            await run_recording(b"unused", Settings(), object(), classify, retrieve, emit)
        self.assertEqual(calls, 2)
        matches = [event for event in events if event["type"] == "match"]
        self.assertEqual(len(matches), 1)
        self.assertEqual((matches[0]["category"], matches[0]["content_id"], matches[0]["content"]),
                         ("address_change", "1", "Synthetic content"))
        self.assertEqual({event["speaker"] for event in events if event["type"] == "transcript"},
                         {"customer", "representative"})
        self.assertEqual(events[-1], {"type": "finished", "matched": True})
