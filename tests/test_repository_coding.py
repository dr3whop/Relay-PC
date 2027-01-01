"""PC coding queue tests use synthetic refs, a scripted model and simulated worker."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, mock

from model import Studio
from relay import Relay, key
import repository_coding
from tests.test_access import ScriptedStudio


ORIGINAL = b"def add(a, b):\r\n    return a - b\r\n"
CORRECT = ORIGINAL.replace(b"a - b", b"a + b")
TEST = "from maths import add\n# fixed tests"
FAIL = dict(passed=False, output="AssertionError: expected 9, received 3", count=1, case_digest="a" * 64)
PASS = dict(passed=True, output="", count=1, case_digest="a" * 64)


class FocusedEditTests(TestCase):
    def edit(self, original, symbol, reply):
        focus = repository_coding._focus(original, symbol)
        replacement = repository_coding._replacement({"content": reply}, "stop", symbol, focus[1])
        return repository_coding._candidate(original, focus, replacement)

    def test_scoped_patch_preserves_multiline_literal_bytes(self):
        lines = ["class Report:", "    def label(self):", '        prefix = "old"',
                 '        template = """a', " " * 8, '        b"""', "        return prefix, template", ""]
        patch = '<<<<<<< SEARCH\n    prefix = "old"\n=======\n    prefix = "new"\n>>>>>>> REPLACE'
        for newline in ("\n", "\r\n"):
            with self.subTest(newline=repr(newline)):
                source = newline.join(lines)
                expected = source.replace('prefix = "old"', 'prefix = "new"')
                self.assertEqual(self.edit(source, "Report.label", patch), expected)

    def test_scoped_insertion_preserves_unterminated_top_level_function(self):
        source = 'def label():\n    message = """start\n   \nend"""\n    return message'
        patch = ("<<<<<<< SEARCH\n    return message\n=======\n"
                 "    message += '!'\n    return message\n>>>>>>> REPLACE")
        self.assertEqual(self.edit(source, "label", patch),
                         source.replace("    return message", "    message += '!'\n    return message"))

    def test_nested_class_rewrite_preserves_fstring_and_discards_siblings(self):
        source = ("class Outer:\n\tclass Report:\n\t\t@staticmethod\n\t\tasync def label(value):\n"
                  '\t\t\treturn f"""{value}\n\t  \nclosing"""\n\tkeep = True\n')
        reply = ("```python\nimport irrelevant\nclass Report:\n\t@staticmethod\n\tasync def label(value):\n"
                 '\t\treturn f"""{value + 1}\n\t  \nclosing"""\nextra = True\n```')
        candidate = self.edit(source, "Outer.Report", reply)
        self.assertEqual(candidate, source.replace("{value}", "{value + 1}"))
        compile(candidate, "<focused test>", "exec")

    def test_lines_crossing_literal_boundary_use_the_new_indentation(self):
        code = ('class Report:\r\n    def label(self):\n        message = "old"\n'
                '        middle = 1\r\n        last = 2\n        return message\n')
        literal = code.replace('"old"\n        middle = 1\r\n        last = 2',
                               '"""old\n    middle = 1\r\n    last = 2"""')
        code_lines = '    message = "old"\n    middle = 1\n    last = 2'
        literal_lines = '    message = """old\n    middle = 1\n    last = 2"""'
        for source, search, replacement, expected, message in (
            (code, code_lines, literal_lines, literal, "old\n    middle = 1\n    last = 2"),
            (literal, literal_lines, code_lines, code, "old"),
        ):
            with self.subTest(message=message):
                patch = f"<<<<<<< SEARCH\n{search}\n=======\n{replacement}\n>>>>>>> REPLACE"
                candidate = self.edit(source, "Report.label", patch)
                self.assertEqual(candidate, expected)
                namespace = {}
                exec(compile(candidate, "<focused test>", "exec"), namespace)
                self.assertEqual(namespace["Report"]().label(), message)


class CodingTests(TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.folder = root / "chosen"
        self.head = self.folder / ".git" / "HEAD"
        self.ref = self.folder / ".git" / "refs" / "heads" / "main"
        self.ref.parent.mkdir(parents=True)
        self.head.write_text("ref: refs/heads/main\n")
        self.ref.write_text("a" * 40 + "\n")
        self.source = self.folder / "maths.py"
        self.source.write_bytes(ORIGINAL)
        self.test = self.folder / "test_add.py"
        self.test.write_bytes(TEST.encode())
        self.profile = root / "profile"
        self.studio = ScriptedStudio()
        self.core = Relay(self.profile, self.studio)
        self.addCleanup(lambda: self.core.close())
        self.core.persist("model", "local")
        self.pc = self.login()
        draft = key()
        access = self.call("access", op="add", path=str(self.folder), draft=draft, write=True)
        self.data = dict(topic="", draft=draft, root=access["roots"][0]["id"], branch="main",
                         commit="a" * 40, prompt="Fix addition", path="maths.py", symbol="",
                         test=self.test.name, support=[], save=False, requestId="b" * 32)
        self.enterContext(mock.patch("relay.sys.platform", "win32"))

    def login(self):
        return self.core.auth("desktop", self.core.login("desktop", self.core.pin)["token"])

    def call(self, endpoint, **body):
        return self.core.dispatch(endpoint, body, "desktop", self.pc)

    def submit(self, **fields):
        return self.call("repository", **(self.data | fields))

    def process(self, job, steps, results):
        self.studio.steps = steps
        with mock.patch("repository_worker.check_candidate", side_effect=results) as worker:
            self.assertTrue(self.core.process_one())
            self.trials = worker.call_args_list
        return self.core.job(job["id"])

    def test_corrects_failing_candidate_against_unchanged_tests_and_saves_once(self):
        job = self.submit(save=True)
        self.assertEqual(self.core.job(job["id"])["context"]["handoff"], "Programming task")
        self.assertEqual(job, self.submit(save=True))
        with self.assertRaises(ValueError):
            self.submit(save=True, prompt="Another task")
        result = self.process(job, ["def add(a, b):\n    return a * b", CORRECT.decode()],
                              [FAIL, FAIL, PASS])
        self.assertEqual(result["state"], "done", result["error"])
        self.assertEqual(self.source.read_bytes(), CORRECT)
        self.assertEqual(self.submit(save=True), job)
        self.assertFalse(self.core.process_one())
        self.assertEqual([p.read_bytes() for p in (self.profile / "Backups").iterdir()], [ORIGINAL])
        self.assertEqual(len(self.trials), 3)
        for trial in self.trials:
            self.assertEqual(trial.args[2], {self.test.name: TEST})
        self.assertIn("a * b", str(self.studio.requests[1]))
        self.assertIn("expected 9", str(self.studio.requests[1]))
        self.assertTrue(all(not tools for _, tools in self.studio.requests))
        messages = self.call("thread", topic=job["topic"])["messages"]
        self.assertIn("+    return a + b", messages[-1]["codeDiff"])
        self.assertNotIn("return a + b", result["answer"])
        self.assertNotIn("codeDiff", self.core.thread_data(job["topic"], self.login())[0])
        for messages, _ in self.studio.requests:
            system = messages[0]["content"]
            self.assertIn("Before returning any draft, trace the candidate against the full checklist", system)
            self.assertIn("check invalid inputs before they can be discarded or normalized", system)

    def test_invalid_retry_retains_last_tested_source_and_diagnostics(self):
        job = self.submit()
        draft = "def add(a, b):\n    return a * b"
        result = self.process(job, [draft, "def invalid(:", CORRECT.decode()], [FAIL, FAIL, PASS])
        self.assertEqual(result["state"], "review", result["error"])
        self.assertEqual(len(self.trials), 3)
        messages, tools = self.studio.requests[-1]
        prompt = json.loads(messages[-1]["content"])
        self.assertFalse(tools)
        self.assertEqual(prompt["current_code"].splitlines(), draft.splitlines())
        self.assertIn("enforce exact input shapes and boundaries", messages[0]["content"])
        self.assertIn("precedence rules preserve required validation and conflict checks", messages[0]["content"])
        self.assertIn("Treat unexecuted assertions", messages[0]["content"])
        self.assertIn("did not parse", prompt["last_check"])
        self.assertEqual(prompt["last_trial"]["diagnostic"], FAIL["output"])
        self.assertTrue(prompt["last_trial"]["matches_current_code"])
        self.assertEqual(prompt["baseline_status"], "failed")
        self.assertEqual(prompt["reference_status"], {self.test.name: "complete"})
        self.assertEqual(self.source.read_bytes(), ORIGINAL)

    def test_repository_debug_timings_include_only_bounded_usage_and_stage_metadata(self):
        self.core.studio = Studio()
        job = self.submit(prompt="Keep the private goal marker in this request.")

        def generate(*args, completion_usage, **kwargs):
            completion_usage.update(prompt_tokens=12, completion_tokens=True, total_tokens=-1,
                                    private="private source marker")
            return {"content": CORRECT.decode()}, "stop"

        with self.assertLogs("relay.repository_timing", level="DEBUG") as events, \
                mock.patch.object(self.core.studio, "generate", side_effect=generate):
            result = self.process(job, [], [FAIL, PASS])
        self.assertEqual(result["state"], "review", result["error"])
        baseline, trial = [json.loads(line.split("repository attempt ", 1)[1]) for line in events.output]
        self.assertEqual(baseline["outcome"], "baseline_failed")
        self.assertEqual(trial["usage"], {"prompt_tokens": 12})
        self.assertEqual(trial["outcome"], "review_ready")
        self.assertIsNone(baseline["publication_ms"])
        self.assertEqual((baseline["queue_ms"], baseline["dispatch_to_repository_ms"]),
                         (trial["queue_ms"], trial["dispatch_to_repository_ms"]))
        for field in ("generation_ms", "validation_ms", "checking_ms", "publication_ms",
                      "queue_ms", "dispatch_to_repository_ms", "wall_ms"):
            self.assertGreaterEqual(trial[field], 0)
        for secret in ("private", self.test.name, "expected 9", "return a + b"):
            self.assertNotIn(secret, "".join(events.output))

    def test_repository_timing_clock_fault_after_save_preserves_success_and_backup(self):
        import repository_coding as coding
        import repository_timing as timing

        real_save = coding._save
        saved = False
        faulted = False

        def save(*args, **kwargs):
            nonlocal saved
            result = real_save(*args, **kwargs)
            saved = True
            return result

        def clock():
            nonlocal faulted
            if saved and not faulted:
                faulted = True
                raise OSError("optional clock failed")
            return 12345

        job = self.submit(save=True)
        with (mock.patch.object(timing, "_LOG") as log,
              mock.patch.object(timing, "perf_counter_ns", side_effect=clock),
              mock.patch.object(coding, "_save", side_effect=save) as writes):
            log.isEnabledFor.return_value = True
            result = self.process(job, [CORRECT.decode()], [FAIL, PASS])
        self.assertTrue(faulted)
        writes.assert_called_once()
        self.assertEqual(result["state"], "done", result["error"])
        self.assertEqual(self.source.read_bytes(), CORRECT)
        self.assertEqual([p.read_bytes() for p in (self.profile / "Backups").iterdir()], [ORIGINAL])
        self.assertEqual([json.loads(call.args[1])["outcome"] for call in log.debug.call_args_list],
                         ["baseline_failed"])

    def test_repository_timing_clock_fault_preserves_original_interruption(self):
        import repository_timing as timing

        interruption = InterruptedError("original cancellation")
        with (mock.patch.object(timing, "_LOG") as log,
              mock.patch.object(timing, "perf_counter_ns",
                                side_effect=[1, 2, OSError("optional clock failed")])):
            log.isEnabledFor.return_value = True
            sample = timing.RepositoryTiming()
            sample.begin(1)
            with self.assertRaises(InterruptedError) as caught:
                with sample.phase("checking_ms"):
                    raise interruption
            sample.finish("stopped")
        self.assertIs(caught.exception, interruption)
        log.debug.assert_not_called()

    def test_repository_honors_model_opt_out(self):
        self.core.studio = Studio()
        job = self.submit(prompt="Fix addition. DON’T switch   models.")
        self.core.persist("model", "changed")
        reply = dict(role="assistant", content=CORRECT.decode())
        with mock.patch.object(self.core.studio, "generate", return_value=(reply, "stop")) as generate:
            result = self.process(job, [], [FAIL, PASS])
        self.assertNotIn("handoff", result["context"])
        self.assertEqual(generate.call_args.args[0], "qwen4-35b-a3b-ora")
        self.assertEqual(result["state"], "review", result["error"])
        self.assertEqual(self.source.read_bytes(), ORIGINAL)

    def test_create_with_syntax_only_needs_review_and_original_session(self):
        with self.assertRaises(ValueError):
            self.submit(path="new.py", test="", save=True)
        job = self.submit(path="new.py", test="")
        result = self.process(job, ["```python\nanswer = 42\n```"], [dict(PASS, count=0)])
        self.assertEqual(result["state"], "review", result["error"])
        self.assertFalse((self.folder / "new.py").exists())
        self.assertEqual(result["plan"]["operation"], "Create")
        self.assertIn("+answer = 42", result["plan"]["diff"])
        other = self.login()
        self.assertIsNone(self.core.thread_data(job["topic"], other)[0]["plan"])
        approve = dict(action="approve", id=job["id"])
        with self.assertRaises(ValueError):
            self.core.dispatch("action", approve, "desktop", other)
        self.call("action", **approve, allowChat=False)
        self.assertEqual((self.folder / "new.py").read_bytes(), b"answer = 42\n")
        with self.assertRaises(ValueError):
            self.call("action", **approve)
        self.assertEqual(self.core.job(job["id"])["state"], "done")
        self.assertEqual(self.source.read_bytes(), ORIGINAL)

    def test_exhaustion_does_not_modify_source_or_leave_action(self):
        job = self.submit(save=True)
        result = self.process(job, ["bad = 1", "bad = 2", "bad = 3"], [FAIL] * 4)
        self.assertEqual(result["state"], "failed")
        self.assertIn("expected 9", result["error"])
        self.assertIsNone(result["plan"])
        self.assertEqual(len(self.studio.requests), 3)
        self.assertEqual(self.source.read_bytes(), ORIGINAL)

    def test_refuses_authority_from_tools_paths_and_untrusted_origins(self):
        for change in [dict(path=p) for p in ("../maths.py", ".git/main.py", "C:\\main.py", "start.cmd",
                                               "test_add.py", "TEST_ADD.py")] + [
                  dict(test="missing.py"), dict(support=["MATHS.py"]), dict(save=1),
                  dict(commit="0" * 40), dict(branch="other"), dict(draft=key()),
                  dict(command="python"), dict(requestId=None)]:
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.submit(**change)
        with self.assertRaises(ValueError):
            self.core.dispatch("repository", self.data, "phone", self.pc)
        with self.assertRaises(ValueError):
            self.core.dispatch("repository", self.data, "desktop", self.login())
        with self.assertRaises(ValueError):
            self.call("submit", mode="code", prompt="Do this")
        with mock.patch.object(self.core, "offline", True), self.assertRaises(ValueError):
            self.submit()
        job = self.submit(save=True)
        result = self.process(job, [("file_create", {"path": "other.py"})] * 3, [FAIL])
        self.assertEqual(result["state"], "failed")
        self.assertFalse((self.folder / "other.py").exists())
        self.assertEqual(self.source.read_bytes(), ORIGINAL)

    def test_stale_git_pointer_before_start_prevents_even_baseline(self):
        job = self.submit()
        self.ref.write_text("b" * 40 + "\n")
        result = self.process(job, [], [])
        self.assertEqual(result["state"], "failed")
        self.assertEqual(self.trials, [])
        self.assertFalse(self.studio.requests)

    def test_changed_test_during_generation_prevents_publish(self):
        job = self.submit(save=True)
        def change():
            self.test.write_text("# changed")
            return CORRECT.decode()
        result = self.process(job, [change], [FAIL, PASS])
        self.assertEqual(result["state"], "failed")
        self.assertEqual(self.source.read_bytes(), ORIGINAL)

    def test_cancel_during_trial_blocks_retry_and_save(self):
        job = self.submit(save=True)
        def stop(*args, **kwargs):
            if args[1].find("a + b") >= 0:
                self.call("action", action="cancel", id=job["id"])
                self.assertTrue(kwargs["cancelled"]())
                return PASS
            return FAIL
        result = self.process(job, [CORRECT.decode()], stop)
        self.assertEqual(result["state"], "cancelled")
        self.assertEqual(self.source.read_bytes(), ORIGINAL)

    def test_restart_discards_unapplied_review(self):
        job = self.submit()
        result = self.process(job, [CORRECT.decode()], [FAIL, PASS])
        self.assertEqual(result["state"], "review")
        self.core.close()
        self.core = Relay(self.profile, self.studio)
        stored = self.core.job(job["id"])
        self.assertEqual(stored["state"], "failed")
        self.assertIsNone(stored["plan"])
        self.assertEqual(self.source.read_bytes(), ORIGINAL)

    def test_targeted_patch_preserves_decorators_other_code_bom_and_crlf(self):
        raw = (b"\xef\xbb\xbfheader = 'left\x0cright'\r\nclass Maths:\r\n    @staticmethod\r\n"
               b"    def add(a, b):\r\n        return a - b\r\n\r\n# unrelated\r\n")
        self.source.write_bytes(raw)
        job = self.submit(symbol="Maths.add", save=True)
        patch = "<<<<<<< SEARCH\n    return a - b\n=======\n    return a + b\n>>>>>>> REPLACE"
        result = self.process(job, [patch], [FAIL, PASS])
        self.assertEqual(result["state"], "done", result["error"])
        self.assertEqual(self.source.read_bytes(), raw.replace(b"a - b", b"a + b"))
        self.assertNotIn("# unrelated", str(self.studio.requests))

    def test_focused_retry_keeps_mixed_endings_and_maps_against_latest_draft(self):
        raw = (b"\xef\xbb\xbfclass Maths:\n    @staticmethod\r\n    def add(a, b):\r\n"
               b'        note = """start\n        \r\nend"""\n        return a - b\n# outside\r\n')
        self.source.write_bytes(raw)
        job = self.submit(symbol="Maths.add", save=True)
        first = "<<<<<<< SEARCH\n    return a - b\n=======\n    return a * b\n>>>>>>> REPLACE"
        second = "<<<<<<< SEARCH\n    return a * b\n=======\n    return a + b\n>>>>>>> REPLACE"
        result = self.process(job, [first, second], [FAIL, FAIL, PASS])
        self.assertEqual(result["state"], "done", result["error"])
        expected = raw.replace(b"a - b", b"a + b")
        self.assertEqual(self.source.read_bytes(), expected)
        self.assertEqual(self.trials[-1].args[1], expected.decode("utf-8-sig"))
        self.assertIn("-        return a - b", result["context"]["codeDiff"])

    def test_duplicate_search_and_extraneous_model_helpers_never_overwrite_other_lines(self):
        self.source.write_bytes(b"def one(a, b):\n    return a - b\n" + ORIGINAL)
        patch = "<<<<<<< SEARCH\n    return a - b\n=======\n    return a + b\n>>>>>>> REPLACE"
        job = self.submit(save=True)
        result = self.process(job, [patch] * 3, [FAIL])
        self.assertEqual(result["state"], "failed")
        self.assertEqual(len(self.trials), 1)
        job = self.submit(topic=job["topic"], draft="", requestId="d" * 32, symbol="add", save=True)
        result = self.process(job, ["import extra\n\n" + CORRECT.decode() + "\nother = 10\n"], [FAIL, PASS])
        self.assertEqual(result["state"], "done", result["error"])
        self.assertEqual(self.source.read_bytes(), b"def one(a, b):\n    return a - b\n" + CORRECT)

    def test_read_only_and_whole_drive_grants_do_not_authorize_code(self):
        with mock.patch("access.drives", return_value=[str(self.folder)]):
            for options in (dict(op="add", path=str(self.folder), write=False),
                            dict(op="full", confirm=True, write=True)):
                grant = self.call("access", draft=self.data["draft"], **options)["roots"][0]
                with self.assertRaises(ValueError):
                    self.submit(root=grant["id"])

    def test_optional_relay_copy_is_a_hint_only_for_the_normal_pc(self):
        self.assertFalse(self.core.home(True, self.pc)["repositoryCopy"])
        clone = self.profile.parent / "RelayDevelopment" / "Relay-Code"
        (clone / ".git").mkdir(parents=True)
        self.assertEqual(self.core.home(True, self.pc)["repositoryCopy"], str(clone))
        self.assertFalse(self.core.home(False, {"id": key()})["repositoryCopy"])
        with mock.patch.object(self.core, "offline", True):
            self.assertFalse(self.core.home(True, self.pc)["repositoryCopy"])
        self.assertFalse(self.call("access", op="status", draft=key())["roots"])

    def test_disconnect_while_writing_stops_the_next_trial(self):
        job = self.submit(save=True)
        def revoke():
            self.call("access", op="clear", topic=job["topic"])
            return CORRECT.decode()
        result = self.process(job, [revoke], [FAIL])
        self.assertEqual(result["state"], "failed")
        self.assertEqual(len(self.trials), 1)
        self.assertEqual(self.source.read_bytes(), ORIGINAL)

    def test_changing_project_invalidates_approval_even_after_switching_back(self):
        job = self.submit()
        result = self.process(job, [CORRECT.decode()], [FAIL, PASS])
        self.assertEqual(result["state"], "review")
        self.call("spaces", op="create", name="Other", version=0)
        self.call("spaces", op="select", project="owner", version=1)
        with self.assertRaises(ValueError):
            self.call("action", action="approve", id=job["id"])
        self.assertEqual(self.source.read_bytes(), ORIGINAL)
        self.assertIsNone(self.core.job(job["id"])["plan"])

    def test_changed_working_source_before_review_cannot_be_replaced(self):
        job = self.submit()
        self.process(job, [CORRECT.decode()], [FAIL, PASS])
        self.source.write_bytes(b"# unsaved user change")
        with self.assertRaisesRegex(ValueError, "changed"):
            self.call("action", action="approve", id=job["id"])
        self.assertEqual(self.source.read_bytes(), b"# unsaved user change")
        self.assertFalse((self.profile / "Backups").exists())

    def test_switch_to_same_commit_before_checkpoint_blocks_approval(self):
        job = self.submit()
        self.process(job, [CORRECT.decode()], [FAIL, PASS])
        self.ref.with_name("other").write_bytes(self.ref.read_bytes())
        checkpoint = repository_coding.repository_checkpoint

        def switch(*args, **kwargs):
            self.head.write_text("ref: refs/heads/other\n")
            return checkpoint(*args, **kwargs)

        with mock.patch.object(repository_coding, "repository_checkpoint", side_effect=switch):
            with self.assertRaisesRegex(ValueError, "changed"):
                self.call("action", action="approve", id=job["id"])
        self.assertEqual(self.source.read_bytes(), ORIGINAL)
        self.assertFalse((self.profile / "Backups").exists())
        self.assertFalse(list(self.head.parent.glob("refs/tags/relay-checkpoint-*")))

    def test_switch_after_checkpoint_blocks_replacement(self):
        job = self.submit(save=True)
        self.ref.with_name("other").write_bytes(self.ref.read_bytes())
        checkpoint = repository_coding.repository_checkpoint

        def switch(*args, **kwargs):
            result = checkpoint(*args, **kwargs)
            self.head.write_text("ref: refs/heads/other\n")
            return result

        with mock.patch.object(repository_coding, "repository_checkpoint", side_effect=switch):
            result = self.process(job, [CORRECT.decode()], [FAIL, PASS])
        self.assertEqual(result["state"], "failed")
        self.assertIn("changed", result["error"])
        receipt = result["context"]["codeRestore"]
        self.assertEqual((self.profile / "Backups" / receipt["backup"]).read_bytes(), ORIGINAL)
        self.assertEqual(self.source.read_bytes(), ORIGINAL)

    def test_cancel_before_replacement_leaves_backup_receipt(self):
        job = self.submit(save=True)
        backup = repository_coding.fs._backup

        def stop(*args):
            result = backup(*args)
            self.core.stopping.set()
            return result

        with mock.patch("workspace_files._backup", side_effect=stop):
            result = self.process(job, [CORRECT.decode()], [FAIL, PASS])
        self.assertEqual(result["state"], "cancelled")
        self.assertIsNone(result["plan"])
        receipt = result["context"]["codeRestore"]
        self.assertEqual((self.profile / "Backups" / receipt["backup"]).read_bytes(), ORIGINAL)
        self.assertEqual(self.source.read_bytes(), ORIGINAL)

    def test_error_during_commit_keeps_receipt_and_blocks_replay(self):
        job = self.submit()
        self.process(job, [CORRECT.decode()], [FAIL, PASS])
        commit = repository_coding.fs.commit

        def fail(*args, **kwargs):
            backup = commit(*args, **kwargs)
            applying = self.core.job(job["id"])
            self.assertEqual(applying["state"], "applying")
            self.assertIsNone(applying["plan"])
            self.assertEqual(applying["context"]["codeRestore"]["backup"], backup)
            raise OSError("internal path")

        with mock.patch("workspace_files.commit", side_effect=fail) as save:
            with self.assertRaises(OSError):
                self.call("action", action="approve", id=job["id"])
            for action in ("approve", "retry"):
                with self.assertRaises(ValueError):
                    self.call("action", action=action, id=job["id"])
        save.assert_called_once()
        result = self.core.job(job["id"])
        self.assertEqual(result["state"], "failed")
        self.assertNotIn("internal path", result["error"])
        receipt = result["context"]["codeRestore"]
        self.assertTrue((self.head.parent / "refs/tags" / receipt["tag"]).is_file())
        self.assertEqual((self.profile / "Backups" / receipt["backup"]).read_bytes(), ORIGINAL)
        self.assertEqual(self.source.read_bytes(), CORRECT)

    def test_support_is_fixed_and_missing_worker_fails_closed(self):
        helper = self.folder / "helper.py"
        helper.write_bytes(b"example = 123")
        job = self.submit(support=["helper.py"], save=True)
        result = self.process(job, [CORRECT.decode()], [FAIL, ValueError("worker unavailable")])
        self.assertEqual(result["state"], "failed")
        self.assertIn("example = 123", str(self.studio.requests))
        self.assertEqual([trial.args[2]["helper.py"] for trial in self.trials], ["example = 123"] * 2)
        self.assertEqual(self.source.read_bytes(), ORIGINAL)
        self.assertIsNone(result["plan"])

    def test_a_drop_in_test_count_never_autosaves(self):
        job = self.submit(save=True)
        result = self.process(job, [CORRECT.decode()] * 3, [dict(FAIL, count=2)] + [PASS] * 3)
        self.assertEqual(result["state"], "failed")
        self.assertIn("Fewer tests", result["error"])
        self.assertEqual(self.source.read_bytes(), ORIGINAL)

    def test_equal_count_with_changed_test_identity_never_autosaves(self):
        job = self.submit(save=True)
        baseline = dict(FAIL, case_digest="a" * 64)
        candidate = dict(PASS, case_digest="b" * 64)
        result = self.process(job, [CORRECT.decode()] * 3, [baseline, candidate, candidate, candidate])
        self.assertEqual(result["state"], "failed")
        self.assertIn("differ from the baseline", result["error"])
        self.assertEqual(self.source.read_bytes(), ORIGINAL)

    def test_green_baseline_with_matching_identities_requires_review(self):
        job = self.submit(save=True)
        result = self.process(job, [CORRECT.decode()], [PASS, PASS])
        self.assertEqual(result["state"], "review", result["error"])
        self.assertIn("original already passed", result["answer"])
        self.assertEqual(self.source.read_bytes(), ORIGINAL)

    def test_additional_subtests_require_review_without_consuming_retries(self):
        job = self.submit(save=True)
        evidence = (("case", "a" * 64),)
        baseline = dict(FAIL, case_evidence=evidence)
        repaired = dict(PASS, case_digest="b" * 64, additional_subtests=True)
        result = self.process(job, [CORRECT.decode()], [baseline, repaired])
        self.assertEqual(result["state"], "review", result["error"])
        self.assertIn("additional subtests", result["answer"])
        self.assertEqual(self.source.read_bytes(), ORIGINAL)

    def test_initializer_must_be_selected_for_auto_save_and_is_only_read_when_selected(self):
        package = self.folder / "helpers"
        package.mkdir()
        module = package / self.source.name
        module.write_bytes(ORIGINAL)
        initializer = package / "__init__.py"
        initializer.write_bytes(b"FLAG = True\n")
        target = "helpers/maths.py"
        rel_init = "helpers/__init__.py"
        preview = repository_coding.fs.preview
        with mock.patch("workspace_files.preview", wraps=preview) as read:
            with self.assertRaisesRegex(ValueError, "Select the package initializer helpers/__init__.py"):
                self.submit(path=target, save=True)
            job = self.submit(path=target)
            result = self.process(job, [CORRECT.decode()], [FAIL, PASS])
            self.assertEqual(result["state"], "review", result["error"])
            self.assertIn("unselected package initializers: " + rel_init, result["answer"])
            self.assertNotIn(rel_init, [call.args[1] for call in read.call_args_list])
        self.call("action", action="decline", id=job["id"])
        selected = self.submit(topic=job["topic"], draft="", requestId="c" * 32,
                               path=target, save=True, support=[rel_init])
        result = self.process(selected, [CORRECT.decode()], [FAIL, PASS])
        self.assertEqual(result["state"], "done", result["error"])
        self.assertEqual(module.read_bytes(), CORRECT)
        self.assertTrue(all(trial.kwargs["required_initializers"] == (rel_init,) for trial in self.trials))
        self.assertEqual(self.trials[-1].args[2][rel_init], "FLAG = True\n")
        self.assertEqual(self.trials[-1].kwargs["expected_case_digest"], FAIL["case_digest"])

    def test_initializer_added_after_snapshot_invalidates_save_or_approval(self):
        package = self.folder / "helpers"
        package.mkdir()
        module = package / self.source.name
        module.write_bytes(ORIGINAL)
        initializer = package / "__init__.py"
        target = "helpers/maths.py"
        job = self.submit(path=target)
        self.process(job, [CORRECT.decode()], [FAIL, PASS])
        initializer.write_bytes(b"# added after review\n")
        with self.assertRaisesRegex(ValueError, "changed"):
            self.call("action", action="approve", id=job["id"])
        initializer.unlink()

        def trial(path, source, *args, **kwargs):
            if source == CORRECT.decode():
                initializer.write_bytes(b"# added during trial\n")
                return PASS
            return FAIL

        job = self.submit(topic=job["topic"], draft="", requestId="c" * 32, path=target, save=True)
        self.studio.steps = [CORRECT.decode()]
        with mock.patch("repository_worker.check_candidate", side_effect=trial):
            self.assertTrue(self.core.process_one())
        result = self.core.job(job["id"])
        self.assertEqual(result["state"], "failed")
        self.assertIn("changed", result["error"])
        self.assertEqual(module.read_bytes(), ORIGINAL)
        self.assertFalse((self.profile / "Backups").exists())

    def test_auto_save_without_baseline_evidence_falls_back_to_review(self):
        job = self.submit(save=True)
        result = self.process(job, [CORRECT.decode()], [dict(FAIL, case_digest=None), PASS])
        self.assertEqual(result["state"], "review", result["error"])
        self.assertIn("Matching baseline test identities were unavailable", result["answer"])
        self.assertEqual(self.source.read_bytes(), ORIGINAL)
        self.call("action", action="decline", id=job["id"])
        job = self.submit(topic=job["topic"], draft="", requestId="c" * 32, path="new.py", save=True)
        result = self.process(job, ["answer = 42"], [PASS])
        self.assertEqual(result["state"], "review", result["error"])
        self.assertIn("Matching baseline test identities were unavailable", result["answer"])
        self.assertFalse((self.folder / "new.py").exists())

    def test_ambiguous_save_is_never_replayed_on_delivery_or_retry(self):
        job = self.submit(save=True)

        def mismatch(*args):
            applying = self.core.job(job["id"])
            self.assertEqual(applying["state"], "applying")
            self.assertIsNone(applying["plan"])
            self.assertEqual(applying["context"]["codeRestore"]["status"], "pending_verification")
            self.assertTrue(applying["context"]["codeRestore"]["backup"])
            return b"different"

        with mock.patch("workspace_files.read", side_effect=mismatch):
            result = self.process(job, [CORRECT.decode()], [FAIL, PASS])
        self.assert_recovery(job, result, self.source, created=False)
        self.assertEqual(self.submit(save=True), job)
        with self.assertRaises(ValueError):
            self.call("action", action="retry", id=job["id"])
        self.assertFalse(self.core.process_one())
        self.assertEqual(self.source.read_bytes(), CORRECT)

    def test_manual_new_file_readback_failure_keeps_receipt(self):
        target = self.folder / "new.py"
        job = self.submit(path=target.name, test="")
        self.process(job, ["answer = 42"], [dict(PASS, count=0)])
        with mock.patch("workspace_files.read", side_effect=OSError("internal path")):
            with self.assertRaisesRegex(ValueError, "Save could not be verified"):
                self.call("action", action="approve", id=job["id"])
        result = self.core.job(job["id"])
        self.assert_recovery(job, result, target, created=True)
        self.assertNotIn("internal path", result["error"])
        for action in ("approve", "retry"):
            with self.assertRaises(ValueError):
                self.call("action", action=action, id=job["id"])
        self.assertEqual(self.submit(path=target.name, test=""), job)
        self.assertFalse(self.core.process_one())
        self.assertEqual(target.read_bytes(), b"answer = 42\n")

    def assert_recovery(self, job, result, target, *, created):
        self.assertEqual(result["state"], "failed")
        self.assertIsNone(result["plan"])
        self.assertIn("Save could not be verified", result["error"])
        tags = list(self.head.parent.glob("refs/tags/relay-checkpoint-*"))
        tag, = tags
        self.assertEqual(tag.read_bytes(), self.ref.read_text().strip().encode() + b"\n")
        backups = list((self.profile / "Backups").glob("*"))
        if created:
            self.assertEqual(backups, [])
        else:
            self.assertEqual([backup.read_bytes() for backup in backups], [ORIGINAL])
        receipt = dict(status="pending_verification", path=target.name, commit="a" * 40,
                       tag=tag.name, backup="" if created else backups[0].name, created=created)
        self.assertEqual(result["context"].get("codeRestore"), receipt)
        own, = self.call("thread", topic=job["topic"])["messages"]
        self.assertEqual(own.get("codeRestore"), receipt)
        self.assertIn(tag.name, own["error"])
        other, = self.core.thread_data(job["topic"], self.login())
        self.assertNotIn("codeRestore", other)
        self.assertNotIn(tag.name, other["error"])
