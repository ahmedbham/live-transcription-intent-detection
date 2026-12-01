import unittest

import httpx

from transcription_demo.conversation import Content
from transcription_demo.decision import Intent
from transcription_demo.retrieval import VectorRetriever, retrieval_query


class Credential:
    def get_token(self, *_):
        return type("Token", (), {"token": "test"})()


class Search:
    def __init__(self, result):
        self.result = result
        self.query = None

    def search(self, **kwargs):
        self.query = kwargs
        return iter([] if self.result is None else [self.result])


class RetrievalTests(unittest.IsolatedAsyncioTestCase):
    async def test_resolves_accepted_result_from_content_store(self):
        search = Search({"@search.score": 0.9, "id": "test-01", "title": "Index title",
                         "content": "Index content", "category": "address_change"})
        calls = []

        async def resolve(content_id, category):
            calls.append((content_id, category))
            return Content(content_id, "Blob title", "Blob content")

        retriever = VectorRetriever("https://example.test", "embed", Credential(), search,
                                    minimum_score=0.8, resolve_content=resolve)
        content = await retriever.retrieve_vector(Intent("address_change", 0.9), [0.1])
        self.assertEqual(content, Content("test-01", "Blob title", "Blob content"))
        self.assertEqual(calls, [("test-01", "address_change")])
        search.result["@search.score"] = 0.7
        self.assertIsNone(await retriever.retrieve_vector(Intent("address_change", 0.9), [0.1]))
        self.assertEqual(len(calls), 1)

    async def test_customer_query_preserves_context_for_short_replies(self):
        self.assertEqual(
            retrieval_query("representative: Welcome\ncustomer: Does my plan cover acupuncture?"),
            "Does my plan cover acupuncture?",
        )
        context = "representative: Is this about acupuncture?\ncustomer: Yes please"
        self.assertEqual(retrieval_query(context), context)

    async def test_threshold_category_and_empty_results(self):
        def handler(request):
            self.assertEqual(request.headers["Authorization"], "Bearer test")
            return httpx.Response(200, json={"data": [{"embedding": [0.1, 0.2]}]})

        search = Search({"@search.score": 0.6, "id": "1", "title": "Move", "content": "Update address",
                         "category": "address_change"})
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
            retriever = VectorRetriever("https://example.test", "embed", Credential(), search,
                                        minimum_score=0.8, http=http)
            intent = Intent("address_change", 0.9)
            self.assertIsNone(await retriever.retrieve(intent, "customer: I moved"))
            search.result["@search.score"] = 0.9
            self.assertEqual((await retriever.retrieve(intent, "customer: I moved")).id, "1")
            self.assertEqual(search.query["filter"], "category eq 'address_change'")
            search.result = None
            self.assertIsNone(await retriever.retrieve(intent, "customer: I moved"))

    async def test_invalid_embedding_is_not_treated_as_no_match(self):
        async with httpx.AsyncClient(transport=httpx.MockTransport(
            lambda _: httpx.Response(200, json={"data": [{"embedding": []}]})
        )) as http:
            retriever = VectorRetriever("https://example.test", "embed", Credential(), Search(None),
                                        minimum_score=0.8, http=http)
            with self.assertRaisesRegex(ValueError, "Invalid embedding response"):
                await retriever.retrieve(Intent("address_change", 0.9), "customer: I moved")
