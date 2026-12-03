import asyncio
import json
import unittest

import httpx

from transcription_demo.conversation import Content, Conversation
from transcription_demo.decision import (
    DecisionClient,
    GptIntentClient,
    Intent,
    intent_client_factory,
    parse_intent_model,
)


class ConversationTests(unittest.IsolatedAsyncioTestCase):
    async def test_unrelated_content_does_not_finalize_conversation(self):
        assessments = iter([False, True])

        async def classify(_):
            return Intent("address_change", 0.9)

        async def retrieve(_, __):
            return Content("1", "Address", "Content")

        async def is_useful(_, __):
            return next(assessments)

        session = Conversation(classify, retrieve, is_useful=is_useful)
        session.add_turn("customer", "I moved", 0)
        self.assertIsNone(await session.evaluate(0))
        session.add_turn("customer", "My plan is Medicare Advantage", 1)
        self.assertIsNotNone(await session.evaluate(1))

    async def test_relevance_failure_does_not_finalize_conversation(self):
        async def classify(_):
            return Intent("address_change", 0.9)

        async def retrieve(_, __):
            return Content("1", "Address", "Content")

        async def is_useful(_, __):
            raise RuntimeError("Decision unavailable")

        session = Conversation(classify, retrieve, is_useful=is_useful)
        session.add_turn("customer", "I moved", 0)
        with self.assertRaisesRegex(RuntimeError, "Decision unavailable"):
            await session.evaluate(0)
        self.assertIsNone(session.match)
        self.assertIn("I moved", session.transcript(0))

    async def test_embedding_is_prepared_while_intent_is_classified(self):
        started = asyncio.Event()

        async def classify(_):
            await asyncio.wait_for(started.wait(), 1)
            return Intent("address_change", 0.9)

        async def prepare(_):
            started.set()
            return [0.1, 0.2]

        async def retrieve(_, __):
            self.fail("The prepared query should be used")

        async def retrieve_prepared(_, vector):
            self.assertEqual(vector, [0.1, 0.2])
            return Content("1", "Address", "Content")

        session = Conversation(classify, retrieve, prepare_query=prepare, retrieve_prepared=retrieve_prepared)
        session.add_turn("customer", "I moved", 0)
        self.assertIsNotNone(await session.evaluate(0))

    async def test_unused_prefetch_is_cancelled_when_there_is_no_intent(self):
        started = asyncio.Event()
        cancelled = asyncio.Event()

        async def classify(_):
            await started.wait()
            return None

        async def prepare(_):
            started.set()
            try:
                await asyncio.Event().wait()
            finally:
                cancelled.set()

        async def retrieve(*_):
            self.fail("No intent should not trigger retrieval")

        session = Conversation(classify, retrieve, prepare_query=prepare, retrieve_prepared=retrieve)
        session.add_turn("customer", "Hello", 0)
        self.assertIsNone(await session.evaluate(0))
        self.assertTrue(cancelled.is_set())

    async def test_retries_until_useful_and_stops_after_first_match(self):
        attempts = 0
        calls = 0

        async def classify(_):
            nonlocal calls
            calls += 1
            return Intent("address_change", 0.9)

        async def retrieve(_, transcript):
            nonlocal attempts
            attempts += 1
            return Content("1", "Address", transcript) if attempts == 2 else None

        session = Conversation(classify, retrieve)
        session.add_turn("customer", "I moved.", 1)
        self.assertIsNone(await session.evaluate(1))
        session.add_turn("customer", "It is Medicare Advantage.", 2)
        result = await session.evaluate(2)
        self.assertIsNotNone(result)
        self.assertIn("I moved", result.content.text)
        self.assertEqual(await session.evaluate(3), result)
        self.assertEqual((calls, attempts), (2, 2))
        self.assertEqual(session.transcript(3), "")

    async def test_limits_and_customer_context(self):
        seen = []

        async def classify(text):
            seen.append(text)
            return None

        async def retrieve(_, __):
            self.fail("No intent should not trigger retrieval")

        session = Conversation(classify, retrieve, window_seconds=30, max_characters=20)
        session.add_turn("customer", "old", 0)
        session.add_turn("representative", "How can I help?", 31)
        await session.evaluate(31)
        self.assertEqual(seen, [])
        session.add_turn("customer", "a" * 25, 32)
        await session.evaluate(32)
        self.assertEqual(seen, ["customer: " + "a" * 20])
        with self.assertRaises(ValueError):
            session.add_turn("customer", "old", 1)

    async def test_concurrent_evaluations_do_not_duplicate_success(self):
        calls = 0

        async def classify(_):
            nonlocal calls
            calls += 1
            await asyncio.sleep(0)
            return Intent("address_change", 0.9)

        async def retrieve(_, __):
            return Content("1", "Address", "Content")

        session = Conversation(classify, retrieve)
        session.add_turn("customer", "I moved", 0)
        results = await asyncio.gather(session.evaluate(0), session.evaluate(0))
        self.assertEqual(results[0], results[1])
        self.assertEqual(calls, 1)

    async def test_retrieval_error_does_not_finalize(self):
        async def classify(_):
            return Intent("address_change", 0.9)

        async def retrieve(_, __):
            raise RuntimeError("Search unavailable")

        session = Conversation(classify, retrieve)
        session.add_turn("customer", "I moved", 0)
        with self.assertRaisesRegex(RuntimeError, "Search unavailable"):
            await session.evaluate(0)
        self.assertIsNone(session.match)
        self.assertIn("I moved", session.transcript(0))


