"""Automatic ComfyUI through a temporary Relay profile and in-memory HTTP only."""
from hashlib import sha256
from http.client import RemoteDisconnected
import json
import os
from pathlib import Path
import re
import sqlite3
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase, mock

import comfy_receipts
import comfy_runtime as runtime
from comfy_auto import FILES, enrich_video_prompt
from gpu_queue import GPUQueue
from model import ORA, Studio
from relay import Relay
from tests.test_access import ScriptedStudio
from tests.test_vision_images import raster
from tests.test_comfy_auto import _info, _inputs
from tests.test_comfy_jobs import PNG, PROMPT, PROMPT_ID, Reply
from tests.test_comfy_receipts import structure


_ARGS = ["main.py","--listen","127.0.0.1","--port","8197","--disable-auto-launch",
         "--disable-all-custom-nodes","--offline","--disable-metadata","--lowvram"]
_STATS = {"system":{"comfyui_version":"0.45.0","argv":_ARGS},"devices":[]}


class ComfyStartupTests(TestCase):
    """No sockets, child processes, model files or wall-clock delays."""
    def setUp(self):
        self.base = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.app = self.base/"ComfyUI"
        self.python = self.app/"venv"/"Scripts"/"python.exe"
        self.python.parent.mkdir(parents=True)
        self.python.touch()
        self.enterContext(mock.patch.object(runtime,"root",return_value=self.app))
        windows = SimpleNamespace(name="nt",environ={"LOCALAPPDATA":str(self.base)},getenv=lambda name: "0")
        self.enterContext(mock.patch.object(runtime,"os",windows))
        self.enterContext(mock.patch.object(runtime,"_CHILDREN",{}))
        self.http = self.enterContext(mock.patch.object(runtime,"request"))
        self.process = self.enterContext(mock.patch.object(runtime,"subprocess"))
        self.launch = self.process.Popen
        self.child = self.launch.return_value
        self.child.poll.return_value = None
        self.clock = self.enterContext(mock.patch.object(runtime,"time"))
        self.now = 0
        self.clock.monotonic.side_effect = lambda: self.now
        self.clock.sleep.side_effect = self.sleep
        self.guard, self.stage = mock.Mock(), mock.Mock()

    def sleep(self,seconds):
        self.assertTrue(0<=seconds<=.6)
        self.now += seconds

    def test_movie_default_checks_both_local_files_without_starting_a_worker(self):
        import ltx_auto
        files = (("checkpoints",ltx_auto.CHECKPOINT,3),("text_encoders",ltx_auto.ENCODER,4))
        with mock.patch.object(ltx_auto,"DEFAULT_FILES",files):
            self.assertEqual(runtime.default_movie_quality(),"")
            for folder, name, size in files:
                path = self.app/"models"/folder/name
                path.parent.mkdir(parents=True)
                path.write_bytes(b"x"*(size-1))
                self.assertEqual(runtime.default_movie_quality(),"")
                path.write_bytes(b"x"*size)
            self.assertEqual(runtime.default_movie_quality(),"ltx")
            with mock.patch.object(runtime,"root",side_effect=PermissionError):
                self.assertEqual(runtime.default_movie_quality(),"")
            with mock.patch.object(runtime,"root",side_effect=ValueError):
                self.assertEqual(runtime.default_movie_quality(),"")
        self.http.assert_not_called()
        self.launch.assert_not_called()

    def ready(self):
        runtime.ready(self.guard,self.stage)
        for call in self.http.call_args_list:
            self.assertEqual(call.args,("/system_stats",))

    def test_windows_delayed_refusal_launches_one_local_worker_then_checks_until_ready(self):
        def probe(path,timeout):
            if self.http.call_count==1:
                self.now += 2.03
                if timeout<=2.03:
                    raise TimeoutError()
                raise ConnectionRefusedError()
            if self.http.call_count==2:
                raise TimeoutError()
            return _STATS
        self.http.side_effect = probe
        self.ready()
        self.assertEqual(self.http.call_count,3)
        self.launch.assert_called_once()
        opts = self.launch.call_args.kwargs
        self.assertEqual(opts["creationflags"],self.process.CREATE_NO_WINDOW)
        self.assertEqual(opts["cwd"],self.app)
        self.assertEqual(opts["env"]["HF_HUB_OFFLINE"],"1")
        self.assertEqual(opts["env"]["TRANSFORMERS_OFFLINE"],"1")
        args = self.launch.call_args.args[0]
        self.assertEqual(args[:4],[str(self.python),"-E","-s","-B"])
        self.assertEqual(args[4:4+len(_ARGS)],_ARGS)
        for name in ("input","output","temp","user"):
            path = Path(args[args.index("--"+name+"-directory")+1])
            self.assertTrue(path.is_dir() and path.is_relative_to(self.base))

    def test_unconfigured_comfyui_returns_actionable_offline_status(self):
        self.http.side_effect = ConnectionRefusedError
        with mock.patch.object(runtime,"root",side_effect=ValueError("Set the ComfyUI installation folder.")):
            with self.assertRaisesRegex(ValueError,"ComfyUI is offline on your PC"):
                self.ready()
        self.launch.assert_not_called()

    def test_slow_worker_rechecked_and_reused_without_start(self):
        self.http.side_effect = [TimeoutError(),_STATS]
        self.ready()
        self.assertEqual(self.http.call_count,2)
        self.launch.assert_not_called()

    def test_busy_or_disconnecting_listener_never_starts_another_process(self):
        for first,second in ((TimeoutError(),TimeoutError()),(RemoteDisconnected(),ConnectionRefusedError())):
            self.http.side_effect = [first,second]
            with self.assertRaisesRegex(ValueError,"connection to local ComfyUI"):
                self.ready()
        self.launch.assert_not_called()

    def test_startup_timeout_reuses_living_child_until_it_exits(self):
        self.http.side_effect = ConnectionRefusedError()
        with mock.patch.object(runtime,"_START_SECONDS",2), self.assertRaisesRegex(ValueError,"starting"):
            self.ready()
        self.assertAlmostEqual(self.now,2)
        self.launch.assert_called_once()
        self.http.side_effect = [ConnectionRefusedError(),_STATS]
        self.ready()
        self.launch.assert_called_once()
        self.child.poll.return_value = 1
        self.http.side_effect = [ConnectionRefusedError()]
        with self.assertRaisesRegex(ValueError,"exited"):
            self.ready()
        self.assertEqual(self.launch.call_count,2)

    def test_cancel_after_launch_does_not_duplicate_or_kill_the_child(self):
        self.http.side_effect = [ConnectionRefusedError(),ConnectionRefusedError(),_STATS]
        self.child.poll.side_effect = [None,None]
        self.launch.side_effect = lambda *a,**kw: self.child
        def guard():
            if self.launch.called:
                raise ValueError("cancelled")
        with self.assertRaisesRegex(ValueError,"cancelled"):
            runtime.ready(guard,self.stage)
        self.ready()
        self.launch.assert_called_once()
        self.child.kill.assert_not_called()
        self.child.terminate.assert_not_called()

    def test_offline_before_probe_makes_no_request(self):
        with mock.patch.object(runtime.os,"getenv",return_value="1"), self.assertRaisesRegex(ValueError,"offline"):
            self.ready()
        self.launch.assert_not_called()
        self.http.assert_not_called()

    def test_port_collision_or_network_listener_rejected_before_upload(self):
        for args in ([],_ARGS+["--whitelist-custom-nodes","Demo"],_ARGS+["--listen=0.0.0.0"],
                     [a for a in _ARGS if a!="--offline"],[a for a in _ARGS if a!="--disable-metadata"]):
            self.http.return_value = {"system":{"comfyui_version":"test","argv":args}}
            with self.assertRaisesRegex(ValueError,"automatic port"):
                self.ready()
        self.http.return_value = {}
        with self.assertRaisesRegex(ValueError,"automatic port"):
            self.ready()
        self.launch.assert_not_called()


