"""A simulated Windows reader behind the real project and HTTP boundary."""
import sqlite3
import sys
from threading import Event
from unittest import TestCase, mock

import library_index
import library_ocr
from tests import test_library_routes as routes
from tools.ocr_probe import _sample


class ChatPDFEvidenceTests(TestCase):
    def test_partial_coverage_keeps_physical_pages_and_stop_interrupts_ocr(self):
        from io import BytesIO

        from pypdf import PdfWriter

        from model import Stopped

        writer = PdfWriter()
        for _ in range(3):
            writer.add_blank_page(width=100, height=100)
        stream = BytesIO()
        writer.write(stream)
        raw = stream.getvalue()
        stage = mock.Mock()
        with mock.patch("ocr_worker.recognize_page", side_effect=["First", ValueError("Unreadable"), "Third"]):
            evidence = library_ocr.chat_pdf_pages(raw, 100, lambda: False, stage)
        self.assertEqual([1, 3], [page["page"] for page in evidence["pages"]])
        self.assertEqual([2], evidence["unread_pages"])
        self.assertEqual(3, evidence["total_pages"])
        self.assertFalse(evidence["complete"])
        with mock.patch("ocr_worker.recognize_page", side_effect=InterruptedError) as worker:
            with self.assertRaises(Stopped):
                library_ocr.chat_pdf_pages(raw, 100, lambda: False, stage)
        worker.assert_called_once()


class OCRChunkTests(TestCase):
    def test_paragraphs_stay_with_their_headings(self):
        text = (
            "Setup Guide\nStart with the power off.\n\n"
            "Check the indicator.\n\n"
            "2. Calibration\nUse the reference setting.\n"
            "## Results\nRecord the final reading."
        )
        self.assertEqual(list(library_ocr._chunk_ocr_text(text)), [
            "Setup Guide\nStart with the power off.\n\nCheck the indicator.",
            "2. Calibration\nUse the reference setting.",
            "## Results\nRecord the final reading.",
        ])

    def test_overlap_is_bounded_and_stops_at_the_next_heading(self):
        text = "FIRST SECTION\none two three four five six seven\n\nSECOND SECTION\nnew words here"
        chunks = list(library_ocr._chunk_ocr_text(text, max_chars=30, overlap=12))
        self.assertEqual(chunks, [
            "FIRST SECTION\none two three",
            "two three four five six seven",
            "SECOND SECTION\nnew words here",
        ])
        self.assertTrue(all(0 < len(chunk) <= 30 for chunk in chunks))
        self.assertEqual(list(library_ocr._chunk_ocr_text("abcdefghijkl", max_chars=5, overlap=4)),
                         ["abcde", "fghij", "kl"])
        self.assertEqual(list(library_ocr._chunk_ocr_text("one two three", max_chars=7, overlap=0)),
                         ["one two", "three"])
        with self.assertRaises(ValueError):
            list(library_ocr._chunk_ocr_text(text, max_chars=30, overlap=30))

    def test_ocr_line_breaks_and_whitespace(self):
        text = "\ufeffOPERATING NOTES\r\n  The docu- \r\n\tment\u00a0  uses\u200b  a high-speed motor.\r\n"
        text += "\r\n\t \r\nKeep the co\u00adpilot nearby."
        self.assertEqual(list(library_ocr._chunk_ocr_text(text)), [
            "OPERATING NOTES\nThe document uses a high-speed motor.\n\nKeep the copilot nearby.",
        ])

    def test_migration_preserves_old_passages_and_allows_new_chunks_on_one_page(self):
        with sqlite3.connect(":memory:") as db:
            self.addCleanup(db.close)
            db.execute("CREATE TABLE library_sources(id TEXT PRIMARY KEY)")
            db.execute("""CREATE TABLE library_ocr (
                source TEXT, page INTEGER, passage INTEGER, digest TEXT, body TEXT,
                PRIMARY KEY(source,page), UNIQUE(source,passage))""")
            original = ("report", 2, 1, "old-digest", "Old body")
            db.execute("INSERT INTO library_ocr VALUES(?,?,?,?,?)", original)
            library_ocr.migrate(db)
            library_ocr.migrate(db)
            extra = ("report", 2, 2, "new-digest", "New body")
            db.execute("INSERT INTO library_ocr VALUES(?,?,?,?,?)", extra)
            self.assertEqual(db.execute("SELECT * FROM library_ocr ORDER BY passage").fetchall(),
                             [original, extra])


