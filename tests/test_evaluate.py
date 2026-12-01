import io
import struct
import unittest
import wave

from transcription_demo.evaluate import synthetic_question_end_seconds


class EvaluationTests(unittest.TestCase):
    def test_estimates_end_of_customer_speech_not_representative(self):
        audio = io.BytesIO()
        with wave.open(audio, "wb") as recording:
            recording.setnchannels(2)
            recording.setsampwidth(2)
            recording.setframerate(24000)
            recording.writeframes(struct.pack("<hh", 100, 0) * 2400)
            recording.writeframes(struct.pack("<hh", 0, 1000) * 2400)
        self.assertAlmostEqual(synthetic_question_end_seconds(audio.getvalue()), 0.1)

    def test_rejects_silent_customer_channel(self):
        audio = io.BytesIO()
        with wave.open(audio, "wb") as recording:
            recording.setnchannels(2)
            recording.setsampwidth(2)
            recording.setframerate(24000)
            recording.writeframes(struct.pack("<hh", 0, 1000) * 2400)
        with self.assertRaisesRegex(ValueError, "no audible customer"):
            synthetic_question_end_seconds(audio.getvalue())
