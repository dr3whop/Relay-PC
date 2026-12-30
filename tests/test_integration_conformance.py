"""Local fixture canaries, typed MCP result handoffs, revocation and scope."""
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import importlib.util
import json
import os
from pathlib import Path
import tempfile
import sys
import unittest
from threading import Event,Thread
import time
from unittest import TestCase,mock

from starlette.testclient import TestClient

import integration_conformance as conformance
import integration_manifest as manifest
import mcp_bridge
from model import Stopped
import orchestrator
import relay


@contextmanager
def fixture(response):
    class Endpoint(BaseHTTPRequestHandler):
        def log_message(self,*_):
            pass

        def send_json(self,value):
            body=json.dumps(value).encode()
            self.send_response(200 if value is not None else 202)
            self.send_header("Content-Type","application/json")
            self.send_header("Content-Length",str(len(body) if value is not None else 0))
            self.end_headers()
            try:
                if value is not None:self.wfile.write(body)
            except ConnectionError:
                pass

        def do_GET(self):
            self.send_json(response(self.path,None,self.headers))

        def do_POST(self):
            request=json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            self.send_json(response(self.path,request,self.headers))

    with ThreadingHTTPServer(("127.0.0.1",0),Endpoint) as local:
        worker=Thread(target=local.serve_forever,daemon=True)
        worker.start()
        try:
            yield local.server_port
        finally:
            local.shutdown()
            worker.join()


