"""Disposable saved-render records and synthetic PNGs. No model, renderer or browser."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from hashlib import sha256
from io import BytesIO
import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from unittest import TestCase, mock

from PIL import Image, PngImagePlugin

import image_mask as mask
import operations
from relay import Relay, key
from tests.test_access import ScriptedStudio
from tests.test_vision_images import raster


RECT = dict(x=1, y=1, width=4, height=2, sourceWidth=8, sourceHeight=4)
FILL = "#Ffaa50"


class MaskTests(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(mock.patch.dict(os.environ, RELAY_OFFLINE="0"))
        for module in ("comfy_jobs", "comfy_receipts", "model"):
            self.enterContext(mock.patch(module+".HTTPConnection", side_effect=AssertionError("Network")))
        self.studio = ScriptedStudio()
        self.restart()
        self.addCleanup(lambda: self.app.close())
        self.user = self.login()
        self.jid = key()
        self.name = "Relay-render-"+self.jid+".png"
        self.source = self.app.desk.files/self.name
        meta = PngImagePlugin.PngInfo()
        meta.add_text("prompt", "private original text")
        self.before = raster(pnginfo=meta)
        self.digest = sha256(self.before).hexdigest()
        self.assertEqual(self.app.upload(self.name, self.before, "owner"), self.name)
        self.app.sql("""INSERT INTO jobs(id,topic,mode,prompt,files,state,project,actor,origin,output)
                        VALUES(?,?,'comfy','synthetic','[]','done','owner',?,'desktop',?)""",
                     self.jid, self.jid, self.user["id"], self.name)
        self.app.sql("""INSERT INTO comfy_jobs(job_id,actor,project,port,workflow,workflow_version,
                        plan_hash,output_node,prompt_id,seed,output,output_sha256,file_id,state)
                        VALUES(?,?,'owner',8188,'card.json',?,?,'6','synthetic',?,?,?,?,'saved')""",
                     self.jid, self.user["id"], "f"*64, "b"*64, str(2**63+1), self.name,
                     self.digest, operations._file_id(self.source))

    def restart(self):
        if hasattr(self, "app"):
            self.app.close()
        self.app = Relay(self.root, self.studio)
        mask.migrate(self.app.db)

    def login(self):
        return self.app.auth("desktop", self.app.login("desktop", self.app.pin)["token"])

    def call(self, op="source", *, user=None, project="owner", version=0, cancelled=None, **data):
        body = dict(op=op, id=self.jid)
        if op == "save":
            body.update(sourceSha256=self.digest, rect=RECT, color=FILL)
        return mask.dispatch(self.app, self.user if user is None else user, project, version, body | data,
                             cancelled=cancelled)

    def replace(self, raw):
        """Simulate an earlier verified render with other data."""
        self.source.write_bytes(raw)
        self.digest = sha256(raw).hexdigest()
        self.app.register_artifact(self.name, "owner", self.digest)
        self.app.sql("UPDATE comfy_jobs SET output_sha256=?", self.digest)

    def test_numbered_subject_source_still_requires_the_matching_saved_job(self):
        name = "Summer sky (2).png"
        self.source.rename(self.source.with_name(name))
        self.app.sql("UPDATE artifacts SET name=?, normalized=?", name, name.casefold())
        self.app.sql("UPDATE jobs SET prompt=?, output=?", "Draw a picture of a summer sky", name)
        self.app.sql("UPDATE comfy_jobs SET output=?", name)
        self.assertEqual(self.call()["source"], name)
        self.assertTrue(self.call("save")["verified"])
        self.app.sql("UPDATE jobs SET prompt=?", "Draw a stormy sea")
        with self.assertRaises(ValueError):
            self.call()

    def test_legacy_auto_image_requires_the_bound_save_node_and_matching_receipt(self):
        self.app.sql("UPDATE jobs SET option='auto-image'")
        self.app.sql("UPDATE comfy_jobs SET workflow='auto-image',output_node='90',plan_hash=workflow_version")
        self.assertEqual(self.call()["source"], self.name)
        for table, field, value in (("jobs", "option", "auto-video"), ("jobs", "mode", "agent"),
                                    ("comfy_jobs", "output_node", "9"), ("comfy_jobs", "seed", None),
                                    ("comfy_jobs", "workflow", "other.json"), ("comfy_jobs", "plan_hash", "0"*64),
                                    ("comfy_jobs", "output_sha256", "1"*64), ("comfy_jobs", "file_id", "1:2")):
            with self.subTest(field=field):
                old = self.app.one(f"SELECT {field} FROM {table}")[field]
                self.app.sql(f"UPDATE {table} SET {field}=?", value)
                with self.assertRaises(ValueError):
                    self.call()
                self.app.sql(f"UPDATE {table} SET {field}=?", old)
        self.assertTrue(self.call("save")["verified"])

    def test_precise_opaque_fill_exact_provenance_and_repeat_after_restart(self):
        info = self.call()
        self.assertEqual((info["sourceWidth"], info["sourceHeight"]), (8, 4))
        self.assertEqual(info["edits"], [])
        self.assertEqual(info["seed"], str(2**63+1))
        self.assertEqual(info["workflowVersion"], "f"*64)
        result = self.call("save")
        self.assertTrue(result["verified"])
        self.assertEqual(result["sourceSha256"], self.digest)
        self.assertEqual(result["rect"], RECT)
        self.assertEqual(result["changedPixels"], 8)
        self.assertEqual(result["color"], "#ffaa50")
        self.assertNotIn(self.user["id"], str(result))
        self.assertNotIn(str(self.root), str(result))
        self.assertEqual(self.source.read_bytes(), self.before)
        self.assertEqual(self.app.job(self.jid)["output"], self.name)
        raw = self.app.desk.read(result["name"])
        self.assertEqual(sha256(raw).hexdigest(), result["sha256"])
        self.assertNotIn(b"private original text", raw)
        with Image.open(BytesIO(raw)) as copy:
            self.assertEqual((copy.mode, copy.size), ("RGB", (8, 4)))
            for y in range(4):
                for x in range(8):
                    self.assertEqual(copy.getpixel((x, y)), (255, 170, 80) if 1 <= x < 5 and 1 <= y < 3
                                     else (90, 80, 70))
        self.restart()
        self.assertEqual(self.call("recheck", name=result["name"]), result)
        self.assertEqual(self.call("save", color=FILL.lower()), result)
        self.assertEqual(len(self.app.desk.listing()), 2)
        other = self.call("save", color="#112233")
        self.assertNotEqual(result["name"], other["name"])
        self.assertEqual(self.app.desk.read(result["name"]), raw)
        self.assertEqual([r["name"] for r in self.call()["edits"]], [other["name"], result["name"]])
        self.assertFalse(self.studio.requests)

    def test_rgba_only_changes_selected_pixels_including_alpha_and_counts_once_per_pixel(self):
        out = BytesIO()
        with Image.new("RGBA", (8, 4), (255, 170, 80, 0)) as image:
            image.putpixel((1, 1), (255, 170, 80, 255))
            image.save(out, format="PNG")
        self.replace(out.getvalue())
        result = self.call("save")
        self.assertEqual(result["changedPixels"], 7)
        with Image.open(BytesIO(self.app.desk.read(result["name"]))) as saved:
            self.assertEqual(saved.getpixel((3, 1)), (255, 170, 80, 255))
            self.assertEqual(saved.getpixel((0, 0)), (255, 170, 80, 0))

    def test_reject_changes_outside_rectangle_wrong_color_and_no_change_before_save(self):
        raw = raster(color=(1, 2, 3, 0))
        self.replace(raw)
        valid = mask._render(raw, RECT, FILL)
        for point, pixel in [((7, 0), (9, 2, 3, 0)), ((2, 2), (99, 2, 3, 255))]:
            out = BytesIO()
            with Image.open(BytesIO(valid)) as im:
                im.putpixel(point, pixel)
                im.save(out, format="PNG")
            with mock.patch.object(mask, "_render", return_value=out.getvalue()), self.assertRaises(ValueError):
                self.call("save")
        self.replace(raster(color=(255, 170, 80)))
        with self.assertRaisesRegex(ValueError, "already"):
            self.call("save")
        self.assertEqual(list(self.app.desk.files.iterdir()), [self.source])

    def test_wrong_scope_stale_version_original_actor_and_render_state_are_enforced(self):
        for options in ({"user":self.login()}, {"user":{"id":"expired"}}, {"project":"paired-external"},
                        {"project":"space-"+"a"*24}, {"version":1}, {"version":False}, {"user":{}}):
            with self.subTest(options=options), self.assertRaises(ValueError):
                self.call("save", **options)
        with mock.patch.dict(os.environ, RELAY_OFFLINE="1"), self.assertRaisesRegex(ValueError, "offline"):
            self.call("save")
        for table, column, value in [("jobs", "state", "failed"), ("jobs", "mode", "chat"),
                                     ("jobs", "origin", "paired"), ("comfy_jobs", "state", "publishing"),
                                     ("comfy_jobs", "prompt_id", None), ("comfy_jobs", "output", "../bad.png"),
                                     ("comfy_jobs", "actor", "other"), ("artifacts", "project", "paired-other")]:
            with self.subTest(table=table, column=column):
                old = self.app.one(f"SELECT {column} FROM {table}")[column]
                self.app.sql(f"UPDATE {table} SET {column}=?", value)
                with self.assertRaises(ValueError):
                    self.call()
                self.app.sql(f"UPDATE {table} SET {column}=?", old)
        self.assertEqual(list(self.app.desk.files.iterdir()), [self.source])

    def test_unsafe_or_inexact_rectangles_color_names_and_client_pixels_refused(self):
        for update in ({"width":0}, {"height":100}, {"x":-1}, {"x":True}, {"y":0.2}, {"sourceHeight":5},
                       {"x":0, "y":0, "width":8, "height":4}, {"extra":1}):
            with self.subTest(update=update), self.assertRaises(ValueError):
                self.call("save", rect=RECT | update)
        for data in ({"id":"../a"}, {"color":"#ff00aa00"}, {"color":"white"}, {"color":"#ABCDxx"},
                     {"sourceSha256":"0"*64}, {"output":"../bad.png"}, {"pixels":"forged"}, {"name":self.name}):
            with self.subTest(data=data), self.assertRaises(ValueError):
                self.call("save", **data)
        with self.assertRaises(ValueError):
            self.call("recheck", name="../outside")
        self.assertEqual(list(self.app.desk.files.iterdir()), [self.source])

    def test_single_bounded_upright_truecolor_png_required(self):
        exif = Image.Exif()
        exif[274] = 6
        with Image.new("RGB", (8, 4), "red") as frame:
            animated = raster(save_all=True, append_images=[frame])
        for raw in (raster(size=(2049, 2)), animated, raster(exif=exif), raster("JPEG"),
                    raster(transparency=(10, 20, 30)), raster()[:-5]):
            self.replace(raw)
            with self.assertRaises(ValueError):
                self.call()

    def test_input_revision_replacement_and_missing_output_never_trigger_a_new_copy(self):
        result = self.call("save")
        copy = self.app.desk.files/result["name"]
        self.app.sql("UPDATE artifacts SET revision=revision+1 WHERE name=?", self.name)
        with self.assertRaises(ValueError):
            self.call("recheck", name=result["name"])
        self.app.sql("UPDATE artifacts SET revision=revision-1 WHERE name=?", self.name)
        self.app.sql("UPDATE comfy_jobs SET workflow_version=?", "a"*64)
        with self.assertRaises(ValueError):
            self.call("save")
        self.app.sql("UPDATE comfy_jobs SET workflow_version=?", "f"*64)
        copy.write_bytes(b"different")
        with self.assertRaises(ValueError):
            self.call("recheck", name=result["name"])
        copy.unlink()
        with self.assertRaises(ValueError):
            self.call("save")
        self.assertFalse(copy.exists())
        self.source.write_bytes(b"new")
        with self.assertRaises(ValueError):
            self.call()
        self.assertEqual(list(self.app.desk.files.iterdir()), [self.source])

    def test_revocation_change_and_cancellation_before_publication(self):
        original = mask._render
        for event in ("stop", "logout", "source"):
            stopped = False

            def interrupt(raw, rect, color):
                nonlocal stopped
                self.assertFalse(self.app.lock._is_owned())
                if event == "stop":
                    stopped = True
                elif event == "logout":
                    self.app.sql("UPDATE sessions SET expires=0")
                else:
                    self.source.write_bytes(b"other")
                return original(raw, rect, color)

            with mock.patch.object(mask, "_render", side_effect=interrupt), self.assertRaises(ValueError):
                self.call("save", cancelled=lambda:stopped)
            self.app.sql("UPDATE sessions SET expires=9999999999")
            self.assertEqual(list(self.app.desk.files.iterdir()), [self.source])
            self.assertFalse(self.app.many("SELECT * FROM image_masks"))

    def test_interruption_before_rename_rechecks_without_writing_then_explicit_retry_resumes(self):
        with mock.patch.object(operations, "_publish", side_effect=OSError("interruption")), self.assertRaises(ValueError):
            self.call("save")
        self.restart()
        row, = self.call()["edits"]
        self.assertEqual(row["state"], "publishing")
        with self.assertRaisesRegex(ValueError, "interrupted"):
            self.call("recheck", name=row["name"])
        self.assertFalse((self.app.desk.files/row["name"]).exists())
        with mock.patch.object(mask, "_render", side_effect=AssertionError("Recreated")):
            self.assertEqual(self.call("save")["name"], row["name"])
        self.assertEqual(len(list(self.app.desk.files.iterdir())), 2)

    def test_interruption_after_rename_uses_same_file_and_concurrent_retries_reuse_receipt(self):
        publish = operations._publish

        def interrupted(stage, dest):
            publish(stage, dest)
            raise OSError("interruption")

        with mock.patch.object(operations, "_publish", side_effect=interrupted), self.assertRaises(ValueError):
            self.call("save")
        self.restart()
        row, = self.call()["edits"]
        with mock.patch.object(operations, "_publish", side_effect=AssertionError("Duplicated")):
            result = self.call("recheck", name=row["name"])
        with ThreadPoolExecutor(max_workers=2) as pool:
            first, second = [pool.submit(self.call, "save", color="#112233") for _ in range(2)]
            self.assertEqual(first.result(), second.result())
        self.assertEqual(self.call("save"), result)
        self.assertEqual(len(list(self.app.desk.files.iterdir())), 3)

    def test_migration_transaction_ownership_and_original_job_cleanup(self):
        with closing(sqlite3.connect(":memory:")) as db:
            db.execute("BEGIN")
            mask.migrate(db)
            mask.migrate(db)
            db.rollback()
            self.assertFalse(db.execute("SELECT * FROM sqlite_master WHERE name='image_masks'").fetchone())
        result = self.call("save")
        self.app.sql("DELETE FROM jobs WHERE id=?", self.jid)
        self.assertFalse(self.app.many("SELECT * FROM image_masks"))
        self.assertTrue((self.app.desk.files/result["name"]).exists())