class IdleComfyReleaseTests(TestCase):
    """Use a mock connection even if the real PC has a running ComfyUI worker."""
    def setUp(self):
        base = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.enterContext(mock.patch.dict(os.environ,LOCALAPPDATA=str(base),RELAY_OFFLINE="0",
                                          RELAY_COMFY_AUTO_PORT="8197"))
        self.open = self.enterContext(mock.patch.object(runtime,"HTTPConnection"))
        self.conn = self.open.return_value
        process = self.enterContext(mock.patch.object(runtime,"_launch"))
        self.addCleanup(process.assert_not_called)
        self.args = _ARGS.copy()
        for name in ("user","input","output","temp"):
            folder = base/"RelayDevelopment"/"ComfyRuntime"/name
            folder.mkdir(parents=True)
            self.args.extend(["--"+name+"-directory",str(folder)])
        self.stats = {"system":{"comfyui_version":"0.45.0","argv":self.args}}
        self.idle = {"exec_info":{"queue_remaining":0}}

    def test_releases_only_after_both_checks_on_one_non_reconnecting_connection(self):
        self.conn.getresponse.side_effect = [Reply(self.stats),Reply(self.idle),Reply(b"")]
        self.assertTrue(runtime.release_idle())
        self.open.assert_called_once_with("127.0.0.1",8197,timeout=mock.ANY)
        self.conn.connect.assert_called_once_with()
        self.assertEqual(self.conn.auto_open,0)
        self.conn.close.assert_called_once()
        calls = self.conn.request.call_args_list
        self.assertEqual([c.args[:2] for c in calls],
                         [("GET","/system_stats"),("GET","/prompt"),("POST","/free")])
        self.assertEqual(json.loads(calls[-1].args[2]),{"unload_models":True,"free_memory":True})

    def test_does_not_create_missing_folders_or_contact_an_offline_or_starting_worker(self):
        with mock.patch.dict(os.environ,RELAY_OFFLINE="1"):
            self.assertFalse(runtime.release_idle())
        with runtime._STARTING:
            self.assertFalse(runtime.release_idle())
        missing = Path(self.args[-1])
        missing.rmdir()
        self.assertFalse(runtime.release_idle())
        self.assertFalse(missing.exists())
        self.open.assert_not_called()

    def test_rejects_another_local_worker_or_modified_directory_or_flags(self):
        for args in (_ARGS,self.args+["--whitelist-custom-nodes","Demo"],self.args[:-1]+["other"],
                     [a for a in self.args if a!="--offline"],
                     ["0.0.0.0" if a=="127.0.0.1" else a for a in self.args]):
            self.conn.reset_mock()
            self.conn.getresponse.side_effect = [Reply({"system":{"comfyui_version":"0.45.0","argv":args}})]
            self.assertFalse(runtime.release_idle())
            self.conn.request.assert_called_once()
            self.assertEqual(self.conn.request.call_args.args[:2],("GET","/system_stats"))

    def test_busy_or_unverifiable_queue_and_disconnect_never_trigger_a_release(self):
        for reply in (Reply({}),Reply({"exec_info":None}),RemoteDisconnected(),
                      *(Reply({"exec_info":{"queue_remaining":n}}) for n in (1,-1,None,False,"0",0.0))):
            self.conn.reset_mock()
            self.conn.getresponse.side_effect = [Reply(self.stats),reply]
            self.assertFalse(runtime.release_idle())
            self.assertEqual([c.args[0] for c in self.conn.request.call_args_list],["GET","GET"])
            self.conn.close.assert_called_once()

    def test_refusals_and_uncertain_release_are_not_retried(self):
        self.conn.connect.side_effect = ConnectionRefusedError()
        self.assertFalse(runtime.release_idle())
        self.conn.request.assert_not_called()
        self.conn.connect.side_effect = None
        refused = Reply(b"")
        refused.status = 403
        for reply in (refused,Reply({"error":"busy"}),TimeoutError()):
            self.conn.reset_mock()
            self.conn.getresponse.side_effect = [Reply(self.stats),Reply(self.idle),reply]
            self.assertFalse(runtime.release_idle())
            self.assertEqual([c.args[0] for c in self.conn.request.call_args_list],["GET","GET","POST"])
            self.conn.connect.assert_called_once()


