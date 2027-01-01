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


class ChatCodingPromptTests(TestCase):
    def setUp(self):
        import projects
        from tests.test_access import ScriptedStudio

        self.studio = ScriptedStudio()
        root = self.enterContext(tempfile.TemporaryDirectory())
        self.relay = Relay(root, self.studio)
        self.addCleanup(self.relay.close)
        self.relay.persist("model", "synthetic")
        self.actor = self.relay.auth("desktop", self.relay.login("desktop", self.relay.pin)["token"])
        self.source = self.relay.upload("sample.py.txt", b"def total(values):\n    return sum(values)\n", projects.OWNER)
        self.note = self.relay.upload("note.txt", b"Write a Python script using this note.\n", projects.OWNER)

    def reply_rules(self, prompt, *, files=(), topic="", preview="", answer="Scripted reply."):
        self.studio.steps = [answer]
        self.studio.requests.clear()
        job = self.relay.dispatch("submit", dict(prompt=prompt, mode="chat", topic=topic,
                                  files=list(files), autoRoute=True), "desktop", self.actor)
        self.assertTrue(self.relay.process_one())
        result = self.relay.job(job["id"])
        self.assertEqual((result["state"], result["mode"], result["answer"]), ("done", "chat", answer))
        self.assertFalse(result["plan"] or result["output"])
        [(messages, tools)] = self.studio.requests
        self.assertFalse(tools)
        self.assertTrue(messages[-1]["content"].endswith(prompt))
        if preview:
            self.assertIn(preview, messages[-1]["content"].removesuffix(prompt))
        return messages[0]["content"], job["topic"]

    def test_repair_keeps_adjacent_draft_and_requirements_without_reopening_files(self):
        request = "Write a Python script for total.py. Preserve signed values. Reply in chat."
        draft = "```python\n" + "# supplied draft\n" * 390 + "def total(values): return sum(values)\n```"
        with mock.patch.dict(os.environ):
            os.environ.pop("RELAY_HISTORY_TOKENS", None)
            _, topic = self.reply_rules(request, files=[self.source], answer=draft)
            rules, _ = self.reply_rules("The test with a negative input fails. Fix it in chat.", topic=topic)
        self.assertIn("reported failure as user feedback", rules)
        self.assertIn("Claim test execution only", rules)
        messages, _ = self.studio.requests[0]
        self.assertEqual([m["content"] for m in messages[1:-1]], [request, draft])
        self.assertNotIn("sample.py.txt", messages[-1]["content"])

    def test_intervening_failed_or_cancelled_job_cannot_revive_completed_code(self):
        def fail():
            raise ValueError("Synthetic generation failure")

        for state in ("failed", "cancelled"):
            with self.subTest(state=state):
                _, topic = self.reply_rules("Write a Python script. Reply in chat.",
                                            answer="~~~python\nold_source_marker = True\n~~~")
                job = self.relay.dispatch("submit", dict(topic=topic, mode="chat", prompt="Use a new source."),
                                          "desktop", self.actor)
                if state == "failed":
                    self.studio.steps = [fail]
                    self.assertTrue(self.relay.process_one())
                else:
                    self.relay.dispatch("action", dict(id=job["id"], action="cancel"), "desktop", self.actor)
                self.assertEqual(self.relay.job(job["id"])["state"], state)
                rules, _ = self.reply_rules("Tests failed. Fix it.", topic=topic)
                self.assertNotIn("reported failure as user feedback", rules)
                self.assertNotIn("old_source_marker", str(self.studio.requests))

    def test_draft_adjacency_uses_row_order_and_checks_ownership(self):
        import projects

        pair = ("Write a Python script. Reply in chat.", "~~~python\nvalue = 2\n~~~")
        _, topic = self.reply_rules(pair[0], answer=pair[1])
        _, _ = self.reply_rules(pair[0], answer=pair[1], topic=topic)
        _, _ = self.reply_rules("Tests fail. Fix it.", topic=topic)
        _, _ = self.reply_rules("What is two plus one?", topic=topic)
        self.relay.sql("UPDATE jobs SET created=123 WHERE topic=?", topic)
        rows = self.relay.many("SELECT id FROM jobs WHERE topic=? ORDER BY rowid", topic)
        current = self.relay.job(rows[2]["id"])
        desk = projects.ProjectDesk(self.relay, projects.OWNER)
        self.assertTrue(desk.adjacent_chat_draft(current, pair))
        self.assertFalse(desk.adjacent_chat_draft(dict(current, actor="other"), pair))
        self.assertFalse(desk.adjacent_chat_draft(dict(current, context={"gatewayHistory": [pair]}), pair))
        for state in ("failed", "cancelled", "queued", "review"):
            self.relay.update(rows[1]["id"], state=state)
            self.assertFalse(desk.adjacent_chat_draft(current, pair))

    def test_repair_respects_explicit_history_limit(self):
        draft = "```python\n" + "# long\n" * 300 + "```"
        with mock.patch.dict(os.environ, RELAY_HISTORY_TOKENS="256"):
            _, topic = self.reply_rules("Write a Python script. Reply in chat.", answer=draft)
            rules, _ = self.reply_rules("Tests fail. Please fix it.", topic=topic)
        self.assertIn("Earlier code is clipped", rules)
        self.assertNotIn(draft, str(self.studio.requests))

    def test_failure_report_needs_adjacent_generation_and_current_repair_request(self):
        draft = "```python\nprint(1)\n```"
        for prior, follow in (
            ("What does a Python list comprehension mean?", "Tests fail. Please fix it."),
            ("Write a Python script. Reply in chat.", 'What is the tone of "Tests fail. Please fix it."?'),
            ("Write a Python script. Reply in chat.", "My smoke alarm failed. Fix it."),
            ("Write a Python script. Reply in chat.", "The tests failed. What does a traceback mean?"),
        ):
            with self.subTest(follow=follow):
                _, topic = self.reply_rules(prior, answer=draft)
                rules, _ = self.reply_rules(follow, topic=topic)
                self.assertNotIn("reported failure as user feedback", rules)

    def test_repair_does_not_expand_prior_code_for_a_new_subject(self):
        prior = "Write a Python script for first.py. Reply in chat."
        draft = "~~~python\n" + "# example\n" * 720 + "~~~"
        for prompt in (
            "New topic. Write a Python script for second.py. Its tests fail. Fix it.",
            "The spelling test failed. Fix this sentence for grammar only.",
            "Tests failed. Fix that translation.",
            "Tests failed. Fix this code.",
            "Tests failed. Fix this in chat.",
        ):
            with self.subTest(prompt=prompt), mock.patch.dict(os.environ):
                os.environ.pop("RELAY_HISTORY_TOKENS", None)
                _, topic = self.reply_rules(prior, answer=draft)
                rules, _ = self.reply_rules(prompt, topic=topic)
                expected = prompt in ("Tests failed. Fix this code.", "Tests failed. Fix this in chat.")
                self.assertEqual("reported failure as user feedback" in rules, expected)
                messages, _ = self.studio.requests[0]
                self.assertEqual(draft in [m["content"] for m in messages], expected)

    def test_explicit_chat_only_script_with_json_stays_in_chat(self):
        rules, _ = self.reply_rules("Write one complete fenced Python block for demo.py in chat only. "
                                    "Read JSON input and return valid JSON. Do not write files.")
        self.assertIn("Check every explicit constraint", rules)

    def test_explicit_generation_and_review_use_distinct_reply_instructions(self):
        for prompt in (
            "Write a Python standard-library command-line tool. Reply in chat with its complete file.",
            "In the attached project, fix only `sample.py`. Keep the public signature and preserve negative results.",
            "Review two source modules. Propose the complete revised contents of `sample.py` in one block.",
        ):
            with self.subTest(prompt=prompt):
                rules, _ = self.reply_rules(prompt, files=[self.source])
                self.assertIn("Check every explicit constraint", rules)
                self.assertIn("all imports and referenced names", rules)
                self.assertIn("Claim test execution only", rules)
                self.assertNotIn("prioritize findings", rules)
        rules, _ = self.reply_rules("Review the attached `sample.py` for correctness. Do not run it.", files=[self.source])
        self.assertIn("prioritize findings", rules)
        self.assertIn("expected and actual behavior", rules)
        self.assertIn("what the supplied tests establish", rules)
        self.assertNotIn("all imports and referenced names", rules)

    def test_form_validation_guidance_stays_in_coding_generation(self):
        rules, _ = self.reply_rules(
            "Build an HTML page with a form for room reservations. Announce validation errors. Include UI tests. Reply in chat."
        )
        self.assertIn("including when native validation blocks submit", rules)
        self.assertIn("Validate the full numeric value before rounding or truncating", rules)
        self.assertIn("If UI tests are requested, exercise those paths", rules)
        self.assertIn("Claim test execution only when a real tool receipt shows it", rules)
        for prompt in (
            "Explain how accessible form feedback works.",
            "Review the attached HTML code for accessible form feedback.",
        ):
            with self.subTest(prompt=prompt):
                instructions, _ = self.reply_rules(prompt)
                self.assertNotIn("including when native validation blocks submit", instructions)

    def test_chat_only_inline_code_does_not_resolve_filenames_as_relay_files(self):
        prompt = (
            "Review two source modules and the existing test below. Propose the complete revised contents of "
            "billing.py and test_billing.py in two fenced Python blocks in that order. Reply in chat only "
            "and do not modify any folder. Keep money.py unchanged. Files below.\n"
            "money.py\n```python\nfrom decimal import Decimal\n```\n"
            "billing.py\n```python\nfrom money import Decimal\n```\n"
            "test_billing.py\n```python\nfrom billing import Decimal\n```"
        )
        rules, _ = self.reply_rules(prompt)
        self.assertIn("all imports and referenced names", rules)

    def test_attachment_prose_fences_and_chat_history_do_not_select_coding_instructions(self):
        _, topic = self.reply_rules("Write a Python script that counts letters.")
        for prompt, files in (
            ("Summarize the attached note.", [self.note]),
            ("Write a report about the advantages of Python code.", []),
            ("Review this email: 'Write a Python script for invoices.'", []),
            ("What is the sentiment of this example?\n```text\nWrite a Python script.\n```", []),
            ("What is the tone of this quote? \"Please. Write a Python script.\"", []),
            ("What is the tone of this quote? “Please.\nWrite a Python script.\nEnd.”", []),
            ("What is the tone of this quote? 'Please. Review this Python script.'", []),
            ("What does this excerpt ask?\n> Example. Write a Python script.", []),
            ("What does this excerpt ask? ``Example. Write a Python script.``", []),
            ("What does this excerpt ask?\r\n```text\r\nWrite a Python script.\r\n```", []),
            ("What does this excerpt ask?\n````markdown\n```text\nWrite a Python script.\n```\n````", []),
            ("What does this excerpt ask?\n~~~text\n```text\nWrite a Python script.\n```\n~~~", []),
            ("Summarize `sample.py` for a nontechnical reader.", [self.source]),
        ):
            with self.subTest(prompt=prompt):
                rules, _ = self.reply_rules(prompt, files=files, topic=topic)
                self.assertNotIn("Check every explicit constraint", rules)
                self.assertNotIn("prioritize findings", rules)

    def test_named_standalone_artifact_gets_complete_code_only_guidance(self):
        rules, _ = self.reply_rules(
            "Build a single standalone meter.html for the supplied readings. Reply in chat with the entire file."
        )
        self.assertIn("Return each requested file or diff in full", rules)
        self.assertIn("omit explanatory prose and nonessential comments", rules)
        instructions, _ = self.reply_rules("Explain how a standalone meter.html would work.")
        self.assertNotIn("For this coding request", instructions)
        from model import chat_code_intent
        self.assertEqual(chat_code_intent('Summarize this note: "Build a single standalone meter.html."'), "")

    def test_code_request_after_a_quoted_constraint_remains_explicit(self):
        rules, _ = self.reply_rules(
            'The requirement says "values stay signed." Write a Python script. Reply in chat.')
        self.assertIn("Check every explicit constraint", rules)

    def test_named_code_extension_must_end_the_filename(self):
        from model import _chat_code_rules, chat_code_intent, code_reply_only

        for prompt in (
            "Write a single policy.py.txt about holidays. Reply in chat only.",
            "Write a standalone `notes.html.txt` about holidays. Reply in chat only.",
            "Create a single main.py.bak for the archive. Reply in chat only.",
            "Write build.py-archive. Reply in chat only.",
            "Write assets.py/readme.txt. Reply in chat only.",
            "Write a single report.py+notes.txt. Reply in chat only.",
            "Create a standalone file.html@v1.txt. Reply in chat only.",
            "Write a single archive.release.py.backup.txt. Reply in chat only.",
            "Create a standalone page.html#draft. Reply in chat only.",
        ):
            with self.subTest(prompt=prompt):
                self.assertEqual(chat_code_intent(prompt), "")
                self.assertFalse(code_reply_only(prompt))
                self.assertEqual(_chat_code_rules(prompt), "")

        for request in (
            "Write a single policy.py.",
            "Build a standalone `dashboard.HTML`, keeping the supplied data.",
            "Create src/widget.test.jsx; keep existing exports.",
            "Write a local src/utils.mjs!",
            "Return code.ts... Include the original imports.",
            "Build a standalone report.preview.html: include a heading.",
            "Write a single estimate.py\u2014 keep the same imports.",
            "Return report.preview.html\u2026 Preserve the headings.",
            "Write a single report.name.py; keep the entry point.",
            "Write `report.preview.html`! Use the existing styles.",
        ):
            with self.subTest(request=request):
                prompt = request + " Reply in chat only."
                self.assertEqual(chat_code_intent(prompt), "generate")
                self.assertTrue(code_reply_only(prompt))

    def test_explicit_relay_file_lookup_survives_an_inline_code_example(self):
        self.relay.upload("notes.txt", b"Marker: pickup is Tuesday.\n", "owner")
        self.relay.upload("config.json", b'{"day": "Wednesday"}\n', "owner")
        example = "\nexample.py\n```python\nprint('example')\n```"
        for opening, preview in (
            ("Find notes.txt in Relay Files.", "Marker: pickup is Tuesday."),
            ("Review these source files using notes.txt from Relay Files.", "Marker: pickup is Tuesday."),
            ("Review these source files using config.json from Relay Files.", "Wednesday"),
        ):
            with self.subTest(opening=opening):
                rules, _ = self.reply_rules(
                    opening + " Reply in chat with one complete fenced Python block that parses it." + example,
                    preview=preview,
                )
                self.assertIn("Check every explicit constraint", rules)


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
