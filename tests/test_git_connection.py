"""Synthetic Git metadata in throwaway grants only. Never invoke Git or use a checkout."""
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, mock

import git_connection as git
from relay import Relay, key
from test_access import ScriptedStudio


A, B = "a" * 40, "b" * 40


class GitConnectionTests(TestCase):
    def setUp(self):
        home = Path(self.enterContext(TemporaryDirectory()))
        self.root = home / "Chosen"
        self.meta = self.root / ".git"
        self.heads = self.meta / "refs" / "heads"
        self.heads.mkdir(parents=True)
        self.head = self.meta / "HEAD"
        self.head.write_text("ref: refs/heads/main\n", encoding="utf-8")
        self.core = Relay(home / "profile", ScriptedStudio())
        self.addCleanup(self.core.close)
        self.pc = self.login()
        self.draft = key()
        self.root_id = self.access("add", path=str(self.root), write=False)["roots"][0]["id"]

    def login(self):
        return self.core.auth("desktop", self.core.login("desktop", self.core.pin)["token"])

    def access(self, operation, **data):
        return self.core.dispatch("access", dict(op=operation, draft=self.draft, **data),
                                  "desktop", self.pc)

    def inspect(self, session=None, **data):
        request = dict(root=self.root_id, draft=self.draft)
        request.update(data)
        return git.inspect_repository(self.core, self.pc if session is None else session, request)

    def loose(self, name, oid=A):
        path = self.heads / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(oid + "\n", encoding="utf-8")

    def test_local_refs_only_no_process_network_config_or_object_access(self):
        self.loose("main")
        self.loose("feature/ça")
        (self.meta / "config").write_text("[include]\npath = //example.invalid/secret\n")
        (self.meta / "hooks").mkdir()
        (self.meta / "hooks" / "post-checkout").write_text("do not execute\n")
        (self.meta / "packed-refs").write_text(
            f"# pack-refs with: peeled\n{B} refs/heads/main\n{B} refs/heads/packed\n"
            f"{A} refs/remotes/origin/private\n{A} refs/tags/hidden\n^{B}\n")
        before = self.access("status")
        blocked = AssertionError("Unexpected process or network access")
        with mock.patch("subprocess.Popen", side_effect=blocked), \
             mock.patch("os.system", side_effect=blocked), \
             mock.patch("socket.socket", side_effect=blocked), \
             mock.patch("socket.getaddrinfo", side_effect=blocked), \
             mock.patch.object(git.fs, "_read", wraps=git.fs._read) as read:
            data = self.inspect()
        self.assertEqual({call.args[0].relative_to(self.meta).as_posix() for call in read.call_args_list},
                         {"HEAD", "packed-refs", "refs/heads/main", "refs/heads/feature/ça"})
        self.assertEqual((data["branch"], data["commit"], data["detached"]), ("main", A, False))
        self.assertEqual(data["target"], self.root.name)
        self.assertEqual((data["kind"], data["capability"], data["project"]), ("git", "read", "owner"))
        self.assertEqual({r["name"]:r["commit"] for r in data["refs"]},
                         {"main":A, "feature/ça":A, "packed":B})
        self.assertFalse(data["truncated"])
        self.assertNotIn("private", json.dumps(data))
        self.assertNotIn(str(self.root.parent), str(data))
        self.assertEqual(self.access("status"), before)
        self.assertEqual(self.core.studio.requests, [])
        self.assertEqual(self.core.many("SELECT id FROM jobs"), [])

    def test_unborn_packed_and_detached_head_are_distinct_and_not_cached(self):
        empty = self.inspect()
        self.assertIsNone(empty["commit"])
        self.assertEqual(empty["branch"], "main")
        self.assertFalse(empty["detached"])
        (self.meta / "packed-refs").write_text(f"{B} refs/heads/main\n")
        self.assertEqual(self.inspect()["commit"], B)
        self.head.write_text("e"*64 + "\n")
        detached = self.inspect()
        self.assertIsNone(detached["branch"])
        self.assertTrue(detached["detached"])
        self.assertEqual(detached["commit"], "e"*64)

    def test_active_branch_is_first_even_in_bounded_results(self):
        for branch in ("aa", "bb", "main"):
            self.loose(branch)
        with mock.patch.object(git, "MAX_REFS", 2):
            result = self.inspect()
        self.assertTrue(result["truncated"])
        self.assertEqual([item["name"] for item in result["refs"]], ["main", "aa"])

    def test_scans_have_file_visit_size_and_depth_limits(self):
        self.loose("one")
        self.loose("two")
        with mock.patch.object(git, "MAX_VISITS", 1), self.assertRaises(ValueError):
            self.inspect()
        self.loose("more/items/test")
        with mock.patch.object(git, "_MAX_DEPTH", 1), self.assertRaises(ValueError):
            self.inspect()
        (self.meta / "packed-refs").write_text(f"{B} refs/heads/main\n")
        with mock.patch.object(git, "MAX_PACKED", 32), self.assertRaises(ValueError):
            self.inspect()
        self.head.write_bytes(b"x" * 1025)
        with self.assertRaises(ValueError):
            self.inspect()

    def test_no_grant_creation_arbitrary_path_or_access_to_other_sessions(self):
        other = self.login()
        phone = key()
        self.core.sql("INSERT INTO sessions VALUES(?,?,?,0,?)", phone, "test", "mobile", 9_000_000_000)
        existing = set(self.core.grants)
        with mock.patch.object(git, "_inspect", side_effect=AssertionError("unauthorized read")):
            for request in ({"root":str(self.root)}, {"path":"nested"}, {"root":[]},
                            {"draft":key()}, {"draft":""}, {"topic":key()}, {"topic":["bad"]},
                            {"session":other}, {"session":{}}, {"session":{"id":phone}}):
                with self.assertRaises(ValueError):
                    self.inspect(**request)
            self.core.sql("UPDATE sessions SET expires=0 WHERE id=?", self.pc["id"])
            with self.assertRaises(ValueError):
                self.inspect()
        self.assertEqual(set(self.core.grants), existing)

    def test_full_drive_grants_and_revoked_root_ids_are_rejected(self):
        self.access("remove", root=self.root_id)
        with self.assertRaises(ValueError):
            self.inspect()
        with mock.patch("access.drives", return_value=[str(self.root)]):
            full = self.access("full", confirm=True)["roots"][0]
        with self.assertRaises(ValueError):
            self.inspect(root=full["id"])
        fresh = self.access("add", path=str(self.root), write=True)["roots"][0]
        with self.assertRaises(ValueError):
            self.inspect()
        self.assertEqual(self.inspect(root=fresh["id"])["capability"], "read")

    def test_access_follows_the_chat_only_when_the_pending_grant_moves(self):
        self.core.persist("model", "simulated")
        job = self.core.dispatch("submit", {"draft":self.draft, "prompt":"Hello"}, "desktop", self.pc)
        with self.assertRaises(ValueError):
            self.inspect()
        item = self.inspect(topic=job["topic"], draft="")
        self.assertEqual(item["id"], self.root_id)
        with self.assertRaises(ValueError):
            self.inspect(topic=job["topic"], draft="", session=self.login())

    def test_changed_permission_during_read_discards_result(self):
        def change(_):
            self.access("add", path=str(self.core.desk.root))
            return {}
        with mock.patch.object(git, "_inspect", side_effect=change), self.assertRaises(ValueError):
            self.inspect()

    def test_head_contents_never_supply_a_path(self):
        for branch in ("../config", "a/../../secret", "a:stream", "COM1", "//outside.invalid",
                       "a.lock", ".hidden", "x\\y", "bad name", "..", "a/./b", "a\nb"):
            self.head.write_text("ref: refs/heads/" + branch + "\n")
            with self.subTest(branch=branch), self.assertRaises(ValueError):
                self.inspect()
        for invalid in ("ref: refs/remotes/origin/other", "0"*40, "g"*40, "x"*64):
            self.head.write_text(invalid)
            with self.assertRaises(ValueError):
                self.inspect()

    def test_linked_worktree_reftable_and_gitfile_are_unsupported(self):
        for name in ("commondir", "reftable"):
            path = self.meta / name
            path.write_text("../outside\n")
            with self.assertRaises(ValueError):
                self.inspect()
            path.unlink()
        self.meta.rename(self.root / "elsewhere")
        self.meta.write_text("gitdir: //example.invalid/outside\n")
        with mock.patch.object(git, "_read", side_effect=AssertionError("read redirect")):
            with self.assertRaises(ValueError):
                self.inspect()

    def test_hard_links_and_symbolic_ref_contents_fail_closed(self):
        sibling = self.root.parent / "other"
        sibling.write_text(A)
        os.link(sibling, self.heads / "main")
        with self.assertRaises(ValueError):
            self.inspect()
        (self.heads / "main").unlink()
        self.loose("main", "ref: refs/heads/other")
        with self.assertRaises(ValueError):
            self.inspect()
        self.loose("main", A)
        (self.meta / "packed-refs").write_text(f"{B} refs/heads/../hidden\n")
        with self.assertRaises(ValueError):
            self.inspect()