class MediaVRAMTests(TestCase):
    def test_verified_high_end_worker_stays_warm_until_memory_is_tight(self):
        self.studio.hardware_limits = {"warm":True,"reserve":4096}
        with mock.patch.object(runtime,"has_vram_headroom",return_value=True):
            with runtime.media_vram(self.studio,lambda:False,lambda _:None,release=self.release,
                                    required_mib=7168,kind="comfy"):
                pass
            with runtime.resume_model(self.studio,None):
                self.release.assert_not_called()
        with mock.patch.object(runtime,"has_vram_headroom",return_value=False):
            with runtime.resume_model(self.studio,None):
                self.release.assert_called_once()
        self.assertTrue(self.loaded)

    def test_next_chat_waits_for_pending_media_release(self):
        self.release.side_effect = [False,False,True]
        with self.queue.reserve("render","comfy"):
            self.assertFalse(self.loaded)
        queue = GPUQueue(preflight=lambda lease,stage:runtime.resume_model(self.studio,stage,lease=lease))
        with mock.patch.object(runtime.time,"sleep"):
            with queue.reserve("chat","chat"):
                self.assertTrue(self.loaded)
        self.assertEqual(self.release.call_count,3)

    def test_render_keeps_resident_model_with_verified_headroom(self):
        with mock.patch.object(runtime,"has_vram_headroom",return_value=True):
            with runtime.media_vram(self.studio,lambda:False,lambda _:None,required_mib=7168,release=self.release):
                self.assertTrue(self.loaded)
        self.assertEqual(self.events, ["release"])

    def setUp(self):
        self.studio = Studio()
        self.studio.offline = False
        self.manage = self.enterContext(mock.patch.object(self.studio,"_model_management"))
        self.name = ORA
        self.config = {"context_length":8192, "flash_attention":True}
        self.loaded = True
        self.events = []
        self.manage.side_effect = self.manage_model
        self.release = mock.Mock(side_effect=lambda: self.events.append("release") or True)
        self.queue = GPUQueue(preflight=lambda lease, stage: runtime.media_vram(
            self.studio, lease.cancelled, stage or (lambda message: None), release=self.release))

    def manage_model(self, action="", payload=None, timeout=5):
        if action == "/unload":
            self.assertEqual(payload, {"instance_id":self.name})
            self.events.append("unload")
            self.loaded = False
            return {"instance_id":self.name}
        if action == "/load":
            self.assertEqual(payload, {"model":self.name, **self.config})
            self.events.append("restore")
            self.loaded = True
            return {"status":"loaded", "instance_id":self.name}
        instances = [{"id":self.name, "config":self.config}] if self.loaded else []
        return {"models":[{"key":self.name, "loaded_instances":instances}]}

    def test_restores_original_settings_after_release_even_when_render_fails(self):
        with self.assertRaisesRegex(ValueError, "render failed"):
            with self.queue.reserve("render", "comfy"):
                self.assertFalse(self.loaded)
                self.events.append("render")
                raise ValueError("render failed")
        self.assertTrue(self.loaded)
        self.assertEqual(self.events, ["unload", "render", "release", "restore"])

    def test_refuses_to_unload_while_studio_is_active(self):
        self.studio.active = object()
        with self.assertRaisesRegex(ValueError, "request to finish"):
            with self.queue.reserve("render", "comfy"):
                self.fail("A render started while LM Studio was active.")
        self.manage.assert_not_called()

    def test_uncertain_unload_reconciles_before_reloading(self):
        def timeout_after_unload(action="", payload=None, timeout=5):
            result = self.manage_model(action, payload, timeout)
            if action == "/unload":
                raise TimeoutError()
            return result

        self.manage.side_effect = timeout_after_unload
        with self.assertRaises(TimeoutError), self.queue.reserve("render", "comfy"):
            self.fail("A render started after an unconfirmed unload.")
        self.assertTrue(self.loaded)
        self.release.assert_not_called()
        self.assertEqual(self.events, ["unload", "restore"])

    def test_failed_media_release_defers_reload_until_the_next_reservation(self):
        self.release.side_effect = None
        self.release.return_value = False
        with self.queue.reserve("render", "comfy"):
            self.assertFalse(self.loaded)
        self.assertEqual(self.events, ["unload"])
        queue = GPUQueue(preflight=lambda lease, stage: runtime.resume_model(self.studio,stage))
        with self.assertRaisesRegex(ValueError, "release is unverified"), queue.reserve("chat","chat"):
            self.fail("A model request started before media GPU memory cleared.")
        self.release.return_value = True
        with queue.reserve("chat","chat"):
            self.assertTrue(self.loaded)
        self.assertEqual(self.events, ["unload", "restore"])

    def test_comfy_release_waits_for_cuda_allocations_to_clear(self):
        stats = {"system":{"comfyui_version":"test"}}
        busy = {"devices":[{"type":"cuda","torch_vram_total":4096,"torch_vram_free":0}]}
        free = {"devices":[{"type":"cuda","torch_vram_total":4096,"torch_vram_free":4096}]}
        queue = {"exec_info":{"queue_remaining":0}}
        with (mock.patch.dict(os.environ,RELAY_OFFLINE="0",RELAY_COMFY_AUTO_PORT="8197"),
              mock.patch.object(runtime,"HTTPConnection") as dial,
              mock.patch.object(runtime,"_exchange",side_effect=[stats,queue,{},busy,free,queue]) as exchange,
              mock.patch.object(runtime.time,"sleep")):
            self.assertTrue(runtime.release_render(8188))
        self.assertEqual([call.args[1] for call in exchange.call_args_list],
                         ["/system_stats","/prompt","/free","/system_stats","/system_stats","/prompt"])
        self.assertEqual(dial.return_value.auto_open,0)

    def test_persistent_allocation_stops_only_the_verified_idle_managed_worker(self):
        queue = {"exec_info":{"queue_remaining":0}}
        retained = {"devices":[{"type":"cuda","torch_vram_total":64,"torch_vram_free":55}]}
        args = ["main.py","--listen","127.0.0.1","--disable-all-custom-nodes","--offline","--disable-metadata"]
        stats = {"system":{"comfyui_version":"test","argv":args}}
        for managed, probes, outcome in (
            (True, [ConnectionRefusedError], True),
            (True, [ConnectionResetError, ConnectionRefusedError], True),
            (True, [ConnectionResetError, None], False),
            (True, [TimeoutError, TimeoutError], False),
            (False, [], False),
        ):
            with self.subTest(managed=managed, probes=probes):
                child = mock.Mock()
                child.poll.return_value = None
                children = {8197:child} if managed else {}
                with (mock.patch.dict(os.environ,RELAY_OFFLINE="0",RELAY_COMFY_AUTO_PORT="8197"),
                      mock.patch.object(runtime,"_CHILDREN",children),
                      mock.patch.object(runtime,"_runtime_args",return_value=args),
                      mock.patch.object(runtime,"HTTPConnection"),
                      mock.patch.object(runtime,"_exchange",side_effect=[stats,queue,{},retained,queue]),
                      mock.patch.object(runtime.time,"monotonic",side_effect=[0,6]),
                      mock.patch.object(runtime.time,"sleep"),
                      mock.patch.object(runtime,"_probe",side_effect=probes) as probe):
                    self.assertIs(runtime.release_render(8197), outcome)
                self.assertEqual(child.terminate.call_count, int(managed))
                self.assertEqual(child.wait.call_count, int(managed))
                self.assertEqual(probe.call_count, len(probes))

    def test_managed_worker_is_preserved_if_the_queue_stops_being_idle(self):
        child = mock.Mock()
        child.poll.return_value = None
        args = ["main.py","--listen","127.0.0.1","--disable-all-custom-nodes","--offline","--disable-metadata"]
        stats = {"system":{"comfyui_version":"test","argv":args}}
        queue = {"exec_info":{"queue_remaining":0}}
        busy = {"exec_info":{"queue_remaining":1}}
        retained = {"devices":[{"type":"cuda","torch_vram_total":64,"torch_vram_free":55}]}
        with (mock.patch.dict(os.environ,RELAY_OFFLINE="0",RELAY_COMFY_AUTO_PORT="8197"),
              mock.patch.object(runtime,"_CHILDREN",{8197:child}),
              mock.patch.object(runtime,"_runtime_args",return_value=args),
              mock.patch.object(runtime,"HTTPConnection"),
              mock.patch.object(runtime,"_exchange",side_effect=[stats,queue,{},retained,busy]),
              mock.patch.object(runtime.time,"monotonic",side_effect=[0,6])):
            self.assertFalse(runtime.release_render(8197))
        child.terminate.assert_not_called()