class ConformanceTests(TestCase):
    def setUp(self):
        folder=self.enterContext(tempfile.TemporaryDirectory())
        self.core=relay.Relay(folder)
        self.addCleanup(self.core.close)
        self.registry=self.core.mcp.studio
        token=self.core.login("desktop",self.core.pin)["token"]
        self.actor=self.core.auth("desktop",token)
        self.owner={"Origin":relay.LOCAL,"X-Relay":"1","Authorization":"Bearer "+token}
        self.client=self.enterContext(TestClient(relay.make_app(self.core),base_url=relay.LOCAL,client=("127.0.0.1",5500)))

    def api(self,op,*,headers=None,code=200,**fields):
        result=self.client.post("/api/integration-studio",headers=headers or self.owner,json={"op":op,**fields})
        self.assertEqual(result.status_code,code,result.text)
        return result.json()

    def install(self,m,settings):
        raw=json.dumps(m)
        reviewed=self.api("preview",raw=raw)
        saved=self.api("save",raw=raw,digest=reviewed["digest"],revision=None)
        configured=self.api("setup",id=saved["id"],revision=saved["revision"],settings=settings)
        return {"id":configured["id"],"revision":configured["revision"]}

    def active(self,fields):
        ready=self.api("test",**fields)
        self.assertEqual(ready["status"],"ready",ready)
        self.assertGreater(ready["tested"],0)
        enabled=self.api("state",**fields,enabled=True)
        return {"id":enabled["id"],"revision":enabled["revision"]}

    def phone(self):
        origin="https://integration-audit.example.ts.net"
        offer=self.client.post("/api/pair",headers=self.owner,json={"origin":origin}).json()
        headers={"Origin":origin,"Tailscale-User-Login":"fixture@example.test","X-Relay":"1"}
        pair=self.client.post("/api/login",headers=headers,json={"code":offer["code"]}).json()
        return headers|{"Authorization":"Bearer "+pair["token"]}

    def test_loopback_read_is_typed_scoped_revocable_and_has_no_credentials_in_views(self):
        seen=[]
        def response(path,_,headers):
            seen.append(path)
            return {"celsius":21.5}
        with fixture(response) as port:
            fields=self.install(manifest.template("temperature"),{"port":port})
            self.assertFalse(self.core.mcp.catalog())
            fields=self.active(fields)
            alias,=self.core.mcp.catalog()
            self.assertEqual(self.core.mcp.call(alias,{},lambda:False).value,{"celsius":21.5})
            self.assertEqual(seen,["/temperature","/temperature"])
            with self.assertRaisesRegex(ValueError,"input"):
                self.core.mcp.call(alias,{"port":9000},lambda:False)
            phone=self.phone()
            self.assertEqual(self.api("list",headers=phone)["providers"],[])
            device,=self.api("list")["devices"]
            self.api("share",**fields,device=device["id"],enabled=True)
            card,=self.api("list",headers=phone)["providers"]
            self.assertEqual(set(card),{"id","name","description","state","checked"})
            self.api("test",headers=phone,code=400,**fields)
            self.api("state",**fields,enabled=False)
            self.assertEqual(self.api("list",headers=phone)["providers"],[])
            with self.assertRaisesRegex(ValueError,"Review"):
                self.core.mcp.call(alias,{},lambda:False)
            self.assertEqual(len(seen),2)

    def test_offline_denial_and_invalid_setup_block_network(self):
        owner=manifest.template("temperature")
        with mock.patch.object(conformance,"_rest") as request:
            fields=self.install(owner,{"port":3333})
            self.api("setup",**fields,settings={"url":"https://public.example.test"},code=400)
            self.core.offline=True
            self.assertEqual(self.api("list")["providers"][0]["state"],"offline")
            self.api("test",**fields,code=400)
        request.assert_not_called()

    def test_timeout_oversized_bad_schema_and_cancel_are_bounded(self):
        model=manifest.template("temperature")
        with fixture(lambda *_:{"celsius":"bad"}) as port:
            with self.assertRaisesRegex(ValueError,"schema"):
                conformance.checked_call(self.core,model,{"port":port},[(model["tools"][0],{})],lambda:False)
        with fixture(lambda *_:{"celsius":"A"*conformance.MAX_REPLY}) as port:
            with self.assertRaisesRegex(ValueError,"size"):
                conformance._rest(port,lambda:False,1)
        waiting=Event()
        def delayed(*_):
            waiting.wait(.35)
            return {"celsius":23}
        with fixture(delayed) as port:
            started=time.monotonic()
            with self.assertRaises(ValueError):
                conformance._rest(port,lambda:False,.08)
            self.assertLess(time.monotonic()-started,1.5)
            with self.assertRaises(Stopped):
                conformance._rest(port,lambda:True,.08)

    def test_declared_effect_increase_cannot_run_a_canary(self):
        provider=manifest.template("mcp_streamable_http")
        provider["permissions"]=["external_action"]
        provider["tools"][0]["effect"]="external_action"
        self.core.mcp.path.write_text(json.dumps({"servers":{"approved":{"transport":"http",
            "url":"http://127.0.0.1:42042/mcp","tools":["read_temperature"]}}}))
        fields=self.install(provider,{"server":"approved"})
        with mock.patch.object(conformance,"checked_call") as call:
            self.api("test",**fields,code=400)
            self.api("state",**fields,enabled=True,code=400)
        call.assert_not_called()

    def test_builtin_read_status_never_exposes_device_fields(self):
        for kind in ("bambu-status","home-status"):
            fields=self.install(manifest.template(kind),{})
            self.active(fields)
        for alias in self.core.mcp.catalog():
            reply=self.core.mcp.call(alias,{},lambda:False)
            self.assertEqual(set(reply.value),{"configured","status"})

    def test_mcp_stdio_uses_only_the_privately_registered_executable(self):
        model=manifest.template("mcp_stdio")
        self.core.mcp.path.write_text(json.dumps({"servers":{"sample":{"transport":"stdio","command":sys.executable,
            "args":["-B","-m","tests.test_integration_conformance","--studio-read-fixture"],"tools":["read_temperature"]}}}))
        fields=self.install(model,{"server":"sample"})
        if not importlib.util.find_spec("mcp"):
            self.api("test",**fields,code=400)
            return
        self.active(fields)
        alias,=self.core.mcp.catalog()
        self.assertEqual(self.core.mcp.call(alias,{},lambda:False).value,{"celsius":20.5})

    def test_mcp_schema_drift_marks_the_provider_changed_without_calling_tool(self):
        model=manifest.template("mcp_streamable_http")
        spec=model["tools"][0]
        drift,slow,started,cancelled=Event(),Event(),Event(),Event()
        calls=[]
        def serve(_,request,headers):
            if request is None or "id" not in request:return None
            response=mcp_bridge.rpc_response(request,(),lambda *_:{}, "1.0")
            if request["method"]=="tools/list":
                changed=spec["result"]|{"required":[]} if drift.is_set() else spec["result"]
                response["result"]={"tools":[{"name":spec["id"],"description":spec["description"],
                                            "inputSchema":spec["input"],"outputSchema":changed}]}
            if request["method"]=="tools/call":
                calls.append(headers.get("Authorization"))
                if slow.is_set():
                    started.set()
                    time.sleep(.35)
                response.pop("error",None)
                response["result"]={"content":[],"structuredContent":{"celsius":21.5}}
            return response
        if not importlib.util.find_spec("mcp"):
            with fixture(serve) as port:
                self.core.mcp.path.write_text(json.dumps({"servers":{"sample":{"transport":"http",
                    "url":f"http://127.0.0.1:{port}/mcp","tools":[spec["id"]]}}}))
                fields=self.install(model,{"server":"sample"})
                self.api("test",**fields,code=400)
            self.assertEqual(calls,[])
            return
        with fixture(serve) as port,mock.patch.dict(os.environ,{"RELAY_STUDIO_TEST_KEY":"sample-fixture-token"}):
            self.core.mcp.path.write_text(json.dumps({"servers":{"sample":{"transport":"http",
                "url":f"http://127.0.0.1:{port}/mcp","tools":[spec["id"]],"tokenEnv":"RELAY_STUDIO_TEST_KEY"}}}))
            self.active(self.install(model,{"server":"sample"}))
            alias,=self.core.mcp.catalog()
            self.assertEqual(self.core.mcp.call(alias,{},lambda:False).value,{"celsius":21.5})
            self.assertEqual(calls,["Bearer sample-fixture-token"]*2)
            slow.set()
            def cancel_pending():
                if started.wait(3):
                    cancelled.set()
            watcher=Thread(target=cancel_pending,daemon=True)
            watcher.start()
            try:
                with self.assertRaises(Stopped):
                    self.core.mcp.call(alias,{},cancelled.is_set)
            finally:
                watcher.join(4)
            self.assertTrue(started.is_set())
            drift.set()
            with self.assertRaisesRegex(conformance.ChangedSchema,"schema changed"):
                self.core.mcp.call(alias,{},lambda:False)
            self.assertEqual(len(calls),3)
            result=self.api("list")["providers"][0]
            self.assertEqual(result["state"],"changed_schema")
            self.assertNotIn("sample-fixture-token",str(result))

    def test_mcp_typed_result_handoff_through_the_existing_executor(self):
        model=manifest.template("mcp_streamable_http")
        first=model["tools"][0]
        second={"id":"confirm_temperature","description":"Confirm a supplied reading in Celsius.","input":first["result"],
                "result":first["result"],"effect":"read","fixture":{"arguments":{"celsius":21.5},"result":{"celsius":21.5}},
                "next":[]}
        first["next"]=[second["id"]]
        model["tools"].append(second)
        received=[]
        def serve(_,request,headers):
            if request is None or "id" not in request:return None
            response=mcp_bridge.rpc_response(request,(),lambda *_:{}, "1.0")
            if request["method"]=="tools/list":
                response["result"]={"tools":[{"name":spec["id"],"description":spec["description"],
                                "inputSchema":spec["input"],"outputSchema":spec["result"]} for spec in model["tools"]]}
            if request["method"]=="tools/call":
                args=request["params"]["arguments"]
                received.append((request["params"]["name"],args))
                response.pop("error",None)
                response["result"]={"content":[],"structuredContent":args or {"celsius":21.8}}
            return response
        with fixture(serve) as port:
            self.core.mcp.path.write_text(json.dumps({"servers":{"sample":{"transport":"http",
                "url":f"http://127.0.0.1:{port}/mcp","tools":[spec["id"] for spec in model["tools"]]}}}))
            fields=self.install(model,{"server":"sample"})
            if not importlib.util.find_spec("mcp"):
                self.api("test",**fields,code=400)
                self.assertEqual(received,[])
                return
            self.active(fields)
            a,b=self.core.mcp.catalog()
            steps=[{"tool":a,"arguments":{}},{"tool":b,"arguments":{"celsius":{"$relay_result":"celsius"}}}]
            job={"origin":"desktop","actor":self.actor["id"],"project":"owner","files":[],
                 "prompt":"Confirm the reading","context":{"chatUtility":steps}}
            answer,artifact=orchestrator.execute_utility_chain(self.core,job,lambda:None,lambda:False,lambda _:None)
            self.assertIsNone(artifact)
            self.assertIn("21.8",answer)
            self.assertEqual(received[-2:],[(first["id"],{}),(second["id"],{"celsius":21.8})])


def _stdio_fixture():
    spec=manifest.template("mcp_stdio")["tools"][0]
    for line in sys.stdin:
        message=json.loads(line)
        if "id" not in message:
            continue
        response=mcp_bridge.rpc_response(message,(),lambda *_:{}, "1.0")
        if message["method"]=="tools/list":
            response["result"]={"tools":[{"name":spec["id"],"description":spec["description"],
                                       "inputSchema":spec["input"],"outputSchema":spec["result"]}]}
        elif message["method"]=="tools/call":
            response.pop("error",None)
            response["result"]={"content":[],"structuredContent":{"celsius":20.5}}
        print(json.dumps(response),flush=True)


if __name__=="__main__":
    if "--studio-read-fixture" in sys.argv:
        _stdio_fixture()
    else:
        unittest.main()
