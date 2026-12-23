"""Relay, a small single-user Windows assistant with an optional paired phone."""
import base64
import hashlib
import json
import os
import re
import secrets
import socket
import sqlite3
import sys
import threading
import time
import webbrowser
from collections import deque
from pathlib import Path
from urllib.parse import quote

import uvicorn
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import Response, JSONResponse
from starlette.routing import Route
from starlette.concurrency import run_in_threadpool
from desk import APPS, Desk, SIZES, check
from status import snapshot
from model import Studio, Stopped, run_job, visible

ROOT=Path(__file__).resolve().parent
PORT=8765
LOCAL="http://127.0.0.1:"+str(PORT)
HOSTS=re.compile(r"https://[a-z0-9-]+(?:[.][a-z0-9-]+)+[.]ts[.]net")
PENDING=("queued","running","review","applying")
WEEK=7*24*3600

def key():
    return secrets.token_hex(12)

def digest(s):
    return hashlib.sha256(s.encode()).hexdigest()

def text(x, n):
    check(isinstance(x,str) and 0<len(x.strip())<=n,"Enter text up to "+str(n)+" characters.")
    return x.strip()

def qr_svg(url):
    from reportlab.graphics.barcode.qrencoder import QRCode,QRErrorCorrectLevel
    qr=QRCode(None,QRErrorCorrectLevel.M)
    qr.addData(url)
    qr.make()
    size=qr.getModuleCount()
    path="".join(f"M{x+4} {y+4}h1v1h-1z" for y in range(size) for x in range(size) if qr.isDark(y,x))
    svg=f'<svg xmlns="http://www.w3.org/2000/svg" width="400" height="400" viewBox="0 0 {size+8} {size+8}" shape-rendering="crispEdges"><rect width="100%" height="100%" fill="white"/><path d="{path}"/></svg>'
    return "data:image/svg+xml;base64,"+base64.b64encode(svg.encode()).decode()

def readable(err):
    if isinstance(err,(ConnectionRefusedError,ConnectionResetError)):
        return "Could not reach LM Studio. Start its local server in Developer, then retry."
    if isinstance(err,TimeoutError):
        return "Timed out while waiting for the model. Try a shorter prompt or check LM Studio."
    if isinstance(err,json.JSONDecodeError):
        return "A tool or model reply was not valid JSON. Try Chat mode or check the workflow."
    if isinstance(err,(ValueError,SyntaxError,ArithmeticError)):
        return str(err)[:520]
    return "Could not finish ("+type(err).__name__+"). Check the file, model and available memory."

