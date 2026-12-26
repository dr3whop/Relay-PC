"""Offline runtime boundaries with a local test server and simulated model."""
import io
import json
import os
import tempfile
import unittest
from unittest import mock

from tests import test_relay
from desk import extract
from relay import Relay
from model import Studio
from vision_models import select_vision
from voice_service import editor_model


class OfflineTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(mock.patch.dict(os.environ, RELAY_OFFLINE="1", RELAY_OFFLINE_MODELS='["local"]',
                                          RELAY_LM_PORT="9000"))
        self.folder=self.enterContext(tempfile.TemporaryDirectory())

    def start(self):
        app=Relay(self.folder)
        self.addCleanup(app.close)
        self.session(app)
        return app

    def session(self,app):
        token=app.login("desktop",app.pin)["token"]
        session=app.auth("desktop",token)
        self.send=lambda name,**data: app.dispatch(name,data,"desktop",session)
        app.persist("model","local")

    def test_approved_loopback_and_kit_models_only(self):
        studio=Studio(9000)
        self.assertEqual(studio.port,1234)
        with mock.patch("model.HTTPConnection") as connection:
            with self.assertRaisesRegex(ValueError,"offline"):
                studio.http("/v1/other")
            connection.assert_not_called()
            connection.return_value.getresponse.return_value.status=200
            studio.http("/api/v1/models")
            connection.assert_called_once_with("127.0.0.1",1234,timeout=5)
            studio.port=8188
            with self.assertRaisesRegex(ValueError,"offline"):
                studio.http("/api/v1/models")
        studio=Studio()
        rows=[dict(key="local",type="llm",format="gguf",loaded_instances=[{"id":"alias"}],
                   capabilities={"vision":True})]
        rows.append({**rows[0],"key":"outside-kit"})
        def request(route,*args,**kwargs):
            self.assertEqual(route,"/api/v1/models")
            return mock.Mock(),io.BytesIO(json.dumps({"models":rows}).encode())
        with mock.patch.object(studio,"http",side_effect=request), mock.patch("vision_models._load_gemma") as load, \
                mock.patch("subprocess.run") as cli:
            self.assertEqual(studio.models(),["local"])
            self.assertEqual(select_vision(studio,"local","",lambda *_:None),"alias")
            self.assertEqual(editor_model(studio,"local"),"local")
            with self.assertRaisesRegex(ValueError,"offline kit"):
                studio.generate("outside-kit",[],[],None,lambda:False)
            rows[0]["loaded_instances"]=[]
            with self.assertRaisesRegex(ValueError,"offline kit"):
                studio.generate("local",[],[],None,lambda:False)
            with self.assertRaisesRegex(ValueError,"vision"):
                select_vision(studio,"local","",lambda *_:None)
            cli.assert_not_called()
            load.assert_not_called()

    def test_phone_pair_and_existing_remote_session_blocked(self):
        server=test_relay.HTTPTests()
        server.setUp()
        self.addCleanup(server.doCleanups)
        url="https://relay.demo-network.ts.net"
        status,home=server.post("home",{},server.pc)
        self.assertEqual(status,200)
        self.assertTrue(home["offline"])
        self.assertEqual(server.post("pair",dict(origin=url),server.pc)[0],400)
        status,response=server.post("home",{},server.pc,url,"test@example.invalid")
        self.assertEqual(status,400)
        self.assertIn("offline",response["error"])
        self.assertFalse(server.r.auth("mobile",server.pc))

    def test_legacy_and_offline_work_are_isolated_across_restarts(self):
        with mock.patch.dict(os.environ, RELAY_OFFLINE="0"):
            normal=Relay(self.folder)
            try:
                self.session(normal)
                normal.persist("model","normal choice")
                review=self.send("submit",mode="launch",option="Calculator",prompt="launch")["id"]
                normal.process_one()
                legacy=self.send("submit",mode="chat",prompt="previous")["id"]
            finally:
                normal.close()
        offline=Relay(self.folder)
        try:
            self.assertEqual(offline.pref("model"),"")
            self.session(offline)
            with mock.patch.object(offline.desk,"perform") as action:
                with self.assertRaisesRegex(ValueError,"profile"):
                    self.send("action",id=review,action="approve")
                self.assertFalse(offline.process_one())
                self.assertEqual(offline.job(legacy)["state"],"queued")
                action.assert_not_called()
            self.send("action",id=legacy,action="cancel")
            queued=self.send("submit",mode="chat",prompt="offline")["id"]
        finally:
            offline.close()
        with mock.patch.dict(os.environ, RELAY_OFFLINE="0"):
            normal=Relay(self.folder)
            self.addCleanup(normal.close)
            self.assertEqual(normal.pref("model"),"normal choice")
            self.assertFalse(normal.process_one())
            self.assertEqual(normal.job(queued)["state"],"queued")

    def test_disabled_adapters_rejected_before_dispatch_and_before_execution(self):
        app=self.start()
        for mode in ("desktop","launch","comfy"):
            with self.subTest(mode=mode), self.assertRaisesRegex(ValueError,"offline"):
                self.send("submit",mode=mode,prompt="test")
        for kind in ("open_app","comfy"):
            with self.assertRaisesRegex(ValueError,"offline"):
                app.desk.proposal(kind,{})
            with self.assertRaisesRegex(ValueError,"offline"):
                app.desk.perform({"kind":kind,"name":"Calculator"})
        with self.assertRaisesRegex(ValueError,"offline"):
            self.send("desktop_windows")
        with self.assertRaisesRegex(ValueError,"offline"):
            self.send("access",op="pick")
        job=self.send("submit",mode="chat",prompt="test")["id"]
        app.update(job,mode="desktop")
        with mock.patch.object(app,"desktop_step") as dispatch:
            app.process_one()
            dispatch.assert_not_called()
            self.assertEqual(app.job(job)["state"],"failed")

    def test_offline_agent_tools_and_document_export(self):
        app=self.start()
        with mock.patch.object(app.studio,"generate",return_value=({"content":"# Offline note"},"stop")) as reply:
            agent=self.send("submit",mode="agent",prompt="test")["id"]
            app.process_one()
            self.assertEqual(app.job(agent)["state"],"done")
            names={tool["function"]["name"] for tool in reply.call_args.args[2]}
            self.assertFalse(names.intersection({"open_app","comfy"}))
            self.assertIn("write_file",names)
            copy=self.send("submit",mode="docx",prompt="write")["id"]
            app.process_one()
            self.send("action",id=copy,action="approve")
            self.assertEqual(extract(app.desk.read(app.job(copy)["output"]),".docx"),"Offline note")
