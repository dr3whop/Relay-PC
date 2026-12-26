"""Offline tests. No real desktop action, GPU model or external network is needed."""
from contextlib import contextmanager
from concurrent.futures import ThreadPoolExecutor
from unittest import TestCase, main, mock
import io
import time
import os
import json
import tempfile
import zipfile
import threading
import socket
import http.client
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import uvicorn
from relay import Relay,LOCAL,make_app
from model import Studio
from desk import safe_name,calculate,extract,table_summary,make_file,TYPES,Desk,verify_zip

def send(conn, path, data, token="", origin=LOCAL, user="", host=None):
    headers={"Content-Type":"application/json","Origin":origin,"X-Relay":"1",
             "Host":host or origin.split("://")[1]}
    if token:
        headers["Authorization"]="Bearer "+token
    if user:
        headers["Tailscale-User-Login"]=user
    conn.request("POST","/api/"+path,data if isinstance(data,bytes) else json.dumps(data).encode(),headers)
    response=conn.getresponse()
    raw=response.read()
    return response.status, json.loads(raw) if response.getheader("content-type","").startswith("application/json") else raw

class Dummy(BaseHTTPRequestHandler):
    def log_message(self,*args):
        pass
    def do_GET(self):
        raw=json.dumps(dict(data=[dict(id="Qwen-test"),dict(id="Tools-test")])).encode()
        self.send_response(200)
        self.send_header("Content-Type","application/json")
        self.end_headers()
        self.wfile.write(raw)

    def do_POST(self):
        data=json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.records.append(data)
        self.send_response(200)
        if self.path=="/prompt":
            self.send_header("Content-Type","application/json")
            self.end_headers()
            self.wfile.write(b'{"prompt_id":"fake-comfy-id"}')
            return
        self.send_header("Content-Type","text/event-stream")
        self.end_headers()
        last=data["messages"][-1]
        def event(delta,finish=None):
            s=json.dumps({"choices":[{"delta":delta,"finish_reason":finish}]})
            self.wfile.write(("data: "+s+"\n\n").encode())
        if data.get("tools") and last["role"]!="tool":
            event({"tool_calls":[{"id":"test","index":0,"type":"function","function":{"name":"calculate","arguments":'{"expression":'}}]})
            event({"tool_calls":[{"index":0,"function":{"arguments":'"3 * 7"}'}}]},"tool_calls")
        else:
            event({"reasoning_content":"hidden reason"})
            event({"content":"Result "})
            event({"content":last["content"] if last["role"]=="tool" else "ready."},"stop")
        self.wfile.write(b'data: [DONE]\n\n')

@contextmanager
def simulated_model():
    svc=ThreadingHTTPServer(("127.0.0.1",0),Dummy)
    svc.records=[]
    worker=threading.Thread(target=svc.serve_forever,kwargs={"poll_interval":0.05},daemon=True)
    worker.start()
    try:
        yield svc
    finally:
        svc.shutdown()
        worker.join(1)
        svc.server_close()