class Relay:
    def __init__(self, folder, studio=None):
        self.desk=Desk(folder)
        self.studio=studio or Studio(int(os.getenv("RELAY_LM_PORT","1234")))
        self.lock=threading.RLock()
        self.wake=threading.Event()
        self.stopping=threading.Event()
        self.db=sqlite3.connect(self.desk.root/"relay.sqlite3", check_same_thread=False, isolation_level=None)
        self.db.row_factory=sqlite3.Row
        self.db.executescript("""
          PRAGMA journal_mode=WAL;
          CREATE TABLE IF NOT EXISTS prefs (k TEXT PRIMARY KEY,v TEXT NOT NULL);
          CREATE TABLE IF NOT EXISTS sessions (id TEXT PRIMARY KEY, hash TEXT UNIQUE, scope TEXT, created INTEGER, expires INTEGER);
          CREATE TABLE IF NOT EXISTS notes (id TEXT PRIMARY KEY, value TEXT);
          CREATE TABLE IF NOT EXISTS jobs (
            id TEXT PRIMARY KEY, topic TEXT, prompt TEXT, files TEXT, mode TEXT, option TEXT,
            created REAL, due REAL, state TEXT, model TEXT, answer TEXT DEFAULT '',
            events TEXT DEFAULT '[]', plan TEXT, output TEXT, error TEXT DEFAULT '', modified REAL);
          CREATE INDEX IF NOT EXISTS queue ON jobs(state,due);
          CREATE INDEX IF NOT EXISTS titles ON jobs(topic,created);
        """)
        self.sql("UPDATE jobs SET state='failed', error=?, modified=? WHERE state IN ('running','applying')",
                 "Relay was interrupted. Check any output before trying again.",time.time())
        self.sql("DELETE FROM sessions WHERE expires<?", time.time())
        self.pin=str(secrets.randbelow(10**10)).zfill(10)
        self.ticket=None
        self.fails={}
        self.running=None
        self.thread=None

    def sql(self,q,*params):
        with self.lock:
            return self.db.execute(q,params)

    def many(self,q,*params):
        with self.lock:
            return [dict(r) for r in self.db.execute(q,params)]

    def one(self,q,*params):
        with self.lock:
            r=self.db.execute(q,params).fetchone()
            return dict(r) if r else {}

    def pref(self,k):
        return self.one("SELECT v FROM prefs WHERE k=?",k).get("v","")

    def persist(self,k,v):
        self.sql("INSERT OR REPLACE INTO prefs VALUES(?,?)",k,v)

    def auth(self,scope,token):
        if not token or len(token)>128:
            return {}
        return self.one("SELECT id,expires FROM sessions WHERE hash=? AND scope=? AND expires>?",digest(token),scope,time.time())

    def login(self,scope,code):
        with self.lock:
            now=time.time()
            bucket=self.fails.setdefault("pc" if scope=="desktop" else "mobile",deque())
            while bucket and bucket[0]<now-60:
                bucket.popleft()
            check(len(bucket)<6, "Too many attempts. Try again in one minute.")
            ok=False
            code=text(code,64).replace(" ","").replace("-","")
            if scope=="desktop":
                ok=secrets.compare_digest(code.encode(),self.pin.encode())
            elif self.ticket and self.ticket["end"]>now and scope.split("|")[0]==self.ticket["origin"]:
                ok=secrets.compare_digest(code.encode(),self.ticket["code"].encode())
                if ok:
                    self.ticket=None
            if not ok:
                bucket.append(now)
                raise ValueError("Incorrect or expired code. Check the code on your PC.")
            token=secrets.token_urlsafe(32)
            if scope=="desktop":
                self.sql("DELETE FROM sessions WHERE scope='desktop' AND id NOT IN (SELECT id FROM sessions WHERE scope='desktop' ORDER BY created DESC LIMIT 5)")
            self.sql("INSERT INTO sessions VALUES(?,?,?,?,?)",key(),digest(token),scope,now,now+4*WEEK)
            return {"token":token}

    def update(self,jid,**data):
        data["modified"]=time.time()
        self.sql("UPDATE jobs SET "+",".join(k+"=?" for k in data)+" WHERE id=?",*data.values(),jid)

    def job(self,jid):
        r=self.one("SELECT * FROM jobs WHERE id=?",jid)
        check(r, "Task no longer exists.")
        for k in ("events","files","plan"):
            if r[k] is not None:
                r[k]=json.loads(r[k])
        return r

    def thread_data(self,tid):
        rows=self.many("SELECT * FROM jobs WHERE topic=? ORDER BY created",tid)
        for r in rows:
            for k in ("events","files","plan"):
                if r[k]!=None:
                    r[k]=json.loads(r[k])
        return rows

    def notes(self):
        return self.many("SELECT * FROM notes ORDER BY rowid DESC")

    def home(self,is_pc):
        items=self.many("""SELECT id,topic,substr(prompt,1,120) AS prompt,state,mode,created,due,modified FROM jobs
             ORDER BY state IN ('queued','running','review','applying') DESC,created DESC LIMIT 350""")
        threads=self.many("""SELECT t.topic,substr((SELECT prompt FROM jobs WHERE topic=t.topic ORDER BY created LIMIT 1),1,85) title,
            max(t.created) AS ts FROM jobs t GROUP BY t.topic ORDER BY ts DESC LIMIT 100""")
        return dict(pc=is_pc,items=items,topics=threads,notes=self.notes(),model=self.pref("model"),
                    agent_model=self.pref("agent_model"),port=self.studio.port,
                    files=self.desk.listing(),workflows=self.desk.listing(True),
                    folder=str(self.desk.files) if is_pc else "",origin=self.pref("origin") if is_pc else "",
                    devices=self.many("SELECT id,created,expires FROM sessions WHERE scope!='desktop' AND expires>?",time.time()) if is_pc else [])

    def submit(self,d):
        mode=d.get("mode","chat")
        check(mode in ("chat","agent","docx","xlsx","pptx","comfy","launch"),"Unknown task mode.")
        option=d.get("option","")
        check(isinstance(option,str) and len(option)<=128,"Unsupported option.")
        if mode=="launch":
            check(option in APPS, "Unknown PC application.")
        if mode=="comfy":
            self.desk.flow_data(option,"test")
        files=d.get("files",[])
        check(isinstance(files,list) and len(files)<=4 and all(isinstance(f,str) for f in files),
              "Use up to four attached files.")
        for name in files:
            self.desk.read(name)
        prompt=text(d.get("prompt"),12000)
        now=time.time()
        due=float(d.get("due") or now)
        check(now-120<=due<=now+366*86400,"Choose a time within the next year.")
        jid=key()
        topic=d.get("topic") or jid
        with self.lock:
            model=(self.pref("agent_model") if mode=="agent" else "") or self.pref("model")
            check(model or mode=="launch","Choose a local model in Settings on the PC first.")
            if topic!=jid:
                check(self.one("SELECT 1 FROM jobs WHERE topic=?",topic),"Chat not found.")
                check(not self.one("SELECT 1 FROM jobs WHERE topic=? AND state IN ('running','queued','review','applying')",topic),
                      "Finish the previous task in this chat first, or start a new chat.")
            check(self.one("SELECT count(*) n FROM jobs WHERE state IN ('running','queued','review')")["n"]<60,
                  "Finish or cancel older work first (60 active tasks).")
            self.sql("""INSERT INTO jobs(id,topic,prompt,files,mode,option,created,due,state,model,modified)
                VALUES(?,?,?,?,?,?,?,?,?,?,?)""",jid,topic,prompt,json.dumps(files),mode,option,now,due,"queued",model,now)
        self.wake.set()
        return dict(topic=topic,id=jid)

    def start(self):
        self.thread=threading.Thread(target=self.worker,daemon=True)
        self.thread.start()

    def worker(self):
        while not self.stopping.is_set():
            self.wake.clear()
            if not self.process_one():
                self.wake.wait(1.5)

    def process_one(self):
        with self.lock:
            row=self.one("SELECT id FROM jobs WHERE state='queued' AND due<=? ORDER BY due,created LIMIT 1",time.time())
            if not row:
                return False
            jid=row["id"]
            job=self.job(jid)
            self.running=jid
            self.update(jid, state="running")
        events=[]
        last=0
        def cancelled():
            return self.running!=jid or self.stopping.is_set()
        def on_progress(s,force=False):
            nonlocal last
            if force or time.monotonic()-last>=0.28:
                with self.lock:
                    if not cancelled():
                        self.update(jid,answer=visible(s))
                last=time.monotonic()
        def log(m):
            events.append(m)
            with self.lock:
                if not cancelled():
                    self.update(jid,events=json.dumps(events))
        try:
            past=self.many("SELECT prompt,answer FROM jobs WHERE topic=? AND state='done' ORDER BY created DESC LIMIT 8",job["topic"])
            hist=[(x["prompt"][:1300],x["answer"][:2300]) for x in reversed(past)]
            result,plan=run_job(self.studio,self.desk,job,hist,[x["value"] for x in self.notes()],on_progress,log,cancelled)
            with self.lock:
                if not cancelled():
                    self.update(jid, answer=result,plan=json.dumps(plan) if plan else None,state="review" if plan else "done")
        except Stopped:
            pass
        except Exception as e:
            with self.lock:
                if not cancelled():
                    self.update(jid,state="failed",error=readable(e))
        finally:
            self.running=None
        return True

    def dispatch(self,name,d,scope,session):
        pc=scope=="desktop"
        if name in ("models","configure","pair","revoke","memory","remove_note","remove_topic","end_pair"):
            check(pc, "Changes to this setting require the PC.")
        if name=="pc_status":
            return snapshot(self.desk.root)
        if name=="home":
            return self.home(pc)
        if name=="thread":
            return {"messages":self.thread_data(text(d.get("topic"),64))}
        if name=="logout":
            self.sql("DELETE FROM sessions WHERE id=?",session["id"])
            return {}
        if name=="models":
            if "token" in d and d["token"]:
                self.studio.token=text(d["token"],1024)
                check("\n" not in self.studio.token and "\r" not in self.studio.token,"Enter a valid token.")
            return {"models":self.studio.models()}
        if name=="configure":
            # Accept only IDs actually present on this machine.
            models=self.studio.models()
            m=d.get("model")
            agent=d.get("agent_model","")
            check(m in models and (not agent or agent in models),"Select an available model and try again.")
            with self.lock:
                self.persist("model",m)
                self.persist("agent_model",agent)
            return {}
        if name=="pair":
            origin=text(d.get("origin"),250).rstrip("/").lower()
            check(HOSTS.fullmatch(origin),"Paste the https://…ts.net address printed by Tailscale Serve, without a path.")
            code=str(secrets.randbelow(10**10)).zfill(10)
            expires=time.time()+300
            with self.lock:
                self.persist("origin",origin)
                self.ticket=dict(origin=origin,code=code,end=expires)
            return dict(code=code,expires=expires,qr=qr_svg(origin+"/#join="+code))
        if name=="end_pair":
            with self.lock:
                self.ticket=None
            return {}
        if name=="revoke":
            with self.lock:
                self.ticket=None
                self.sql("DELETE FROM sessions WHERE id=? AND scope!='desktop'",text(d.get("id"),64))
            return {}
        if name=="memory":
            v=text(d.get("value"),350)
            with self.lock:
                check(sum(len(n["value"]) for n in self.notes())+len(v)<=2600,"Remove an old memory first (2,600 character limit).")
                self.sql("INSERT INTO notes VALUES(?,?)",key(),v)
            return {}
        if name=="remove_note":
            self.sql("DELETE FROM notes WHERE id=?",text(d.get("id"),64))
            return {}
        if name=="submit":
            return self.submit(d)
        if name=="remove_topic":
            tid=text(d.get("topic"),64)
            with self.lock:
                check(not self.one("SELECT 1 FROM jobs WHERE topic=? AND state IN ('running','queued','review','applying')",tid),
                      "Cancel unfinished work before deleting the chat.")
                self.sql("DELETE FROM jobs WHERE topic=?",tid)
            return {}
        if name=="action":
            op=d.get("action")
            jid=text(d.get("id"),64)
            with self.lock:
                job=self.job(jid)
                state=job["state"]
                if op=="cancel" or op=="decline":
                    check(state in ("queued","running","review"),"Task has already finished.")
                    self.update(jid,state="cancelled",plan=None)
                    if self.running==jid:
                        self.running=None
                        try:
                            if self.studio.active and self.studio.active.sock:
                                self.studio.active.sock.shutdown(socket.SHUT_RDWR)
                        except (OSError,AttributeError):
                            pass
                    return {}
                if op=="retry":
                    check(state in ("failed","cancelled"),"Only stopped jobs can be retried.")
                    return self.submit({k:job[k] for k in ("prompt","mode","files","option")})
                check(state=="review" and op=="approve" and job["plan"],"This request is no longer waiting for approval.")
                self.update(jid,state="applying")
            try:
                status,filename=self.desk.perform(job["plan"])
                answer=job["answer"] or (job["plan"]["content"] if job["plan"]["kind"]=="write_file" else "")
                self.update(jid,state="done",output=filename,answer=(answer+"\n\n"+status).strip(),plan=None,
                            events=json.dumps(job["events"]+["Approved on "+("PC" if pc else "paired device")]))
            except Exception as e:
                err="The action could not be confirmed. Check ComfyUI on your PC before resubmitting." if job["plan"]["kind"]=="comfy" else readable(e)
                self.update(jid,state="failed",error=err,plan=None)
            return {}
        raise ValueError("Unknown request.")

    def close(self):
        self.stopping.set()
        self.wake.set()
        if self.thread:
            self.thread.join(1)
        if not self.thread or not self.thread.is_alive():
            self.db.close()


