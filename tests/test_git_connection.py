"""Git preview and source checkpoint tests using throwaway directories."""
import json
import os
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, mock, skipUnless

import git_connection as git
import source_update as update
from relay import Relay, key
from tests.test_access import ScriptedStudio


A, B = "a" * 40, "b" * 40


class ChangelogSummaryTests(TestCase):
    def test_groups_recent_subjects_and_preserves_pr_references(self):
        history = "\n".join((
            "Check PR readiness",
            "Add iPhone pairing (#108)",
            "Improve local reasoning",
            "Level movie narration",
            "Add iPhone pairing (#108)",
            "Polish café dictation",
            "Show <details> and *literal* text",
        )).encode()
        with mock.patch.object(git, "_git", return_value=history) as run:
            summary = git.generate_changelog_summary()
        run.assert_called_once_with(Path(git.__file__).resolve().parent, "log", "--no-merges",
                                    "--format=%s", "--max-count=30", "HEAD", "--")
        self.assertEqual(summary, (
            "### AI & Reasoning\n\n- Improve local reasoning\n\n"
            "### Voice & Media\n\n- Level movie narration\n- Polish café dictation\n\n"
            "### Desktop & Mobile\n\n- Add iPhone pairing (#108)\n\n"
            "### Developer & Infrastructure\n\n- Check PR readiness\n"
            "- Show &lt;details&gt; and \\*literal\\* text\n"
        ))

    def test_omits_subjects_with_private_paths_credentials_and_machine_details(self):
        private = (
            r"Use C:\Users\someone\Desktop\private.txt",
            "Read /home/someone/private.txt",
            r"Open \\example\share",
            "Record local-reports",
            "Update .env",
            "Use " + "ghp_" + "Example42" * 4,
            "Set api_key=example",
            "Update host 192.0.2.22",
            "Update node.example.internal",
            "Contact person@example.invalid",
        )
        with mock.patch.object(git, "_git", return_value="\n".join(private).encode()):
            self.assertEqual(git.generate_changelog_summary(10), "")

    def test_limit_and_safe_git_failure(self):
        with mock.patch.object(git, "_git", side_effect=OSError("private path")) as run:
            self.assertEqual(git.generate_changelog_summary(0), "")
            for invalid in (-1, True, "10"):
                with self.subTest(limit=invalid), self.assertRaisesRegex(ValueError, "nonnegative"):
                    git.generate_changelog_summary(invalid)
            run.assert_not_called()
            with self.assertRaisesRegex(ValueError, "^Could not read Relay's Git history[.]$"):
                git.generate_changelog_summary(3)
            self.assertIn("--max-count=3", run.call_args.args)


