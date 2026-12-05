import asyncio
import hashlib
import unittest
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, MagicMock, patch

from pydantic import ValidationError
from fastapi.testclient import TestClient

from transcription_demo.sop import (
    Catalog, Procedure, SopQuery, SopService, SopSettings, SourceDocument,
    expand, select_procedures, source_pages,
)
from transcription_demo.sop_ingest import procedure_chunks


def fixture():
    doc = SourceDocument(id="demo", version="1", title="Demo", blob="sources/demo.pdf",
                         sha256=hashlib.sha256(b"pdf").hexdigest(),
                         effective_date="2025-01-01", approved=True, extraction_blob="extraction.json")
    procedures = [
        Procedure(id="primary", document_id="demo", title="Primary", heading="Primary", pages=[1],
                  markdown="Preserve these steps.", spans=[{"offset": 0, "length": 21}],
                  requires={"product": "Maple"}, references=["dependency", "missing", "restricted"]),
        Procedure(id="dependency", document_id="demo", title="Dependency", heading="Dependency",
                  pages=[2], markdown="Verify the caller.", spans=[{"offset": 21, "length": 18}],
                  references=["primary"]),
    ]
    restricted = doc.model_copy(update={"id": "secret", "scope": "restricted"})
    procedures.append(procedures[1].model_copy(update={"id": "restricted", "document_id": "secret"}))
    return Catalog(synthetic_only=True, revision="a" * 16,
                   documents=[doc, restricted], procedures=procedures)


