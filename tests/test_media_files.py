"""Delete only disposable, explicitly confirmed media in Personal Relay Files."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, mock
import os

from relay import Relay
from test_access import ScriptedStudio
from test_vision_images import raster
from tests.test_comfy_jobs import PNG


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

    def test_no_other_device_unlisted_path_project_or_non_media(self):
        request=dict(name=self.name,version=self.version)
        for scope,actor in (("paired",dict(id="other")),("desktop",self.login()),
                            ("desktop",dict(self.owner,_version=90)),("desktop",dict(self.owner,_space="another"))):
            with self.assertRaises(ValueError):
                self.core.dispatch("delete_media",request,scope,actor)
        note=self.core.upload("note.txt",b"hi","owner")
        self.assertNotIn("mediaVersion",self.listed()[note])
        for wrong in (note,"../still.png","STILL.png",str(self.original),"still.png:meta","",None):
            with self.assertRaises(ValueError):
                self.remove(name=wrong)
        self.core.sql("UPDATE artifacts SET project='paired-other' WHERE name=?",self.name)
        self.assertNotIn(self.name,self.listed())
        with self.assertRaises(ValueError):
            self.remove()
        self.assertEqual(self.path.read_bytes(),PNG)
        self.assertEqual(self.original.read_bytes(),PNG)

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