class AutomaticComfyTests(TestCase):
    def setUp(self):
        base = Path(self.enterContext(TemporaryDirectory())).resolve(strict=True)
        self.profile, self.comfy = base/"profile", base/"ComfyUI"
        (self.comfy/"models").mkdir(parents=True)
        (self.comfy/"main.py").touch()
        self.enterContext(mock.patch.dict(os.environ,LOCALAPPDATA=str(base),RELAY_OFFLINE="0",
                                          RELAY_COMFY_ROOT=str(self.comfy),RELAY_COMFY_AUTO_PORT="8197"))
        for module in ("comfy_jobs","comfy_runtime","comfy_receipts"):
            self.enterContext(mock.patch(module+".HTTPConnection",side_effect=self.connect))
        if os.name!="nt":
            # Installation discovery needs an absolute Windows drive path.
            self.enterContext(mock.patch("comfy_runtime.root",return_value=self.comfy))
        self.launch = self.enterContext(mock.patch("comfy_runtime.subprocess"))
        self.ensure = self.enterContext(mock.patch("comfy_assets.ensure"))
        self.studio = ScriptedStudio()
        self.restart()
        self.addCleanup(lambda: self.core.close())
        self.owner = self.core.auth("desktop",self.core.login("desktop",self.core.pin)["token"])
        self.calls, self.info = [], _info()
        self.on_post = None

    def restart(self):
        if hasattr(self,"core"):
            self.core.close()
        self.core = Relay(self.profile,self.studio)
        self.core.persist("model","")

    def api(self,route,**args):
        return self.core.dispatch(route,args,"desktop",self.owner)

    def submit(self,kind="image",files=None,seconds=None):
        self.option = "auto-"+kind
        self.frames = (seconds or 5)*16 if kind in ("video","animate") and seconds!=1 else 17
        data = dict(mode="comfy",option=self.option,prompt=PROMPT,files=files or [],requestId="a"*32)
        if seconds is not None:
            data["videoSeconds"] = seconds
        self.req = self.api("submit",**data)
        self.assertEqual(self.api("submit",**data),self.req)
        self.jid = self.req["id"]
        row = self.message()
        self.assertEqual(row["state"],"queued")
        self.assertFalse(row.get("plan"))
        self.assertFalse(row.get("comfyReceipt"))
        self.assertEqual(self.calls,[])

    def message(self):
        rows = self.api("thread",topic=self.req["topic"])["messages"]
        self.assertEqual(len(rows),1)
        return rows[0]

    def process(self,expected="done"):
        self.assertTrue(self.core.process_one())
        row = self.message()
        self.assertEqual(row["state"],expected,row.get("error"))
        self.assertFalse(self.core.process_one())
        self.assertFalse(self.core.gpu.status()["busy"])
        self.assertEqual(self.studio.requests,[])
        self.launch.Popen.assert_not_called()
        if expected=="done":
            receipt = row["comfyReceipt"]
            self.assertEqual((receipt["state"],receipt["promptId"],receipt["workflow"]),
                             ("saved",PROMPT_ID,self.option))
            self.assertEqual(receipt["workflowVersion"],self.binding)
            self.assertEqual(receipt["seed"],self.seed)
            self.assertIn(self.seed,row["answer"])
            self.assertEqual(row["output"],receipt["output"])
            expected = "Synthetic local image.png" if self.option=="auto-image" else "Relay-render-"+self.jid+self.extension
            self.assertEqual(row["output"],expected)
            self.assertEqual(self.core.desk.read(row["output"]),self.result)
            self.assertEqual(self.core.one("SELECT project,sha256 FROM artifacts WHERE name=?",row["output"]),
                             dict(project="owner",sha256=sha256(self.result).hexdigest()))
        return row

    def connect(self,host,port,timeout):
        self.assertEqual((host,port),("127.0.0.1",8197))
        self.assertTrue(0<timeout<=20)
        conn = mock.Mock()
        def request(method,path,body=None,headers=None):
            self.assertFalse(self.core.lock._is_owned(),"Stop must be available during HTTP")
            self.assertTrue(self.core.gpu.status()["busy"])
            self.calls.append(path)
            conn.getresponse.return_value = Reply(self.reply(method,path,body,headers))
        conn.request.side_effect = request
        return conn

    def reply(self,method,path,body,headers):
        self.assertEqual(method,"POST" if path in ("/prompt","/upload/image") else "GET")
        if path=="/system_stats":
            return _STATS
        if path=="/object_info":
            return self.info
        if path=="/upload/image":
            self.assertTrue(headers["Content-Type"].startswith("multipart/form-data; boundary="))
            head, data = body.split(b"\r\n\r\n",1)
            self.assertTrue(data.startswith(b"\x89PNG\r\n\x1a\n"))
            self.upload = re.search(rb'filename="(Relay_[0-9a-f]{32}\.png)"',head)[1].decode()
            self.info["LoadImage"]["input"]["required"]["image"][0].append(self.upload)
            return dict(name=self.upload,type="input",subfolder="")
        if path=="/prompt":
            self.graph = json.loads(body)["prompt"]
            expected_prompt = PROMPT if self.option == "auto-image" else enrich_video_prompt(PROMPT)
            self.assertEqual(_inputs(self.graph,"CLIPTextEncode")[0]["text"], expected_prompt)
            self.binding = sha256(body).hexdigest()
            self.seed = str(_inputs(self.graph,"KSamplerAdvanced")[-1]["noise_seed"])
            db = sqlite3.connect(self.profile/"relay.sqlite3")
            try:
                claim = db.execute("""SELECT state,port,workflow,plan_hash,seed FROM comfy_jobs
                                      WHERE job_id=?""",(self.jid,)).fetchone()
                self.assertEqual(claim,("submitting",8197,self.option,self.binding,self.seed))
            finally:
                db.close()
            if self.on_post:
                self.on_post()
            return dict(prompt_id=PROMPT_ID)
        if path=="/history/"+PROMPT_ID:
            self.assertEqual(self.core.one("SELECT prompt_id FROM comfy_jobs WHERE job_id=?",self.jid),
                             dict(prompt_id=PROMPT_ID))
            video = self.option!="auto-image"
            self.extension = ".mp4" if video else ".png"
            self.result = structure(frames=self.frames) if video else PNG
            output = {"images":[dict(filename="Relay_00001_"+self.extension,type="output",subfolder="")]}
            if video:
                output["animated"] = [True]
            return {PROMPT_ID:dict(prompt=[0,PROMPT_ID,self.graph,{},["90"]],outputs={"90":output},
                                   status=dict(status_str="success",completed=True))}
        self.assertEqual(path,"/view?filename=Relay_00001_"+self.extension+"&subfolder=&type=output")
        return self.result

    def test_image_runs_directly_without_template_model_review_or_download(self):
        self.submit()
        self.process()
        self.assertEqual(self.graph["90"]["class_type"],"SaveImage")
        self.assertEqual(self.calls[:3],["/system_stats","/object_info","/prompt"])
        self.assertEqual(len(self.calls),5)
        self.ensure.assert_not_called()
        with self.assertRaises(ValueError):
            self.api("action",action="retry",id=self.jid)

    def test_automatic_image_eviction_surrounds_the_submitted_render(self):
        media = MediaVRAMTests()
        self.addCleanup(media.doCleanups)
        media.setUp()
        self.core.studio = media.studio
        self.submit()
        self.on_post = lambda: self.assertFalse(media.loaded)
        with (mock.patch.object(runtime,"release_render",side_effect=lambda number: media.release()),
              mock.patch.object(runtime,"has_vram_headroom",return_value=False)):
            self.process()
        self.assertTrue(media.loaded)
        self.assertEqual(media.events,["unload","release","restore"])

    def test_movie_frame_and_motion_keep_receipt_bindings_without_publishing_intermediates(self):
        args = (lambda:None,lambda stage:None,lambda:False)
        with self.core.gpu.reserve("test-movie","render",cancelled=args[2]):
            still = runtime.prepare_still(self.core,PROMPT,*args)
            motion = runtime.prepare_motion(self.core,PROMPT,PNG,*args)
            self.assertEqual(self.calls,["/system_stats","/object_info","/system_stats","/upload/image",
                                         "/object_info"])
            self.assertEqual(_inputs(motion[0],"LoadImage"),[{"image":self.upload}])
            self.assertEqual(_inputs(motion[0],"WanImageToVideo")[0]["length"],81)
            for (graph,seed),seconds in ((still,None),(motion,5)):
                video = seconds is not None
                raw = structure(frames=80) if video else PNG
                output = {"images":[dict(filename="Relay_00001_"+(".mp4" if video else ".png"),
                                         subfolder="",type="output")]}
                if video:
                    output["animated"] = [True]
                entry = dict(prompt=[0,PROMPT_ID,graph,{},["90"]],outputs={"90":output},
                             status=dict(status_str="success",completed=True))
                with mock.patch.object(self,"reply",side_effect=[{PROMPT_ID:entry},raw]):
                    receipt = comfy_receipts.check_once(PROMPT_ID,port=8197,video=video,seconds=seconds)
                self.assertEqual(receipt.state,"verified")
                self.assertEqual((receipt.image.node_id,receipt.image.seed),("90",seed))
                self.assertEqual(receipt.image.graph_hash,sha256(json.dumps({"prompt":graph}).encode()).hexdigest())
        self.assertFalse(self.core.desk.listing())
        self.ensure.assert_not_called()
        self.launch.Popen.assert_not_called()

    def test_movie_reference_rejects_bad_png_and_checks_stop_before_upload(self):
        with self.core.gpu.reserve("test-movie","render",cancelled=lambda:False):
            with self.assertRaises(ValueError):
                runtime.prepare_motion(self.core,PROMPT,PNG[:-2],lambda:None,mock.Mock(),lambda:False)
            guard = mock.Mock(side_effect=[None,None,ValueError("stopped")])
            with self.assertRaisesRegex(ValueError,"stopped"):
                runtime.prepare_motion(self.core,PROMPT,PNG,guard,mock.Mock(),lambda:True)
        self.assertEqual(self.calls,["/system_stats","/system_stats"])

    def test_named_auto_image_supports_thumbnail_and_verified_mask_without_another_render(self):
        self.submit()
        row = self.process()
        calls = list(self.calls)
        self.assertTrue(self.api("thumbnail", name=row["output"])["src"].startswith("data:image/"))
        source = self.api("image_mask", op="source", id=self.jid)
        self.assertEqual(source["source"], "Synthetic local image.png")
        self.assertEqual(source["sourceSha256"], sha256(PNG).hexdigest())
        result = self.api("image_mask", op="save", id=self.jid, sourceSha256=source["sourceSha256"],
                          color="#123456", rect=dict(x=1, y=1, width=3, height=2, sourceWidth=8, sourceHeight=4))
        self.assertTrue(result["verified"])
        self.assertEqual(self.core.desk.read(row["output"]), PNG)
        self.assertEqual(self.calls, calls)

    def test_five_second_video_survives_restart_and_receipt_binds_timed_graph(self):
        self.submit("video",seconds=5)
        self.assertEqual(self.core.job(self.jid)["context"]["videoSeconds"],5)
        self.restart()
        row = self.process()
        self.assertEqual(row["videoSeconds"],5)
        self.assertEqual(_inputs(self.graph,"EmptyHunyuanLatentVideo")[0]["length"],81)
        self.assertEqual(_inputs(self.graph,"ImageFromBatch")[0]["length"],80)
        self.assertEqual(self.calls.count("/prompt"),1)
        self.ensure.assert_not_called()

    def test_ten_second_animation_keeps_uploaded_first_frame_and_duration(self):
        name = self.core.upload("original.png",PNG,"owner")
        self.submit("animate",[name],seconds=10)
        row = self.process()
        self.assertEqual(row["videoSeconds"],10)
        self.assertEqual(_inputs(self.graph,"WanImageToVideo")[0]["length"],161)
        self.assertEqual(_inputs(self.graph,"ImageFromBatch")[0]["length"],160)
        self.assertEqual(_inputs(self.graph,"CreateVideo")[0]["fps"],16)
        self.assertEqual(self.calls.count("/upload/image"),1)
        self.assertEqual(self.calls.count("/prompt"),1)
        self.assertEqual(self.core.desk.read(name),PNG)

    def test_damaged_duration_stops_before_worker_probe_or_frame_upload(self):
        job = {"option":"auto-animate","context":{"videoSeconds":True},"files":["image.png"]}
        with self.assertRaisesRegex(ValueError,"seconds"):
            runtime.prepare(self.core,job,lambda:None,lambda stage:None,lambda:False)
        self.assertEqual(self.calls,[])
        self.launch.Popen.assert_not_called()
        self.ensure.assert_not_called()

    def test_metadata_disconnect_reports_comfyui_instead_of_a_drive_or_model_failure(self):
        self.submit()
        with mock.patch.object(self,"reply",side_effect=[_STATS,RemoteDisconnected()]):
            row = self.process("failed")
        self.assertIn("local ComfyUI",row["error"])
        self.assertFalse(row.get("comfyReceipt"))
        self.assertEqual(self.calls,["/system_stats","/object_info"])

    def test_disconnected_upload_never_repeats_or_submits_a_render(self):
        name = self.core.upload("original.png",PNG,"owner")
        self.submit("animate",[name])
        with mock.patch.object(self,"reply",side_effect=[_STATS,TimeoutError()]):
            row = self.process("failed")
        self.assertIn("local ComfyUI",row["error"])
        self.assertEqual(self.calls,["/system_stats","/upload/image"])
        self.assertEqual(self.core.desk.read(name),PNG)
        self.assertFalse(row.get("comfyReceipt"))

    def test_video_rechecks_only_missing_models_once_then_uses_the_listed_nested_path(self):
        vaes = self.info["VAELoader"]["input"]["required"]["vae_name"][0]
        vaes.clear()
        def available(root,roles,stage,cancelled):
            self.assertEqual((root,roles),(self.comfy,("vae",)))
            self.assertFalse(cancelled())
            vaes.append("local\\wan\\"+FILES["vae"])
            return {"vae":vaes[0]}
        self.ensure.side_effect = available
        self.submit("video")
        self.process()
        self.ensure.assert_called_once()
        self.assertEqual(self.calls[:4],["/system_stats","/object_info","/object_info","/prompt"])
        self.assertEqual(self.graph["90"]["class_type"],"SaveVideo")
        self.assertEqual(_inputs(self.graph,"VAELoader")[0]["vae_name"],vaes[0])

    def test_no_repeated_setup_or_submission_when_models_remain_unavailable(self):
        self.info["UNETLoader"]["input"]["required"]["unet_name"][0].clear()
        self.submit("video")
        row = self.process("failed")
        self.ensure.assert_called_once()
        self.assertEqual(self.ensure.call_args.args[1],("t2v_high","t2v_low"))
        self.assertEqual(self.calls,["/system_stats","/object_info","/object_info"])
        self.assertFalse(row.get("comfyReceipt"))
        self.assertFalse(self.core.desk.listing())

    def test_stop_during_model_setup_never_submits_even_if_setup_returns_late(self):
        self.info["CLIPLoader"]["input"]["required"]["clip_name"][0].clear()
        def interrupted(root,roles,stage,cancelled):
            self.assertEqual(roles,("text",))
            self.api("action",action="cancel",id=self.jid)
            self.assertTrue(cancelled())
            self.info = _info()
        self.ensure.side_effect = interrupted
        self.submit("video")
        row = self.process("cancelled")
        self.ensure.assert_called_once()
        self.assertEqual(self.calls,["/system_stats","/object_info"])
        self.assertFalse(row.get("comfyReceipt"))

    def test_invalid_starting_image_requests_rejected_before_any_work(self):
        name = self.core.upload("still.png",PNG,"owner")
        for option,files in (("auto-image",[name]),("auto-video",[name]),("auto-animate",[name,name]),
                             ("auto-animate",["note.txt"])):
            with self.subTest(option=option,files=files), self.assertRaises(ValueError):
                self.api("submit",mode="comfy",option=option,prompt=PROMPT,files=files)
        self.assertFalse(self.core.process_one())
        self.assertEqual(self.calls,[])

    def test_delete_render_keeps_receipt_and_cannot_repost_or_revive_download(self):
        self.submit("video",seconds=5)
        saved=self.process()
        name=saved["output"]
        media=next(f for f in self.api("home")["files"] if f["name"]==name)
        self.api("delete_media",name=name,version=media["mediaVersion"])
        self.assertFalse((self.core.desk.files/name).exists())
        self.restart()
        row=self.message()
        self.assertTrue(row["removedMedia"])
        self.assertFalse(row.get("output") or row.get("comfyReceipt"))
        self.assertEqual(self.api("submit",mode="comfy",option="auto-video",prompt=PROMPT,files=[],
                                  videoSeconds=5,requestId="a"*32),self.req)
        self.assertFalse(self.core.process_one())
        self.assertEqual(self.calls.count("/prompt"),1)
        self.assertEqual(self.core.one("SELECT state FROM comfy_jobs WHERE job_id=?",self.jid)["state"],"saved")

    def test_stop_during_post_keeps_id_retry_after_restart_never_reuploads_or_resubmits(self):
        name = self.core.upload("original.png",PNG,"owner")
        self.submit("animate",[name])
        self.on_post = lambda: self.api("action",action="cancel",id=self.jid)
        row = self.process("cancelled")
        self.assertEqual(_inputs(self.graph,"LoadImage"),[dict(image=self.upload)])
        self.assertNotIn(name,json.dumps(self.graph))
        self.assertEqual(row["comfyReceipt"]["promptId"],PROMPT_ID)
        self.assertTrue(row["comfyReceipt"]["canRecheck"])
        self.assertEqual(self.calls,["/system_stats","/upload/image","/object_info","/prompt"])
        self.assertEqual(self.core.desk.read(name),PNG)
        self.restart()
        os.environ["RELAY_COMFY_AUTO_PORT"] = "9123"
        self.assertEqual(self.api("action",action="retry",id=self.jid),self.req)
        self.process()
        self.assertEqual(self.calls[4:],["/history/"+PROMPT_ID,"/view?filename=Relay_00001_.mp4&subfolder=&type=output"])
        self.assertEqual(self.core.desk.read(name),PNG)
        self.assertEqual(len(self.core.desk.listing()),2)
        self.ensure.assert_not_called()

    def test_uncertain_submission_never_repeats_even_after_restart(self):
        self.submit("video")
        self.on_post = mock.Mock(side_effect=TimeoutError())
        row = self.process("failed")
        self.assertEqual(row["comfyReceipt"]["state"],"unresolved")
        self.assertFalse(row["comfyReceipt"]["canRecheck"])
        self.restart()
        with self.assertRaises(ValueError):
            self.api("action",action="retry",id=self.jid)
        self.assertFalse(self.core.process_one())
        self.assertEqual(self.calls,["/system_stats","/object_info","/prompt"])

    def test_replaced_starting_frame_stops_before_upload_or_job_submission(self):
        name = self.core.upload("original.png",PNG,"owner")
        self.submit("animate",[name])
        changed = raster(color=(0,1,2))
        (self.core.desk.files/name).write_bytes(changed)
        row = self.process("failed")
        self.assertIn("changed",row["error"])
        self.assertFalse(row.get("comfyReceipt"))
        self.assertEqual(self.core.desk.read(name),changed)
        self.assertNotIn("/upload/image",self.calls)
        self.assertNotIn("/prompt",self.calls)
        self.ensure.assert_not_called()
