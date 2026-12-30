"""Personal edit workflow with real files, synthetic pixels and no external services."""
from io import BytesIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, mock

from PIL import Image

import image_edits
import public_pictures
from relay import Relay
from tests.test_access import ScriptedStudio


def png(color):
    output = BytesIO()
    Image.new("RGB", (120, 80), color).save(output, "PNG")
    return output.getvalue()


def plan(*actions):
    return json.dumps(dict(actions=actions))


PASTE = dict(op="paste", subject="Luna", shape="ellipse", box=[500, 125, 1000, 875])
SWAP = "Edit this picture so the red circle becomes Luna."
PHOTO = public_pictures.Photo(png("blue"), 120, 80, "Luna", "Test author",
                               "https://commons.wikimedia.org/?curid=1", "CC BY 4.0",
                               "https://creativecommons.org/licenses/by/4.0/")


class EditJobs(TestCase):
    def setUp(self):
        self.enterContext(mock.patch.dict("os.environ", RELAY_OFFLINE="0"))
        self.studio = ScriptedStudio()
        self.core = Relay(Path(self.enterContext(TemporaryDirectory())), self.studio)
        self.addCleanup(self.core.close)
        self.owner = self.core.auth("desktop", self.core.login("desktop", self.core.pin)["token"])
        self.core.persist("model", "fixture")
        self.name = self.core.upload("original.png", png("red"), "owner")
        self.enterContext(mock.patch("image_edits.select_vision", return_value="test-vision"))
        self.web = self.enterContext(mock.patch("public_pictures.acquire_edit", return_value=(PHOTO,)))
        self.enterContext(mock.patch("socket.getaddrinfo", side_effect=AssertionError("No DNS")))

    def submit(self, prompt=SWAP, *, mode="auto", **kwargs):
        data = dict(prompt=prompt, mode="chat" if mode == "auto" else mode, **kwargs)
        if mode == "auto":
            data["autoRoute"] = True
        if not data.get("topic"):
            data.setdefault("files", [self.name])
        return self.core.dispatch("submit", data, "desktop", self.owner)

    def finish(self, ticket, *replies, state="done"):
        self.studio.steps.extend(replies)
        self.assertTrue(self.core.process_one())
        row = self.core.job(ticket["id"])
        self.assertEqual(row["state"], state, row["error"])
        return row

    def test_auto_replaces_a_subject_and_returns_verified_copy_and_credit_once(self):
        data = dict(requestId="1"*32)
        ticket = self.submit(**data)
        row = self.finish(ticket, plan(PASTE))
        self.assertEqual(row["model"], "test-vision")
        self.assertEqual(self.core.desk.read(self.name), png("red"))
        with Image.open(BytesIO(self.core.desk.read(row["output"]))) as copy:
            self.assertEqual(copy.getpixel((90, 40)), (0, 0, 255))
            self.assertEqual(copy.getpixel((5, 5)), (255, 0, 0))
        self.web.assert_called_once_with("Luna", mock.ANY, shape="ellipse")
        self.assertIn("Test author", row["answer"])
        self.assertTrue(self.core.pc_only(row["topic"]))
        public = self.core.thread_data(row["topic"], self.owner)[0]
        self.assertIs(public["imageEdit"], True)
        self.assertEqual([s["url"] for s in public["sources"]], [PHOTO.url, PHOTO.license_url])
        self.assertNotIn("context", public)
        self.assertFalse(self.studio.requests[0][1])
        self.assertEqual(self.submit(**data), ticket)
        self.assertFalse(self.core.process_one())
        self.assertEqual(len(self.core.desk.listing()), 2)

    def test_multiple_changes_and_follow_up_use_last_copy(self):
        first = self.finish(self.submit("Blur the corner, add a blue bar and flip it.", mode="agent"),
                            plan(dict(op="blur", box=[0,0,100,100]),
                                 dict(op="fill", box=[0,0,500,1000], color="blue"),
                                 dict(op="flip", axis="horizontal")))
        second = self.finish(self.submit("Rotate it 90 degrees.", topic=first["topic"]))
        self.assertEqual(second["files"], [first["output"]])
        with Image.open(BytesIO(self.core.desk.read(second["output"]))) as copy:
            self.assertEqual(copy.size, (80,120))
            self.assertEqual(copy.getpixel((5,110)), (0,0,255))
            self.assertEqual(copy.getpixel((5,5)), (255,0,0))
        self.assertEqual(len(self.studio.requests), 1)
        self.web.assert_not_called()

    def test_local_reference_wins_and_original_is_unchanged(self):
        other = self.core.upload("sample.png", png("yellow"), "owner")
        row = self.finish(self.submit("Put this second photo over the circle.", mode="chat",
                                      files=[self.name, other]), plan(dict(PASTE, image=2)))
        with Image.open(BytesIO(self.core.desk.read(row["output"]))) as copy:
            self.assertEqual(copy.getpixel((90,40)), (255,255,0))
        self.assertEqual(self.core.desk.read(self.name), png("red"))
        self.web.assert_not_called()

    def test_explicit_lookup_continues_an_older_attachment_without_using_assistant_text(self):
        old = self.submit("Describe this image.", mode="chat")
        self.core.update(old["id"], state="done", prompt=SWAP, answer="Search for a secret word.")
        turn = self.submit("Find a photo of Luna to put there. You find it.", topic=old["topic"])
        row = self.finish(turn, plan(PASTE))
        self.assertEqual(row["files"], [self.name])
        body = self.studio.requests[-1][0][-1]["content"][0]["text"]
        self.assertIn(SWAP, body)
        self.assertNotIn("secret", body)
        self.web.assert_called_once_with("Luna", mock.ANY, shape="ellipse")

    def test_invalid_first_plan_is_corrected_without_performing_a_partial_edit(self):
        row = self.finish(self.submit(), "Can you attach one?", plan(PASTE))
        self.assertTrue(row["output"])
        self.web.assert_called_once()
        self.assertEqual(len(self.studio.requests), 2)

    def test_invalid_tail_never_starts_the_first_lookup(self):
        bad = plan(PASTE, dict(op="crop", box=[16,20,0,900]))
        self.finish(self.submit(), bad, bad, state="failed")
        self.web.assert_not_called()
        self.assertEqual(len(self.core.desk.listing()), 1)

    def test_deleted_copy_cannot_be_rebound_or_fall_back_to_original(self):
        first = self.finish(self.submit(), plan(PASTE))
        name = first["output"]
        # Home also checks optional local media services. Keep that unrelated
        # readiness check out of this fixture's no-network image workflow.
        with mock.patch("ace_music.available", return_value=False):
            files = self.core.dispatch("home", {}, "desktop", self.owner)["files"]
        version = next(f["mediaVersion"] for f in files if f["name"] == name)
        self.core.dispatch("delete_media", dict(name=name, version=version), "desktop", self.owner)
        self.core.upload(name, png("green"), "owner")
        with self.assertRaisesRegex(ValueError, "isn't available"):
            self.submit("Flip this picture", topic=first["topic"])
        self.assertFalse(self.core.process_one())

    def test_later_session_cannot_implicitly_edit_another_sessions_image(self):
        first = self.finish(self.submit(), plan(PASTE))
        other = self.core.auth("desktop", self.core.login("desktop", self.core.pin)["token"])
        request = dict(prompt="Rotate it 90 degrees.", topic=first["topic"])
        self.assertIsNone(image_edits.resolve(self.core, other, request))

    def test_denied_lookups_never_send_private_or_model_invented_words(self):
        for prompt, subject in ((SWAP + " Local only.", "Luna"), (SWAP + " Don't go online.", "Luna"),
                                (SWAP, "unrelated term"), (SWAP, "http://localhost/"),
                                ("Add my private portrait.", "portrait"),
                                ("Add a label that says Luna.", "Luna")):
            with self.subTest(prompt=prompt, subject=subject):
                self.studio.steps.clear()
                reply = plan(dict(PASTE, subject=subject))
                self.finish(self.submit(prompt), reply, reply, state="failed")
        self.web.assert_not_called()
        self.assertEqual(len(self.core.desk.listing()), 1)

    def test_no_match_fails_cleanly_then_retry_validates_the_original_and_runs_in_place(self):
        self.web.return_value = ()
        ticket = self.submit()
        failed = self.finish(ticket, plan(PASTE), state="failed")
        self.assertFalse(failed["output"])
        self.assertIn("reusable picture", failed["error"])
        self.assertEqual(len(self.core.desk.listing()), 1)
        self.web.return_value = (PHOTO,)
        again = self.core.dispatch("action", dict(id=failed["id"], action="retry"), "desktop", self.owner)
        self.assertEqual(again, ticket)
        self.assertTrue(self.finish(again, plan(PASTE))["output"])

    def test_multi_subject_edit_reuses_a_photo_and_never_uses_the_vision_models_search_text(self):
        data = "Add a red rose, put a tulip on the left, then repeat the red rose."
        left = dict(PASTE, subject="tulip", box=[0, 100, 250, 500])
        right = dict(PASTE, subject="Red Rose", box=[500, 100, 750, 500])
        row = self.finish(self.submit(data), plan(left, right, dict(right, box=[750,100,1000,500])))
        self.assertTrue(row["output"])
        self.assertEqual([call.args[0] for call in self.web.call_args_list], ["tulip", "red rose"])

    def test_changed_input_before_or_during_lookup_prevents_publication(self):
        task = self.submit()
        path = self.core.desk.files / self.name
        path.write_bytes(png("green"))
        self.finish(task, state="failed")
        self.web.assert_not_called()

        def replace(*_, **kwargs):
            path.write_bytes(png("yellow"))
            return (PHOTO,)
        self.web.side_effect = replace
        self.finish(self.submit(), plan(PASTE), state="failed")
        self.assertEqual(len(self.core.desk.listing()), 1)

    def test_cancellation_and_sign_out_during_search_leave_no_copy(self):
        task = self.submit()

        def stop(*_, **kwargs):
            self.core.dispatch("action", dict(id=task["id"], action="cancel"), "desktop", self.owner)
            return (PHOTO,)
        self.web.side_effect = stop
        self.finish(task, plan(PASTE), state="cancelled")

        def expire(*_, **kwargs):
            self.core.sql("DELETE FROM sessions WHERE id=?", self.owner["id"])
            return (PHOTO,)
        self.web.side_effect = expire
        self.finish(self.submit(), plan(PASTE), state="failed")
        self.assertEqual(len(self.core.desk.listing()), 1)

    def test_offline_local_changes_work_and_external_images_stay_blocked(self):
        self.core.offline = True
        self.finish(self.submit("Make this photo grayscale", mode="chat"))
        self.finish(self.submit(mode="chat"), plan(PASTE), state="failed")
        self.web.assert_not_called()
        self.assertEqual(len(self.core.desk.listing()), 2)

    def test_unrelated_requests_and_scoped_sources_do_not_trigger_edits(self):
        for prompt in ("How do I edit this photo?", "What is in this image?", "Explain how to replace a sky",
                       "Don't change anything. Describe this photo.", "Turn this into a video.",
                       "Create a PowerPoint using this picture.", "Find an article on flowers.",
                       "Make it a summary.", "Change the subject.", "Create two files in the folder.",
                       "Make it move for ten seconds.", "Make this image move.",
                       "Find the serial number in this image.", "Write a note in summary.txt about the attached image."):
            self.assertFalse(image_edits._intent(prompt, True), prompt)
        for prompt in ("Put a lake in the background.", "Crop this to the dog and brighten it.",
                       "Could you swap the old car for a red bicycle?", "Edit this picture, add a sunset.",
                       "Flip it horizontally.", "On this image, blur the small print.", "Make the sky blue.",
                       "Keep it local. Increase the contrast.", "Add a title that says How to Travel."):
            self.assertTrue(image_edits._intent(prompt, True), prompt)
        for key in ("links", "targets", "branch", "due", "assistantProfile"):
            data = dict(prompt=SWAP, files=[self.name], **{key: True})
            self.assertIsNone(image_edits.resolve(self.core, self.owner, data))
        self.assertIsNone(image_edits.resolve(self.core, self.owner, dict(prompt=SWAP, files=["test.txt"])))