STATIC={"/":"index.html","/app.js":"app.js","/style.css":"style.css","/icons.js":"icons.js","/logo.svg":"logo.svg","/ridge.svg":"ridge.svg"}
TYPES={".html":"text/html",".css":"text/css",".js":"text/javascript",".svg":"image/svg+xml"}

def secure_scope(r):
    host=r.headers.get("host","").lower()
    origin=r.headers.get("origin","").lower()
    login=r.headers.get("tailscale-user-login","")
    if host==f"127.0.0.1:{PORT}" and not login and not r.headers.get("x-forwarded-for"):
        check(not origin or origin==LOCAL,"Local origin mismatch.")
        return "desktop"
    # Never use the identity header alone for authorization. Require a valid device session as well.
    ts_origin=origin or "https://"+host
    check(login and HOSTS.fullmatch(ts_origin) and (ts_origin=="https://"+host or host==f"127.0.0.1:{PORT}"),
          "Use the private Tailscale Serve link on an untagged device.")
    return ts_origin+"|"+digest(login)

async def bounded(request,limit):
    total=0
    data=[]
    async for block in request.stream():
        total+=len(block)
        check(total<=limit,"Upload or request exceeds the size limit.")
        data.append(block)
    return b"".join(data)

def make_app(core):
    async def respond(r:Request):
        try:
            path=r.url.path
            if path in STATIC and r.method=="GET":
                # Only static content can be seen before login. No database or paths here.
                filename=ROOT/"web"/STATIC[path]
                return Response(filename.read_bytes(),media_type=TYPES[filename.suffix])
            if not path.startswith("/api/") or r.method!="POST":
                return Response(status_code=404)
            check(r.headers.get("x-relay")=="1" and r.headers.get("origin"),"Use the Relay app.")
            scope=secure_scope(r)
            name=path[5:]
            token=r.headers.get("authorization","")
            session=core.auth(scope,token[7:]) if token.startswith("Bearer ") else {}
            if not session and name!="login":
                return JSONResponse({"error":"Please unlock Relay."},401)
            if name=="upload":
                filename=r.query_params.get("name","")
                content=await bounded(r,SIZES)
                saved=await run_in_threadpool(core.desk.store,filename,content,True)
                return JSONResponse({"name":saved})
            check(r.headers.get("content-type","").split(";")[0]=="application/json","Expected JSON.")
            d=json.loads(await bounded(r,96000))
            check(isinstance(d,dict),"Expected a JSON object.")
            if name=="login":
                return JSONResponse(core.login(scope,d.get("code")))
            if name=="download":
                filename=text(d.get("name"),110)
                b=await run_in_threadpool(core.desk.read,filename)
                return Response(b,media_type="application/octet-stream",
                                headers={"Content-Disposition":"attachment; filename*=UTF-8''"+quote(filename,safe="")})
            return JSONResponse(await run_in_threadpool(core.dispatch,name,d,scope,session))
        except Exception as exc:
            return JSONResponse({"error":readable(exc)},400)
    async def safe_response(r):
        response=await respond(r)
        response.headers.update({"Cache-Control":"no-store","X-Content-Type-Options":"nosniff","X-Frame-Options":"DENY",
              "Content-Security-Policy":"default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'",
              "Referrer-Policy":"no-referrer","Permissions-Policy":"camera=(), microphone=(), geolocation=()"})
        return response
    return Starlette(routes=[Route("/{path:path}",safe_response,methods=["GET","POST"])])

