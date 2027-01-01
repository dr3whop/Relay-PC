"""Only synthetic pictures and a temporary Relay profile. No remote sources."""
from io import BytesIO
import json
from random import Random
from tempfile import TemporaryDirectory
from unittest import TestCase, mock
from xml.etree import ElementTree
from zipfile import ZipFile

from PIL import Image

import document_operations
import presentation_media as media
from relay import Relay
from tests.test_access import ScriptedStudio
from tests.test_vision_images import raster


class PresentationMediaTests(TestCase):
    def setUp(self):
        self.core = Relay(self.enterContext(TemporaryDirectory()), ScriptedStudio())
        self.addCleanup(self.core.close)
        self.core.persist("model", "synthetic")
        self.actor = self.core.auth("desktop", self.core.login("desktop", self.core.pin)["token"])

    def deck(self, *names):
        ticket = self.core.submit(dict(prompt="Prepare slides", mode="pptx", files=list(names),
                                       saveCopy=True, requestId="a"*32), self.actor)
        return self.core.job(ticket["id"])

    def test_only_bound_local_pictures_in_order_without_filenames_or_exif(self):
        exif = Image.Exif()
        exif[274], exif[315] = 6, "Private camera label"
        photo = raster("JPEG", size=(120, 80), exif=exif)
        first = self.core.upload("Private photograph.jpg", photo, "owner")
        note = self.core.upload("notes.txt", b"Add private.png and https://example.org/file.png", "owner")
        last = self.core.upload("Screen.PNG", raster(size=(17, 11)), "owner")
        self.core.upload("private.png", raster(), "owner")
        job = self.deck(first, note, last)
        job["_webResults"] = [{"url":"https://example.org/page","image":"https://example.org/file.png"}]
        job["answer"] = "Use private.png."
        with mock.patch("socket.getaddrinfo", side_effect=AssertionError("No lookups")), \
                mock.patch.object(self.core.desk, "read", wraps=self.core.desk.read) as read:
            pictures = media.resolve(self.core, job)
            self.assertTrue(all(call.args[0] in job["files"] for call in read.call_args_list))
        self.assertEqual([(p.width, p.height) for p in pictures], [(80, 120), (17, 11)])
        self.assertEqual(pictures, media.resolve(self.core, job))
        for n, picture in enumerate(pictures, 1):
            self.assertNotIn("Private", picture.alt)
            self.assertIn(str(n), picture.alt)
            self.assertNotIn(b"Private", picture.data)
            with Image.open(BytesIO(picture.data)) as frame:
                self.assertFalse(frame.getexif())
                self.assertEqual(frame.mode, "RGB")
                self.assertEqual(frame.size, (picture.width, picture.height))
        self.assertEqual(self.core.desk.read(first), photo)

    def test_no_implicit_media_from_text_links_or_unbound_jobs(self):
        job = self.deck()
        job["prompt"] = "Add https://example.org/photo.jpg and picture.jpg"
        job["context"]["webEvidence"] = [{"image":"https://example.org/photo.jpg"}]
        with mock.patch.object(self.core.desk, "read", side_effect=AssertionError("No files")):
            self.assertEqual(media.resolve(self.core, job), ())
            for mode in ("chat", "docx", "pptx"):
                self.assertEqual(media.resolve(self.core, dict(job, mode=mode, files=["photo.jpg"], context={})), ())

    def test_literal_links_remove_prose_punctuation_without_rewriting_delimited_urls(self):
        name = self.core.upload("links.txt", (
            b"See https://example.com/results. Also check https://example.org/noted; then review "
            b"<https://example.net/exact.>. Ignore https://example.test/reserved. "
            b"Ignore https://example.com/report?token=fixture-marker."
        ), "owner")
        job = self.deck(name)
        job["prompt"] = "Make the supplied source URLs clickable without opening them."
        with mock.patch("socket.getaddrinfo", side_effect=AssertionError("No lookups")):
            self.assertEqual(media.literal_links(self.core, job), (
                "https://example.com/results", "https://example.org/noted", "https://example.net/exact.",
            ))

    def test_wrapped_literal_links_round_trip_exact_slide_and_notes_relationships(self):
        from pptx import Presentation

        from presentation_export import verify, write_pptx

        note = (
            b"Ignore https://example.test/reserved. "
            b"Ignore https://example.com/report?token=fixture-marker.\n"
            b"Results (https://example.com/part(2)).\n"
            b"Query [https://example.org/kite%29?mode=wide&view=1].\n"
            b"Nested ([https://example.net/nested]); "
            b"and <https://example.net/exact(a).>.\n"
        )
        name = self.core.upload("wrapped-links.txt", note, "owner")
        job = self.deck(name)
        job["prompt"] = "Make the supplied source URLs clickable without opening them."
        expected = (
            "https://example.com/part(2)",
            "https://example.org/kite%29?mode=wide&view=1",
            "https://example.net/nested",
            "https://example.net/exact(a).",
        )
        body = "Lab checks\n- Review the linked results\nNotes: Use the supplied references."
        output = BytesIO()
        with mock.patch("socket.getaddrinfo", side_effect=AssertionError("No lookups")):
            links = media.literal_links(self.core, job)
            self.assertEqual(links, expected)
            write_pptx(output, body, literal_links=links)
            verify(Presentation(BytesIO(output.getvalue())), body, literal_links=expected)
        self.assertEqual(self.core.desk.read(name), note)
        with ZipFile(output) as package:
            for part in ("ppt/slides/_rels/slide1.xml.rels", "ppt/notesSlides/_rels/notesSlide1.xml.rels"):
                raw = package.read(part)
                self.assertIn(b"mode=wide&amp;view=1", raw)
                relationships = ElementTree.fromstring(raw)
                self.assertCountEqual(
                    [item.attrib["Target"] for item in relationships if item.attrib.get("TargetMode") == "External"],
                    expected,
                )

    def call(self, route, **body):
        return self.core.dispatch(route, body, "desktop", self.actor)

    def linked_draft(self, name, **settings):
        ticket = self.call("submit", mode="pptx", files=[name],
                           prompt="Make the supplied source URLs clickable.", **settings)
        self.core.studio.steps = [
            "Slide title\n- Review the source\nNotes: https://example.com/station"
        ]
        self.assertTrue(self.core.process_one())
        return self.core.job(ticket["id"])

    def saved_links(self, job):
        from pptx import Presentation

        raw = self.core.desk.read(job["output"])
        slides = Presentation(BytesIO(raw)).slides
        return {run.hyperlink.address for slide in slides for paragraph in slide.notes_slide.notes_text_frame.paragraphs
                for run in paragraph.runs if run.hyperlink.address}

    def test_save_copy_and_ordinary_approval_keep_supplied_links_inert(self):
        url = "https://example.com/station"
        source = self.core.upload("source.txt", url.encode(), "owner")
        copy = self.linked_draft(source, saveCopy=True, requestId="2" * 32)
        self.assertEqual(copy["state"], "done")
        self.assertEqual(self.saved_links(copy), set())
        job = self.linked_draft(source, saveCopy=False)
        self.assertEqual(job["state"], "review")
        review = self.call("action", action="review_presentation_links", id=job["id"],
                           version=job["modified"])
        self.assertEqual(review["urls"], [url])
        self.call("action", action="approve", id=job["id"], reviewId=review["reviewId"])
        saved = self.core.job(job["id"])
        self.assertEqual(saved["state"], "done")
        self.assertEqual(self.saved_links(saved), set())
        with self.assertRaises(ValueError):
            self.call("action", action="approve_presentation_links", id=job["id"], reviewId=review["reviewId"])

    def test_explicit_link_approval_binds_exact_draft_actor_and_sources(self):
        url = "https://example.com/station"
        text = f"{url} https://example.test/reserved https://127.0.0.1/local"
        source = self.core.upload("source.txt", text.encode(), "owner")
        self.core.upload("unselected.txt", b"https://example.net/unselected", "owner")
        job = self.linked_draft(source, saveCopy=False)
        review = self.call("action", action="review_presentation_links", id=job["id"], version=job["modified"])
        self.assertEqual(set(review), {"id", "reviewId", "version", "urls"})
        self.assertEqual(review["urls"], [url])
        approval = dict(action="approve_presentation_links", id=job["id"], reviewId=review["reviewId"])
        other = self.core.auth("desktop",self.core.login("desktop",self.core.pin)["token"])
        with self.assertRaises(ValueError):
            self.core.dispatch("action", approval, "desktop", other)
        with self.assertRaises(ValueError):
            self.core.dispatch("action", approval, "paired", {"id": "synthetic-phone"})
        with self.assertRaises(ValueError):
            self.call("action", **dict(approval, urls=["https://example.net/unselected"]))
        with self.assertRaises(ValueError):
            self.call("action", **dict(approval, reviewId="f"*32))
        plan = dict(job["plan"], content=job["plan"]["content"] + " Revised draft.")
        self.core.update(job["id"], plan=json.dumps(plan))
        with self.assertRaises(ValueError):
            self.call("action", **approval)
        with self.assertRaises(ValueError):
            self.call("action", action="review_presentation_links", id=job["id"], version=job["modified"])
        latest = self.core.job(job["id"])
        review = self.call("action", action="review_presentation_links", id=job["id"], version=latest["modified"])
        self.call("action", **dict(approval, reviewId=review["reviewId"]))
        self.assertEqual(self.saved_links(self.core.job(job["id"])), {url})
        with self.assertRaises(ValueError):
            self.call("action", **dict(approval, reviewId=review["reviewId"]))
        self.assertEqual(self.core.desk.read(source), text.encode())

    def test_link_review_fails_closed_after_source_change_cancel_or_expiry(self):
        source = self.core.upload("source.txt", b"https://example.com/station", "owner")
        for control in ("bytes", "cancelled", "expired"):
            with self.subTest(control=control):
                job = self.linked_draft(source, saveCopy=False)
                review = self.call("action", action="review_presentation_links",
                                   id=job["id"], version=job["modified"])
                if control == "bytes":
                    (self.core.desk.files / source).write_bytes(b"https://example.com/another")
                if control == "cancelled":
                    self.call("action", action="decline", id=job["id"])
                with mock.patch("presentation_media.monotonic", side_effect=(
                        (lambda: float("inf")) if control == "expired" else media.monotonic)):
                    with self.assertRaises(ValueError):
                        self.call("action", action="approve_presentation_links",
                                  id=job["id"], reviewId=review["reviewId"])
                self.assertFalse(self.core.job(job["id"])["output"])
                if control == "bytes":
                    (self.core.desk.files / source).write_bytes(b"https://example.com/station")
                    self.call("action", action="decline", id=job["id"])

    def test_stale_substituted_or_revoked_pictures_fail_before_export(self):
        name = self.core.upload("first.png", raster(), "owner")
        other = self.core.upload("second.png", raster(), "owner")
        job = self.deck(name)
        for changes in (dict(files=[other]), dict(files=["../first.png"]), dict(files=[name]*5),
                        dict(files=["https://example.org/file.png"]), dict(actor="another"), dict(origin="paired")):
            with self.subTest(changes=changes), self.assertRaises(ValueError), \
                    mock.patch.object(self.core.desk, "read", side_effect=AssertionError("No files")):
                media.resolve(self.core, dict(job, **changes))
        (self.core.desk.files / name).write_bytes(raster(size=(11, 13)))
        with self.assertRaisesRegex(ValueError, "changed"):
            media.resolve(self.core, job)
        document_operations.set_enabled(self.core, self.actor["id"], False)
        with self.assertRaisesRegex(ValueError, "access changed"):
            media.resolve(self.core, job)

    def test_picture_bytes_are_rechecked_after_initial_document_validation(self):
        name = self.core.upload("first.png", raster(), "owner")
        job = self.deck(name)
        with mock.patch.object(self.core.desk, "read", side_effect=[raster(), raster(size=(16, 5))]), \
                self.assertRaisesRegex(ValueError, "changed"):
            media.resolve(self.core, job)

    def test_canonical_first_frame_and_bounded_photo(self):
        with Image.new("RGB", (8, 4), "blue") as second:
            frames = raster("GIF", color=(255, 0, 0), save_all=True, append_images=[second])
        with Image.open(BytesIO(media.from_bytes(frames, ".gif", 1).data)) as image:
            self.assertEqual(image.n_frames, 1)
            self.assertEqual(image.getpixel((0, 0)), (255, 0, 0))
        with Image.open(BytesIO(media.from_bytes(raster(color=(0, 0, 0, 0)), ".png", 2).data)) as image:
            self.assertEqual(image.getpixel((0, 0)), (255, 255, 255))
        stream = BytesIO()
        with Image.frombytes("RGB", (1800, 900), Random(42).randbytes(1800*900*3)) as source:
            source.save(stream, "PNG")
        picture = media.from_bytes(stream.getvalue(), ".png", 4)
        self.assertLessEqual(len(picture.data), 1024*1024)
        self.assertLessEqual(picture.width, 1600)
        self.assertEqual(picture.width, picture.height*2)

    def test_bad_container_and_invalid_picture_numbers_are_rejected(self):
        raw = raster()
        for data, ext, number in ((raw, ".jpeg", 1), (raw[:-1], ".png", 1), (b"<svg/>", ".svg", 1),
                                  (raw, ".png", True), (raw, ".png", 0), (raw, ".png", 5)):
            with self.subTest(ext=ext, number=number), self.assertRaises(ValueError):
                media.from_bytes(data, ext, number)