class Base(TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.r=Relay(self.tmp.name)
        self.r.studio.token=""
        self.addCleanup(self.r.close)

    def dispatch(self,route,**kwargs):
        return self.r.dispatch(route,kwargs,"desktop",{"id":"test"})

class HTTPTests(Base):
    def setUp(self):
        super().setUp()
        sock=socket.socket()
        sock.bind(("127.0.0.1",0))
        sock.listen()
        self.port=sock.getsockname()[1]
        server=uvicorn.Server(uvicorn.Config(make_app(self.r),ws="none",http="h11",
                                   access_log=False,log_level="error",proxy_headers=False))
        thread=threading.Thread(target=server.run,kwargs={"sockets":[sock]},daemon=True)
        thread.start()
        def stop():
            server.should_exit=True
            thread.join(3)
            sock.close()
        self.addCleanup(stop)
        for i in range(100):
            if server.started:
                break
            time.sleep(.02)
        self.assertTrue(server.started)
        self.pc=self.post("login",{"code":self.r.pin})[1]["token"]

    def post(self,*a,**kw):
        conn=http.client.HTTPConnection("127.0.0.1",self.port,timeout=5)
        try:
            return send(conn,*a,**kw)
        finally:
            conn.close()

    def test_model_and_stream_on_live_app(self):
        with simulated_model() as svc:
            self.r.studio=Studio(svc.server_port)
            self.r.studio.token=""
            self.assertEqual(self.post("models",{},self.pc)[1]["models"][0],"Qwen-test")
            self.assertEqual(self.post("configure",dict(model="Qwen-test",agent_model="Tools-test"),self.pc)[0],200)
            self.post("memory",{"value":"Use metric sizes."},self.pc)
            status,attachment=self.post("upload?name=figures.csv",b"fruit,kg\napple,4\npear,8\n",self.pc)
            self.assertEqual(status,200)
            self.r.start()
            _,job=self.post("submit",dict(prompt="Calculate",mode="agent",files=[attachment["name"]]),self.pc)
            for i in range(100):
                item=self.post("thread",dict(topic=job["topic"]),self.pc)[1]["messages"][0]
                if item["state"] in ("done","failed"):break
                time.sleep(.02)
            self.assertEqual(item["state"],"done",item)
            self.assertEqual(item["answer"],"Result 21")
            self.assertIn('Use metric sizes.',svc.records[0]["messages"][0]["content"])
            self.assertIn('"sum": "12"',svc.records[0]["messages"][-1]["content"])
            self.assertEqual(svc.records[0]["model"],"qwen4-35b-a3b-ora")
            self.assertEqual(len(svc.records),2)
            self.assertEqual(self.post("pc_status",{},self.pc)[0],200)

    def test_pair_review_revoke_and_permissions(self):
        url="https://relay.demo-network.ts.net"
        user="test@example.invalid"
        self.assertEqual(self.post("home",{})[0],401)
        self.assertEqual(self.post("home",{},self.pc,"https://unrelated.invalid")[0],400)
        self.assertEqual(self.post("home",{},self.pc,url,user)[0],401)
        status,invite=self.post("pair",dict(origin=url),self.pc)
        self.assertEqual(status,200)
        self.assertTrue(invite["qr"].startswith("data:image/svg+xml;base64,"))
        self.assertEqual(self.post("login",dict(code=invite["code"]),origin=url)[0],400)
        _,res=self.post("login",dict(code=invite["code"]),origin=url,user=user)
        mobile=res["token"]
        self.assertEqual(self.post("login",dict(code=invite["code"]),origin=url,user=user)[0],400)
        def phone(route,**d):
            return self.post(route,d,mobile,url,user)
        self.assertFalse(phone("home")[1]["pc"])
        self.assertEqual(self.post("home",{},mobile,url,"other@example.invalid")[0],401)
        self.assertEqual(phone("configure",model="Qwen-test")[0],400)
        self.assertEqual(phone("pair",origin=url)[0],400)
        _,j=phone("submit",mode="launch",prompt="test",option="Calculator")
        self.r.process_one()
        self.assertEqual(self.r.job(j["id"])["state"],"review")
        with mock.patch.object(self.r.desk,"perform",return_value=("Simulated launch",None)) as apply:
            def approve(i):
                if i:return phone("action",id=j["id"],action="approve")[0]
                return self.post("action",dict(id=j["id"],action="approve"),self.pc)[0]
            with ThreadPoolExecutor(max_workers=2) as pool:
                self.assertEqual(sorted(pool.map(approve,[0,1])),[200,400])
            self.assertEqual(apply.call_count,1)
        mob_id=self.post("home",{},self.pc)[1]["devices"][0]["id"]
        self.post("revoke",dict(id=mob_id),self.pc)
        self.assertEqual(phone("home")[0],401)

    def test_chat_draft_download(self):
        with simulated_model() as svc:
            self.r.studio=Studio(svc.server_port)
            self.r.studio.token=""
            self.r.persist("model","Qwen-test")
            j=self.post("submit",dict(mode="docx",prompt="Make a note"),self.pc)[1]
            self.r.process_one()
            self.assertEqual(self.r.desk.listing(),[])
            self.assertEqual(self.r.job(j['id'])['state'],"review")
            self.post("action",dict(action="approve",id=j['id']),self.pc)
            f=self.r.job(j["id"])["output"]
            raw=self.post("download",dict(name=f),self.pc)[1]
            self.assertEqual(extract(raw,".docx"),"Result ready.")
            self.assertEqual(self.post("download",dict(name="../relay.sqlite3"),self.pc)[0],400)

class ActionTests(Base):
    def test_table_totals_and_formula_safety(self):
        blob=make_file("test.xlsx","Item,Cost,Code\nA,5.50,=1+1\nB,0.05,0032\n")
        verify_zip(blob)
        info=table_summary(blob,".xlsx")
        self.assertEqual(info["columns"][1]["sum"],"5.55")
        from openpyxl import load_workbook
        book=load_workbook(io.BytesIO(blob))
        self.assertEqual(book.active["C2"].data_type,"s")
        self.assertEqual(book.active["C3"].value,"0032")
        csv=table_summary(b'Name,Amount\nItem,"$1,000.55"\ntest,-10\nOther,foo\n',".csv")
        self.assertEqual(csv["columns"][1]["sum"],"990.55")
        self.assertEqual(csv["columns"][1]["numbers"],2)

    def test_scoped_files(self):
        for name in ["../escape.txt","C:\\temp\\test.txt","bad:stream.txt","bad.py","NUL.txt","com1.log","test.lnk","file.docm"]:
            with self.assertRaises(ValueError):
                safe_name(name,TYPES)
        self.assertEqual(self.r.desk.store("A.txt",b"x"),"A.txt")
        self.assertEqual(self.r.desk.store("A.txt",b"y"),"A (1).txt")
        self.assertEqual(self.r.desk.read("A.txt"),b"x")
        with self.assertRaises(ValueError):
            self.r.desk.proposal("open_app",dict(app="Unknown"))
        with self.assertRaises(ValueError):
            self.r.desk.proposal("write_file",dict(name="bad.cmd",content="X"))
        with self.assertRaises(ValueError):
            self.r.desk.proposal("other",{})
        with self.assertRaises(ValueError):
            self.r.desk.store("Bad.txt",b"x"*(8*1024*1024+1))

    def test_pptx_docx_pdf(self):
        slides=make_file("test.pptx","Slide one\nRed\n---\nSlide two\nGreen")
        verify_zip(slides)
        self.assertIn("Green",extract(slides,".pptx"))
        word=make_file("test.docx","# Test\n## Overview\n- Result")
        verify_zip(word)
        self.assertIn("Result",extract(word,".docx"))
        from reportlab.pdfgen import canvas
        b=io.BytesIO()
        c=canvas.Canvas(b)
        c.drawString(12,40,"Local text layer")
        c.save()
        self.assertIn("Local text layer",extract(b.getvalue(),".pdf"))

    def test_math(self):
        self.assertEqual(calculate("12 * (9 + 2)"),132)
        for expr in ["x + 1","2**500","1 + abs(3)","a[1]","1j"]:
            with self.assertRaises(ValueError):
                calculate(expr)

    def test_comfy_template_and_review(self):
        f=self.r.desk.flows/"test.json"
        orig={"2":{"inputs":{"text":"{{prompt}}"},"class_type":"CLIPTextEncode"}}
        f.write_text(json.dumps(orig))
        plan=self.r.desk.proposal("comfy",{"workflow":"test.json","prompt":"warm light"})
        graph,version,node=self.r.desk.flow_data(plan["name"],plan["content"])
        self.assertEqual(graph[node]["inputs"]["text"],"warm light")
        self.assertEqual(version,plan["version"])
        with self.assertRaisesRegex(ValueError,"render queue"):
            self.r.desk.perform(plan)
        f.write_text(json.dumps(orig, indent=2))
        self.assertNotEqual(version,self.r.desk.flow_data(plan["name"],plan["content"])[1])

    def test_expired_invite(self):
        self.dispatch('pair',origin='https://this.account.ts.net')
        self.r.ticket["end"]=time.time()-1
        with self.assertRaises(ValueError):
            self.r.login('https://this.account.ts.net|example',self.r.ticket['code'])

    def test_schedule_and_decline(self):
        future=self.r.submit(dict(mode="launch",option="Files folder",prompt="Open",due=time.time()+3600))
        self.assertFalse(self.r.process_one())
        self.r.update(future["id"],due=time.time()-1)
        self.assertTrue(self.r.process_one())
        self.dispatch('action',action='decline',id=future["id"])
        self.assertEqual(self.r.job(future['id'])["state"],'cancelled')
        with self.assertRaises(ValueError):
            self.dispatch('action',action='approve',id=future["id"])

    def test_recovery(self):
        with tempfile.TemporaryDirectory() as temp:
            r=Relay(temp)
            r.persist("model","Qwen-test")
            with self.assertRaises(ValueError):
                r.dispatch("memory",{"value":"Metric units"},"desktop",{})
            owner=r.auth("desktop",r.login("desktop",r.pin)["token"])
            r.dispatch("memory",{"value":"Metric units"},"desktop",owner)
            j1=r.submit(dict(prompt="Test A"))
            j2=r.submit(dict(prompt="Test B"))
            r.update(j2['id'],state="applying")
            r.close()
            r=Relay(temp)
            self.assertEqual(r.job(j1["id"])["state"],"queued")
            self.assertEqual(r.job(j2["id"])["state"],"failed")
            self.assertEqual(r.pref("model"),"Qwen-test")
            self.assertEqual(r.notes()[0]["value"],"Metric units")
            r.close()

if __name__=="__main__":
    main()
