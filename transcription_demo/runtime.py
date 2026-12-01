"""Stream stereo audio at its original speed and emit demonstration events."""

import asyncio
import time
from collections import deque
from contextlib import AsyncExitStack
from io import BytesIO

from .audio import EndpointDetector, stereo_frames
from .conversation import Conversation
from .transcription import TranscriptionSession


async def run_recording(audio, settings, credential, classify, retrieve, emit, *, prepare_query=None,
                        retrieve_prepared=None, is_useful=None):
    conversation = Conversation(classify, retrieve, prepare_query=prepare_query,
                                retrieve_prepared=retrieve_prepared, is_useful=is_useful)
    starts = {"customer": deque(), "representative": deque()}
    item_starts = {"customer": {}, "representative": {}}
    pending = {"customer": 0, "representative": 0}
    processing = {"customer": 0, "representative": 0}
    detectors = {speaker: EndpointDetector() for speaker in pending}
    errors = asyncio.Queue()
    evaluations = asyncio.Queue()

    async def evaluate_customer():
        try:
            while True:
                start = await evaluations.get()
                try:
                    if conversation.match is not None:
                        continue
                    try:
                        match = await conversation.evaluate(time.monotonic())
                        if match:
                            await emit({
                                "type": "match",
                                "category": match.intent.category,
                                "probability": match.intent.probability,
                                "content_id": match.content.id,
                                "title": match.content.title,
                                "content": match.content.text,
                                "endpoint_to_result_ms": (
                                    round((time.monotonic() - start) * 1000) if start else None
                                ),
                            })
                    except Exception as exc:
                        await emit({"type": "warning", "message": f"Intent or retrieval failed: {exc}"})
                finally:
                    processing["customer"] -= 1
                    evaluations.task_done()
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            await errors.put(exc)

    async def receive(speaker, session):
        try:
            async for event in session.events():
                kind = event["type"]
                if kind == "input_audio_buffer.committed":
                    if not starts[speaker]:
                        raise RuntimeError("Unexpected audio commit acknowledgement.")
                    item_starts[speaker][event["item_id"]] = starts[speaker].popleft()
                elif kind == "conversation.item.input_audio_transcription.completed":
                    processing[speaker] += 1
                    scheduled = False
                    try:
                        pending[speaker] -= 1
                        if pending[speaker] < 0:
                            raise RuntimeError("Unexpected transcript completion.")
                        text = event.get("transcript", "").strip()
                        start = item_starts[speaker].pop(event.get("item_id"), None)
                        if text:
                            if conversation.match is None:
                                conversation.add_turn(speaker, text, time.monotonic())
                            await emit({"type": "transcript", "speaker": speaker, "text": text})
                            if speaker == "customer" and conversation.match is None:
                                await evaluations.put(start)
                                scheduled = True
                    finally:
                        if not scheduled:
                            processing[speaker] -= 1
            raise RuntimeError(f"The {speaker} transcription stream closed unexpectedly.")
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            await errors.put(exc)

    async def check_errors():
        if not errors.empty():
            raise await errors.get()

    async with AsyncExitStack() as stack:
        sessions = {
            speaker: await stack.enter_async_context(
                TranscriptionSession(settings.foundry_endpoint, settings.transcription_deployment, credential)
            ) for speaker in pending
        }
        tasks = [asyncio.create_task(receive(speaker, session)) for speaker, session in sessions.items()]
        tasks.append(asyncio.create_task(evaluate_customer()))

        async def commit(speaker):
            starts[speaker].append(time.monotonic())
            pending[speaker] += 1
            await sessions[speaker].commit()

        try:
            await emit({"type": "ready"})
            start = time.monotonic()
            samples_sent = 0
            for customer, representative in stereo_frames(BytesIO(audio)):
                samples_sent += len(customer) // 2
                await asyncio.sleep(max(0, start + samples_sent / 24000 - time.monotonic()))
                await check_errors()
                for speaker, pcm in (("customer", customer), ("representative", representative)):
                    await sessions[speaker].append(pcm)
                    if detectors[speaker].add(pcm):
                        await commit(speaker)
            for speaker, detector in detectors.items():
                if detector.finish():
                    await commit(speaker)
            async with asyncio.timeout(45):
                while any(pending.values()) or any(processing.values()):
                    await check_errors()
                    await asyncio.sleep(0.05)
            await check_errors()
            await emit({"type": "finished", "matched": conversation.match is not None})
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