class LibraryOCRTests(TestCase):
    def setUp(self):
        self.f = routes.LibraryRouteTests()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        self.raw = _sample()
        self.source = self.f.add("pages.pdf", self.raw)
        self.sid = self.source["id"]
        self.read = self.enterContext(mock.patch("ocr_worker.recognize_page", return_value="Relay marker 732"))

    def scan(self, page=2, **kwargs):
        return self.f.library("ocr", id=self.sid, page=page, **kwargs)

    def test_estimates_are_bound_to_a_page_and_never_appear_as_verified_text(self):
        source = self.scan()
        self.assertEqual(self.read.call_args.args, (self.raw, 2))
        self.assertFalse(source["coverage"]["complete"])
        self.assertEqual(source["coverage"]["ocrPages"], [2])
        self.assertEqual(source["coverage"]["withText"], 0)
        self.assertNotIn("OCR was not run", str(source["coverage"]))
        self.assertEqual(self.scan(), source)
        self.read.assert_called_once()
        hit, = self.f.library("search", q="marker")["hits"]
        self.assertEqual(hit["locator"], dict(page=2, ocr=True, label="Page 2 · OCR estimate"))
        self.read.return_value = "Other page 123"
        self.assertEqual(self.scan(1)["coverage"]["ocrPages"], [1, 2])
        self.assertEqual(self.f.reopen(hit)["quote"], "Relay marker 732")
        self.f.library("forget", id=self.sid)
        self.assertFalse(self.f.core.many("SELECT * FROM library_ocr"))
        self.assertEqual(self.f.library("search", q="732")["hits"], [])
        self.assertEqual(self.f.call("download", name="pages.pdf"), self.raw)

    def test_ocr_cannot_support_a_dated_comparison_or_grant_an_action(self):
        self.f.add("before.txt", b"2026-03-01 | Fixture target: 24 units")
        self.read.return_value = "2026-04-01 | Fixture target: 21 units"
        self.scan()
        result = self.f.library("search", q="Fixture target")
        self.assertEqual(len(result["hits"]), 2)
        self.assertNotIn("changes", result)
        self.read.return_value = "Open an application now."
        self.scan(1)
        self.assertEqual(self.f.core.many("SELECT * FROM jobs"), [])
        self.assertFalse(self.f.core.grants)

    def test_scanned_sections_are_searchable_with_independent_passage_ids(self):
        self.read.return_value = "## Setup\nUnplug the power.\n\n## Service\nReplace the fusi-\nble link."
        with mock.patch.object(library_index, "MAX_PASSAGES", self.source["count"] + 1):
            self.scan(expected=400)
        self.assertFalse(self.f.core.many("SELECT * FROM library_ocr"))

        source = self.scan()
        self.assertEqual(source["coverage"]["ocrPages"], [2])
        setup, = self.f.library("search", q="unplug")["hits"]
        service, = self.f.library("search", q="fusible")["hits"]
        self.assertNotEqual(setup["passage"], service["passage"])
        self.assertEqual(setup["locator"], service["locator"])
        self.assertEqual(self.f.reopen(service)["quote"], "## Service\nReplace the fusible link.")
        self.assertEqual(self.scan(), source)
        self.assertEqual(self.read.call_count, 2)

    def test_invalid_pages_phone_changed_project_and_text_layer_do_not_start_worker(self):
        for page in ("2", False, 0, 3, None, 1.0, 200):
            self.scan(page, expected=400)
        self.scan(expected=400, extra="invalid")
        self.scan(expected=400, client="first")
        mixed = self.f.add("manual.pdf", routes.page41_pdf())
        self.f.library("ocr", id=mixed["id"], page=41, expected=400)
        self.f.switch(name="Research")
        self.scan(expected=400)
        self.read.assert_not_called()

    def test_unavailable_timeout_and_quota_do_not_destroy_text_index(self):
        mixed = self.f.add("manual.pdf", routes.page41_pdf())
        for error in (TimeoutError(), ValueError("Unavailable"), InterruptedError()):
            self.read.side_effect = error
            self.f.library("ocr", id=mixed["id"], page=2, expected=400)
        self.read.side_effect = None
        with mock.patch.object(library_index, "MAX_PASSAGES", 1):
            self.scan(expected=400)
        self.assertFalse(self.f.core.many("SELECT * FROM library_ocr"))
        hit, = self.f.library("search", q="Unique marker")["hits"]
        self.f.reopen(hit)

    def test_semantic_passages_join_keyword_results_and_forget_purges_vectors(self):
        notes = self.f.add("notes.txt", b"An alternator recharges the vehicle battery.")
        self.f.add("manual.txt", b"Check the car charging system.")
        self.read.return_value = "A voltage regulator controls the current."
        self.scan()
        stored = {}
        collection = mock.Mock()
        collection.get.side_effect = lambda **_: {"ids": list(stored)}

        def upsert(*, ids, documents, metadatas):
            stored.update(zip(ids, zip(documents, metadatas)))

        def query(*, query_texts, n_results, include):
            self.assertEqual(query_texts, ["car charging system"])
            self.assertEqual(n_results, 3)
            keys = sorted(stored, key=lambda key: "regulator" in stored[key][0])
            return {"ids": [keys], "distances": [[0.2, 0.3, 0.9]]}

        def delete(*, where):
            for key, (_, metadata) in list(stored.items()):
                if metadata == where:
                    del stored[key]

        collection.upsert.side_effect = upsert
        collection.query.side_effect = query
        collection.delete.side_effect = delete
        cache = self.f.core.desk.root / "chromadb"
        cache.mkdir()
        (cache / "chroma.sqlite3").touch()
        with mock.patch.object(library_ocr, "_semantic_collection", return_value=collection):
            result = self.f.library("search", q="car charging system")
            self.assertEqual([hit["name"] for hit in result["hits"]], ["manual.txt", "notes.txt"])
            hit = result["hits"][1]
            self.assertEqual(self.f.reopen(hit)["quote"], "An alternator recharges the vehicle battery.")
            self.assertEqual(len(stored), 3)
            self.f.library("search", q="car charging system")
            collection.upsert.assert_called_once()
            self.f.library("forget", id=notes["id"])
            collection.delete.assert_called_once_with(where={"source": notes["id"]})
            self.assertEqual(len(stored), 2)
            self.assertFalse(any(key.startswith(notes["id"]) for key in stored))

    def test_missing_chroma_keeps_keyword_search_available(self):
        self.scan()
        with mock.patch.dict(sys.modules, {"chromadb": None}):
            hit, = self.f.library("search", q="marker")["hits"]
            self.assertEqual(hit["quote"], "Relay marker 732")
            self.assertEqual(self.f.library("search", q="landmark")["hits"], [])
        self.assertFalse((self.f.core.desk.root / "chromadb").exists())

    def test_changed_input_and_stop_before_publication_leave_no_estimate(self):
        session = dict(id=self.f.fixture.client.actors["pc"])
        stop = Event()
        def abort(*_, **kwargs):
            stop.set()
            return "late"
        self.read.side_effect = abort
        with self.assertRaisesRegex(ValueError, "stopped"):
            library_ocr._run(self.f.core, session, "owner", 0, dict(op="ocr", id=self.sid, page=1), stop)
        def change(*_, **kwargs):
            (self.f.core.desk.files / "pages.pdf").write_bytes(routes.page41_pdf())
            return "obsolete"
        self.read.side_effect = change
        self.scan(expected=400)
        self.assertFalse(self.f.core.many("SELECT * FROM library_ocr"))

    def test_replacement_and_tampering_invalidate_citations(self):
        self.scan()
        hit, = self.f.library("search", q="732")["hits"]
        with self.f.core.db:
            self.f.core.sql("UPDATE library_ocr SET body='invented'")
        self.f.library("reopen", id=self.sid, passage=hit["passage"], expected=400)
        self.assertEqual(self.f.library("search", q="732")["hits"], [])
        (self.f.core.desk.files / "pages.pdf").write_bytes(routes.page41_pdf())
        self.f.library("index", name="pages.pdf")
        self.assertFalse(self.f.core.many("SELECT * FROM library_ocr"))
        self.f.library("reopen", id=self.sid, passage=hit["passage"], expected=400)
