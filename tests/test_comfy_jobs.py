"""Temporary SQLite and Files, scripted HTTP replies only. No real rendering."""
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from threading import Event
from unittest import TestCase, mock

import comfy_jobs as jobs
import comfy_receipts as receipts
import operations
from relay import Relay, key
from tests.test_access import ScriptedStudio
from tests.test_comfy_receipts import structure
from tests.test_vision_images import raster


PROMPT = "Synthetic local image"
PROMPT_ID = "one-test-prompt"
WORKFLOW = {
    "1": {"class_type": "CLIPTextEncode", "inputs": {"text": "{{prompt}}"}},
    "3": {"class_type": "KSampler", "inputs": {"seed": 2**63 + 7}},
    "8": {"class_type": "VAEDecode", "inputs": {"samples": ["3", 0]}},
    "9": {"class_type": "SaveImage", "inputs": {"images": ["8", 0], "filename_prefix": "Example"}},
}
PNG = raster()
LABEL_CARD = (Path(__file__).resolve().parents[1] / "docs" / "samples" / "label-card.json").read_bytes()


class Reply(BytesIO):
    status = 200
    def __init__(self, data):
        super().__init__(data if isinstance(data, bytes) else json.dumps(data).encode())

    def getheader(self, key, default=None):
        return default


