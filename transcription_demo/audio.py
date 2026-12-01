"""Stereo PCM input and a simple, locally configurable endpoint detector."""

import array
import struct
import sys
import wave
from io import BytesIO
from pathlib import Path
from typing import Iterator

import webrtcvad

SAMPLE_RATE = 24000
FRAME_MS = 100


def stereo_frames(path: Path | BytesIO) -> Iterator[tuple[bytes, bytes]]:
    """Read 24 kHz, 16-bit stereo WAV in 100 ms customer/representative frames."""
    source = str(path) if isinstance(path, Path) else path
    with wave.open(source, "rb") as recording:
        if (
            recording.getnchannels() != 2
            or recording.getsampwidth() != 2
            or recording.getframerate() != SAMPLE_RATE
            or recording.getcomptype() != "NONE"
        ):
            raise ValueError("Recording must be uncompressed 24 kHz, 16-bit stereo WAV.")
        while frame := recording.readframes(SAMPLE_RATE * FRAME_MS // 1000):
            samples = struct.iter_unpack("<hh", frame)
            customer = bytearray()
            representative = bytearray()
            for left, right in samples:
                customer.extend(struct.pack("<h", left))
                representative.extend(struct.pack("<h", right))
            yield bytes(customer), bytes(representative)


class EndpointDetector:
    """WebRTC voice activity detection with silence and maximum-duration triggers."""

    def __init__(
        self, *, silence_ms: int = 500, cap_ms: int = 4000, vad=None
    ) -> None:
        if not 500 <= silence_ms <= 800 or not 3000 <= cap_ms <= 5000:
            raise ValueError("Invalid endpointing settings.")
        self.silence_ms = silence_ms
        self.cap_ms = cap_ms
        self.vad = vad if vad is not None else webrtcvad.Vad(2)
        self._buffer = bytearray()
        self.active = False
        self.elapsed_ms = 0.0
        self.silent_ms = 0.0

    def add(self, pcm: bytes) -> bool:
        if not pcm or len(pcm) % 2:
            raise ValueError("Expected nonempty PCM16 mono audio.")
        self._buffer.extend(pcm)
        frame_bytes = SAMPLE_RATE * 20 // 1000 * 2
        while len(self._buffer) >= frame_bytes:
            frame = bytes(self._buffer[:frame_bytes])
            del self._buffer[:frame_bytes]
            # WebRTC VAD supports 48 kHz but not 24 kHz. Repeat each sample for
            # classification only; the original audio still goes to Foundry.
            upsampled = array.array("h")
            for (sample,) in struct.iter_unpack("<h", frame):
                upsampled.extend((sample, sample))
            if sys.byteorder != "little":
                upsampled.byteswap()
            speaking = self.vad.is_speech(upsampled.tobytes(), 48000)
            if speaking:
                self.active = True
                self.silent_ms = 0
            elif self.active:
                self.silent_ms += 20
            if self.active:
                self.elapsed_ms += 20
                if self.silent_ms >= self.silence_ms or self.elapsed_ms >= self.cap_ms:
                    self.active = False
                    self.elapsed_ms = 0
                    self.silent_ms = 0
                    self._buffer.clear()
                    return True
        return False

    def finish(self) -> bool:
        self._buffer.clear()
        if not self.active:
            return False
        self.active = False
        self.elapsed_ms = 0
        self.silent_ms = 0
        return True