@skipUnless(shutil.which("git"), "Git is required for local PR readiness")
class PrReadinessTests(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        git._git(self.root, "init", "-b", "main")
        self.stage("example.py", b"value = 1\n")
        self.commit()
        git._git(self.root, "switch", "-c", "feature")

    def stage(self, path, content):
        file = self.root / path
        file.parent.mkdir(exist_ok=True, parents=True)
        file.write_bytes(content)
        git._git(self.root, "add", "-f", "--", path)

    def commit(self):
        git._git(self.root, "-c", "user.name=Relay Test", "-c", "user.email=test@localhost",
                 "-c", "commit.gpgSign=false", "commit", "-m", "Test change")

    def check(self, **options):
        return git.check_pr_readiness(self.root, "main", **options)

    def test_clean_staged_diff_and_committed_branch_ignore_untracked_files(self):
        (self.root / ".env").write_bytes(b"LOCAL_ONLY=1\n")
        self.stage("example.py", b"value = 2\n")
        self.check()
        with self.assertRaisesRegex(ValueError, "Commit all tracked"):
            self.check(require_clean=True)
        self.commit()
        self.assertEqual(self.check(require_clean=True), git._git(self.root, "rev-parse", "HEAD").decode())

    def test_staged_private_paths_and_token_content_are_rejected(self):
        for path in (".ENV", "nested/.env.local", "local-reports/check.txt", "nested/tokens.json"):
            with self.subTest(path=path):
                self.stage(path, b"private\n")
                with self.assertRaisesRegex(ValueError, "private paths"):
                    self.check()
                git._git(self.root, "rm", "-f", "--", path)
        token = "ghp_" + "Example42" * 4
        self.stage("example.py", f"++ {token}\n".encode())
        with self.assertRaisesRegex(ValueError, "credential material") as error:
            self.check()
        self.assertNotIn(token, str(error.exception))

    def test_branch_history_catches_removed_private_material(self):
        for path, contents, reason in (
            ("local-reports/result.txt", b"private\n", "private paths"),
            ("example.py", ("ghp_" + "Example42" * 4 + "\n").encode(), "credential material"),
        ):
            with self.subTest(path=path):
                git._git(self.root, "switch", "-C", "feature", "main")
                self.stage(path, contents)
                self.commit()
                git._git(self.root, "rm", "--", path)
                self.commit()
                with self.assertRaisesRegex(ValueError, reason):
                    self.check(require_clean=True)

    def test_staged_and_committed_formatting_is_checked(self):
        self.stage("example.py", b"value = 2 \n")
        with self.assertRaisesRegex(ValueError, "whitespace"):
            self.check()
        self.commit()
        with self.assertRaisesRegex(ValueError, "whitespace"):
            self.check(require_clean=True)


@skipUnless(shutil.which("git"), "Git is required for local checkpoints")
class SourceCheckpointTests(TestCase):
    def test_checkpoint_preserves_head_index_and_verified_local_source(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            git._git(root, "init")
            source = root / "example.py"
            source.write_bytes(b"x = 1\n")
            git._git(root, "add", "--", source.name)
            git._git(root, "-c", "user.name=Relay Test", "-c", "user.email=test@localhost",
                     "-c", "commit.gpgSign=false", "commit", "-m", "Initial source")
            head = git._git(root, "rev-parse", "HEAD")
            tag = git.source_checkpoint(root)
            self.assertTrue(tag.startswith("relay-checkpoint-"))
            self.assertEqual(git._git(root, "rev-parse", tag), head)

            source.write_bytes(b"x = 2\n")
            with self.assertRaises(ValueError):
                git.source_checkpoint(root)
            tag = git.source_checkpoint(root, allow_verified_edits=True)
            self.assertEqual(git._git(root, "show", tag + ":" + source.name), b"x = 2")
            self.assertEqual(git._git(root, "rev-parse", "HEAD"), head)
            self.assertEqual(git._git(root, "show", ":" + source.name), b"x = 1")
            self.assertEqual(source.read_bytes(), b"x = 2\n")

            git._git(root, "add", "--", source.name)
            with self.assertRaises(ValueError):
                git.source_checkpoint(root, allow_verified_edits=True)


    def test_failed_post_apply_probe_restores_checkpoint_bytes(self):
        with TemporaryDirectory() as folder:
            home = Path(folder)
            root = home / "checkout"
            root.mkdir()
            profile = home / "profile"
            profile.mkdir()
            base = home / "update"
            base.mkdir()
            files = {"relay.py": b"x = 1\n", "source_update.py": b"# recovery\n",
                     "web/app.js": b"// relay\n", "tools/required_tests.json": b"{}\n"}
            update.tree(root, files)
            git._git(root, "init")
            git._git(root, "add", "--", *files)
            git._git(root, "-c", "user.name=Relay Test", "-c", "user.email=test@localhost",
                     "-c", "commit.gpgSign=false", "commit", "-m", "Initial source")
            slot = update.freeze(root, profile, base, files, {"relay.py": b"x = 2\n"},
                                 "Passed", "Update x", "diff", checkpoint=True)

            def start(checkout, probe=False):
                if probe:
                    self.assertEqual((checkout / "relay.py").read_bytes(), b"x = 2\n")
                    raise ValueError("Startup probe failed")
                self.assertEqual((checkout / "relay.py").read_bytes(), files["relay.py"])

            with (mock.patch.object(update, "free_port"),
                  mock.patch.object(update, "preserve", return_value={}),
                  mock.patch.object(update, "restore_profile") as restore,
                  mock.patch.object(update, "start", side_effect=start) as restart):
                update.supervise(slot)
            tag = update.read(slot / "plan.json")["gitCheckpoint"]
            self.assertEqual(git._git(root, "show", tag + ":relay.py"), b"x = 1")
            self.assertEqual(update.tracked(root), files)
            self.assertEqual(update.status(base)["state"], "failed")
            restore.assert_called_once_with(profile, slot)
            self.assertEqual(restart.call_count, 2)
            self.assertFalse((base / "pending.json").exists())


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
