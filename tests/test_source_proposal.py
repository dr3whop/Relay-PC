"""Original, model-directed source edits with a scripted, tool-free local model."""
import json
from unittest import TestCase

from model import Stopped
from source_proposal import explain, propose
from tests.test_access import ScriptedStudio


def choose(*names):
    return json.dumps({"files":[{"path":name, "find":"lost"} for name in names]})


def edit(path, old, new):
    return f"{path}\n<<<<<<< SEARCH\n{old}\n=======\n{new}\n>>>>>>> REPLACE"


PICK = choose("retry.py")
REASON = "Treat lost connections as retryable. Check both queued and completed jobs."
FIX = edit("retry.py", "retry = False", 'retry = status == "lost"')
DRAFT = REASON + "\n" + FIX
DIFF = "--- a/retry.py\n+++ b/retry.py\n@@ -1 +1 @@\n-retry = False\n+retry = lost\n"
EXPLANATION = dict(action="I propose to let Relay retry after a lost connection.",
                   change="Today it stops. With this change it would retry when the connection drops.",
                   purpose="You could finish a task without starting over.")


class SourceProposal(TestCase):
    def setUp(self):
        self.files = {"retry.py":'\ufeffstatus = "lost"\r\nretry = False\r\n',
                      "web/progress.js":"show();\nwait();", "app.css":".busy {}\n"}
        self.studio = ScriptedStudio()
        self.cancel = False

    def generate(self, *steps, goal=""):
        self.studio.steps = list(steps)
        return propose(self.studio, "local", self.files, goal, "2 interrupted tasks", lambda:self.cancel)

    def test_model_selects_original_changes_across_files_without_owner_focus(self):
        before = self.files.copy()
        draft = DRAFT + "\n\n" + edit("web/progress.js", "wait();", "showSpinner();\nwait();")
        draft += "\n" + edit("app.css", ".busy {}", ".busy { cursor: progress }")
        why, edits = self.generate(choose(*self.files), draft)
        self.assertEqual(why, REASON)
        self.assertEqual(edits, {"retry.py":'\ufeffstatus = "lost"\r\nretry = status == "lost"\r\n',
                                "web/progress.js":"show();\nshowSpinner();\nwait();",
                                "app.css":".busy { cursor: progress }\n"})
        self.assertEqual(self.files, before)
        self.assertEqual(len(self.studio.requests), 2)
        for messages, tools in self.studio.requests:
            self.assertIn("2 interrupted tasks", messages[1]["content"])
            self.assertFalse(tools)

    def test_repairs_bad_selection_and_invalid_python_without_running_source(self):
        draft = REASON + "\n" + edit("retry.py", "retry = False", 'raise SystemExit("never run")')
        why, edits = self.generate("not json", "```json\n" + PICK + "\n```",
                                   DRAFT.replace('status == "lost"', "("), draft, goal="Improve retry handling")
        self.assertIn("SystemExit", edits["retry.py"])
        self.assertEqual(len(self.studio.requests), 4)
        last = self.studio.requests[-1][0]
        self.assertIn("Python syntax", last[0]["content"])
        self.assertIn("Improve retry handling", last[1]["content"])
        self.assertNotIn("wait();", last[1]["content"])

    def test_unknown_or_duplicate_file_fields_and_tools_confer_no_authority(self):
        for response in (choose("../retry.py"), choose("C:/private.py"), choose(*self.files, "app.css"),
                         '{"files":[],"files":' + PICK.split(":",1)[1], PICK[:-1] + ',"run":"now"}'):
            with self.subTest(response=response), self.assertRaises(ValueError):
                self.generate(response, response)
        with self.assertRaises(ValueError):
            self.generate(PICK, ("file_edit", {"path":"retry.py"}))

    def test_rejects_invisible_ambiguous_overlapping_or_incomplete_edits(self):
        self.files["retry.py"] += "x = 0\n" * 3000 + "tail = 8\n"
        for bad in (FIX + "\n" + FIX, edit("retry.py", "x = 0", "x = 2"),
                    edit("retry.py", "tail = 8", "tail = 4"), edit("app.css", ".busy {}", ".busy {color:red}"),
                    edit("retry.py", "retry = False", "  retry = False"), FIX[:-4], FIX + "\nrun it!",
                    edit("retry.py", "retry = False", "x = 1\0"), FIX.replace("False", "false")):
            draft = REASON + "\n" + bad
            with self.subTest(edit=bad), self.assertRaises(ValueError):
                self.generate(PICK, draft, draft)
        self.assertNotIn("tail = 8", self.studio.requests[-1][0][-1]["content"])

    def test_preserves_offsets_and_line_endings_for_multiple_replacements(self):
        self.files["web/progress.js"] = "show();\r\nready();\nwait();"
        draft = REASON + "\n" + edit("web/progress.js", "show();", "show();\nstart();")
        draft += "\n" + edit("web/progress.js", "wait();", "check();")
        _, edits = self.generate(choose("web/progress.js"), draft)
        self.assertEqual(edits["web/progress.js"], "show();\r\nstart();\r\nready();\ncheck();")

    def test_cancellation_before_or_during_generation_returns_no_candidate(self):
        def stop():
            self.cancel = True
            return DRAFT
        with self.assertRaises(Stopped):
            self.generate(PICK, stop)
        with self.assertRaises(Stopped):
            self.generate()
        self.assertEqual(len(self.studio.requests), 2)

    def test_explanation_is_tool_free_and_grounded_in_the_review_diff(self):
        self.studio.steps = [json.dumps(EXPLANATION)]
        result = explain(self.studio, "local", "Improve retries", REASON, DIFF, lambda:False)
        self.assertEqual(result, EXPLANATION)
        (messages, tools), = self.studio.requests
        self.assertFalse(tools)
        self.assertEqual(json.loads(messages[1]["content"]),
                         dict(focus="Improve retries", notes=REASON, diff=DIFF))
        self.assertNotIn(REASON, messages[0]["content"])

    def test_explanation_retries_incomplete_repeated_past_or_formatted_claims(self):
        for bad in ({"action":"Missing details"}, EXPLANATION | {"run":"now"},
                    *(EXPLANATION | {"action":v} for v in (
                        None, " ", "x"*401, "a\nb", "a\u2028b", "<b>Update</b>", "`retry.py`",
                        "I’ve installed the change.", "All tests passed.", "Users reported issues.",
                        EXPLANATION["purpose"].upper() + "!"))):
            with self.subTest(bad=bad):
                self.studio.steps = [json.dumps(bad), json.dumps(EXPLANATION)]
                self.assertEqual(explain(self.studio, "local", "", REASON, DIFF, lambda:False), EXPLANATION)
                self.assertFalse(self.studio.steps)
        self.studio.steps = ["{}", "{}"]
        with self.assertRaises(ValueError):
            explain(self.studio, "local", "", REASON, DIFF, lambda:False)

    def test_explanation_samples_changed_regions_in_large_multifile_diff(self):
        pad = "x" * 13000
        large = ("--- a/show.js\n+++ b/show.js\n@@ -1 +1 @@\n-" + pad + "before" + pad +
                 "\n+" + pad + "after" + pad + "\n" + DIFF)
        self.studio.steps = [json.dumps(EXPLANATION)]
        explain(self.studio, "local", "", REASON, large, lambda:False)
        excerpt = json.loads(self.studio.requests[0][0][1]["content"])["diff"]
        self.assertLess(len(excerpt), 8200)
        for part in ("show.js", "before", "after", "retry.py", "-retry = False", "+retry = lost"):
            self.assertIn(part, excerpt)

    def test_explanation_rejects_actions_and_honors_cancellation(self):
        self.studio.steps = [("file_edit", {"path":"retry.py"})]
        with self.assertRaises(ValueError):
            explain(self.studio, "local", "", REASON, DIFF, lambda:False)
        def stop():
            self.cancel = True
            return json.dumps(EXPLANATION)
        self.studio.steps = [stop]
        with self.assertRaises(Stopped):
            explain(self.studio, "local", "", REASON, DIFF, lambda:self.cancel)
        with self.assertRaises(Stopped):
            explain(self.studio, "local", "", REASON, DIFF, lambda:self.cancel)
        self.assertEqual(len(self.studio.requests), 2)
