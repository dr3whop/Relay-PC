"""In-memory ASGI, real queue and worker, synthetic inference and no device access."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
import json
from threading import Event, Timer
from time import monotonic, sleep
from unittest import TestCase, mock

from relay import LOCAL
from tests.test_vision_images import raster
from tests import test_project_boundaries as boundaries
from tests.test_evidence import CSV, SHARE


class GPUJobTests(TestCase):
    def setUp(self):
        self.metrics = self.enterContext(mock.patch("relay.snapshot", return_value={"NVIDIA graphics":"Fixture"}))
        for target in ("subprocess.run", "subprocess.Popen", "model.HTTPConnection", "comfy_jobs.HTTPConnection"):
            self.enterContext(mock.patch(target, side_effect=AssertionError("Unexpected device or service access")))
        self.client = boundaries.ProjectBoundaryTests()
        self.addCleanup(self.client.doCleanups)
        self.client.setUp()
        self.core = self.client.r
        self.api = self.client.api
        self.studio = self.client.model
        self.studio.token = "fixture"
        self.editor = mock.Mock()
        self.editor.generate.return_value = ({"content":"Revise this sentence."}, "stop")
        self.enterContext(mock.patch("voice_service.Studio", return_value=self.editor))
        self.load_editor = self.enterContext(mock.patch("voice_service.editor_model", return_value="fake-editor"))
        self.pool = self.enterContext(ThreadPoolExecutor(max_workers=3))
        self.addCleanup(self.core.gpu.close)
        # Bound a failure if a future change holds Relay's SQL lock while waiting.
        watchdog = Timer(12, self.core.gpu.close)
        watchdog.daemon = True
        watchdog.start()
        self.addCleanup(watchdog.cancel)
        self.started, self.release = Event(), Event()
        self.addCleanup(self.release.set)

    def gpu(self, op="status"):
        return self.api("pc", "gpu", op=op)

    def wait_until(self, condition):
        deadline = monotonic() + 3
        while not condition():
            if monotonic() >= deadline:
                self.fail("The expected GPU queue transition did not occur.")
            sleep(.01)

    def waiting_worker(self):
        worker = self.pool.submit(self.core.process_one)
        self.wait_until(lambda: self.core.gpu.status()["waiting"] == 1)
        return worker

    def hold_inference(self):
        self.started.set()
        if not self.release.wait(5):
            raise TimeoutError("Worker was never released.")
        return "Foreground result"

    def voice(self, mode="cleanup", *, disconnect=None, expected=200):
        """Only deliver the ASGI disconnect after the test requests it."""
        async def request():
            transcribe = mode == "transcribe"
            name = "transcribe" if transcribe else "format_dictation"
            content = "application/octet-stream" if transcribe else "application/json"
            body = b"\x01\x02"*4000 if transcribe else json.dumps(
                dict(mode=mode, target="steer", text="Private sample transcript.")).encode()
            headers = {"host":LOCAL.split("//")[1], "origin":LOCAL, "x-relay":"1", "content-type":content,
                       "authorization":"Bearer " + self.client.tokens["pc"]}
            scope = dict(type="http", http_version="1.1", scheme="http", method="POST", path="/api/" + name,
                         query_string=b"", headers=[(k.encode(), v.encode()) for k,v in headers.items()])
            messages = []
            sent = False

            async def receive():
                nonlocal sent
                if not sent:
                    sent = True
                    return dict(type="http.request", body=body, more_body=False)
                if disconnect is None:
                    await asyncio.Future()
                else:
                    await asyncio.to_thread(disconnect.wait, 5)
                return dict(type="http.disconnect")

            async def send(message):
                messages.append(message)

            await self.client.app(scope, receive, send)
            result = json.loads(b"".join(m.get("body", b"") for m in messages[1:]))
            self.assertEqual(messages[0]["status"], expected, result)
            return result

        return asyncio.run(request())

    def test_queue_controls_require_authenticated_pc_and_status_has_no_private_details(self):
        for op in ("status", "pause", "resume"):
            self.api("first", "gpu", op=op, expected=400)
        self.assertFalse(self.gpu()["paused"])
        ticket = self.api("pc", "submit", prompt="Private question marker")
        self.studio.steps.append(self.hold_inference)
        worker = self.pool.submit(self.core.process_one)
        self.assertTrue(self.started.wait(2))
        status = self.gpu("pause")
        self.assertTrue(status["paused"])
        self.assertTrue(status["busy"])
        for marker in (ticket["id"], self.client.actors["pc"], "Private question marker"):
            self.assertNotIn(marker, json.dumps(self.gpu()))
        self.release.set()
        self.assertTrue(worker.result(3))
        self.assertEqual(self.core.job(ticket["id"])["answer"], "Foreground result")
        self.assertFalse(self.gpu()["busy"])
        self.assertFalse(self.gpu("resume")["paused"])
        self.api("pc", "logout")
        self.api("pc", "gpu", op="status", expected=401)

    def test_paused_work_can_report_progress_and_stop_without_starting_inference(self):
        self.gpu("pause")
        ticket = self.api("pc", "submit", mode="agent", prompt="Pending agent")
        worker = self.waiting_worker()
        self.assertEqual(self.gpu()["waiting"], 1)
        progress = self.api("pc", "progress", id=ticket["id"])
        self.assertFalse(progress["can_steer"])
        self.api("pc", "action", id=ticket["id"], action="cancel")
        self.assertTrue(worker.result(3))
        self.assertEqual(self.core.job(ticket["id"])["state"], "cancelled")
        self.assertEqual(self.gpu()["waiting"], 0)
        self.assertFalse(self.studio.requests)
        next_job = self.api("pc", "submit", prompt="Next question")
        self.studio.steps.append("Ready")
        worker = self.waiting_worker()
        self.gpu("resume")
        self.assertTrue(worker.result(3))
        self.assertEqual(self.core.job(next_job["id"])["answer"], "Ready")

    def test_offline_status_skips_device_metrics(self):
        self.metrics.reset_mock()
        with mock.patch.object(self.core, "offline", True):
            self.assertFalse(self.gpu()["paused"])
            self.assertTrue(self.gpu("pause")["paused"])
            self.assertFalse(self.gpu("resume")["paused"])
        self.metrics.assert_not_called()

    def test_idle_trial_yields_to_chat_only_after_backend_cleanup(self):
        ticket = self.api("pc", "submit", prompt="Foreground")
        self.studio.steps.append("Chat result")
        with self.core.gpu.reserve("fixture-trial", "test", idle=True) as lease:
            worker = self.waiting_worker()
            self.wait_until(lease.cancelled)
            self.assertTrue(self.gpu()["yielding"])
            self.assertFalse(self.studio.requests)
        self.assertTrue(worker.result(3))
        self.assertEqual(self.core.job(ticket["id"])["answer"], "Chat result")

    def test_synthetic_render_blocks_vision_selection_and_load_failure_releases_slot(self):
        image = self.api("pc", "upload?name=chart.png", data=raster())["name"]
        ticket = self.api("pc", "submit", prompt="Read the chart", mode="agent", files=[image])
        observations = []

        def unavailable(*args):
            observations.append(self.core.gpu.status()["busy"])
            raise ValueError("Synthetic loading failure")

        with mock.patch("relay.select_vision", side_effect=unavailable):
            with self.core.gpu.reserve("fixture-render", "comfy"):
                worker = self.waiting_worker()
                self.assertEqual(observations, [])
                self.assertFalse(self.studio.requests)
            self.assertTrue(worker.result(3))
        self.assertEqual(observations, [True])
        self.assertEqual(self.core.job(ticket["id"])["state"], "failed")
        self.assertFalse(self.gpu()["busy"])
        other = self.api("pc", "submit", prompt="Recover")
        self.studio.steps.append("Recovered")
        self.assertTrue(self.core.process_one())
        self.assertEqual(self.core.job(other["id"])["answer"], "Recovered")

    def test_desktop_worker_reserves_before_entering_the_simulated_adapter(self):
        observed = []

        def simulated_task(*args):
            observed.append(self.core.gpu.status()["busy"])
            return "Simulation only"

        with mock.patch.object(self.core.desktop, "start"):
            ticket = self.api("pc", "submit", mode="desktop", prompt="Synthetic task")
        task = mock.Mock(automatic=False, expires=monotonic()+30, review=None)
        task.choice.owner = self.client.actors["pc"]
        task.run.side_effect = simulated_task
        self.core.desktop.tasks[ticket["id"]] = task
        with self.core.gpu.reserve("fixture-render", "comfy"):
            worker = self.waiting_worker()
            self.assertEqual(observed, [])
        self.assertTrue(worker.result(3))
        self.assertEqual(observed, [True])
        self.assertEqual(self.core.job(ticket["id"])["state"], "done")
        self.assertFalse(self.gpu()["busy"])

    def test_stop_does_not_release_slot_until_actual_model_thread_returns(self):
        ticket = self.api("pc", "submit", prompt="Hold this reply")
        self.studio.steps.append(self.hold_inference)
        worker = self.pool.submit(self.core.process_one)
        self.assertTrue(self.started.wait(2))
        self.api("pc", "action", id=ticket["id"], action="cancel")
        self.assertTrue(self.gpu()["busy"])
        error = self.voice(expected=400)
        self.assertIn("original transcript", error["error"].lower())
        self.assertNotIn("Private sample", str(error))
        self.load_editor.assert_not_called()
        self.release.set()
        self.assertTrue(worker.result(3))
        self.assertEqual(self.core.job(ticket["id"])["state"], "cancelled")
        self.assertFalse(self.gpu()["busy"])
        self.assertEqual(self.voice(), {"text":"Revise this sentence."})
        self.assertFalse(self.gpu()["busy"])

    def test_paused_gpu_keeps_transcription_verbatim_and_fixed_calculations_available(self):
        self.gpu("pause")
        with mock.patch("relay.transcribe", return_value="Raw transcript") as decoder:
            self.assertEqual(self.voice("transcribe"), {"text":"Raw transcript"})
            decoder.assert_called_once()
        self.assertEqual(self.voice("verbatim"), {"text":"Private sample transcript."})
        self.assertIn("original transcript", self.voice(expected=400)["error"].lower())
        self.load_editor.assert_not_called()
        self.editor.generate.assert_not_called()
        name = self.api("pc", "upload?name=log.csv", data=CSV)["name"]
        ticket = self.api("pc", "submit", prompt=SHARE, files=[name])
        self.assertTrue(self.pool.submit(self.core.process_one).result(3))
        self.assertIn("73.3%", self.core.job(ticket["id"])["answer"])
        copy = self.api("pc", "edited_export", source=ticket["id"], format="docx",
                        content="Edited result", requestId="a"*32)
        self.assertTrue(self.pool.submit(self.core.process_one).result(3))
        self.assertEqual(self.core.job(copy["id"])["state"], "done")
        self.assertFalse(self.studio.requests)
        self.assertTrue(self.gpu()["paused"])

    def test_editor_disconnect_interrupts_only_its_own_client_and_retains_slot_until_exit(self):
        disconnect, interrupted = Event(), Event()
        self.addCleanup(disconnect.set)
        self.editor.interrupt.side_effect = interrupted.set

        def slow_editor(*args):
            return {"content":self.hold_inference()}, "stop"

        self.editor.generate.side_effect = slow_editor
        editing = self.pool.submit(self.voice, disconnect=disconnect, expected=400)
        self.assertTrue(self.started.wait(2))
        self.assertTrue(self.gpu()["busy"])
        ticket = self.api("pc", "submit", prompt="New chat")
        self.studio.steps.append("Chat completed")
        worker = self.waiting_worker()
        disconnect.set()
        self.assertTrue(interrupted.wait(2))
        self.assertTrue(self.gpu()["busy"])
        self.assertFalse(self.studio.requests)
        self.release.set()
        self.assertIn("original transcript", editing.result(3)["error"].lower())
        self.assertTrue(worker.result(3))
        self.assertEqual(self.core.job(ticket["id"])["answer"], "Chat completed")
        self.assertFalse(self.gpu()["busy"])

    def test_model_and_editor_failures_release_their_own_slots(self):
        observed = []

        def fail():
            observed.append(self.core.gpu.status()["busy"])
            raise ValueError("Simulated failure")

        ticket = self.api("pc", "submit", mode="docx", prompt="Draft a note")
        self.studio.steps.append(fail)
        self.assertTrue(self.core.process_one())
        self.assertEqual(observed, [True])
        self.assertEqual(self.core.job(ticket["id"])["state"], "failed")
        self.assertFalse(self.gpu()["busy"])
        self.editor.generate.side_effect = ValueError("Private sample transcript.")
        error = self.voice(expected=400)
        self.assertNotIn("Private sample", str(error))
        self.assertFalse(self.gpu()["busy"])
        self.editor.generate.side_effect = None
        self.assertEqual(self.voice(), {"text":"Revise this sentence."})

    def test_revoking_paired_session_during_contention_prevents_model_access(self):
        ticket = self.api("first", "submit", prompt="Revoked private question")
        self.studio.steps.append("Should never run")
        with self.core.gpu.reserve("fixture-render", "comfy"):
            worker = self.waiting_worker()
            self.api("pc", "revoke", id=self.client.actors["first"])
        self.assertTrue(worker.result(3))
        self.assertFalse(self.studio.requests)
        self.assertEqual(self.core.job(ticket["id"])["state"], "failed")
        self.assertFalse(self.gpu()["busy"])