class ComfyJobTests(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(mock.patch.dict(os.environ, RELAY_OFFLINE="0", RELAY_COMFY_PORT="8193"))
        self.enterContext(mock.patch.object(jobs, "HTTPConnection", side_effect=self.connect))
        self.enterContext(mock.patch.object(receipts, "HTTPConnection", side_effect=self.connect))
        self.enterContext(mock.patch("desk.Desk.perform", side_effect=AssertionError("Legacy submission")))
        self.studio = ScriptedStudio()
        self.restart()
        self.addCleanup(lambda: self.core.close())
        self.actor = self.core.auth("desktop", self.core.login("desktop", self.core.pin)["token"])["id"]
        self.path = self.core.desk.flows / "test.json"
        self.path.write_text(json.dumps(WORKFLOW), encoding="utf-8")
        self.calls, self.after_post, self.after_history = [], None, None
        self.jid = self.review()
        self.log, self.stage = mock.Mock(), mock.Mock()

    def restart(self):
        if hasattr(self, "core"):
            self.core.close()
        self.core = Relay(self.root, self.studio)
        jobs.migrate(self.core.db)

    def review(self, mode="comfy"):
        jid = key()
        plan = self.core.desk.proposal("comfy", dict(workflow=self.path.name, prompt=PROMPT))
        self.core.sql("""INSERT INTO jobs(id,topic,mode,prompt,files,state,option,plan,project,actor,origin,created)
                      VALUES(?,?,?,'Render a sample','[]','review',?,?,'owner',?,'desktop',1)""",
                      jid, jid, mode, self.path.name if mode == "comfy" else "", json.dumps(plan), self.actor)
        return jid

    def connect(self, host, port, timeout):
        self.assertEqual(host, "127.0.0.1")
        self.assertTrue(0 < timeout <= 10)
        conn = mock.Mock()
        def request(method, path, body=None, headers=None):
            self.assertFalse(self.core.lock._is_owned(), "Network I/O must leave Stop available")
            self.calls.append((port, method, path))
            if method == "POST":
                self.assertEqual(path, "/prompt")
                # A second connection must already see the durable one-way claim.
                db = sqlite3.connect(self.root / "relay.sqlite3")
                try:
                    row = db.execute("SELECT state,workflow_version,port FROM comfy_jobs WHERE job_id=?",
                                     (self.jid,)).fetchone()
                    self.assertEqual(row, ("submitting", sha256(self.path.read_bytes()).hexdigest(), port))
                finally:
                    db.close()
                self.graph = json.loads(body)["prompt"]
                self.assertEqual(self.graph["1"]["inputs"]["text"], PROMPT)
                if self.after_post:
                    self.after_post()
                conn.getresponse.return_value = Reply({"prompt_id": PROMPT_ID})
            elif method == "GET" and path == "/history/" + PROMPT_ID:
                self.assertEqual(self.receipt()["prompt_id"], PROMPT_ID)
                if self.after_history:
                    self.after_history()
                conn.getresponse.return_value = Reply({PROMPT_ID: {
                    "prompt": [0, PROMPT_ID, self.graph],
                    "status": {"status_str": "success", "completed": True},
                    "outputs": {"9": {"images": [{"type": "output", "subfolder": "", "filename": "image.png"}]}},
                }})
            else:
                self.assertEqual((method, path), ("GET", "/view?filename=image.png&subfolder=&type=output"))
                conn.getresponse.return_value = Reply(PNG)
        conn.request.side_effect = request
        return conn

    def receipt(self):
        return self.core.one("SELECT * FROM comfy_jobs WHERE job_id=?", self.jid)

    def approve(self):
        return jobs.start(self.core, self.jid, self.actor)

    def begin(self):
        snapshot = self.core.job(self.jid)
        self.core.running = self.jid
        self.core.update(self.jid, state="running")
        return snapshot

    def execute(self, job=None):
        return jobs.execute(self.core, job or self.begin(), lambda: self.core.running != self.jid, self.log, self.stage)

    def recheck(self):
        return jobs.recheck(self.core, self.jid, self.actor)

    def test_changed_duration_or_starting_image_during_preparation_blocks_the_post(self):
        context = dict(videoSeconds=5,initialFrame=sha256(PNG).hexdigest())
        self.core.update(self.jid,option="auto-animate",plan=None,context=json.dumps(context))
        snapshot = self.begin()
        graph = {"90":{"class_type":"SaveVideo"}}
        for key,value in (("videoSeconds",10),("initialFrame","0"*64)):
            self.core.update(self.jid,context=json.dumps(context|{key:value}))
            with mock.patch.object(jobs.comfy_runtime,"prepare",return_value=(graph,123)):
                with self.assertRaisesRegex(ValueError,"workflow changed"):
                    self.execute(snapshot)
            self.assertFalse(self.receipt())
            self.assertFalse(self.calls)

    def test_duration_is_rechecked_before_publish_and_when_reopening_a_saved_render(self):
        self.core.update(self.jid,option="auto-video",plan=None,context=json.dumps(dict(videoSeconds=10)))
        def receipt(frames):
            raw = structure(frames=frames)
            image = receipts.RenderImage("clip.mp4","","90",123,sha256(raw).hexdigest(),raw)
            return receipts.Receipt("verified",PROMPT_ID,"test",image)
        with mock.patch.object(jobs.comfy_runtime,"prepare",return_value=({"90":{"class_type":"SaveVideo"}},123)), \
             mock.patch.object(jobs,"_post",return_value=receipts.Receipt("pending",PROMPT_ID,"test")) as submit, \
             mock.patch.object(receipts,"poll",side_effect=[receipt(80),receipt(160)]) as poll:
            with self.assertRaisesRegex(ValueError,"duration"):
                self.execute()
            self.assertEqual(poll.call_args.kwargs["seconds"],10)
            self.assertFalse(self.core.desk.listing())
            self.restart()
            self.recheck()
            summary,name = self.execute()
            self.assertIn("10 seconds",summary)
            self.assertEqual(self.core.desk.read(name),structure(frames=160))
            self.core.update(self.jid,context=json.dumps(dict(videoSeconds=5)))
            with self.assertRaisesRegex(ValueError,"duration"):
                self.execute()
            submit.assert_called_once()
            self.assertEqual(poll.call_count,2)

    def test_approval_and_worker_import_exactly_once_without_queue_id_as_success(self):
        self.assertIsNone(jobs.info(self.core, self.jid))
        self.assertEqual(self.approve(), {"id": self.jid, "topic": self.jid})
        self.assertEqual((self.receipt()["state"], self.core.job(self.jid)["state"]), ("approved", "queued"))
        self.assertEqual(self.calls, [])
        with self.assertRaises(ValueError):
            self.approve()
        summary, name = self.execute()
        self.assertIn("Saved and verified", summary)
        self.assertEqual(name, "Sample.png")
        self.assertEqual(self.core.desk.read(name), PNG)
        self.assertEqual(self.core.job(self.jid)["output"], name)
        self.assertIsNone(self.core.job(self.jid)["plan"])
        self.assertEqual(self.core.one("SELECT project,sha256 FROM artifacts WHERE name=?", name),
                         {"project": "owner", "sha256": sha256(PNG).hexdigest()})
        info = jobs.info(self.core, self.jid)
        self.assertEqual((info["state"], info["seed"], info["promptId"]), ("saved", str(2**63 + 7), PROMPT_ID))
        self.assertNotIn(self.actor, str(info))
        self.assertNotIn(PROMPT, str(self.receipt()))
        self.assertEqual(self.execute(), (summary, name))
        self.assertEqual([v[1] for v in self.calls], ["POST", "GET", "GET"])
        self.assertFalse(self.studio.requests)

    def test_migration_is_repeatable_and_part_of_the_callers_transaction(self):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.execute("BEGIN")
        jobs.migrate(db)
        jobs.migrate(db)
        db.rollback()
        self.assertIsNone(db.execute("SELECT 1 FROM sqlite_master WHERE name='comfy_jobs'").fetchone())

    def test_foreign_legacy_offline_wrong_state_or_ineligible_plan_cannot_approve(self):
        prior = self.core.job(self.jid)
        other = self.core.auth("desktop", self.core.login("desktop", self.core.pin)["token"])["id"]
        for actor in ("expired", other, None):
            with self.assertRaises(ValueError):
                jobs.start(self.core, self.jid, actor)
        for fields in ({"origin": "legacy"}, {"origin": "paired"}, {"project": "paired-other"},
                       {"state": "cancelled"}, {"mode": "chat"}, {"context": '{"offline":true}'},
                       {"plan": json.dumps(prior["plan"] | {"kind": "open_app"})}):
            self.core.update(self.jid, **fields)
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                self.approve()
            self.core.update(self.jid, **{k:json.dumps(prior[k]) if k in ("plan", "context") else prior[k] for k in fields})
        for env in (dict(RELAY_OFFLINE="1"), dict(RELAY_COMFY_PORT="outside.invalid"), dict(RELAY_COMFY_PORT="65536")):
            with mock.patch.dict(os.environ, env), self.assertRaises(ValueError):
                self.approve()
        self.assertFalse(jobs.has_receipt(self.core, self.jid))
        self.assertEqual(self.calls, [])

    def test_local_workflow_policy_and_changed_template_block_before_the_post(self):
        for extra in ({"class_type": "UnknownCloudNode", "inputs": {}}, WORKFLOW["9"],
                      {"class_type": "EmptyLatentImage", "inputs": {"batch_size": 2}}):
            self.path.write_text(json.dumps(WORKFLOW | {"10": extra}), encoding="utf-8")
            with self.assertRaises(ValueError):
                jobs.start(self.core, self.review(), self.actor)
        self.path.write_text(json.dumps(WORKFLOW), encoding="utf-8")
        self.approve()
        self.path.write_text(json.dumps(WORKFLOW, indent=2), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "changed"):
            self.execute()
        self.assertEqual(self.calls, [])

    def label_workflow(self, graph):
        # Isolate approved-graph validation from template selection and routing.
        digest = sha256(LABEL_CARD).hexdigest()
        label = "Relay  •  Draft 2"
        graph["5"]["inputs"]["text"] = label
        job = dict(mode="comfy", option="label-card.json",
                   plan=dict(kind="comfy", name="label-card.json", content=label, node="5", version=digest))
        with mock.patch.object(self.core.desk, "flow_data", return_value=(graph, digest, "5")) as read:
            checked, _, output = jobs._workflow(self.core, job)
        read.assert_called_once_with("label-card.json", label)
        self.assertEqual(output, "6")
        self.assertEqual(checked["5"]["inputs"]["text"], label)
        self.assertEqual(self.calls, [])
        return checked

    def test_reviewed_label_card_has_one_rectangular_stripe_and_an_exact_label(self):
        graph = json.loads(LABEL_CARD)
        self.assertEqual([k for k, n in graph.items() if n["inputs"].get("text") == "{{prompt}}"], ["5"])
        checked = self.label_workflow(graph)
        self.assertEqual(checked["1"]["inputs"], dict(width=768, height=384, batch_size=1, color=0x103E36))
        self.assertEqual(checked["2"]["inputs"], dict(width=576, height=16, batch_size=1, color=0xFFAB50))
        self.assertEqual(checked["3"]["inputs"], dict(width=576, height=16, value=1.0))
        self.assertEqual(checked["4"]["inputs"], dict(destination=["1",0], source=["2",0], mask=["3",0],
                                                      x=96, y=312, resize_source=False))
        text = checked["5"]["inputs"]
        self.assertEqual((text["images"], text["position"], text["align"], text["font_size"], text["color"]),
                         (["4", 0], "top", "center", 8.0, "#ffffff"))
        self.assertEqual(checked["6"]["inputs"], dict(images=["5",0], filename_prefix="RelayLabel"))

    def test_label_dimensions_colors_links_controls_and_paths_are_validated_before_submission(self):
        cases = [
            ("1", {"batch_size": 2}), ("2", {"batch_size": True}), ("1", {"width": 2049}),
            ("2", {"height": 0}), ("3", {"height": True}), ("3", {"width": 576.0}),
            ("1", {"color": -1}), ("2", {"color": 0x1000000}), ("3", {"value": float("nan")}),
            ("3", {"value": 1.5}), ("3", {"width": 575}), ("4", {"x": -1}), ("4", {"y": 369}),
            ("4", {"mask": ["1", 0]}), ("4", {"source": ["4", 0]}), ("4", {"resize_source": "true"}),
            ("5", {"font_size": False}), ("5", {"font_size": 51}), ("5", {"color": "file://image.png"}),
            ("5", {"align": "unknown"}), ("5", {"outline": 1}), ("5", {"images": ["4", 1]}),
            ("5", {"font": "C:\\Fonts\\font.ttf"}), ("6", {"filename_prefix": "../outside"}),
            ("6", {"images": ["4", 0]}), ("6", {"images": ["../file", 0]}),
            ("6", {"output_dir": "/other"}), ("6", {"images": ["5", False]}),
        ]
        for node, change in cases:
            graph = json.loads(LABEL_CARD)
            graph[node]["inputs"].update(change)
            with self.subTest(node=node, change=change), self.assertRaises(ValueError):
                self.label_workflow(graph)
        graph = json.loads(LABEL_CARD)
        graph["7"] = WORKFLOW["3"]
        with self.assertRaises(ValueError):
            self.label_workflow(graph)
        self.assertEqual(self.calls, [])

    def test_competing_worker_cannot_repeat_a_pending_post_and_stop_is_not_blocked(self):
        started, release = Event(), Event()
        def delayed():
            started.set()
            self.assertTrue(release.wait(5))
        self.after_post = delayed
        self.approve()
        snapshot = self.begin()
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(self.execute, snapshot)
            try:
                self.assertTrue(started.wait(3))
                with self.assertRaises(ValueError):
                    self.execute(snapshot)
                with self.core.lock:
                    self.core.cancel_task(self.jid)
            finally:
                release.set()
            with self.assertRaisesRegex(ValueError, "stopped"):
                future.result(timeout=5)
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.receipt()["prompt_id"], PROMPT_ID)
        self.assertTrue(jobs.info(self.core, self.jid)["canRecheck"])
        self.assertEqual(self.core.desk.listing(), [])
        self.recheck()
        self.execute()
        self.assertEqual([r[1] for r in self.calls], ["POST", "GET", "GET"])

    def test_uncertain_post_and_crash_before_ack_never_repeat_even_after_restart(self):
        for crash in (False, True):
            self.jid = self.review()
            self.approve()
            failure = (mock.patch.object(jobs, "_ack", side_effect=RuntimeError("crash")) if crash else
                       mock.patch.object(self, "after_post", mock.Mock(side_effect=TimeoutError())))
            with failure:
                with self.assertRaises((RuntimeError, ValueError)):
                    self.execute()
            self.restart()
            info = jobs.info(self.core, self.jid)
            self.assertEqual((info["state"], info["promptId"], info["canRecheck"]), ("unresolved", None, False))
            with self.assertRaises(ValueError):
                self.recheck()
            with self.assertRaises(ValueError):
                self.execute()
        self.assertEqual([r[1] for r in self.calls], ["POST", "POST"])

    def test_timeout_resume_reuses_confirmed_id_and_port_without_workflow_or_model(self):
        self.jid = self.review(mode="agent")
        self.approve()
        with mock.patch.object(receipts, "poll", return_value=receipts.Receipt("unresolved", PROMPT_ID, "timeout")):
            with self.assertRaisesRegex(ValueError, "timeout"):
                self.execute()
        self.assertIsNone(self.core.job(self.jid)["output"])
        self.restart()
        self.path.unlink()
        self.assertTrue(jobs.info(self.core, self.jid)["canRecheck"])
        with mock.patch.dict(os.environ, RELAY_COMFY_PORT="12345"):
            self.recheck()
            self.execute()
        self.assertEqual([r[:2] for r in self.calls], [(8193, "POST"), (8193, "GET"), (8193, "GET")])
        self.assertEqual(len(self.core.desk.listing()), 1)
        self.assertEqual(self.studio.requests, [])

    def test_revocation_during_history_prevents_download_import_and_recheck_from_another_session(self):
        self.approve()
        self.after_history = lambda: self.core.sql("DELETE FROM sessions WHERE id=?", self.actor)
        with self.assertRaises(ValueError):
            self.execute()
        self.restart()
        with self.assertRaises(ValueError):
            self.recheck()
        other = self.core.auth("desktop", self.core.login("desktop", self.core.pin)["token"])["id"]
        with self.assertRaises(ValueError):
            jobs.recheck(self.core, self.jid, other)
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(self.core.desk.listing(), [])

    def test_publication_before_receipt_commit_reopens_the_only_copy_without_network(self):
        self.approve()
        publish = operations._publish
        def interrupt(src, dest):
            publish(src, dest)
            raise TimeoutError
        with mock.patch.object(operations, "_publish", side_effect=interrupt), self.assertRaises(ValueError):
            self.execute()
        op = self.receipt()
        self.assertEqual(op["state"], "publishing")
        self.assertEqual(self.core.desk.read(op["output"]), PNG)
        self.assertFalse(self.core.one("SELECT * FROM artifacts"))
        self.restart()
        self.recheck()
        with mock.patch.object(operations, "_publish", side_effect=AssertionError("duplicate publication")):
            self.assertEqual(self.execute()[1], op["output"])
        self.assertEqual(self.receipt()["state"], "saved")
        self.assertEqual(len(self.calls), 3)
        self.assertEqual(len(self.core.desk.listing()), 1)

    def test_existing_file_and_altered_or_deleted_saved_image_are_never_overwritten(self):
        self.core.update(self.jid, prompt="Please make an image of a blue fox at dawn, watercolor")
        self.approve()
        initial = self.core.desk.files / "Blue fox at dawn.png"
        initial.write_bytes(b"preexisting")
        _, name = self.execute()
        self.assertEqual(initial.read_bytes(), b"preexisting")
        self.assertEqual(name, "Blue fox at dawn (2).png")
        dest = self.core.desk.files / name
        self.assertEqual(dest.read_bytes(), PNG)
        initial.unlink()
        self.restart()
        self.recheck()
        self.assertEqual(self.execute()[1], name)
        before = len(self.calls)
        dest.write_bytes(b"changed")
        with self.assertRaises(ValueError):
            self.execute()
        self.assertEqual(dest.read_bytes(), b"changed")
        dest.unlink()
        with self.assertRaises(ValueError):
            self.execute()
        self.assertFalse(dest.exists())
        self.assertEqual(len(self.calls), before)
        self.assertEqual(sum(method == "POST" for _, method, _ in self.calls), 1)

    def test_descriptive_names_remain_bound_to_their_job_and_respect_reserved_receipts(self):
        self.approve()
        other = self.review()
        self.core.sql("""INSERT INTO comfy_jobs
            (job_id,actor,project,port,workflow,workflow_version,plan_hash,output_node,output,state)
            VALUES(?,?,'owner',8193,'test.json','a','b','9','Sample.png','publishing')""", other, self.actor)
        self.assertEqual(self.execute()[1], "Sample (2).png")
        job = self.core.job(self.jid)
        op = self.receipt()
        legacy = f"Relay-render-{self.jid}.png"
        self.assertEqual(jobs._verify_name(job, op | {"output":legacy}), legacy)
        for bad in ("Other.png", f"Relay-render-{other}.png", "Sample (1).png", "../Sample.png"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                jobs._verify_name(job, op | {"output":bad})

    def test_reused_queue_id_is_never_imported_into_a_second_job(self):
        self.approve()
        self.execute()
        self.jid = self.review()
        self.approve()
        with self.assertRaisesRegex(ValueError, "confirmed"):
            self.execute()
        self.assertIsNone(self.receipt()["prompt_id"])
        self.assertEqual(self.receipt()["state"], "unresolved")
        self.assertEqual(len(self.core.desk.listing()), 1)
        self.assertEqual(len(self.calls), 4)

    def test_wrong_prompt_or_output_node_does_not_receive_a_file(self):
        self.approve()
        image = receipts.RenderImage("result.png", "", "wrong", 0, sha256(PNG).hexdigest(), PNG)
        for prompt_id in ("other", PROMPT_ID):
            fake = receipts.Receipt("verified", prompt_id, "fake", image)
            with mock.patch.object(receipts, "poll", return_value=fake), self.assertRaises(ValueError):
                self.execute()
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.core.desk.listing(), [])