if __name__=="__main__":
    home=Path(os.environ.get("LOCALAPPDATA",str(Path.home()/".local"/"share")))/"RelayPC"
    srv=socket.socket(socket.AF_INET,socket.SOCK_STREAM)
    if os.name=="nt":
        srv.setsockopt(socket.SOL_SOCKET,socket.SO_EXCLUSIVEADDRUSE,1)
    try:
        srv.bind(("127.0.0.1",PORT))
        srv.listen(64)
    except OSError:
        sys.exit("Port 8765 is busy. If Relay is already running, open "+LOCAL+" in your browser.")
    core=Relay(home)
    core.start()
    print("\n    RELAY    |    Local assistant\n\nOpen "+LOCAL+"\nPC unlock code: "+core.pin+
          "\nKeep this window open. Ctrl+C stops Relay.\nLocal files: "+str(core.desk.files)+"\n")
    if not os.getenv("RELAY_NO_BROWSER"):
        threading.Timer(1,lambda:webbrowser.open(LOCAL+"/#join="+core.pin)).start()
    try:
        server=uvicorn.Server(uvicorn.Config(make_app(core),host="127.0.0.1",port=PORT,workers=1,
             http="h11",ws="none",proxy_headers=False,access_log=False,log_level="warning",
             server_header=False,limit_concurrency=35,timeout_keep_alive=6,timeout_graceful_shutdown=10))
        server.run(sockets=[srv])
    finally:
        core.close()
        srv.close()
