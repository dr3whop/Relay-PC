"""Real project/session and worker state. No approval touches the installed source."""
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest import TestCase, mock

from relay import Relay
from tests.test_access import ScriptedStudio
import learning
import source_improvements as changes
import source_update as update


class SourceReview(TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(TemporaryDirectory()))
        self.root = self.base/"source"
        self.files = {"orchestrator.py":b"limit = 60\n","code_worker.py":b"steps = 60\n",
                      "desktop_navigation.py":b"pass\n",
                      "source_update.py":b"# original updater\n","assets/icon.png":b"data"}
        update.tree(self.root,self.files)
        self.core = Relay(self.base/"RelayPC",ScriptedStudio())
        self.addCleanup(self.core.close)
        self.core.persist("model","local")
        self.actor = self.login()
        self.shutdown = mock.Mock()
        self.enterContext(mock.patch.object(update,"tracked",
            side_effect=lambda root:{n:(root/n).read_bytes() for n in self.files}))
        self.control = self.core.improvements = changes.Controller(self.core,self.root,self.shutdown)
        self.model = self.enterContext(mock.patch("source_proposal.propose",return_value=(
            "Make chat routing more consistent.",{"orchestrator.py":"limit = 65\n","code_worker.py":"steps = 65\n"})))
        self.explain = self.enterContext(mock.patch("source_proposal.explain",return_value=dict(
            action="Allow slightly longer voice input.",
            change="Both the browser and the server would accept 65 seconds instead of 60.",
            purpose="This would help finish a thought without splitting the recording.")))
        self.runner = self.enterContext(mock.patch("approved_code.verify_patch",return_value=("All checks passed.","")))

    def login(self):
        return dict(self.core.auth("desktop",self.core.login("desktop",self.core.pin)["token"]),
                    _space="owner",_version=0)

    def call(self,op="status",**data):
        return self.core.dispatch("improvements",dict(op=op,**data),"desktop",self.actor)

    def finish(self):
        task = self.control.task
        if task:
            task.join(10)
            self.assertFalse(task.is_alive())
        return self.call()

    def propose(self):
        self.call("propose",goal="")
        item = self.finish()
        self.assertEqual(item["state"],"proposed")
        return item["id"]

    def test_memory_count_combines_source_and_local_reviews_and_drops_on_dismiss(self):
        def count():
            return self.core.home(True,self.actor)["improvementCount"]
        self.assertEqual(count(),0)
        self.core.studio.models=lambda:["local"]
        for _ in range(2):
            self.core.studio.steps=["200"]
            self.core.dispatch("submit",dict(prompt="What is 4 + 5?"),"desktop",self.actor)
            self.assertTrue(self.core.process_one())
        self.assertEqual(count(),1)
        self.assertEqual(self.call("propose",goal="")["improvementCount"],1)
        proposal=self.finish()
        self.assertEqual(proposal["improvementCount"],2)
        self.assertEqual(count(),2)
        self.assertEqual(self.core.dispatch("learning",dict(op="status"),"desktop",self.actor)["improvementCount"],2)
        self.assertEqual(self.core.home(False,{"id":"other"})["improvementCount"],0)
        self.assertEqual(self.call("dismiss",id=proposal["id"])["improvementCount"],1)
        self.assertEqual(count(),1)
        self.runner.assert_called_once()

    def test_freeform_multi_file_review_and_tested_handoff(self):
        def test(files, paths, cancelled):
            self.assertFalse(cancelled())
            self.assertEqual(files, self.files)
            self.assertEqual(paths, {"orchestrator.py":b"limit = 65\n","code_worker.py":b"steps = 65\n"})
            update.verify(self.root,self.files)
            return "Five tests passed.", ""
        self.runner.side_effect = test
        token = self.propose()
        self.assertIn("-limit = 60",self.call()["diff"])
        self.assertIn("+steps = 65",self.call()["diff"])
        self.assertNotIn("assets/icon.png",self.model.call_args.args[2])
        self.runner.assert_called_once()
        self.shutdown.assert_not_called()
        self.call("approve",id=token)
        self.assertEqual(self.finish()["state"],"restarting")
        self.shutdown.assert_called_once()
        slot, undo = self.control.handoff
        self.assertFalse(undo)
        self.assertEqual((slot/"recover.py").read_bytes(),self.files["source_update.py"])
        self.assertEqual(update.read(slot/"plan.json")["explanation"],self.call()["explanation"])
        self.assertEqual((slot/"after/code_worker.py").read_bytes(),b"steps = 65\n")
        self.assertTrue(update.read(slot/"plan.json")["checkpoint"])
        self.runner.assert_called_once()
        update.verify(self.root,self.files)

    def test_explanation_uses_real_paths_and_counts_and_follows_the_diff_in_chat(self):
        token = self.propose()
        item = self.call()
        details = item["explanation"]
        self.assertEqual(details["files"],[dict(path="code_worker.py",added=1,removed=1),
                                          dict(path="orchestrator.py",added=1,removed=1)])
        self.assertEqual(self.explain.call_args.args[4],item["diff"])
        reply = learning.improvement_reply(self.core,self.actor,"owner",0)
        for field in ("action","change","purpose"):
            self.assertIn(details[field],reply)
        for path in ("code_worker.py","orchestrator.py"):
            self.assertIn(path,reply)
        self.assertNotIn("steps = 65",reply)
        self.assertIn("Nothing has been installed",reply)
        self.control.proposal["explanation"]["purpose"]="A different purpose."
        self.assertRaises(ValueError,self.call,"approve",id=token)
        self.runner.assert_called_once()

    def test_missing_or_incomplete_explanation_never_offers_approval(self):
        self.explain.side_effect = [ValueError("private input"),dict(action="A",change="B"),
                                    dict(action="A",change="B",purpose="A")]
        for _ in range(3):
            self.call("propose",goal="voice input")
            item=self.finish()
            self.assertEqual(item["state"],"failed")
            self.assertFalse(item["diff"])
            self.assertIsNone(item["explanation"])
            self.assertNotIn("private input",item["message"])
            self.assertRaises(ValueError,self.call,"approve",id=item["id"])
        self.assertEqual(self.runner.call_count,3)
        self.shutdown.assert_not_called()

    def test_reject_untrusted_arguments_stale_owner_busy_and_replayed_consent(self):
        token = self.propose()
        for data in (dict(path="web/app.js"),dict(source="pass"),dict(command="unused")):
            self.assertRaises(ValueError,self.call,"approve",id=token,**data)
        body = dict(op="approve",id=token)
        for scope,actor in [("paired",self.actor),("desktop",self.login()),
                            ("desktop",dict(self.actor,_version=2)),("desktop",dict(self.actor,_space="other"))]:
            self.assertRaises(ValueError,self.core.dispatch,"improvements",body,scope,actor)
        with mock.patch.object(self.core,"offline",True):
            self.assertRaises(ValueError,self.call,"approve",id=token)
        with mock.patch.object(self.core,"running","busy"):
            self.assertRaises(ValueError,self.call,"approve",id=token)
        self.call("dismiss",id=token)
        fresh = self.propose()
        self.assertNotEqual(token,fresh)
        self.assertRaises(ValueError,self.call,"approve",id=token)
        self.assertEqual(self.runner.call_count,2)

    def test_failed_tests_and_changed_snapshot_never_install(self):
        self.runner.return_value = ("", "AssertionError: wrong value")
        self.call("propose",goal="")
        self.assertIn("three unsuccessful attempts",self.finish()["message"])
        self.assertEqual(self.runner.call_count,3)
        self.assertIn("AssertionError",self.model.call_args.kwargs["repair"])
        self.runner.return_value = ("Passed", "")
        token = self.propose()
        (self.root/"orchestrator.py").write_bytes(b"local work\n")
        self.call("approve",id=token)
        self.assertEqual(self.finish()["state"],"failed")
        self.assertEqual(self.runner.call_count,4)
        self.assertEqual((self.root/"orchestrator.py").read_bytes(),b"local work\n")
        self.shutdown.assert_not_called()

    def test_edit_during_tests_or_revocation_blocks_activation(self):
        self.call("auto_apply",enabled=True)
        def expire(*_):
            self.core.sql("DELETE FROM sessions WHERE id=?",self.actor["id"])
            return "Passed", ""
        self.runner.side_effect = expire
        self.call("propose",goal="")
        task = self.control.task
        if task:
            task.join(10)
        self.assertEqual(self.control.state,"failed")
        self.shutdown.assert_not_called()
        update.verify(self.root,self.files)

    def test_cancel_during_testing_never_hands_off(self):
        entered, resume = Event(), Event()
        def test(stage,cancelled,paths):
            entered.set()
            resume.wait(5)
            return "passed", ""
        self.runner.side_effect = test
        self.call("propose",goal="")
        self.assertTrue(entered.wait(5))
        self.call("cancel",id=self.call()["id"])
        resume.set()
        self.assertEqual(self.finish()["state"],"failed")
        self.shutdown.assert_not_called()

    def test_auto_proposes_only_after_new_work_and_cannot_install(self):
        self.assertFalse(self.call()["automatic"])
        self.call("automatic",enabled=True)
        self.model.return_value = ("Improve routing", {"orchestrator.py":"limit = 65\n"})
        for i in range(2):
            task = self.core.submit(dict(prompt="Private test phrase "+str(i)),self.actor)
            self.core.update(task["id"],state="failed",error="Sensitive text")
            job = self.core.job(task["id"])
            learning.command_failed(job)
            learning.record_friction(self.core,job)
        self.core.dispatch("learning",dict(op="pause"),"desktop",self.actor)
        self.control.idle()
        self.model.assert_not_called()
        self.core.dispatch("learning",dict(op="resume"),"desktop",self.actor)
        self.control.next_check=0
        self.control.idle()
        self.assertEqual(self.finish()["state"],"proposed")
        self.assertNotIn("Sensitive",str(self.model.call_args))
        self.assertNotIn("Private test",str(self.model.call_args))
        self.assertIn('"count": 2',self.model.call_args.args[4])
        self.assertEqual(set(self.model.call_args.args[2]),{"orchestrator.py"})
        self.shutdown.assert_not_called()
        self.call("dismiss",id=self.call()["id"])
        self.control.next_check=0
        self.control.idle()
        self.model.assert_called_once()
        self.runner.assert_called_once()

    def test_overnight_requires_passed_tests_and_explicit_approval_even_with_auto_apply(self):
        self.call("auto_apply", enabled=True)
        self.model.return_value = ("Improve routing", {"orchestrator.py": "limit = 65\n"})
        for i in range(2):
            job = self.core.job(self.core.submit(dict(prompt=f"Try request {i}"), self.actor)["id"])
            self.core.update(job["id"], state="failed")
            learning.command_failed(job)
            learning.record_friction(self.core, job)
        finished = mock.Mock()
        with self.core.lock:
            self.assertEqual(self.control.overnight(self.actor, "local", ("schedule", "day"), finished), "running")
        item = self.finish()
        self.assertEqual(item["state"], "proposed")
        self.assertEqual(item["explanation"]["risk"], "high")
        self.assertIn("+limit = 65", item["diff"])
        self.runner.assert_called_once()
        finished.assert_called_once_with("review")
        self.shutdown.assert_not_called()
        self.assertIsNone(self.control.handoff)
        self.assertEqual((self.root/"orchestrator.py").read_bytes(), self.files["orchestrator.py"])

    def test_overnight_never_queues_a_patch_that_needs_tools_or_fails_checks(self):
        self.model.return_value = ("Improve routing", {"orchestrator.py": "limit = 65\n"})
        candidates = [{"target": "orchestrator.py", "kind": "command failure"}]
        for tools, expected_checks in ((("requests",), 0), ((), 3)):
            with self.subTest(tools=tools), mock.patch.object(learning, "improvement_candidates", return_value=candidates), \
                 mock.patch.object(changes, "proposed_tools", return_value=tools):
                self.runner.reset_mock(return_value=True)
                self.runner.return_value = ("", "Checks failed.")
                finished = mock.Mock()
                with self.core.lock:
                    self.control.overnight(self.actor, "local", ("schedule", "day"), finished)
                self.assertEqual(self.finish()["state"], "failed")
                self.assertEqual(self.runner.call_count, expected_checks)
                finished.assert_called_once_with("failed")
                self.assertIsNone(self.control.proposal)
                self.shutdown.assert_not_called()

    def test_auto_apply_hands_off_a_verified_patch(self):
        self.assertFalse(self.call()["autoApply"])
        self.call("auto_apply",enabled=True)
        self.call("propose",goal="")
        self.assertEqual(self.finish()["state"],"restarting")
        self.runner.assert_called_once()
        self.shutdown.assert_called_once()
        slot, undo = self.control.handoff
        self.assertFalse(undo)
        self.assertTrue(update.read(slot/"plan.json")["checkpoint"])

    def test_untracked_path_hidden_edit_and_oversize_diff_rejected(self):
        for path, value in (("../outside.py","x"),("assets/icon.png","x"),
                            ("web/app.js","x\u202e"),("web/app.js","y"*70000)):
            self.assertRaises(ValueError,changes.review,self.files,"test",{path:value})
