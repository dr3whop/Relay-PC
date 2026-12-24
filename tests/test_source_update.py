"""Stopped-app tests with physical files, an invented SQLite profile and simulated server."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, mock
import sqlite3

import source_update as updates


class StoppedUpdate(TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(TemporaryDirectory()))
        self.base, self.root = self.home/"updates", self.home/"checkout"
        self.base.mkdir()
        self.profile = self.home/"RelayPC"
        self.profile.mkdir()
        self.keep = self.profile/"Files"/"example.txt"
        self.keep.parent.mkdir()
        self.keep.write_bytes(b"original")
        db = sqlite3.connect(self.profile/"relay.sqlite3")
        db.execute("CREATE TABLE jobs(state TEXT)")
        db.close()
        self.old = {"source_update.py":b"# original recovery","web/app.js":b"let x = 1;\n",
                    "relay.py":b"answer = 1\n"}
        self.changes = {"web/app.js":b"let x = 2;\n","relay.py":b"answer = 2\n"}
        updates.tree(self.root,self.old)
        self.kit = self.home/"RelayDevelopment"/"kit"/"manifest.json"
        self.kit.parent.mkdir(parents=True)
        updates.record(self.kit,{"assets":{"web-app.js":{"path":"app.js","location":"web",
                       "sha256":updates.digest(self.old["web/app.js"])}}})
        self.manifest = self.kit.read_bytes()
        self.enterContext(mock.patch.object(updates,"tracked",side_effect=lambda r:{n:(r/n).read_bytes() for n in self.old}))
        self.enterContext(mock.patch.object(updates,"free_port"))
        self.launch = self.enterContext(mock.patch.object(updates,"start"))
        self.slot = updates.freeze(self.root,self.profile,self.base,self.old,self.changes,"OK","test","diff")

    def test_install_and_manual_rollback_preserve_newer_profile_and_kit(self):
        updates.supervise(self.slot)
        self.launch.assert_called_once_with(self.root,probe=True)
        updates.verify(self.root,self.old|self.changes)
        self.assertEqual(updates.status(self.base)["active"], self.slot.name)
        self.assertNotEqual(self.kit.read_bytes(),self.manifest)
        self.keep.write_bytes(b"later")
        updates.supervise(self.slot,undo=True)
        updates.verify(self.root,self.old)
        self.assertEqual(self.kit.read_bytes(),self.manifest)
        self.assertEqual(self.keep.read_bytes(),b"original")
        self.assertEqual(next(self.slot.glob("preserved-*/Files/example.txt")).read_bytes(),b"later")
        self.assertEqual(updates.status(self.base)["state"],"reverted")
        self.assertFalse(updates.status(self.base)["active"])
        self.assertRaises(ValueError,updates.supervise,self.slot,True)

    def test_failed_start_restores_stopped_source_profile_and_original_server(self):
        def launch(root,probe=False):
            if probe:
                self.keep.write_bytes(b"failed migration")
                raise OSError
        self.launch.side_effect = launch
        updates.supervise(self.slot)
        updates.verify(self.root,self.old)
        self.assertEqual(self.keep.read_bytes(),b"original")
        self.assertEqual(self.kit.read_bytes(),self.manifest)
        self.assertEqual(updates.status(self.base)["state"],"failed")
        self.assertEqual(self.launch.call_count,2)
        self.assertFalse((self.base/"pending.json").exists())

    def test_partial_publication_failure_reverts_only_exact_files(self):
        write = updates.put
        calls = []
        def fail(path, data):
            if path.parent==self.root/"web" and not calls:
                calls.append(path)
                raise OSError
            write(path,data)
        with mock.patch.object(updates,"put",side_effect=fail):
            updates.supervise(self.slot)
        self.assertEqual(len(calls),1)
        updates.verify(self.root,self.old)
        self.assertEqual(self.kit.read_bytes(),self.manifest)
        self.launch.assert_called_once_with(self.root)

    def test_multiple_updates_recover_in_order_even_if_updater_changes(self):
        updates.supervise(self.slot)
        second = updates.freeze(self.root,self.profile,self.base,self.old|self.changes,
                                 {"source_update.py":b"# new updater"},"OK","test","diff")
        updates.supervise(second)
        self.assertEqual((second/"recover.py").read_bytes(),self.old["source_update.py"])
        self.assertRaises(ValueError,updates.rescue,self.slot)
        updates.rescue(second)
        updates.verify(self.root,self.old|self.changes)
        self.assertEqual(updates.status(self.base)["active"],self.slot.name)
        updates.rescue(self.slot)
        updates.verify(self.root,self.old)

    def test_new_jobs_source_or_unreadable_backup_fail_closed(self):
        db = sqlite3.connect(self.profile/"relay.sqlite3")
        db.execute("INSERT INTO jobs VALUES('queued')")
        db.commit()
        db.close()
        updates.supervise(self.slot)
        self.assertEqual(updates.status(self.base)["state"],"failed")
        updates.verify(self.root,self.old)
        self.launch.assert_called_once_with(self.root)
        (self.root/"relay.py").write_bytes(b"local edit")
        updates.supervise(self.slot)
        self.assertEqual((self.root/"relay.py").read_bytes(),b"local edit")

    def test_corrupt_profile_backup_blocks_downgrade(self):
        updates.supervise(self.slot)
        (self.slot/"profile/Files/example.txt").write_bytes(b"damaged")
        self.keep.write_bytes(b"still current")
        updates.supervise(self.slot,True)
        updates.verify(self.root,self.old|self.changes)
        self.assertEqual(self.keep.read_bytes(),b"still current")
        self.assertEqual(updates.status(self.base)["active"],self.slot.name)

    def test_path_escape_refused_and_missing_kit_supported(self):
        for name in ["../x.py","/x","x\\y","a.", "x:ads","a//b"]:
            self.assertRaises(ValueError,updates.path_in,self.root,name)
        self.kit.unlink()
        updates.supervise(self.slot)
        updates.verify(self.root,self.old|self.changes)