class SopTests(unittest.IsolatedAsyncioTestCase):
    async def test_missing_context_not_bypassed_and_eligible_filter(self):
        catalog = fixture()
        useful = AsyncMock(return_value=True)
        hits = [{"procedure_id": value} for value in ["restricted", "primary", "primary", "dependency"]]
        result = await select_procedures(catalog, SopQuery(query="Need help"), hits, useful)
        self.assertEqual(result["status"], "needs_context")
        self.assertIsNone(result["primary"])
        self.assertNotIn("markdown", result["alternatives"][0])
        self.assertEqual(useful.await_count, 2)
        result = await select_procedures(
            catalog, SopQuery(query="Need help", context={"product": "maple"}), hits, useful)
        self.assertEqual(result["primary"]["procedure_id"], "primary")
        self.assertEqual([d["procedure_id"] for d in result["primary"]["dependencies"]], ["dependency"])
        warnings = " ".join(result["primary"]["warnings"])
        self.assertIn("unavailable", warnings)
        self.assertIn("cyclic", warnings)
        self.assertIn("#page=1", result["primary"]["source_url"])

    async def test_nonmatch_mismatch_retired_future_and_unapproved(self):
        catalog = fixture()
        hits = [{"procedure_id": "primary"}]
        result = await select_procedures(catalog, SopQuery(query="unrelated"), hits,
                                         AsyncMock(return_value=False))
        self.assertEqual(result["status"], "no_match")
        useful = AsyncMock(return_value=True)
        result = await select_procedures(
            catalog, SopQuery(query="request", context={"product": "Other"}), hits, useful)
        self.assertEqual(result["status"], "no_match")
        useful.assert_not_called()
        for update in ({"retired": True}, {"approved": False}, {"effective_date": __import__("datetime").date(2099, 1, 1)}):
            catalog.documents[0] = fixture().documents[0].model_copy(update=update)
            self.assertFalse(catalog.eligible(catalog.procedures[0]))

    async def test_semantic_ambiguity_and_unavailable_selection(self):
        catalog = fixture()
        useful = AsyncMock(return_value=True)
        hits = [{"procedure_id": "primary"}, {"procedure_id": "dependency"}]
        result = await select_procedures(catalog, SopQuery(query="generic request"), hits, useful,
                                         AsyncMock(return_value="needs_context"))
        self.assertEqual(result["status"], "needs_context")
        self.assertIsNone(result["primary"])
        result = await select_procedures(catalog, SopQuery(query="old unavailable source"), hits, useful,
                                         AsyncMock(return_value="none"))
        self.assertEqual(result["status"], "no_match")
        with self.assertRaisesRegex(ValueError, "unavailable"):
            await select_procedures(catalog, SopQuery(query="request"), hits, useful,
                                    AsyncMock(return_value="invented-source"))
        result = await select_procedures(
            catalog, SopQuery(query="dependency request"), hits, AsyncMock(return_value=False),
            AsyncMock(return_value="dependency"))
        self.assertEqual(result["primary"]["procedure_id"], "dependency")

    async def test_hybrid_filter_and_pdf_hash(self):
        with patch("transcription_demo.sop.BlobServiceClient"), patch("transcription_demo.sop.SearchClient"):
            service = SopService(SopSettings(endpoint="https://search.test", index="sop-v1",
                                            container="sop-v1"), "https://blob.test", object(),
                                 AsyncMock(return_value=[0.1, 0.2]), AsyncMock(return_value=True))
        catalog = fixture()
        service.catalog = AsyncMock(return_value=catalog)
        service.search.search.return_value = [{"procedure_id": "dependency"}]
        result = await service.query(SopQuery(query="verify caller"))
        self.assertEqual(result["status"], "ready")
        args = service.search.search.call_args.kwargs
        self.assertEqual(args["vector_filter_mode"], "preFilter")
        self.assertIn("eligible eq true", args["filter"])
        self.assertEqual(args["vector_queries"][0].fields, "contentVector")
        service.container.download_blob.return_value.readall.return_value = b"pdf"
        self.assertEqual(await service.pdf("demo"), b"pdf")
        self.assertIsNone(await service.pdf("secret"))
        service.container.download_blob.return_value.readall.return_value = b"corrupted"
        with self.assertRaisesRegex(ValueError, "integrity"):
            await service.pdf("demo")

    def test_source_spans_table_integrity_and_atomic_chunking(self):
        markdown = "First\n<table>\n<tr><td>12 visits</td></tr>\n</table>\nFootnote\nLast"
        split = markdown.index("Footnote")
        analysis = {"result": {"contents": [{
            "kind": "document", "markdown": markdown,
            "pages": [{"pageNumber": 1, "spans": [{"offset": 0, "length": split}]},
                      {"pageNumber": 2, "spans": [{"offset": split, "length": len(markdown) - split}]}],
            "tables": [{"span": {"offset": 6, "length": len(markdown) - 6}}],
        }]}}
        with self.assertRaisesRegex(ValueError, "escapes"):
            source_pages(analysis, [1])
        content, spans = source_pages(analysis, [1, 2])
        self.assertEqual(content, markdown)
        self.assertEqual(spans, [{"offset": 0, "length": len(markdown)}])
        proc = fixture().procedures[0].model_copy(update={
            "markdown": "intro\n\n<table>\n\n<tr><td>unit</td></tr>\n\n</table>\n\nfootnote"})
        chunks = procedure_chunks(proc, maximum=15)
        self.assertTrue(any("<table>" in part and "</table>" in part for part in chunks))

    def test_conflicting_catalog_and_invalid_context_fail_closed(self):
        catalog = fixture()
        with self.assertRaises(ValidationError):
            Catalog(**{**catalog.model_dump(), "documents": catalog.documents * 2})
        with self.assertRaises(ValidationError):
            SopQuery(query="hello", context={"scope": "restricted"})
        with self.assertRaises(ValidationError):
            fixture().procedures[0].__class__(**{
                **fixture().procedures[0].model_dump(), "pages": [1, 3]})

    def test_disabled_and_enabled_sop_routes(self):
        from transcription_demo.app import app
        service = MagicMock()
        service.query = AsyncMock(return_value={"status": "no_match"})
        service.pdf = AsyncMock(return_value=b"pdf")
        @asynccontextmanager
        async def lifespan(app):
            app.state.sop = None
            app.state.sop_slots = asyncio.Semaphore(2)
            yield

        with patch.object(app.router, "lifespan_context", lifespan), TestClient(app) as client:
            self.assertFalse(client.get("/sop/status").json()["enabled"])
            self.assertEqual(client.post("/sop/query", json={"query": "request"}).status_code, 404)
            app.state.sop = service
            self.assertEqual(client.post("/sop/query", json={"query": "request"}).json()["status"], "no_match")
            source = client.get("/sop/sources/demo")
            self.assertEqual(source.content, b"pdf")
            self.assertEqual(source.headers["content-type"], "application/pdf")
            service.query.side_effect = ValueError("private diagnostic")
            response = client.post("/sop/query", json={"query": "request"})
            self.assertEqual(response.status_code, 503)
            self.assertNotIn("private diagnostic", response.text)