class DecisionTests(unittest.IsolatedAsyncioTestCase):
    async def test_gpt_structured_outputs_drive_existing_thresholds(self):
        class Credential:
            def get_token(self, *_):
                return type("Token", (), {"token": "test"})()

        outputs = iter([
            {"category": "address_change", "probability": 0.79},
            {"category": "address_change", "probability": 0.8},
            {"probability": 0.94},
            {"probability": 0.95},
        ])

        def handler(request):
            self.assertEqual(request.url.path, "/openai/v1/chat/completions")
            self.assertEqual(request.headers["Authorization"], "Bearer test")
            payload = json.loads(request.content)
            self.assertEqual(payload["model"], "gpt-6-luna")
            self.assertTrue(payload["response_format"]["json_schema"]["strict"])
            self.assertEqual(payload["response_format"]["json_schema"]["schema"]["additionalProperties"], False)
            if "criteria" in json.loads(payload["messages"][1]["content"]):
                self.assertIn("dependent", json.loads(payload["messages"][1]["content"])["criteria"]["marriage_name_change"])
            return httpx.Response(200, json={
                "choices": [{"message": {"content": json.dumps(next(outputs))}}],
            })

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
            client = GptIntentClient(
                "https://example.test", "gpt-6-luna", Credential(), client=http,
            )
            self.assertIsNone(await client.classify("customer: I moved"))
            self.assertEqual(
                (await client.classify("customer: I moved")).category,
                "address_change",
            )
            self.assertFalse(await client.is_useful("customer: moving", "unrelated"))
            self.assertTrue(await client.is_useful("customer: moving", "address guidance"))

    async def test_gpt_rejects_malformed_and_unexpected_structured_fields(self):
        class Credential:
            def get_token(self, *_):
                return type("Token", (), {"token": "test"})()

        outputs = [
            {"category": "address_change", "probability": True},
            {"category": "address_change", "probability": 0.9, "extra": "unexpected"},
            {"probability": False},
        ]

        def handler(_request):
            return httpx.Response(200, json={
                "choices": [{"message": {"content": json.dumps(outputs.pop(0))}}],
            })

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
            client = GptIntentClient("https://example.test", "gpt-6-luna", Credential(), client=http)
            with self.assertRaisesRegex(ValueError, "Invalid GPT intent response"):
                await client.classify("customer: I moved")
            with self.assertRaisesRegex(ValueError, "Invalid GPT intent response"):
                await client.classify("customer: I moved")
            with self.assertRaisesRegex(ValueError, "Invalid GPT relevance response"):
                await client.is_useful("customer: moving", "guidance")

    def test_factory_maps_logical_model_ids_to_configured_deployments(self):
        credential = object()
        create = intent_client_factory(
            "https://example.test", "decision-deployment", "gpt-deployment", credential,
        )
        decision = create("Decision-1.1")
        gpt = create("gpt-6-luna")
        self.assertIsInstance(decision, DecisionClient)
        self.assertEqual(decision.deployment, "decision-deployment")
        self.assertIsInstance(gpt, GptIntentClient)
        self.assertEqual(gpt.deployment, "gpt-deployment")
        self.assertEqual(parse_intent_model(None), "Decision-1.1")
        with self.assertRaisesRegex(ValueError, "Unsupported intent model"):
            create("unknown")

    async def test_relevance_gate_rejects_mismatches_and_invalid_responses(self):
        class Credential:
            def get_token(self, *_):
                return type("Token", (), {"token": "test"})()

        answers = [
            {"type": "noul", "noul": 0.2},
            {"type": "noul", "noul": 0.99},
            {"type": "noul", "noul": True},
        ]
        def handler(request):
            self.assertIn("useful", json.loads(request.content)["questions"])
            return httpx.Response(200, json={"answers": {"useful": answers.pop(0)}})

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
            client = DecisionClient("https://example.test", "model", Credential(), client=http)
            self.assertFalse(await client.is_useful("customer: moving", "unrelated content"))
            self.assertTrue(await client.is_useful("customer: moving", "address guidance"))
            with self.assertRaisesRegex(ValueError, "Invalid Decision relevance response"):
                await client.is_useful("customer: moving", "address guidance")

    async def test_probability_gate_and_invalid_response(self):
        class Credential:
            def get_token(self, *_):
                return type("Token", (), {"token": "test"})()

        responses = [
            {"answers": {"intent": {"type": "choice", "choice": "address_change",
                                    "probabilities": {"address_change": 0.5}}}},
            {"answers": {"intent": {"type": "choice", "choice": "address_change",
                                    "probabilities": {"address_change": 0.9}}}},
            {"answers": {"intent": {"type": "choice", "choice": "none",
                                    "probabilities": {"none": 0.99}}}},
            {"answers": {"intent": {"type": "choice", "choice": "unknown",
                                    "probabilities": {"unknown": 1.0}}}},
        ]
        def handler(request):
            self.assertEqual(request.headers["Authorization"], "Bearer test")
            question = json.loads(request.content)["questions"]["intent"]
            criteria = question["criteria"]
            self.assertIn("dependent", criteria["marriage_name_change"])
            self.assertIn("confirming", criteria["address_change"])
            for brand in ("Medicare Advantage", "Concierge", "IFP"):
                self.assertNotIn(brand, " ".join(criteria.values()))
            self.assertIn("not exact words or phrases", question["instructions"])
            self.assertIn("name is not required", question["instructions"])
            self.assertIn("genuinely ambiguous", question["instructions"])
            return httpx.Response(200, json=responses.pop(0))

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
            client = DecisionClient("https://example.test", "model", Credential(), client=http)
            self.assertIsNone(await client.classify("customer: I moved"))
            self.assertEqual((await client.classify("customer: I moved")).category, "address_change")
            self.assertIsNone(await client.classify("customer: Can you reset my password?"))
            with self.assertRaisesRegex(ValueError, "Invalid Decision API response"):
                await client.classify("customer: I moved")


if __name__ == "__main__":
    unittest.main()
