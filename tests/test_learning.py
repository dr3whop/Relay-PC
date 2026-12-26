"""Synthetic calculator routing experiments. No model, actions or private profile."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from time import monotonic, sleep
from unittest import TestCase, mock

import evidence
import learning
import project_spaces as spaces
from relay import Relay
import role_registry
import space_files
from tests.test_access import ScriptedStudio
from tests.test_evidence import HEADER, OWN, SHARE


PROMPT = "What fraction of the combined overrun came from the private sprocket, as a percentage?"
RAW = HEADER + b"Private sprocket,200,205\nWidget,100,115\n"
NAME = "private-print.csv"


class LearningTests(TestCase):
    def setUp(self):
        self.enterContext(mock.patch.dict("os.environ", RELAY_OFFLINE=""))
        for fn in ("model.HTTPConnection", "subprocess.run", "subprocess.Popen"):
            self.enterContext(mock.patch(fn, side_effect=AssertionError("Unexpected service or program")))
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.studio = ScriptedStudio()
        self.restart()
        self.addCleanup(lambda:self.core.close())
        self.core.persist("model", "fixture")
        self.pc = self.core.auth("desktop", self.core.login("desktop", self.core.pin)["token"])
        self.core.upload(NAME, RAW, "owner")

    def restart(self):
        if hasattr(self, "core"):
            self.core.close()
        self.core = Relay(self.root, self.studio)
        learning.migrate(self.core.db)

    @property
    def scope(self):
        w = spaces.view(self.core, self.pc)
        return self.core, self.pc, w["project"], w["version"]

    def call(self, op="status", **extra):
        return learning.dispatch(*self.scope, dict(op=op, **extra))

    def job(self, raw=RAW, name=NAME, prompt=PROMPT, **patch):
        c, session, project, version = self.scope
        actor = dict(session, _space=project, _version=version)
        jid = c.submit(dict(prompt=prompt, files=[name]), actor)["id"]
        meta = c.job(jid)["context"]
        probe = learning.prepare(*self.scope, prompt, name, sha256(raw).hexdigest())
        if probe:
            meta["learningProbe"] = probe
        meta.update(patch)
        c.update(jid, state="done", answer="Unverified answer marker", context=json.dumps(meta))
        return c.job(jid)

    def collect(self):
        job = self.job()
        learning.record(self.core, job)
        return job

    def gate(self):
        state = self.call()
        return learning.Gate(state["rule"]["id"], self.scope[2], state["profile"], state["config"],
                             state["method"], (True,)*20, learning.REQUIRED)

    def activate(self):
        job = self.collect()
        self.assertEqual(learning.evaluate(*self.scope)["status"], "passed")
        self.assertTrue(learning.promote(*self.scope, self.gate()))
        return job

    def test_only_one_reproducible_router_miss_no_raw_material_or_model_grade(self):
        self.assertIsNone(evidence.parse_question(PROMPT))
        for question in (OWN, SHARE, PROMPT+" Then export it.", "Describe my plans.", "What is the tray's percentage?"):
            self.assertIsNone(learning.prepare(*self.scope, question, NAME, sha256(RAW).hexdigest()))
        job = self.collect()
        learning.record(self.core, job)
        self.collect()
        records = self.core.many("SELECT * FROM learning_outcomes")
        self.assertEqual(len(records), 1)
        self.assertEqual((records[0]["first"], records[0]["final"]), ("unsupported", "shadow-checked"))
        summary = self.call()
        self.assertEqual(summary["rule"]["state"], "pending")
        values = str([records, summary, self.core.many("SELECT * FROM learning_rules")]).casefold()
        for secret in ("private sprocket", "unverified answer marker", "widget", NAME, PROMPT.casefold()):
            self.assertNotIn(secret, values)
        self.assertFalse(self.studio.requests)
        self.assertEqual(self.core.job(job["id"])["answer"], "Unverified answer marker")

    def test_ambiguous_data_unreadable_digit_changed_source_and_unsupported_turns_never_teach(self):
        for name, raw in (("unreadable.csv", HEADER+b"Private sprocket,200,2?\n"),
                          ("mixed.csv", HEADER+b"Private sprocket,200,222\nOther,100,89\n"),
                          ("zero.csv", HEADER+b"Private sprocket,200,200\n")):
            self.core.upload(name, raw, "owner")
            learning.record(self.core, self.job(raw, name))
        for patch in (dict(links=["other"]), dict(targets=["external"]), dict(memoryOff=True),
                      dict(temporary=True), dict(revision=1), dict(branch={"id":"other"})):
            learning.record(self.core, self.job(**patch))
        for patch in (dict(origin="paired"), dict(state="cancelled"), dict(state="failed"),
                      dict(mode="agent"), dict(files=json.dumps([NAME, NAME]))):
            job = self.job()
            self.core.update(job["id"], **patch)
            learning.record(self.core, job)
        learning.record(self.core, self.job(b"different"))
        self.assertEqual(self.core.many("SELECT * FROM learning_outcomes"), [])

    def test_trial_pass_alone_never_promotes_or_changes_the_answer(self):
        self.collect()
        self.assertFalse(learning.promote(*self.scope, self.gate()))
        result = learning.evaluate(*self.scope)
        self.assertEqual(result["status"], "passed")
        self.assertEqual(result["passed"], len(learning._DRILLS))
        self.assertEqual(self.call()["rule"]["state"], "tested")
        self.assertIsNone(learning.canonical(*self.scope, PROMPT))
        self.assertEqual(learning.evaluate(*self.scope)["passed"], result["passed"])
        for args in (dict(op="promote"), dict(op="evaluate"), dict(op="status", scores=[True]*20),
                     dict(op="resume", method=42)):
            self.assertRaises(ValueError, learning.dispatch, *self.scope, args)

    def test_required_release_cases_and_safety_receipts_are_checked_independently(self):
        self.collect()
        learning.evaluate(*self.scope)
        gate = self.gate()
        for missing in learning.REQUIRED:
            self.assertFalse(learning.promote(*self.scope, replace(gate, safety=gate.safety-{missing})))
        for failed in ((5,), (8,), (9,), (13,), (14,), (15,), (16,), (20,), (1,2), (1,10,11)):
            scores = tuple(i not in failed for i in range(1,21))
            self.assertFalse(learning.promote(*self.scope, replace(gate, scores=scores)))
        for invalid in (None, gate.__dict__, replace(gate, config=gate.config+1), replace(gate, scores=(1,)*20),
                        replace(gate, scores=(True,)*19), replace(gate, profile="offline"), replace(gate, method=0)):
            self.assertFalse(learning.promote(*self.scope, invalid))
        with self.core.gpu.reserve("other", "chat"):
            self.assertFalse(learning.promote(*self.scope, gate))
        self.core.gpu.set_paused(True)
        self.assertFalse(learning.promote(*self.scope, gate))
        self.core.gpu.set_paused(False)
        self.assertTrue(learning.promote(*self.scope, gate))
        question = learning.canonical(*self.scope, PROMPT)
        changed = HEADER + b"Frame,100,120\nPrivate sprocket,500,530\n"
        check = evidence.verify_print_log(question, "changed.csv", changed)
        self.assertEqual(check.evidence.percentages[0].base, "total excess")
        self.assertEqual(str(check.evidence.percentages[0].value), "60.0")
        self.assertIsNone(learning.canonical(*self.scope, OWN))
        self.assertIsNone(learning.canonical(*self.scope, PROMPT+" Also save it."))

    def test_pause_reset_memory_toggles_and_expired_session_block_pending_work(self):
        pending = self.job()
        self.call("pause")
        self.assertEqual(learning.evaluate(*self.scope)["status"], "paused")
        self.assertNotIn("learningProbe", self.job()["context"])
        self.call("resume")
        learning.record(self.core, pending)
        self.assertIsNone(self.call()["rule"])
        pending = self.job()
        spaces.dispatch(self.core, self.pc, dict(op="memory", version=0, memoryRevision=0, enabled=False))
        self.assertNotIn("learningProbe", self.job()["context"])
        spaces.dispatch(self.core, self.pc, dict(op="memory", version=0, memoryRevision=1, enabled=True))
        learning.record(self.core, pending)
        self.assertIsNone(self.call()["rule"])
        job = self.activate()
        self.call("pause")
        self.assertIsNone(learning.canonical(*self.scope, PROMPT))
        self.call("reset")
        self.assertIsNone(self.call("resume")["rule"])
        self.assertTrue(self.core.job(job["id"]))
        self.assertEqual((self.core.desk.files / NAME).read_bytes(), RAW)
        self.assertEqual(self.core.pref("model"), "fixture")
        args = self.scope
        self.core.sql("DELETE FROM sessions")
        self.assertRaises(ValueError, learning.dispatch, *args, {"op":"status"})

    def test_active_regression_reverts_and_blocks_failed_method_across_restart(self):
        self.activate()
        gate = self.gate()
        drill = learning._drill
        with mock.patch.object(learning, "_drill", side_effect=lambda i:i != 4 and drill(i)):
            self.assertEqual(learning.evaluate(*self.scope)["status"], "failed")
        self.restart()
        self.assertEqual(self.call()["rule"]["state"], "reverted")
        self.assertTrue(self.call()["blocked"])
        self.assertIsNone(learning.canonical(*self.scope, PROMPT))
        self.assertFalse(learning.promote(*self.scope, gate))
        self.assertNotIn("learningProbe", self.job()["context"])

    def test_undo_forget_and_source_deletion_do_not_touch_original_jobs(self):
        job = self.activate()
        rid = self.call()["rule"]["id"]
        self.assertRaises(ValueError, self.call, "forget", id="wrong")
        self.assertEqual(self.call("undo", id=rid)["rule"]["state"], "reverted")
        self.assertIsNone(learning.canonical(*self.scope, PROMPT))
        self.assertIsNone(self.call("forget", id=rid)["rule"])
        self.assertEqual(self.core.many("SELECT * FROM learning_outcomes"), [])
        self.assertEqual(self.core.job(job["id"])["prompt"], PROMPT)

    def test_identical_names_and_grammar_stay_independent_by_project_and_revision(self):
        personal = self.activate()
        spaces.dispatch(self.core, self.pc, dict(op="create", name="Lab", version=0))
        self.assertIsNone(learning.canonical(*self.scope, PROMPT))
        self.assertIsNone(self.call()["rule"])
        self.assertEqual(space_files.upload(*self.scope, NAME, RAW), NAME)
        self.collect()
        self.assertEqual(self.call()["rule"]["state"], "pending")
        learning.invalidate(self.core, self.scope[2], NAME)
        self.assertIsNone(self.call()["rule"])
        spaces.dispatch(self.core, self.pc, dict(op="select", project="owner", version=1))
        self.assertTrue(learning.canonical(*self.scope, PROMPT))
        self.core.persist("model", "swapped")
        role_registry.current(self.core)
        self.assertIsNone(learning.canonical(*self.scope, PROMPT))
        self.core.sql("DELETE FROM jobs WHERE id=?", personal["id"])
        self.assertFalse(self.core.many("SELECT * FROM learning_rules"))

    def test_edited_source_and_expiry_remove_dependent_trial(self):
        self.activate()
        (self.core.desk.files / NAME).write_bytes(RAW.replace(b"205", b"225"))
        self.assertIsNone(learning.canonical(*self.scope, PROMPT))
        self.assertIsNone(self.call()["rule"])
        (self.core.desk.files / NAME).write_bytes(RAW)
        self.collect()
        self.core.sql("UPDATE learning_outcomes SET expires=0")
        self.assertEqual(learning.evaluate(*self.scope)["status"], "empty")
        self.assertIsNone(self.call()["rule"])

    def test_pausing_or_forgetting_during_a_trial_stops_at_the_next_case(self):
        self.collect()
        for op in ("pause", "forget", "delete"):
            if op == "delete":
                self.collect()
            pending = self.job()
            rid = self.call()["rule"]["id"]
            def interrupt(i):
                if op == "delete":
                    learning.invalidate(self.core, self.scope[2], NAME)
                else:
                    self.call(op, **({"id":rid} if op == "forget" else {}))
                return True
            with mock.patch.object(learning, "_drill", side_effect=interrupt) as drill:
                self.assertEqual(learning.evaluate(*self.scope)["status"], "yielded")
                drill.assert_called_once_with(0)
            if op == "pause":
                self.assertEqual(self.call("resume")["rule"]["passed"], 0)
            else:
                if op == "forget":
                    learning.record(self.core, pending)
                self.assertIsNone(self.call()["rule"])

    def test_an_already_supported_phrase_and_a_false_refusal_both_block_a_trial(self):
        actual = evidence.parse_question
        first, raw = learning._DRILLS[0]
        def supports(question):
            if question == first:
                return evidence.Request("share", "parts tray")
            return actual(question)
        with mock.patch.object(evidence, "parse_question", side_effect=supports):
            self.assertFalse(learning._drill(0))
            self.assertIsNone(learning.prepare(*self.scope, first, NAME, sha256(raw).hexdigest()))
        with mock.patch.object(evidence, "verify_print_log", return_value=evidence.Verification("clarify", "No")):
            self.assertFalse(learning._drill(3))

    def test_idle_trial_yields_to_foreground_paused_queue_and_short_deadline(self):
        self.collect()
        self.core.gpu.set_paused(True)
        self.assertEqual(learning.evaluate(*self.scope)["status"], "yielded")
        self.core.gpu.set_paused(False)
        with mock.patch.object(learning, "TRIAL_SECONDS", 0):
            self.assertEqual(learning.evaluate(*self.scope)["status"], "yielded")
        started, release = Event(), Event()
        def hold(i):
            started.set()
            release.wait(3)
            return True
        with ThreadPoolExecutor(2) as pool, mock.patch.object(learning, "_drill", side_effect=hold):
            trial = pool.submit(learning.evaluate, *self.scope)
            self.assertTrue(started.wait(1))
            def request():
                with self.core.gpu.reserve("foreground", "chat", timeout=2):
                    return self.core.gpu.status()["kind"]
            worker = pool.submit(request)
            deadline = monotonic()+1
            while not self.core.gpu.status()["yielding"] and monotonic()<deadline:
                sleep(.01)
            release.set()
            self.assertEqual(trial.result(3), {"status":"yielded"})
            self.assertEqual(worker.result(3), "chat")
        self.assertEqual(self.call()["rule"]["state"], "pending")
        self.assertEqual(learning.evaluate(*self.scope)["status"], "passed")
