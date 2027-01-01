"""Delete only disposable, explicitly confirmed copies in Personal Relay Files."""
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, mock
import os

from desk import OFFICE, RENDER_TYPES, make_file
import library_index
import orchestrator
from relay import Relay
from tests.test_access import ScriptedStudio
from tests.test_vision_images import raster
from tests.test_comfy_jobs import PNG
from tests.test_source_passages import pdf


class MediaFilesTests(TestCase):
    def setUp(self):
        self.root=Path(self.enterContext(TemporaryDirectory()))
        self.core=Relay(self.root/"profile",ScriptedStudio())
        self.addCleanup(self.core.close)
        self.owner=self.login()
        self.core.persist("model","test")
        self.original=self.root/"still.png"
        self.original.write_bytes(PNG)
        self.name=self.core.upload("still.png",self.original.read_bytes(),"owner")
        self.path=self.core.desk.files/self.name
        self.version=self.listed()[self.name]["mediaVersion"]

    def login(self):
        return self.core.auth("desktop",self.core.login("desktop",self.core.pin)["token"])

    def listed(self):
        return {f["name"]:f for f in self.core.dispatch("home",{},"desktop",self.owner)["files"]}

    def remove(self,**more):
        return self.core.dispatch("delete_media",dict({"name":self.name,"version":self.version},**more),
                                  "desktop",self.owner)

    def test_gallery_lists_only_media_in_the_current_pc_project(self):
        import project_spaces
        import space_files

        (self.core.desk.files / "job_repaired.3mf").write_bytes(b"fixture mesh")
        (self.core.desk.files / "Relay Print Studio - job.json").write_bytes(b"{}")
        (self.core.desk.files / "note.txt").write_bytes(b"ordinary notes")
        response = self.core.dispatch("media_gallery", {}, "desktop", self.owner)
        self.assertEqual(response["project"]["name"], "Personal")
        self.assertEqual({row["name"]: row["kind"] for row in response["items"]},
                         {self.name: "images", "job_repaired.3mf": "printing",
                          "Relay Print Studio - job.json": "printing"})
        with self.assertRaises(ValueError):
            self.core.dispatch("media_gallery", {}, "paired", {"id": "phone"})
        selected = self.core.dispatch("spaces", {"op": "create", "version": 0, "name": "Studio"},
                                      "desktop", self.owner)
        actor = dict(self.owner)
        headers = {"x-relay-project": selected["project"], "x-relay-version": str(selected["version"])}
        request_actor = project_spaces.begin_request(self.core, actor, headers, "media_gallery")
        try:
            space_files.upload(self.core, actor, selected["project"], selected["version"], "studio.png", PNG)
            response = self.core.dispatch("media_gallery", {}, "desktop", actor)
        finally:
            project_spaces.end_request(self.core, request_actor)
        with self.assertRaisesRegex(ValueError, "project changed"):
            project_spaces.begin_request(self.core, self.owner,
                                         {"x-relay-project": "owner", "x-relay-version": "0"}, "media_gallery")
        self.assertEqual(response["project"]["name"], "Studio")
        self.assertEqual([f["name"] for f in response["items"]], ["studio.png"])
        with self.assertRaises(ValueError):
            self.core.dispatch("media_gallery", {}, "desktop", self.owner)

    def test_gallery_video_download_checks_registered_render_identity(self):
        from hashlib import sha256
        from media_files import download_personal_video

        path = self.core.desk.files / "render.mp4"
        raw = b"bounded example video fixture"
        path.write_bytes(raw)
        self.core.register_artifact(path.name, "owner", sha256(raw).hexdigest())
        self.assertEqual(download_personal_video(self.core, path.name), raw)
        path.write_bytes(b"replacement")
        with self.assertRaises(ValueError):
            download_personal_video(self.core, path.name)

    def test_gallery_revision_rejects_same_name_replacement_and_substituted_bytes(self):
        import media_files

        path = self.core.desk.files / "fixture.mp3"
        original, replacement = b"fixture A", b"fixture B"
        path.write_bytes(original)

        def listed_revision():
            rows = media_files.gallery(self.core, self.owner, "owner")["items"]
            return next(row["downloadRevision"] for row in rows if row["name"] == path.name)

        token = listed_revision()
        request = self.core, self.owner, 0, path.name
        self.assertEqual(media_files.download_gallery_revision(*request, token), original)
        with mock.patch.object(media_files.files, "_read", return_value=(replacement, len(replacement))) as read:
            with self.assertRaisesRegex(ValueError, "changed"):
                media_files.download_gallery_revision(*request, token)
            read.assert_called_once()
        info = path.stat()
        path.write_bytes(replacement)
        os.utime(path, ns=(info.st_atime_ns, info.st_mtime_ns))
        self.assertEqual(path.stat().st_size, info.st_size)
        with self.assertRaisesRegex(ValueError, "changed"):
            media_files.download_gallery_revision(*request, token)
        self.assertEqual(media_files.download_gallery_revision(*request, listed_revision()), replacement)

    def test_gallery_revision_checks_bytes_when_file_mutates_after_open(self):
        import media_files

        path = self.core.desk.files / "during-read.mp3"
        original, replacement = b"fixture A", b"fixture B"
        path.write_bytes(original)
        rows = media_files.gallery(self.core, self.owner, "owner")["items"]
        revision = next(row["downloadRevision"] for row in rows if row["name"] == path.name)
        open_file = Path.open
        edited = False

        @contextmanager
        def mutate_after_open(candidate, mode="r", *args, **kwargs):
            nonlocal edited
            with open_file(candidate, mode, *args, **kwargs) as stream:
                if candidate == path and mode == "rb":
                    with open_file(path, "r+b") as writer:
                        writer.write(replacement)
                    edited = True
                yield stream

        with mock.patch.object(Path, "open", mutate_after_open):
            with self.assertRaisesRegex(ValueError, "changed"):
                media_files.download_gallery_revision(self.core, self.owner, 0, path.name, revision)
        self.assertTrue(edited)
        self.assertEqual(path.read_bytes(), replacement)

    def test_revision_download_reuses_the_existing_bounded_media_limits(self):
        from hashlib import sha256
        import media_files
        import music_jobs
        from desk import SIZES

        for name, limit, registered in (
            ("fixture.mp3", SIZES, False),
            ("fixture.mp4", media_files._GALLERY_MAX_VIDEO, True),
            ("Relay-music-" + "a" * 24 + ".wav", music_jobs._MAX_WAV, True),
        ):
            with self.subTest(name=name):
                path = self.core.desk.files / name
                raw = b"registered fixture bytes"
                path.write_bytes(raw)
                if registered:
                    self.core.register_artifact(name, "owner", sha256(raw).hexdigest())
                rows = media_files.gallery(self.core, self.owner, "owner")["items"]
                token = next(row["downloadRevision"] for row in rows if row["name"] == name)
                with mock.patch.object(media_files.files, "_read", wraps=media_files.files._read) as read:
                    self.assertEqual(media_files.download_gallery_revision(self.core, self.owner, 0, name, token), raw)
                    read.assert_called_once_with(path, limit, full=True)

    def test_remove_only_the_confirmed_copy_history_cannot_bind_a_new_file_by_name(self):
        first=self.core.submit(dict(prompt="Describe",files=[self.name]),self.owner)
        self.core.update(first["id"],state="done",answer="Original description.")
        self.assertEqual(self.version,self.listed()[self.name]["mediaVersion"])
        self.assertEqual(self.remove(),{})
        self.assertEqual(self.original.read_bytes(),PNG)
        self.assertFalse(self.path.exists())
        self.assertNotIn(self.name,self.listed())
        self.assertFalse(self.core.one("SELECT id FROM artifacts WHERE name=?",self.name))
        self.assertEqual(self.core.upload("still.png",PNG,"owner"),self.name)
        with self.assertRaises(ValueError):
            self.remove()
        row=self.core.thread_data(first["topic"],self.owner)[0]
        self.assertTrue(row["removedMedia"] and row["removedFrame"])
        self.assertFalse(row["files"])
        self.assertEqual(row["answer"],"Original description.")
        with self.assertRaisesRegex(ValueError,"deleted"):
            self.core.dispatch("submit",dict(prompt="Animate it",autoRoute=True,mode="chat",topic=first["topic"]),
                               "desktop",self.owner)
        self.assertEqual(self.path.read_bytes(),PNG)

    def test_no_other_device_unlisted_path_project_or_unsupported_extension(self):
        request=dict(name=self.name,version=self.version)
        for scope,actor in (("paired",dict(id="other")),("desktop",self.login()),
                            ("desktop",dict(self.owner,_version=90)),("desktop",dict(self.owner,_space="another"))):
            with self.assertRaises(ValueError):
                self.core.dispatch("delete_media",request,scope,actor)
        note=self.core.upload("note.txt",b"hi","owner")
        hidden=self.core.desk.files/"private.bin"
        hidden.write_bytes(b"unlisted")
        self.assertNotIn(hidden.name,self.listed())
        for wrong in (note,hidden.name,"../still.png","STILL.png",str(self.original),"still.png:meta","",None):
            with self.assertRaises(ValueError):
                self.remove(name=wrong)
        self.assertEqual(hidden.read_bytes(),b"unlisted")
        self.core.sql("UPDATE artifacts SET project='paired-other' WHERE name=?",self.name)
        self.assertNotIn(self.name,self.listed())
        with self.assertRaises(ValueError):
            self.remove()
        self.assertEqual(self.path.read_bytes(),PNG)
        self.assertEqual(self.original.read_bytes(),PNG)

    def test_every_personal_file_type_can_be_deleted_without_touching_its_original(self):
        for ext in sorted(RENDER_TYPES):
            with self.subTest(ext=ext):
                original=self.root/("Sample & test"+ext.upper())
                if ext in OFFICE:
                    raw=make_file(original.name,"Item,Count\nBox,2")
                elif ext==".pdf":
                    raw=pdf(1)
                else:
                    raw=b"sample"
                original.write_bytes(raw)
                if ext in OFFICE or ext==".pdf":
                    name=self.core.upload(original.name,raw,"owner")
                else:
                    name=original.name
                    (self.core.desk.files/name).write_bytes(raw)
                version=self.listed()[name]["mediaVersion"]
                self.assertEqual(self.remove(name=name,version=version),{})
                self.assertFalse((self.core.desk.files/name).exists())
                self.assertEqual(original.read_bytes(),raw)
                self.assertEqual(self.path.read_bytes(),PNG)

    def test_document_output_and_index_retired_without_rebinding_after_reupload(self):
        name=self.core.upload("Report.docx",make_file("Report.docx","Quarterly totals"),"owner")
        args=(self.core,self.owner,"owner",0)
        library_index.index(*args,name)
        job=self.core.submit(dict(prompt="Create report",files=[self.name]),self.owner)
        self.core.update(job["id"],state="done",answer="Report ready.",output=name)
        version=self.listed()[name]["mediaVersion"]
        self.remove(name=name,version=version)
        self.assertEqual(library_index.list_sources(*args),[])
        self.assertEqual(self.core.upload(name,make_file(name,"Different report"),"owner"),name)
        with self.assertRaises(ValueError):
            self.remove(name=name,version=version)
        row=self.core.thread_data(job["topic"],self.owner)[0]
        self.assertEqual((row["answer"],row["files"],row["output"]),("Report ready.",[self.name],""))
        self.assertTrue(row["removedMedia"])
        self.assertFalse(row["removedFrame"])
        with self.assertRaisesRegex(ValueError,"deleted"):
            orchestrator.source_files(self.core,job["topic"],"Read this file","file",[],actor=self.owner["id"])
        self.assertEqual(orchestrator.source_files(self.core,job["topic"],"Read this file","file",[name]),[name])

    def test_damaged_legacy_office_file_does_not_break_listing_or_require_parsing(self):
        self.core.offline=True
        path=self.core.desk.files/"Interrupted.pptx"
        path.write_bytes(b"partial")
        version=self.listed()[path.name]["mediaVersion"]
        self.remove(name=path.name,version=version)
        self.assertFalse(path.exists())

    def test_busy_document_and_interrupted_publication_are_protected(self):
        name=self.core.upload("report.txt",b"Keep this input.","owner")
        job=self.core.submit(dict(prompt="Summarize",files=[name]),self.owner)
        version=self.listed()[name]["mediaVersion"]
        with self.assertRaisesRegex(ValueError,"task is using"):
            self.remove(name=name,version=version)
        self.core.update(job["id"],state="failed")
        path=self.core.desk.files/"Saved.pptx"
        path.write_bytes(make_file(path.name,"Heading\nLine"))
        self.core.sql("""INSERT INTO document_operations
            (job_id,actor,project,request_id,binding,content,output,state)
            VALUES(?,?,'owner','request','spec','text',?,'publishing')""",
            job["id"],self.owner["id"],path.name)
        with self.assertRaisesRegex(ValueError,"task is using"):
            self.remove(name=path.name,version=self.listed()[path.name]["mediaVersion"])
        self.assertTrue(path.exists())

    def test_changed_images_and_multiple_hard_links_cannot_be_deleted(self):
        replacement=raster(color=(0,1,2))
        self.path.write_bytes(replacement)
        with self.assertRaises(ValueError):
            self.remove()
        with self.assertRaises(ValueError):
            self.remove(version=self.listed()[self.name]["mediaVersion"])
        self.assertEqual(self.path.read_bytes(),replacement)
        self.path.write_bytes(PNG)
        current=self.listed()[self.name]["mediaVersion"]
        alias=self.root/"alias.png"
        os.link(self.path,alias)
        self.assertNotIn("mediaVersion",self.listed()[self.name])
        with self.assertRaises(ValueError):
            self.remove(version=current)
        self.assertEqual(alias.read_bytes(),PNG)
        self.assertEqual(self.path.read_bytes(),PNG)

    def test_active_work_protected_and_failed_delete_rolls_back_metadata(self):
        first=self.core.submit(dict(prompt="Describe",files=[self.name]),self.owner)
        for state in ("queued","running","review","applying"):
            self.core.update(first["id"],state=state)
            with self.assertRaisesRegex(ValueError,"task is using"):
                self.remove()
        self.core.update(first["id"],state="done")
        with mock.patch("media_files._delete",side_effect=PermissionError()),self.assertRaisesRegex(ValueError,"denied"):
            self.remove()
        self.assertTrue(self.path.exists())
        self.assertEqual(self.core.job(first["id"])["files"],[self.name])
        self.assertEqual(self.listed()[self.name]["mediaVersion"],self.version)

    def test_older_files_are_versioned_and_removable_without_online_access(self):
        self.core.offline=True
        self.core.sql("UPDATE artifacts SET project='legacy',sha256=NULL WHERE name=?",self.name)
        self.remove(version=self.listed()[self.name]["mediaVersion"])
        self.assertFalse(self.path.exists())
        self.assertEqual(self.original.read_bytes(),PNG)
