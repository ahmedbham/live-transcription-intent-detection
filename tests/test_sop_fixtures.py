import json
import re
import shutil
import subprocess
import sys
import unittest
import uuid
from datetime import date
from pathlib import Path

from transcription_demo.sop_fixtures import generate

try:
    from pypdf import PdfReader
except ImportError:
    PdfReader = None


class SopFixtureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = Path.cwd() / "generated" / f"sop-test-{uuid.uuid4().hex}"
        cls.root.mkdir(parents=True)
        try:
            cls.manifest_path = generate(cls.root / "corpus")
            cls.manifest = json.loads(cls.manifest_path.read_text(encoding="utf-8"))
        except BaseException:
            shutil.rmtree(cls.root)
            raise

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.root)

    def test_manifest_and_pdfs_are_self_consistent(self):
        manifest = self.manifest
        self.assertIs(manifest["synthetic_only"], True)
        documents = manifest["documents"]
        procedures = manifest["procedures"]
        self.assertGreaterEqual(len(documents), 6)
        self.assertEqual(len({d["id"] for d in documents}), len(documents))
        self.assertEqual(len({d["filename"] for d in documents}), len(documents))
        self.assertEqual(len({p["id"] for p in procedures}), len(procedures))
        self.assertEqual(len({p["heading"] for p in procedures}), len(procedures))
        self.assertTrue(any(d["retired"] for d in documents))
        self.assertTrue(any(d["scope"] == "restricted" for d in documents))
        docs = {d["id"]: d for d in documents}
        occupied = set()
        for document in documents:
            self.assertIn(document["scope"], ("demo", "restricted"))
            self.assertIsInstance(document["retired"], bool)
            self.assertEqual(date.fromisoformat(document["effective_date"]).isoformat(), document["effective_date"])
            self.assertTrue(document["version"])
            self.assertEqual(Path(document["filename"]).name, document["filename"])
            data = (self.manifest_path.parent / document["filename"]).read_bytes()
            self.assertTrue(data.startswith(b"%PDF-"))
            self.assertTrue(data.rstrip().endswith(b"%%EOF"))
            pages = len(re.findall(rb"/Type\s*/Page\b", data))
            self.assertEqual(pages, max(page for p in procedures if p["document_id"] == document["id"] for page in p["pages"]))
        for proc in procedures:
            self.assertRegex(proc["id"], r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
            self.assertTrue(proc["heading"].isascii())
            self.assertIn(proc["document_id"], docs)
            self.assertEqual(proc["pages"], list(range(proc["pages"][0], proc["pages"][-1] + 1)))
            self.assertGreater(proc["pages"][0], 0)
            self.assertLessEqual(set(proc["requires"]), {"state", "product"})
            for page in proc["pages"]:
                key = (proc["document_id"], page)
                self.assertNotIn(key, occupied)
                occupied.add(key)
        self.assertTrue(any(len(p["pages"]) > 1 for p in procedures))

    def test_reference_edges_and_gold_queries(self):
        procedures = {p["id"]: p for p in self.manifest["procedures"]}
        docs = {d["id"]: d for d in self.manifest["documents"]}
        edges = {p["id"]: set(p["references"]) for p in procedures.values()}
        self.assertTrue(any(target not in procedures for targets in edges.values() for target in targets))
        self.assertTrue(any(source in edges.get(target, set()) for source, targets in edges.items() for target in targets))
        self.assertTrue(any("identity-verification" in targets for targets in edges.values()))
        queries = self.manifest["gold_queries"]
        self.assertGreaterEqual(len(queries), 30)
        self.assertEqual(len({q["id"] for q in queries}), len(queries))
        self.assertEqual({q["expected_status"] for q in queries}, {"ready", "needs_context", "no_match"})
        for query in queries:
            self.assertTrue(query["query"])
            self.assertIsInstance(query["context"], dict)
            self.assertEqual(bool(query["expected"]), query["expected_status"] == "ready")
            for proc_id in query["expected"]:
                proc = procedures[proc_id]
                document = docs[proc["document_id"]]
                self.assertFalse(document["retired"])
                self.assertEqual(document["scope"], "demo")
                self.assertTrue(all(query["context"].get(k) == v for k, v in proc["requires"].items()))

    @unittest.skipIf(PdfReader is None, "optional pypdf not installed")
    def test_source_pages_contain_their_own_sections(self):
        docs = {d["id"]: d for d in self.manifest["documents"]}
        readers = {key: PdfReader(self.manifest_path.parent / doc["filename"]) for key, doc in docs.items()}
        for proc in self.manifest["procedures"]:
            reader = readers[proc["document_id"]]
            pages = [reader.pages[n - 1].extract_text() for n in proc["pages"]]
            if proc["id"] == "acupuncture-benefits":
                self.assertFalse("".join(pages).strip(), "scanned page must not have a hidden text layer")
                self.assertTrue(reader.pages[0].images)
                continue
            self.assertIn(proc["heading"], pages[0])
            self.assertIn(proc["id"], pages[0])
            for ref in proc["references"]:
                self.assertIn(ref, "".join(pages))
            for other in self.manifest["procedures"]:
                if other["id"] != proc["id"]:
                    self.assertNotIn(f"Procedure ID: {other['id']}", "".join(pages))
            if len(pages) > 1:
                self.assertIn("Table 1", pages[0])
                self.assertIn("Table 1", pages[1])
                self.assertIn("Field", pages[0])
                self.assertIn("Field", pages[1])
                self.assertIn("Unit", pages[0])
                self.assertIn("Unit", pages[1])
                self.assertIn("Footnote", "".join(pages))

    def test_existing_manifest_and_files_are_not_overwritten(self):
        original = self.manifest_path.read_bytes()
        with self.assertRaises(FileExistsError):
            generate(self.manifest_path.parent)
        self.assertEqual(self.manifest_path.read_bytes(), original)
        blocked = self.root / "blocked"
        blocked.mkdir()
        existing = blocked / self.manifest["documents"][1]["filename"]
        existing.write_bytes(b"keep")
        with self.assertRaises(FileExistsError):
            generate(blocked)
        self.assertEqual(existing.read_bytes(), b"keep")
        self.assertFalse((blocked / "manifest.json").exists())
        self.assertFalse((blocked / self.manifest["documents"][0]["filename"]).exists())

    def test_generation_is_deterministic_and_cli_requires_output(self):
        other = generate(self.root / "repeat")
        self.assertEqual(self.manifest_path.read_bytes(), other.read_bytes())
        for document in self.manifest["documents"]:
            filename = document["filename"]
            self.assertEqual((self.manifest_path.parent / filename).read_bytes(), (other.parent / filename).read_bytes())
        result = subprocess.run([sys.executable, "-m", "transcription_demo.sop_fixtures"],
                                capture_output=True, text=True, check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("--output", result.stderr)


if __name__ == "__main__":
    unittest.main()
