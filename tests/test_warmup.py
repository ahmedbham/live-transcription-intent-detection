import unittest
from types import SimpleNamespace

from transcription_demo.warmup import warmup


class WarmupTests(unittest.IsolatedAsyncioTestCase):
    async def test_warms_all_services_and_surfaces_failures(self):
        calls = []

        async def classify(text):
            calls.append(("decision", text))
            raise RuntimeError("unavailable")

        async def embed(text):
            calls.append(("embedding", text))
            return [1.0]

        def search(**kwargs):
            calls.append(("search", kwargs))
            return []

        with self.assertLogs("uvicorn.error", level="WARNING") as logs:
            await warmup(SimpleNamespace(classify=classify),
                         SimpleNamespace(embed=embed, search=SimpleNamespace(search=search)))
        self.assertEqual({name for name, _ in calls}, {"decision", "embedding", "search"})
        self.assertIn("service=decision failed: unavailable", logs.output[0])
