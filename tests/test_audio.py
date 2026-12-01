import struct
import tempfile
import unittest
import wave
from pathlib import Path

from transcription_demo.audio import EndpointDetector, stereo_frames


class AudioTests(unittest.TestCase):
    def test_silence_and_continuous_speech(self):
        loud = struct.pack("<h", 1000) * 2400
        silence = bytes(4800)
        class FakeVad:
            def is_speech(self, frame, rate):
                self.assert_rate = rate
                return any(frame)
        gate = EndpointDetector(vad=FakeVad())
        self.assertFalse(gate.add(silence))
        self.assertFalse(gate.add(loud))
        for _ in range(4):
            self.assertFalse(gate.add(silence))
        self.assertTrue(gate.add(silence))
        self.assertFalse(gate.finish())
        for _ in range(39):
            self.assertFalse(gate.add(loud))
        self.assertTrue(gate.add(loud))
        self.assertFalse(gate.add(loud))
        self.assertTrue(gate.finish())
        self.assertEqual(gate.vad.assert_rate, 48000)

    def test_separates_channels_and_rejects_bad_format(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "recording.wav"
            with wave.open(str(path), "wb") as recording:
                recording.setnchannels(2)
                recording.setsampwidth(2)
                recording.setframerate(24000)
                recording.writeframes(struct.pack("<hh", 5, -7) * 2400)
            customer, representative = next(stereo_frames(path))
            self.assertEqual(struct.unpack_from("<h", customer)[0], 5)
            self.assertEqual(struct.unpack_from("<h", representative)[0], -7)
            with wave.open(str(path), "wb") as recording:
                recording.setnchannels(1)
                recording.setsampwidth(2)
                recording.setframerate(24000)
                recording.writeframes(bytes(4800))
            with self.assertRaisesRegex(ValueError, "stereo WAV"):
                list(stereo_frames(path))
