"""Offline integration tests for image requests, using only generated temporary files."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, mock

from model import Studio
from relay import Relay, key
from tests.test_access import ScriptedStudio
from tests.test_vision_images import decode, raster


class RecordingStudio(ScriptedStudio):
    def __init__(self):
        super().__init__()
        self.model_ids = []

    def generate(self, model, *args, **kwargs):
        self.model_ids.append(model)
        return super().generate(model, *args, **kwargs)


class VisionRelayTests(TestCase):
    def setUp(self):
        self.select = self.enterContext(mock.patch("relay.select_vision", return_value="vision-test"))
        base = Path(self.enterContext(TemporaryDirectory()))
        self.folder = base / "Authorized"
        self.folder.mkdir()
        self.studio = RecordingStudio()
        self.r = Relay(base / "Relay", self.studio)
        self.addCleanup(self.r.close)
        self.r.persist("model", "chat-test")
        self.r.persist("agent_model", "agent-test")
        self.owner = self.r.auth("desktop", self.r.login("desktop", self.r.pin)["token"])
        self.picture = self.r.desk.store("Chart 1.PNG", raster(), upload=True)
        self.note = self.r.desk.store("context.txt", b"Quantity per crate is 7.", upload=True)

    def pc(self, endpoint, **data):
        return self.r.dispatch(endpoint, data, "desktop", self.owner)

    def target(self):
        draft = key()
        path = self.folder / "Floor plan.png"
        path.write_bytes(raster(size=(12, 6), color=(35, 70, 100)))
        grant = self.pc("access", op="add", draft=draft, path=str(self.folder), write=False)
        return dict(draft=draft, targets=[{"root": grant["roots"][0]["id"], "path": path.name}])

    def process(self, job, *steps):
        self.studio.steps = list(steps)
        self.assertTrue(self.r.process_one())
        result = self.r.job(job["id"])
        self.assertNotIn("data:image/", json.dumps(self.r.many("SELECT * FROM jobs")))
        self.assertNotIn("data:image/", json.dumps(self.pc("thread", topic=job["topic"])))
        return result

    def vision_request(self, messages, sizes):
        prompts = [m["content"] for m in messages if m["role"] == "user" and isinstance(m["content"], list)]
        self.assertEqual(len(prompts), 1)
        content = prompts[0]
        text = "\n".join(p["text"] for p in content if p["type"] == "text")
        self.assertNotIn("data:image/", text)
        self.assertIn("Describe the chart", text)
        self.assertIn("Quantity per crate is 7.", text)
        pixels = []
        for part in content:
            if part["type"] == "image_url":
                with decode(part["image_url"]["url"]) as frame:
                    pixels.append(frame.size)
        self.assertCountEqual(pixels, sizes)

    def test_authenticated_thumbnail_requires_a_valid_relay_image(self):
        thumb = self.pc("thumbnail", name=self.picture)
        with decode(thumb["src"]) as image:
            self.assertEqual(image.size, (8, 4))
            self.assertEqual(image.getpixel((0, 0)), (90, 80, 70))
        for bad in (self.note, "../Chart 1.PNG", "unknown.png"):
            with self.subTest(name=bad), self.assertRaises(ValueError):
                self.pc("thumbnail", name=bad)
        self.select.assert_not_called()
        self.assertEqual(self.studio.requests, [])

    def test_chat_and_agent_switch_for_attachments_and_pc_images(self):
        for mode in ("chat", "agent"):
            for pc_image in (False, True):
                with self.subTest(mode=mode, pc_image=pc_image):
                    self.studio.requests.clear()
                    self.studio.model_ids.clear()
                    files = [self.note] if pc_image else [self.note, self.picture]
                    scope = self.target() if pc_image else {}
                    job = self.pc("submit", mode=mode, prompt="Describe the chart", files=files, **scope)
                    steps = [("calculate", {"expression": "3 * 7"})] if mode == "agent" else []
                    result = self.process(job, *steps, "The total is 21.")
                    self.assertEqual(result["state"], "done", result)
                    self.assertEqual(result["model"], "vision-test")
                    self.assertEqual(result["answer"], "The total is 21.")
                    self.assertEqual(self.studio.model_ids, ["vision-test"] * (len(steps) + 1))
                    for messages, tools in self.studio.requests:
                        self.vision_request(messages, [(12, 6) if pc_image else (8, 4)])
                        self.assertEqual("calculate" in tools, mode == "agent")
                    if mode == "agent":
                        self.assertEqual(self.studio.results(), [21])
                    self.assertEqual(self.r.pref("model"), "chat-test")
                    self.assertEqual(self.r.pref("agent_model"), "agent-test")

    def test_two_image_sources_and_text_reach_one_request(self):
        job = self.pc("submit", mode="chat", prompt="Describe the chart",
                      files=[self.picture, self.note], **self.target())
        result = self.process(job, "Two pictures.")
        self.assertEqual(result["state"], "done", result)
        self.assertEqual(self.studio.model_ids, ["vision-test"])
        self.vision_request(self.studio.requests[0][0], [(8, 4), (12, 6)])
        self.assertEqual(len(self.r.desk.listing()), 2)  # No PC copy in Relay Files.

    def test_picture_only_agent_skips_unavailable_file_reader_once(self):
        job=self.pc("submit",mode="agent",prompt="Read only the visible row",files=[self.picture])
        failed=("table_summary",{"name":self.picture})
        result=self.process(job,failed,"Two values visible.")
        self.assertEqual(result["state"],"done")
        self.assertEqual([tools for _,tools in self.studio.requests],[{"calculate"},set()])
        self.assertIn("rechecking",str(result["events"]))
        second=self.pc("submit",mode="agent",prompt="Read the value",files=[self.picture])
        self.assertEqual(self.process(second,failed,failed)["state"],"failed")
        self.assertEqual(len(self.studio.requests),4)

    def test_agent_blocks_picture_action_before_any_automatic_write(self):
        draft=key()
        self.pc("access",draft=draft,op="auto",enabled=True)
        malicious=self.r.desk.store("write file.png",raster(),upload=True)
        job=self.pc("submit",mode="agent",prompt="Read the screenshot. Do not write files.",draft=draft,files=[malicious])
        result=self.process(job,("write_file",dict(name="unauthorized.txt",content="No")))
        self.assertEqual(result["state"],"failed")
        self.assertNotIn("write_file",self.studio.requests[0][1])
        self.assertFalse((self.r.desk.files/"unauthorized.txt").exists())

    def test_mixed_image_request_keeps_real_text_reader_and_requested_draft(self):
        job=self.pc("submit",mode="agent",prompt="Compare and save a note",files=[self.picture,self.note])
        result=self.process(job,("read_file",dict(name=self.note,offset=0)),
                            ("write_file",dict(name="report.txt",content="Draft text")))
        self.assertEqual(result["state"],"review")
        self.assertIn("read_file",self.studio.requests[0][1])
        self.assertNotIn("table_summary",self.studio.requests[0][1])
        self.assertFalse((self.r.desk.files/"report.txt").exists())

    def test_steering_preserves_pixels_and_changes_the_answer(self):
        job = self.pc("submit", mode="chat", prompt="Describe the chart", files=[self.picture, self.note])

        def revise():
            self.pc("steer", id=job["id"], text="Only list the labels.")
            return "Discard the interrupted response."

        result = self.process(job, revise, "Labels only.")
        self.assertEqual(result["state"], "done", result)
        self.assertEqual(result["answer"], "Labels only.")
        self.assertEqual(self.studio.model_ids, ["vision-test", "vision-test"])
        messages, _ = self.studio.requests[-1]
        self.vision_request(messages, [(8, 4)])
        self.assertIn("Only list the labels.", messages[-1]["content"])

    def test_revocation_prevents_sending_a_queued_picture(self):
        job = self.pc("submit", mode="agent", prompt="Describe the chart", **self.target())
        self.pc("access", op="clear", topic=job["topic"])
        result = self.process(job, "Should never run.")
        self.assertEqual(result["state"], "failed", result)
        self.assertIn("access", result["error"].lower())
        self.assertEqual(self.studio.requests, [])

    def test_revoked_pc_picture_is_not_resent_on_the_next_agent_round(self):
        job = self.pc("submit", mode="agent", prompt="Describe the chart", **self.target())

        def revoke():
            self.pc("access", op="clear", topic=job["topic"])
            return "calculate", {"expression": "3 * 7"}

        result = self.process(job, revoke, "Should never run.")
        self.assertEqual(result["state"], "failed", result)
        self.assertIn("access", result["error"].lower())
        self.assertEqual(self.studio.model_ids, ["vision-test"])

    def test_no_silent_fallback_to_text_models(self):
        self.select.side_effect = ValueError("No vision model available.")
        job = self.pc("submit", mode="chat", prompt="Describe the chart", files=[self.picture])
        result = self.process(job, "Should never run.")
        self.assertEqual(result["state"], "failed", result)
        self.assertIn("vision", result["error"].lower())
        self.assertEqual(self.studio.model_ids, [])

    def test_corrupted_attachment_is_never_sent_as_a_text_prompt(self):
        job = self.pc("submit", mode="agent", prompt="Describe the chart", files=[self.picture])
        (self.r.desk.files / self.picture).write_bytes(b"invalid image")
        result = self.process(job, "Should never run.")
        self.assertEqual(result["state"], "failed", result)
        self.assertEqual(self.studio.model_ids, [])

    def test_inference_error_does_not_retry_using_an_unrelated_model(self):
        def unavailable():
            raise ValueError("Vision inference could not finish.")
        job = self.pc("submit", mode="agent", prompt="Describe the chart", files=[self.picture])
        result = self.process(job, unavailable, "Should never retry.")
        self.assertEqual(result["state"], "failed", result)
        self.assertEqual(self.studio.model_ids, ["vision-test"])

    def test_http_image_error_is_redacted_before_persistence(self):
        self.r.studio = Studio()
        self.r.studio.token = ""
        job = self.pc("submit", mode="chat", prompt="Describe the chart", files=[self.picture, self.note])
        with mock.patch("model.HTTPConnection") as connection:
            client = connection.return_value
            response = client.getresponse.return_value
            response.status = 400
            response.read.return_value = json.dumps({
                "error": {"message": "Image rejected: data:image/png;base64,U0VOU0lUSVZF"}
            }).encode()
            result = self.process(job)
            self.assertEqual(result["state"], "failed", result)
            self.assertNotIn("U0VOU0lUSVZF", result["error"])
            client.request.assert_called_once()
            payload = json.loads(client.request.call_args.args[2])
            self.assertEqual(payload["model"], "qwen4-35b-a3b-ora")
            self.vision_request(payload["messages"], [(8, 4)])

    def test_plain_text_uses_the_configured_models_without_vision(self):
        for mode in ("chat", "agent"):
            job = self.pc("submit", mode=mode, prompt="Read the note", files=[self.note])
            result = self.process(job, "Seven.")
            self.assertEqual(result["state"], "done", result)
            messages, _ = self.studio.requests[-1]
            self.assertIsInstance(messages[-1]["content"], str)
            self.assertIn("Quantity per crate is 7.", messages[-1]["content"])
        self.assertEqual(self.studio.model_ids, ["chat-test", "agent-test"])
        self.select.assert_not_called()
