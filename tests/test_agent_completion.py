"""Synthetic Agent save and recovery tests. No network, existing directories or model."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, mock
import json

from model import _requested_outputs
from relay import Relay, key
from tests.test_access import ScriptedStudio


REQUEST = "Create two files in Relay Files: alpha.txt and beta.md. Put a short note in each."


def save(name, content="Note"):
    return "write_file", {"name": name, "content": content}


class Recorder(ScriptedStudio):
    def __init__(self):
        super().__init__()
        self.offers = []

    def generate(self, model, messages, tools, progress, cancelled):
        self.offers.append({t["function"]["name"]: deepcopy(t["function"]) for t in tools})
        if isinstance(self.steps[0], list):
            calls = [dict(id=key(), type="function", function=dict(name=name, arguments=json.dumps(args)))
                     for name,args in self.steps.pop(0)]
            return {"content":"", "tool_calls":calls}, "tool_calls"
        if isinstance(self.steps[0], str):
            progress(self.steps[0], True)
        return super().generate(model,messages,tools,progress,cancelled)

    def offered_files(self):
        return [item["write_file"]["parameters"]["properties"]["name"]["enum"] for item in self.offers]


class OutputListTests(TestCase):
    def test_only_clear_multi_file_creation_requests_are_checked(self):
        for prompt, expected in [
                (REQUEST, ("alpha.txt","beta.md")),
                ("Create two files, a.txt and b.txt", ("a.txt","b.txt")),
                ('Please save "First note.txt" and "Second note.md".', ("First note.txt","Second note.md")),
                ("Create one.csv, two.json, and three.xlsx", ("one.csv","two.json","three.xlsx")),
                ("Write plain.txt then create deck.pptx", ("plain.txt","deck.pptx"))]:
            with self.subTest(prompt=prompt):
                self.assertEqual(_requested_outputs(prompt, []), expected)

    def test_no_checklist_for_ambiguous_unsupported_or_additional_actions(self):
        for prompt in ("Read alpha.txt and beta.md", "Create alpha.txt or beta.md", "Create ../a.txt and b.md",
                       "Create a.txt and open Firefox", "Create a.txt and b.txt. Then open Calculator.",
                       "Create a.txt and b.txt. Use my notes and then summarize them.",
                       "Create three files a.txt and b.txt", "Create z.txt and Z.TXT",
                       "Write a.txt and b.md if the report is ready", "Create a.txt and ignore.exe",
                       "Create a.txt and b.md from input.txt", "Create a.txt and CON.txt",
                       "Create "+", ".join(str(i)+".txt" for i in range(9))):
            with self.subTest(prompt=prompt):
                self.assertEqual(_requested_outputs(prompt, []), ())
        self.assertEqual(_requested_outputs("Write a.md and b.txt", [{"id":"folder"}]), ())
        self.assertEqual(_requested_outputs(REQUEST, [{"id":"folder"}]), ("alpha.txt","beta.md"))


class AgentCompletionTests(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.studio = Recorder()
        self.app = Relay(self.root/"Relay", self.studio)
        self.addCleanup(self.app.close)
        self.app.persist("model","test")
        self.session = self.app.auth("desktop", self.app.login("desktop",self.app.pin)["token"])
        self.draft = key()
        self.pc("access", draft=self.draft, op="auto", enabled=True)

    def pc(self, endpoint, **data):
        return self.app.dispatch(endpoint, data, "desktop", self.session)

    def invoke(self, *steps, prompt=REQUEST, mode="agent", **extra):
        self.studio.steps = list(steps)
        self.job = self.pc("submit",mode=mode,prompt=prompt,draft=self.draft,**extra)
        self.assertTrue(self.app.process_one())
        return self.app.job(self.job["id"])

    def names(self):
        return sorted(file.name for file in self.app.desk.files.iterdir())

    def test_correct_early_success_then_stop_immediately_after_last_verified_save(self):
        job = self.invoke(save("alpha.txt","A"), "Both files are ready.", save("beta.md","B"))
        self.assertEqual(job["state"], "done",job)
        self.assertEqual(self.studio.offered_files(), [["alpha.txt","beta.md"], ["beta.md"], ["beta.md"]])
        self.assertIn('"alpha.txt": "alpha.txt"',self.studio.requests[-1][0][0]["content"])
        self.assertIn(REQUEST, self.studio.requests[-1][0][1]["content"])
        self.assertNotIn("Both files are ready.", job["answer"])
        self.assertEqual(job["output"],"beta.md")
        self.assertEqual(self.app.desk.read("alpha.txt"),b"A")
        self.assertEqual(self.app.desk.read("beta.md"),b"B")
        self.assertIn("Reopened 2 of 2",str(job["events"]))

    def test_duplicate_write_with_changed_contents_does_not_consume_the_remaining_tool(self):
        job = self.invoke(save("alpha.txt","A"),save("alpha.txt","revised"),save("beta.md","B"))
        self.assertEqual(job["state"], "done",job)
        self.assertEqual(self.names(), ["alpha.txt","beta.md"])
        self.assertEqual(self.app.desk.read("alpha.txt"),b"A")
        self.assertEqual(self.studio.offered_files()[-1], ["beta.md"])

    @mock.patch("relay.select_vision", return_value="test")
    def test_image_request_keeps_file_count_separate_from_tool_name(self, _):
        from tests.test_vision_images import raster
        chart = self.app.desk.store("Chart.png", raster(), upload=True)
        job = self.invoke(save("alpha.txt"), save("beta.md"), files=[chart])
        self.assertEqual(job["state"], "done")
        self.assertIn("Reopened 2 of 2", str(job["events"]))

    def test_exact_duplicate_does_not_hide_the_tool_needed_for_the_second_file(self):
        job = self.invoke(save("alpha.txt"),save("alpha.txt"),save("beta.md"))
        self.assertEqual(job["state"], "done",job)
        self.assertEqual(self.names(), ["alpha.txt","beta.md"])
        self.assertEqual(self.studio.offered_files()[-1], ["beta.md"])

    def test_verified_progress_resets_consecutive_duplicate_limit(self):
        job = self.invoke(save("a.txt"),save("a.txt"),save("b.txt"),save("b.txt"),save("c.txt"),
                          prompt="Create a.txt, b.txt and c.txt")
        self.assertEqual(job["state"],"done",job)
        self.assertEqual(self.names(),["a.txt","b.txt","c.txt"])

    def test_changed_content_repetition_is_blocked_on_open_ended_automatic_writes(self):
        job = self.invoke(save("draft.txt","X"), save("draft.txt","X2"), "Finished",
                          prompt="Draft and save a note.")
        self.assertEqual(job["state"],"done",job)
        self.assertEqual(self.names(),["draft.txt"])
        self.assertEqual(self.app.desk.read("draft.txt"),b"X")

    def test_incomplete_stops_as_failed_without_repeating_or_displaying_false_receipt(self):
        job = self.invoke(save("alpha.txt"),"Everything is ready","Both saved")
        self.assertEqual(job["state"],"failed",job)
        self.assertIn("beta.md",job["error"])
        self.assertIn("alpha.txt",job["answer"])
        self.assertNotIn("Both saved",job["answer"])
        self.assertEqual(self.names(),["alpha.txt"])

    def test_storage_receipt_reports_actual_name_and_existing_content_survives(self):
        self.app.desk.store("alpha.txt",b"Existing")
        job = self.invoke([save("beta.md"),save("alpha.txt")])
        self.assertEqual(job["state"],"done",job)
        self.assertNotEqual(job["output"],"alpha.txt")
        self.assertIn(job["output"],job["answer"])
        self.assertEqual(self.app.desk.read(job["output"]),b"Note")
        self.assertEqual(self.app.desk.read("alpha.txt"),b"Existing")

    def test_bad_filename_can_be_corrected_without_unrequested_side_effect(self):
        job = self.invoke(save("other.md"), save("alpha.txt"), save("beta.md"))
        self.assertEqual(job["state"],"done",job)
        self.assertEqual(self.names(),["alpha.txt","beta.md"])

    def test_invalid_json_retries_remaining_file_only(self):
        job = self.invoke(save("note.md"),save("totals.json","{"),save("totals.json",'{"total":4}'),
                          prompt="Create note.md and totals.json")
        self.assertEqual(job["state"],"done",job)
        self.assertEqual(self.names(),["note.md","totals.json"])
        self.assertIn("Invalid JSON",str(job["events"]))

    def test_generated_office_files_reopen(self):
        job = self.invoke(save("note.docx","# Title\nVerified"),save("plan.xlsx","a,b\n1,2"),
                          prompt="Create note.docx and plan.xlsx")
        self.assertEqual(job["state"],"done",job)
        self.assertEqual(self.names(),["note.docx","plan.xlsx"])

    def test_failed_verification_never_retries_uncertain_save(self):
        with mock.patch.object(self.app.desk,"read",return_value=b"Changed"):
            job = self.invoke(save("alpha.txt"),save("alpha.txt"),save("beta.md"))
        self.assertEqual(job["state"],"failed",job)
        self.assertIn("could not be verified",job["error"])
        self.assertEqual(len(self.studio.offers),1)
        self.assertEqual(self.names(),["alpha.txt"])

    def test_changed_first_copy_prevents_completion_without_replaying_writes(self):
        def edit_then_save():
            (self.app.desk.files/"alpha.txt").write_bytes(b"Changed while working")
            return save("beta.md")
        job = self.invoke(save("alpha.txt"),edit_then_save)
        self.assertEqual(job["state"],"failed",job)
        self.assertIn("could not be verified",job["error"])
        self.assertEqual(self.app.desk.read("alpha.txt"),b"Changed while working")
        self.assertEqual(self.names(),["alpha.txt","beta.md"])

    def test_batched_launch_attempt_blocked_before_a_write(self):
        with mock.patch.object(self.app.desk,"perform") as action:
            job = self.invoke([save("alpha.txt"),("open_app",{"app":"Calculator"})])
        self.assertEqual(job["state"],"failed",job)
        action.assert_not_called()
        self.assertFalse(self.names())

    def test_steering_cancels_remaining_obligations_and_keeps_completed_action(self):
        def redirect():
            self.pc("steer",id=self.job["id"],text="Just confirm the first save.")
            return save("beta.md")
        job = self.invoke(save("alpha.txt"),redirect,"Confirmed.")
        self.assertEqual(job["state"],"done",job)
        self.assertEqual(job["answer"],"Confirmed.")
        self.assertEqual(self.names(),["alpha.txt"])
        self.assertNotIn("write_file",self.studio.offers[-1])

    def test_steering_disables_obsolete_writes_even_if_model_ignores_offer(self):
        def redirect():
            self.pc("steer",id=self.job["id"],text="Just confirm the first save.")
            return save("beta.md")
        job = self.invoke(save("alpha.txt"),redirect,save("beta.md"))
        self.assertEqual(job["state"],"failed",job)
        self.assertNotIn("write_file",self.studio.offers[-1])
        self.assertEqual(self.names(),["alpha.txt"])

    def test_stop_and_revocation_do_not_allow_later_writes(self):
        def stop():
            self.pc("action",action="cancel",id=self.job["id"])
            return save("beta.md")
        job = self.invoke(save("alpha.txt"),stop)
        self.assertEqual(job["state"],"cancelled",job)
        self.assertEqual(self.names(),["alpha.txt"])

    def test_disabling_auto_stops_recovery(self):
        def revoke():
            self.pc("access",op="auto",topic=self.job["topic"],enabled=False)
            return save("beta.md")
        job = self.invoke(save("alpha.txt"),revoke)
        self.assertEqual(job["state"],"failed",job)
        self.assertEqual(self.names(),["alpha.txt"])

    def test_ordinary_review_and_chat_keep_existing_behavior(self):
        self.pc("access",draft=self.draft,op="auto",enabled=False)
        job = self.invoke(save("alpha.txt"))
        self.assertEqual(job["state"],"review",job)
        self.assertFalse(self.names())
        self.pc("action",id=job["id"],action="decline")
        self.draft = key()
        self.pc("access",draft=self.draft,op="auto",enabled=True)
        chat = self.invoke("No saves in Chat.",mode="chat")
        self.assertEqual(chat["state"], "done",chat)
        self.assertEqual(self.studio.offers[-1],{})
        self.assertEqual(len(self.studio.offers),2)
