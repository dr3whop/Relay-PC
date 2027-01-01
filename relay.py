"""Relay, a small single-user Windows assistant with an optional paired phone."""
import asyncio
import base64
import hashlib
import json
import os
import re
import secrets
import socket
import sqlite3
import subprocess
import sys
import threading
import time
import webbrowser
from contextlib import ExitStack, nullcontext
from collections import deque
from datetime import datetime
from http.client import HTTPException
from pathlib import Path
from urllib.parse import quote, urlsplit
from zipfile import BadZipFile

import uvicorn
from starlette.applications import Starlette
from starlette.background import BackgroundTask
from starlette.requests import Request
from starlette.responses import Response, JSONResponse, StreamingResponse, HTMLResponse
from starlette.routing import Route
from starlette.concurrency import run_in_threadpool
from desk import APPS, Desk, SIZES, UnconfirmedFileSave, VerifiedFileSave, check
from status import snapshot
from speech import MAX_BYTES as MAX_AUDIO_BYTES, MODEL as SPEECH_MODEL, transcribe
from voice_service import VoiceService
from gpu_queue import GPUQueue, Cancelled as GPUCancelled
from desktop import Desktop, EXPIRED as DESKTOP_EXPIRED
import desktop_learning
from desktop_stop import emergency_stop
import window_control
import live_desktop
import live_game_control
import desktop_talk
import talk_session
import live_overlay
import chat_timing
import operations
import document_operations as documents
import connections
import git_connection
import snapshots
import crop_sources
import preferences
import conversations
import edited_exports
import evidence
import evidence_store
import comfy_jobs
import comfy_runtime
import movie_jobs
import movie_plan
import ace_music
import music_jobs
import orchestrator
import relay_commands
import model_handoff
import task_planning
import media_files
import web_lookup
import web_research
import academic_search
import role_registry
import second_opinion
import review
import text_ratios
import checked_planning
import project_spaces
import space_files
import temporary_chat
import library_index
import knowledge_vault
import creative_presets
import skill_catalog
import integration_studio
import library_ocr
import table_service
import local_form
import form_control
import speech_service
import voice_settings
import assistant_profiles
import recurrences
import quick_actions
import event_reflexes
import tool_provisioner
from capability_registry import TOOL_PACK
import episodic_memory
from clipboard_history import ClipboardHistory
from bambu_print_watchdog import PrintWatchdog
import image_mask
import image_edits
import learning
import approved_code
import projects
import goal_ledger
import personal_identity
import performance_lab
import voice_turns
import profile_preflight
from access import (ChatAccess, Work, paired_memory_shared, pairing_device_label,
                    prepare_pairing_audit, recent_pairing_events, revoke_paired_session,
                    save_paired_session, set_paired_memory)
from security import LocalAPIKey, PairingCooldown
import local_api_gateway
import mesh_nodes
import mesh_coordinator
import mcp_bridge
from model import Studio, Stopped, run_job, visible
from vision_images import IMAGE_TYPES, image_url
from vision_models import select_vision, vision_models, model_guide

ROOT=Path(__file__).resolve().parent
PORT=8765
LOCAL="http://127.0.0.1:"+str(PORT)
HOSTS=re.compile(r"https://[a-z0-9-]+(?:[.][a-z0-9-]+)+[.]ts[.]net")
PENDING=("queued","running","review","applying")
OFFLINE_MODES=("chat","agent","docx","xlsx","pptx")
OFFLINE_LIMIT="Unavailable in offline mode. Use local chat, attached files or document export."


def offline_job_allowed(job):
    # Only the dedicated authenticated editor can create a PDF operation.
    # The worker still revalidates the draft, request and grant before writing.
    if job["mode"] in OFFLINE_MODES:
        return True
    spec = job.get("context", {}).get("document")
    return (job["mode"]=="pdf" and job.get("origin")=="desktop" and job.get("project")==projects.OWNER
            and isinstance(spec,dict) and spec.get("mode")=="pdf" and isinstance(spec.get("edited"),dict))

WEEK=7*24*3600

def key():
    return secrets.token_hex(12)

def digest(s):
    return hashlib.sha256(s.encode()).hexdigest()

def text(x, n):
    check(isinstance(x,str) and 0<len(x.strip())<=n,"Enter text up to "+str(n)+" characters.")
    return x.strip()

def history_window(rows):
    """Use the existing eight-turn character budget, prioritizing the latest exchange."""
    def excerpt(value, limit):
        if len(value)<=limit:
            return value
        marker="\n[… excerpt omitted …]\n"
        tail=(limit-len(marker))//2
        return value[:limit-len(marker)-tail]+marker+value[-tail:]

    remaining=8*(1300+2300)
    history=[]
    for i,row in enumerate(rows):
        if remaining<500:
            break
        # Let short prompts leave space for the preceding draft, including its ending.
        budget=min(remaining,18000 if i==0 else 3600)
        prompt=excerpt(row["prompt"],min(budget//2,6000 if i==0 else 1300))
        answer=excerpt(row["answer"],budget-len(prompt))
        history.append((prompt,answer))
        remaining-=len(prompt)+len(answer)
    return history[::-1]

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

class LiveTask:
    """Ephemeral progress and instructions for one running job."""
    def __init__(self, lock):
        self.lock = lock
        self.started = time.monotonic()
        self.stage = "Preparing request"
        self.accepting = False
        self.pending = []
        self.revisions = 0
        self.research = False
        self.preparing_research = False

    def status(self, message):
        with self.lock:
            if not self.pending:
                self.stage = message

    def begin(self, *, preparing_research=False):
        with self.lock:
            if self.research and self.pending:
                raise orchestrator.ResearchUpdate()
            self.preparing_research=preparing_research
            instructions, self.pending = self.pending, []
            self.accepting = True
            return instructions

    def end(self):
        with self.lock:
            self.accepting = False
            return bool(self.pending)


class Relay:
    def __init__(self, folder, studio=None):
        root=Path(folder).absolute()
        original=profile_preflight.check_profile(root,projects.VERSION)
        self.desk=Desk(folder)
        self.offline=self.desk.offline
        self.mcp=mcp_bridge.Bridge(self.desk.mcp_config())
        self.mcp.studio=integration_studio.IntegrationStudio(self)
        self.local_api_key=LocalAPIKey()
        self.mesh=mesh_nodes.MeshNodes()
        self.tray_drafts=None
        self.github=None
        self.webhook_bridge = orchestrator.configured_webhook_bridge()
        if not self.offline and os.getenv("RELAY_ENABLE_GITHUB")=="1" and os.getenv("RELAY_OFFLINE","0")=="0":
            from github_service import GitHubService
            self.github=GitHubService(self)
        self.studio=studio or Studio(1234 if self.offline else int(os.getenv("RELAY_LM_PORT","1234")))
        self.gpu=GPUQueue(preflight=lambda lease, stage: comfy_runtime.resume_model(
            self.studio, stage, lease=lease))
        self.planner=None
        self.voice=VoiceService(self.gpu)
        self.desktop=Desktop(self.forget_desktop)
        self.talk_session=None
        self.voice_turns=voice_turns.VoiceTurns(self)
        self.creative_reviews={}
        self.presentation_link_reviews={}
        self.local_forms={}
        self.schedule_issue=False
        self.briefing_attempt=(None, 0)
        self.desktop_epoch=key()
        self.lock=threading.RLock()
        self.project_requests={}
        self.practice_pending={}
        self.evidence_pending={}
        self.practice_errors=set()
        self.improvements=None
        from recovery_center import Center
        self.recovery=Center(self,ROOT)
        from self_routing_audit import RoutingAudit, ShadowEval
        self.routing_audit = RoutingAudit()
        self.shadow_eval = ShadowEval(self)
        self.update_probe=""
        self.wake=threading.Event()
        self.stopping=threading.Event()
        self.grants={}
        check(profile_preflight.files(root)==original,profile_preflight.CHANGED)
        self.db=sqlite3.connect(self.desk.root/"relay.sqlite3", check_same_thread=False, isolation_level=None)
        try:
            profile_preflight.supported_version(self.db,projects.VERSION)
            self.db.row_factory=sqlite3.Row
            self._prepare_profile()
            self.performance_lab=performance_lab.PerformanceLab(self)
        except BaseException:
            self.db.close()
            raise
        self.feature_packs=tool_provisioner.FeaturePacks(self)
        self.pin=str(secrets.randbelow(10**10)).zfill(10)
        self.ticket=None
        self.fails=deque()
        self.pairing_cooldown=PairingCooldown()
        self.running=None
        self.live=None
        self.thread=None
        self.print_watchdog=PrintWatchdog()
        self.print_watch_thread=None
        self.reflex_thread=None
        self.reflexes=event_reflexes.Reflexes()
        self.quick_reviews={}
        self.clipboard_history=ClipboardHistory()

    def _prepare_profile(self):
        self.db.executescript("""
          PRAGMA journal_mode=WAL;
          PRAGMA foreign_keys=ON;
          CREATE TABLE IF NOT EXISTS prefs (k TEXT PRIMARY KEY,v TEXT NOT NULL);
          CREATE TABLE IF NOT EXISTS sessions (id TEXT PRIMARY KEY, hash TEXT UNIQUE, scope TEXT, created INTEGER, expires INTEGER);
          CREATE TABLE IF NOT EXISTS notes (id TEXT PRIMARY KEY, value TEXT);
          CREATE TABLE IF NOT EXISTS jobs (
            id TEXT PRIMARY KEY, topic TEXT, prompt TEXT, files TEXT, mode TEXT, option TEXT,
            created REAL, due REAL, state TEXT, model TEXT, answer TEXT DEFAULT '',
            events TEXT DEFAULT '[]', plan TEXT, output TEXT, error TEXT DEFAULT '', modified REAL);
          CREATE INDEX IF NOT EXISTS queue ON jobs(state,due);
          CREATE INDEX IF NOT EXISTS titles ON jobs(topic,created);
          CREATE TABLE IF NOT EXISTS pc_topics (topic TEXT PRIMARY KEY);
          CREATE TABLE IF NOT EXISTS remembered_desktops (
            owner TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
            topic TEXT NOT NULL REFERENCES pc_topics(topic) ON DELETE CASCADE,
            PRIMARY KEY(owner,topic));
        """)
        prepare_pairing_audit(self.db)
        if "context" not in {r["name"] for r in self.many("PRAGMA table_info(jobs)")}:
            self.sql("ALTER TABLE jobs ADD COLUMN context TEXT NOT NULL DEFAULT '{}'")
        projects.migrate(self.db,self.desk)
        import repository_journal
        from project_handoff_host import relay_host

        self.code_repairs = repository_journal.journal(self)
        self.code_repairs.recover_on_startup()
        self.project_handoff = relay_host(self, self.code_repairs)
        self.sql("""UPDATE jobs SET state='failed', error=?, plan=NULL, modified=?
                    WHERE mode='desktop' AND state IN ('running','applying','review','queued')""",
                 "Relay restarted. Check the window before sending a new Desktop task.",time.time())
        self.sql("""UPDATE jobs SET state='failed', error=?, plan=NULL, modified=?
                    WHERE mode='code' AND state IN ('running','applying','review','queued')""",
                 "Relay restarted. Check the working file and Backups before reconnecting the repository.",time.time())
        goal_ledger.recover(self)
        # An approved Relay Files write may have published before the host stopped.
        # Keep the existing Retry guard even if the readback failure was never recorded.
        self.sql("""UPDATE jobs SET state='failed', plan=NULL, error=?, modified=?,
                    context=json_set(context,'$.unconfirmedFileSave',json('true'))
                    WHERE state='applying' AND json_extract(context,'$.printLogGoal') IS NULL
                    AND CASE WHEN json_valid(plan) THEN json_extract(plan,'$.kind') END='write_file'""",
                 str(UnconfirmedFileSave()),time.time())
        self.sql("""UPDATE jobs SET state='failed', error=?, modified=? WHERE state IN ('running','applying')
                    AND json_extract(context,'$.printLogGoal') IS NULL""",
                 "Relay was interrupted. Check any output before trying again.",time.time())
        self.sql("DELETE FROM sessions WHERE expires<=?", time.time())
        for row in self.many("""SELECT d.owner,d.topic FROM remembered_desktops d
                JOIN sessions s ON s.id=d.owner JOIN pc_topics p ON p.topic=d.topic
                WHERE s.scope='desktop' AND s.expires>? AND EXISTS
                    (SELECT 1 FROM jobs j WHERE j.topic=d.topic AND j.mode='desktop')""",time.time()):
            self.desktop.restore(row["owner"],row["topic"])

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

    def pref_key(self,k):
        if self.offline and k in ("model","agent_model","vision_model","reasoning_model","response_speed","review_depth"):
            return "offline."+k
        return k

    def pref(self,k):
        return self.one("SELECT v FROM prefs WHERE k=?",self.pref_key(k)).get("v","")

    def persist(self,k,v):
        self.sql("INSERT OR REPLACE INTO prefs VALUES(?,?)",self.pref_key(k),v)

    def auth(self,scope,token):
        if not token or len(token)>128 or (self.offline and scope!="desktop"):
            return {}
        return self.one("SELECT id,expires FROM sessions WHERE hash=? AND scope=? AND expires>?",digest(token),scope,time.time())

    def login(self,scope,code,user_agent=""):
        check(not self.offline or scope=="desktop",OFFLINE_LIMIT)
        with self.lock:
            now=time.time()
            if scope!="desktop":
                self.pairing_cooldown.verify_pin(self.ticket,scope,code,now)
                token=secrets.token_urlsafe(32)
                # secure_scope only permits remote browsers through Tailscale Serve.
                save_paired_session(self.db,session_id=key(),token_hash=digest(token),scope=scope,
                                    created=now,expires=now+4*WEEK,
                                    device_label=pairing_device_label(user_agent),connection_type="Tailscale")
                self.ticket=None
                self.pairing_cooldown.reset()
                return {"token":token}
            while self.fails and self.fails[0]<now-60:
                self.fails.popleft()
            check(len(self.fails)<6, "Too many attempts. Try again in one minute.")
            code=text(code,64).replace(" ","").replace("-","")
            if not secrets.compare_digest(code.encode(),self.pin.encode()):
                self.fails.append(now)
                raise ValueError("Incorrect or expired code. Check the code on your PC.")
            token=secrets.token_urlsafe(32)
            self.sql("DELETE FROM sessions WHERE scope='desktop' AND id NOT IN (SELECT id FROM sessions WHERE scope='desktop' ORDER BY created DESC LIMIT 5)")
            self.sql("INSERT INTO sessions VALUES(?,?,?,?,?)",key(),digest(token),scope,now,now+4*WEEK)
            return {"token":token}

    def update(self,jid,**data):
        data["modified"]=time.time()
        with self.lock:
            self.sql("UPDATE jobs SET "+",".join(k+"=?" for k in data)+" WHERE id=?",*data.values(),jid)
            if data.get("state")=="done":
                learning.observe_episode(self,jid)

    def job(self,jid):
        r=self.one("SELECT * FROM jobs WHERE id=?",jid)
        check(r, "Task no longer exists.")
        for k in ("events","files","plan","context"):
            if r[k] is not None:
                r[k]=json.loads(r[k])
        return r

    def live_status(self,row,session,guide,scope):
        # Older completed Live jobs were always single-window. An entire-desktop
        # run must never expose its transiently selected window in the browser.
        scope=scope or "window"
        row.update(desktopLive=True,desktopGuide=bool(guide),desktopScope=scope)
        task=self.desktop.tasks.get(row["id"])
        if (row["state"] in ("queued","running") and session and task and task.live and
                task.choice.owner==session["id"] and task.choice.scope==scope):
            control=getattr(task,"game_control",None)
            if (control and control.ready and row["state"]=="running" and self.running==row["id"]
                    and task.expires>time.monotonic()):
                row["liveGame"]=True
            if scope=="entire":
                row["liveWindow"]="Entire desktop"
            elif task.choice.target is not None:
                row["liveWindow"]=task.choice.target.name

    def thread_data(self,tid,session=None,project=projects.OWNER):
        rows=self.many("""SELECT * FROM jobs WHERE topic=? AND (project=? OR (?='owner' AND project='legacy'))
                          ORDER BY created""",tid,project,project)
        for r in rows:
            for k in ("events","files","plan"):
                if r[k]!=None:
                    r[k]=json.loads(r[k])
            meta=json.loads(r.pop("context"))
            if (meta.get("capabilities") or meta.get("capabilityOverview")) and session and r["actor"]==session["id"]:
                r["capabilityHelp"]=True
                if meta.get("capabilityRevision"):
                    r["capabilityGuide"]=meta.get("capabilityOverview")
            if meta.get("visualRevision"):
                r["renderScene"], r["prompt"] = r["prompt"], meta["visualRevision"]
            if meta.get("repairGoal"):
                import repository_journal

                r["plan"] = None
                if repository_journal.can_view(self, session, r["actor"], project):
                    r["repairGoal"] = meta["repairGoal"]
                else:
                    r.update(answer="", events=[], error="")
            elif r["mode"]=="code":
                if not session or r["actor"]!=session["id"] or self.offline:
                    r["plan"]=None
                elif r["state"]=="done":
                    r["codeDiff"]=meta.get("codeDiff","")
                elif r["state"] in ("failed", "cancelled") and (restore := meta.get("codeRestore")):
                    r["codeRestore"]=restore
                    receipt=f"Recovery for {restore['path']}. Git checkpoint {restore['tag']}."
                    if restore["backup"]:
                        receipt+=f" Original in Relay Backups as {restore['backup']}."
                    r["error"]=" ".join(filter(None,(r["error"],receipt)))
            if r["state"] == "done" and r["output"] and meta.get("approvedOutput"):
                r["outputReceipt"] = True
            if r["state"] == "done" and meta.get("toolResult"):
                r["toolResult"] = meta["toolResult"]
            if meta.get("removedMedia"):
                r["removedMedia"]=True
                r["removedFrame"]=bool(meta.get("removedFrame"))
            if project==projects.OWNER and (r["project"]!=projects.OWNER or r["origin"]!="desktop"
                                            or r["state"] not in ("done","failed","review")):
                r["frameEligible"]=False
            if "videoSeconds" in meta:
                r["videoSeconds"]=meta["videoSeconds"]
            if meta.get("movieAce"):
                r["movieAce"]=True
            if "imageEdit" in meta:
                r["imageEdit"]=True
            if r["state"] in ("done","review") and meta.get("webEvidence"):
                r["sources"]=orchestrator.source_links(meta)
            if meta.get("desktopLive"):
                self.live_status(r,session,meta["desktopGuide"],meta.get("desktopScope"))
            if project==projects.OWNER and r["mode"]=="desktop":
                desktop_talk.annotate(self,r,session)
            if "recurrence" in meta:
                r["recurring"]=True
            if "assistantProfile" in meta:
                r["profileTurn"]=True
            if speech_service.eligible(self,r,meta,session,project):
                r["canSpeak"]=True
            if session and r["actor"]==session["id"]:
                if not self.offline and self.desktop_session(session["id"]) and skill_catalog.eligible_receipt(r,meta):
                    r["canTeachSkill"]=True
                if r["mode"]=="pptx" and r["state"]=="review":
                    from presentation_media import can_review_links

                    if can_review_links(self,session,r,meta):
                        r["canReviewPresentationLinks"]=True
                if project==projects.OWNER and r["mode"]=="comfy":
                    r.update(movie_jobs.live_movie_fields(meta))
                if r["mode"]=="music" and r["state"] in ("failed","cancelled") and not self.offline:
                    r["canRetryMusic"]=True
                r.update(second_opinion.controls(self,r,meta))
                if (project==projects.OWNER and r["state"]=="done" and r["option"]=="auto-movie"
                        and r["mode"]=="comfy" and r["output"] and meta.get("movie")
                        and not meta.get("branch") and self.desktop_session(session["id"])):
                    r["storyboard"]=movie_plan.formatted(meta["movie"]["plan"])
                    if "productionReceipt" in meta["movie"]:
                        r["productionReceipt"]=meta["movie"]["productionReceipt"]
                    if meta.get("movieQuality"):
                        r["movieQuality"]=meta["movieQuality"]
            if r["project"]==projects.OWNER and r["mode"] in ("agent","comfy"):
                receipt=comfy_jobs.info(self,r["id"])
                if receipt and not (meta.get("removedMedia") and not r["output"] and receipt.get("output")):
                    r["comfyReceipt"]=receipt
            if meta.get("printLogSha256") and r["state"]=="done":
                snapshot=evidence_store.public(self,r["project"],r["id"])
                if snapshot is not None:
                    r["evidence"]=snapshot
            r["canExport"]=bool(r["project"]==projects.OWNER and r["origin"]=="desktop" and
                                r["actor"] and bool(meta.get("offline"))==self.offline)
            if meta.get("branch"):
                r["branched"]=True
            for internal in ("actor","project","request_id","request_hash","origin"):
                r.pop(internal,None)
            if meta.get("workbook"):
                r["workbook"]=True
            if meta.get("document"):
                r["documentCopy"]=True
                if "edited" in meta["document"]:
                    r["editedFrom"]=meta["document"]["edited"]["source"]
            if r["mode"]=="desktop" and r["state"]=="review":
                task=self.desktop.tasks.get(r["id"])
                if task and session and meta.get("owner")==session["id"] and task.review:
                    r["plan"]=dict(task.review)
            r["links"]=self.link_titles(meta.get("links",[]),project)
            r["targets"]=meta.get("targets",[])
            if r.get("plan"):
                r["plan"].pop("revision",None)
        return rows

    def pc_only(self,topic):
        return bool(self.one("SELECT 1 FROM pc_topics WHERE topic=?",topic))

    def link_titles(self,ids,project):
        result=[]
        for tid in ids:
            item=self.one("""SELECT topic,substr(prompt,1,85) AS title FROM jobs WHERE topic=?
                AND (project=? OR (?='owner' AND project='legacy')) ORDER BY created LIMIT 1""",tid,project,project)
            if item:
                result.append(item)
        return result

    def linked_context(self,job):
        excerpts=[]
        project=job["project"]
        for link in self.link_titles(job["context"].get("links",[]),project):
            if self.pc_only(link["topic"]) and not self.pc_only(job["topic"]):
                continue
            turns=self.many("""SELECT substr(prompt,1,350) AS question,substr(answer,1,900) AS answer
                FROM jobs WHERE topic=? AND state='done' AND modified<=?
                AND (project=? OR (?='owner' AND project='legacy')) ORDER BY created DESC LIMIT 4""",
                link["topic"],job["created"],project,project)
            if turns:
                excerpts.append({"title":link["title"],"turns":turns[::-1]})
        return excerpts

    def file_access(self,session,d):
        topic=d.get("topic") or ""
        if topic:
            check(isinstance(topic,str) and self.one("SELECT 1 FROM jobs WHERE topic=?",topic),"Chat not found.")
        else:
            draft=d.get("draft")
            check(isinstance(draft,str) and re.fullmatch("[0-9a-f]{24}",draft),"Reopen the file access panel.")
            topic="draft-"+draft
        with self.lock:
            key=(session["id"],topic)
            if key not in self.grants:
                self.grants[key]=ChatAccess(self.desk)
                self.grants[key].lock=self.lock
            access=self.grants[key]
        return access.change(d)

    def work_for(self,job,cancelled):
        meta=job["context"]
        if "revision" not in meta:
            return None
        key=(meta["owner"],job["topic"])
        with self.lock:
            grant=self.grants.get(key)
        def authorize():
            check(not cancelled(),"Task stopped.")
            check(grant and self.grants.get(key) is grant and self.one(
                "SELECT 1 FROM sessions WHERE id=? AND scope='desktop' AND expires>?",key[0],time.time()),
                "File access expired. Grant access in this chat and send a new request.")
        authorize()
        return Work(grant,meta,authorize)

    def register_artifact(self,name,project,sha256):
        with self.lock:
            projects.register(self.db,name,project,sha256)

    def _register_reviewed_save(self, filename: str, project: str, saved: VerifiedFileSave):
        if saved.filename != filename or hashlib.sha256(self.desk.read(filename)).hexdigest() != saved.sha256:
            raise UnconfirmedFileSave()
        self.register_artifact(saved.filename, project, saved.sha256)

    def upload(self,name,content,project):
        with self.lock:
            saved=self.desk.store_verified(name,content,upload=True)
            self.register_artifact(saved,project,hashlib.sha256(content).hexdigest())
            return saved

    def notes(self,project=projects.OWNER):
        return self.many("""SELECT id,value FROM notes WHERE project=? OR (?='owner' AND project='legacy')
                          ORDER BY rowid DESC""",project,project)

    def topic_allowed(self,topic,project):
        record=self.one("SELECT project FROM jobs WHERE topic=? ORDER BY created LIMIT 1",topic)
        return bool(record and projects.allowed(project,record["project"]))

    def workspace_jobs(self, is_pc, project, columns):
        # Both readers use exactly the same workspace and private-topic predicates.
        visible = " WHERE (project=? OR (?='owner' AND project='legacy')) "
        if not is_pc:
            visible += " AND topic NOT IN (SELECT topic FROM pc_topics) "
        return self.many(f"SELECT {columns} FROM jobs"+visible+
                         " ORDER BY state IN ('queued','running','review','applying') DESC,created DESC LIMIT 350",
                         project,project)

    def home(self,is_pc,session=None,*,workspace_revisions=False):
        workspace=project_spaces.view(self,session) if is_pc and session and self.desktop_session(session.get("id")) else None
        project=workspace["project"] if workspace else projects.workspace(is_pc,session or {"id":"anonymous"})
        named=space_files.is_named(project)
        personal=is_pc and not named
        with self.lock:
            pairing_audit=recent_pairing_events(self.db) if personal else []
            quick_pending=quick_actions.pending(self) if personal and workspace and not self.offline else 0
            reflex_notices = self.reflexes.view(paired=not is_pc) if (
                session and not self.offline and (not is_pc or (personal and workspace))) else []
        items=self.workspace_jobs(is_pc,project,"id,topic,substr(prompt,1,120) AS prompt,state,mode,created,due,modified")
        threads=conversations.recent(self,project)
        files=space_files.listing(self,project) if named else [f for f in self.desk.listing() if projects.can_read(self,f["name"],project)]
        if personal and workspace and project==projects.OWNER:
            media_files.mark(self,session["id"],files)
            if workspace_revisions:
                media_files.mark_workspace_downloads(self,session,workspace["version"],files)
        copies=personal and bool(self.one("SELECT enabled FROM workbook_grant WHERE project='owner'")["enabled"])
        selected_packs=tool_provisioner.enabled(self)
        windows_personal=bool(personal and workspace and not self.offline and sys.platform=="win32")
        live_available=windows_personal and "desktop" in selected_packs
        media_available=windows_personal and "media" in selected_packs
        voice_available=windows_personal and "voice" in selected_packs
        development=self.desk.root.parent/"RelayDevelopment"/"Relay-Code"
        if windows_personal and self.improvements:
            self.improvements.observe(session,workspace["version"])
            self.shadow_eval.observe(dict(id=session["id"], _version=workspace["version"]))
        return dict(pc=is_pc,offline=self.offline,desktopEpoch=self.desktop_epoch if personal else None,
                    improvementCount=learning.improvement_count(self,session,project,workspace["version"]) if workspace else 0,
                    sourceImprovements=bool(windows_personal and self.improvements),
                    repositoryCoding=windows_personal,
                    repositoryCopy=str(development) if windows_personal and (development/".git").is_dir() else "",
                    featurePacks=sorted(selected_packs) if personal and workspace and not self.offline else None,
                    featureSetup=bool(personal and workspace and not self.offline and
                                      self.feature_packs.first_launch()),
                    desktopMethods=bool(personal and not self.offline and "desktop" in selected_packs),
                    liveDesktop=live_available,liveGameVoice=live_available and voice_available and SPEECH_MODEL.is_file(),
                    desktopTalk=live_available and voice_available and SPEECH_MODEL.is_file(),
                    talkSession=voice_available and SPEECH_MODEL.is_file(),
                    pairedTalk=bool(not is_pc and session and not self.offline and sys.platform=="win32"
                                    and "voice" in selected_packs and SPEECH_MODEL.is_file()),
                    voiceSettings=voice_settings.settings(self) if voice_available else None,
                    autoRoute=windows_personal,autoComfy=media_available,
                    aceMusic=media_available and ace_music.available(),
                    movieScores=movie_jobs.score_choices(self) if media_available else [],
                    movieDefaultQuality=comfy_runtime.default_movie_quality(getattr(self.studio,"hardware_limits",None))
                                        if media_available else "",
                    movieNarrator=movie_jobs.movie_sound.installed() if media_available else "",
                    workspace=workspace,previousSources=bool(named and workspace),
                    draftSession=digest("draft-session|"+session["id"]) if workspace else "",
                    draftScope=digest("drafts|"+project+"|"+session["id"]) if is_pc and session and session.get("id") else "",
                    displayName=self.pref("display_name") if is_pc else "",
                    identity=personal_identity.view(self,session,is_pc),
                    performanceShared=bool(not is_pc and not self.offline and session and
                                           performance_lab.paired_allowed(self,session["id"])),
                    documentCopies=personal and documents.enabled(self),
                    replyStyle=preferences.get(self,project) if is_pc else None,
                    assistantProfile=assistant_profiles.current(self,project) if workspace else None,
                    github=bool(self.github and personal and workspace and not self.offline),
                    items=items,topics=threads,notes=project_spaces.notes(self,project) if workspace else self.notes(project),
                    model=self.pref("model"),workbookCopies=copies,
                    primaryModel=self.studio.primary_model if isinstance(self.studio,Studio) and not self.offline else "",
                    agent_model=self.pref("agent_model"),port=self.studio.port,
                    vision_model=self.pref("vision_model"),fast=self.pref("response_speed")!="default",
                    reviewDepth=self.pref("review_depth") or "standard",
                    files=files,workflows=self.desk.listing(True) if personal else [],
                    folder=str(self.desk.files) if personal else "",origin=self.pref("origin") if personal else "",
                    projectSkills=bool(named and workspace and not self.offline and self.one(
                        "SELECT 1 FROM relay_skills WHERE project=? AND state='enabled'",project)),
                    savedMemory=bool(not is_pc and session and paired_memory_shared(self, session["id"])),
                    devices=self.many("""SELECT s.id,s.created,s.expires,(m.session_id IS NOT NULL) AS savedMemory,
                        (a.session_id IS NOT NULL) AS appearanceShared,(b.session_id IS NOT NULL) AS performanceShared
                        FROM sessions s LEFT JOIN paired_memory m ON m.session_id=s.id
                        LEFT JOIN paired_appearance a ON a.session_id=s.id
                        LEFT JOIN paired_performance b ON b.session_id=s.id
                        WHERE s.scope!='desktop' AND s.expires>?""",time.time()) if personal else [],
                    pairingAudit=pairing_audit,quickPending=quick_pending,reflexNotices=reflex_notices,
                    printWatchdog=self.print_watchdog.view(paired=True)
                    if session and not self.offline and (not is_pc or (personal and workspace)) else None)

    @staticmethod
    def checked_answer(prompt):
        """Use the same narrow, whole-question calculators for Talk, Auto and the worker."""
        return text_ratios.calculate(prompt) or checked_planning.calculate(prompt)

    def submit(self,d,session=None,*,paired=None,retrying=False,search=False,routed_key=None,setting=False,
               article=False,paper=False,research_from="",deep=False,academic=False,coding=None,source_request=None,
               planned_reasoning=False,question="",capabilities=False,related="",image_edit=None,clipboard=None,
               revision_request="",workbook_source_sha="",vault_question=None,creative_render=None,creative_draft=None,
               skill_task=None,skill_message="",help_overview=False,help_submitted_at=None):
        help_submitted_at = help_submitted_at or time.time()
        project=projects.workspace(paired is None,paired or session)
        named=space_files.is_named(project)
        actor=(paired or session or {}).get("id")
        origin="paired" if paired else "desktop" if session else "legacy"
        mode=d.get("mode","chat")
        tool_provisioner.require(self,tool_provisioner.MODES.get(mode) if isinstance(mode,str) else None)
        if "previousSources" in d:
            check(origin=="desktop" and named and mode=="chat" and not retrying and not d.get("branch")
                  and type(d["previousSources"]) is list,
                  "Choose previous sources in the current project Chat.")
        if "assistantProfile" in d:
            check(origin=="desktop" and mode=="chat" and not retrying,
                  "Choose a profile in Memory for a new text Chat on this PC.")
        if named:
            check(session and mode=="chat" and not any(d.get(k) for k in
                  ("draft","option","targets","due","window","desktopScope","desktopAuto","saveCopy")),
                  "Use Chat with project attachments, or switch to Personal for PC tools.")
        check(not paired or mode not in ("desktop","comfy","music") or mode=="comfy" and creative_render is not None,
              "Use this feature on the PC.")
        check(not self.offline or mode in OFFLINE_MODES,OFFLINE_LIMIT)
        check(mode in ("chat","agent","docx","xlsx","pptx","comfy","launch","desktop","music")
              or (mode=="code" and coding is not None),"Unknown task mode.")
        check(mode=="music" or not {"musicSeconds","musicLyrics"}.intersection(d),
              "Choose Create music to set a duration or lyrics.")
        is_live=d.get("desktopAuto")=="live"
        if is_live or any(k in d for k in ("desktopLive","desktopGuide","desktopEpoch")):
            check(is_live and d.get("desktopLive") is True and type(d.get("desktopGuide")) is bool
                  and mode=="desktop" and d.get("desktopScope","window") in ("window","entire")
                  and not retrying and d.get("requestId") is None
                  and d.get("desktopEpoch")==self.desktop_epoch and project==projects.OWNER and session,
                  "Choose a new Live Desktop target on this PC.")
        remember=d.get("desktopRemember",False)
        check(remember is False or (remember is True and mode=="desktop" and
              d.get("desktopScope")=="entire" and d.get("desktopAuto") is True),
              "Only an explicit Entire desktop selection can be remembered.")
        if mode=="desktop":
            check(session,"Use Desktop on the PC.")
            check(not any(d.get(k) for k in ("files","targets","links","due","option","draft")),
                  "Desktop accepts a window and a message only.")
        option=d.get("option","")
        check(isinstance(option,str) and len(option)<=128,"Unsupported option.")
        if mode=="launch":
            check(option in APPS, "Unknown PC application.")
        label_version=None
        if mode=="comfy" and option=="auto-video" and creative_render is None and isinstance(d.get("prompt"),str):
            if orchestrator.screenplay(d["prompt"]) or orchestrator.movie_request(d["prompt"]):
                option="auto-movie"
        automatic=mode=="comfy" and option in comfy_runtime.OPTIONS
        movie=automatic and option=="auto-movie"
        video=automatic and option in ("auto-animate","auto-video")
        check(movie or not {"shotFrames","movieScore","reuseMovie","movieQuality","movieVoice"}.intersection(d),"Shot references, quality and scores require Cinematic clip.")
        if "movieVoice" in d:
            import movie_sound
            check(d.get("movieScore") in ("narrated","ace-narrated") and d["movieVoice"] in tuple(movie_sound.VOICES),
                  "Choose a listed voice with local narration.")
        check("videoSeconds" not in d or video,"Choose Cinematic clip (30s) for a screenplay, or send one shot."
              if movie else "Choose an automatic video to set a duration.")
        generate_frame=d.get("generateFrame",False)
        check(type(generate_frame) is bool and (not generate_frame or
              (automatic and option=="auto-animate" and not d.get("files"))),"Choose one source for the first frame.")
        if automatic:
            check((session and not paired and not named or paired and creative_render is not None and not movie)
                  and not self.offline and len(d.get("prompt",""))<=(12000 if movie else 4000)
                  and not any(d.get(k) for k in ("quickLabel","targets","links","due","branch")),
                  "Use a short automatic ComfyUI request in Personal.")
            check(movie or not d.get("files") or (option=="auto-animate" and type(d["files"]) is list
                  and len(d["files"])==1 and type(d["files"][0]) is str and Path(d["files"][0]).suffix.lower() in IMAGE_TYPES),
                  "Choose one starting image for image-to-video, or leave it blank.")
        elif mode=="comfy":
            graph,version,node=self.desk.flow_data(option,"test")
            if graph[node]["class_type"]=="TextOverlay":
                check(not any(d.get(k) for k in ("files","targets","links")),
                      "Text labels use the typed message alone. Detach files and linked chats first.")
                label_version=version
        files=d.get("files",[])
        limit=7 if movie else 4
        check(isinstance(files,list) and len(files)<=limit and all(isinstance(f,str) for f in files),
              "Choose up to six starting images and one WAV." if movie else "Use up to four attached files.")
        prompt=text(d.get("prompt"),12000)
        triage=(origin=="desktop" and project==projects.OWNER and not files
                and not (retrying or setting or clipboard or search or research_from or image_edit)
                and orchestrator.github_triage_request(d))
        if triage:
            setting=True
        utility = (orchestrator.chat_utility(d) if (paired or session and project==projects.OWNER)
                   and not (retrying or setting or clipboard or search or research_from or image_edit) else "")
        if (not utility and origin=="desktop" and project==projects.OWNER and routed_key is None
                and not (self.offline or retrying or setting or clipboard or search or research_from or image_edit)):
            utility = orchestrator.explicit_prompt_rewrite(d)
        plain_help = (origin in ("desktop", "paired") and mode == "chat" and not files and not utility
                      and not (retrying or setting or clipboard or search or research_from or image_edit)
                      and not any(d.get(k) for k in
                                  ("assistantProfile","due","option","targets","links","branch","draft","saveCopy")))
        if plain_help and relay_commands.help_overview_request(prompt):
            help_overview = True
        if (plain_help and not help_overview and origin == "desktop" and project == projects.OWNER
                and routed_key is None and not learning.memory_message(prompt)
                and orchestrator.relay_help_request(prompt)):
            setting = capabilities = True
        check(not help_overview or plain_help, "Ask for an overview in a text chat without attachments.")
        memory_chat=(origin in ("desktop","paired") and mode=="chat" and not retrying and not files and not utility
                     and not (clipboard or setting or search or research_from or image_edit)
                     and not any(d.get(k) for k in ("due","option","targets","links","branch"))
                     and learning.memory_message(prompt))
        memory_command=memory_chat and learning.memory_command(prompt)
        if movie:
            check("movieQuality" not in d or d["movieQuality"] in ("standard","wan","wan-full","ltx"),
                  "Choose an available cinematic quality.")
            images=[f for f in files if Path(f).suffix.lower() in IMAGE_TYPES]
            board=movie_plan.storyboard(prompt)
            count=len(board["shots"]) if board else 5
            frames=d.get("shotFrames",images+[""]*(count-len(images)))
            soundtrack=movie_jobs.inputs(files,frames)
            media_studio=(orchestrator.media_studio_request(prompt)
                          if not board and not soundtrack and "movieScore" not in d and "reuseMovie" not in d
                          else None)
            if media_studio is not None:
                movie_jobs.validate_studio_request(**media_studio)
            if count==6 and len(frames)==5:
                frames=frames+[""]
            check(len(frames)==count,"Add a Shot 6 line to the storyboard to use a sixth frame.")
            hashes={}
        seconds=(orchestrator.video_seconds(prompt,d.get("videoSeconds")) or 5) if video else None
        check(mode == "chat" or movie or not any(Path(f).suffix.lower()==".wav" for f in files),
              "Attach WAV in Chat or use it as a Cinematic clip soundtrack.")
        want_open=None if retrying or d.get("branch") is not None else projects.workbook_request(d,prompt,files)
        request_id,request_hash=routed_key or projects.request_key(d)
        check(not request_id or actor,"A signed-in session is required.")
        if want_open is not None:
            check(session and project==projects.OWNER and self.desktop_session(actor),
                  "Run verified workbook copies from your signed-in PC.")
            check(not want_open or not self.offline,
                  "Offline mode can save the copy. Remove the request to open it.")
        now=time.time()
        due=float(d.get("due") or now)
        check(now-120<=due<=now+366*86400,"Choose a time within the next year.")
        jid=key()
        topic=d.get("topic") or jid
        links=d.get("links",[])
        targets=d.get("targets",[])
        check(isinstance(topic,str) and isinstance(links,list) and len(links)<=3
              and all(isinstance(t,str) and t!=topic for t in links) and len(set(links))==len(links),
              "Choose up to three other chats.")
        check(isinstance(targets,list) and len(targets)+len(files)<=limit,
              "Choose up to six starting images and one WAV." if movie else "Use up to four files in total.")
        with self.lock:
            if request_id:
                previous=self.one("SELECT id,topic,request_hash,project FROM jobs WHERE actor=? AND request_id=?",actor,request_id)
                if previous:
                    check(previous.pop("project")==project,"This request belongs to another project.")
                    check(previous.pop("request_hash")==request_hash,"This request ID belongs to a different task.")
                    return previous
            if mode == "music":
                if not d.get("musicLyrics") and (song := music_jobs.structured_song(self, actor, d)):
                    d = dict(d, **{"prompt": song["prompt"], "musicLyrics": song["musicLyrics"]})
                    if "musicSeconds" in song:
                        d.setdefault("musicSeconds", song["musicSeconds"])
                    prompt = d["prompt"]
                music = music_jobs.prepare(self,session,d)
            branch=conversations.prepare_branch(self,d,project)
            document=documents.prepare(self,d,actor,project,origin)
            if document and routed_key:
                document["digest"]=request_hash
            table_sources=[]
            office_inputs=[]
            if named:
                inputs=space_files.snapshot(self,session,project,session["_version"],files,
                                            topic=topic,previous=d.get("previousSources"))
            else:
                if (not routed_key and not retrying and origin=="desktop" and project==projects.OWNER
                        and not (setting or utility or search or research_from or coding)):
                    image_edit=image_edits.resolve(self,session,d)
                if image_edit:
                    files=image_edit["names"]
                    image_edit["inputs"]=[]
                if automatic and option=="auto-animate" and not files and not generate_frame:
                    files=orchestrator.source_files(self,topic,prompt,"animate",[])
                for name in files:
                    raw=projects.read(self,name,project)
                    suffix=Path(name).suffix.lower()
                    if origin=="desktop" and project==projects.OWNER and suffix in documents.OFFICE_SOURCE_TYPES:
                        revision=self.one("SELECT id,revision FROM artifacts WHERE normalized=?",name.casefold())
                        snapshot={"name":name,"sha256":hashlib.sha256(raw).hexdigest(),"artifact":revision}
                        office_inputs.append(snapshot)
                        if suffix in (".csv",".xlsx"):
                            table_sources.append(snapshot)
                    if movie:
                        hashes[name]=hashlib.sha256(raw).hexdigest()
                    if image_edit:
                        image_edit["inputs"].append(dict(name=name,sha256=hashlib.sha256(raw).hexdigest()))
            model=(self.pref("agent_model") if mode=="agent" else "") or self.pref("model")
            if model and isinstance(self.studio, Studio) and not self.offline:
                model=self.studio.primary_model
            calculation=(mode in ("chat","agent") and len(files)==1 and not links and not targets
                         and Path(files[0]).suffix.lower() in (".csv",".xlsx") and evidence.parse_question(prompt))
            report=evidence.report_question(prompt) if mode=="docx" else None
            if report:
                check(origin=="desktop" and project==projects.OWNER and self.desktop_session(actor)
                      and len(files)==1 and Path(files[0]).suffix.lower() in (".csv",".xlsx")
                      and not (links or targets or branch or d.get("due") or search or research_from),
                      "Attach one CSV or XLSX print log in Personal without other sources or a schedule.")
            ratio=(mode in ("chat","agent") and not (files or links or targets or branch)
                   and self.checked_answer(prompt) is not None)
            check(model or utility or memory_command or (clipboard and clipboard[0]=="copy")
                  or image_edit or setting or automatic or ratio or label_version or calculation or report or skill_task
                  or skill_message or help_overview or want_open is not None
                  or mode in ("launch","desktop","music"),"Choose a local model in Settings on the PC first.")
            if topic!=jid:
                check(self.topic_allowed(topic,project),"Chat not found.")
                check(not self.one("SELECT 1 FROM jobs WHERE topic=? AND state IN ('running','queued','review','applying')",topic),
                      "Finish the previous task in this chat first, or start a new chat.")
            check(self.one("""SELECT count(*) n FROM jobs WHERE state IN ('running','queued','review','applying')
                              AND (project=? OR (?='owner' AND project='legacy'))""",project,project)["n"]<60,
                  "Finish or cancel older work first (60 active tasks).")
            for linked in links:
                check(self.topic_allowed(linked,project) and self.one("SELECT 1 FROM jobs WHERE topic=? AND state='done'",linked),
                      "A linked chat has no completed messages. Unlink it and try again.")
            private=(origin=="desktop" and memory_command) or any(self.pc_only(t) for t in [topic,*links])
            check(session or not private,"This chat is available only on the PC.")
            meta={"links":links,"fast":self.pref("response_speed")!="default","vision_model":self.pref("vision_model")}
            if table_sources:
                meta["tableSources"]=table_sources
            if office_inputs and len(office_inputs)==len(files) and mode in ("chat","docx","pptx"):
                meta["officeSourceInputs"]=office_inputs
            if isinstance(session,local_api_gateway.GatewayActor):
                meta["gatewayHistory"]=session.history
                meta["gatewayInstructions"]=session.instructions
                if session.satellite:
                    meta.update(memoryOff=True, meshInference=True)
                private=True
            if skill_task is not None:
                meta.update(relaySkill=skill_task["marker"],relaySkillInputs=skill_task["inputs"],memoryOff=True)
                private=True
            if "skillReview" in d:
                check(mode=="desktop" and session and not retrying and not is_live and
                      d.get("desktopScope")=="entire" and d.get("desktopAuto") is True and not remember,
                      "Choose Entire desktop for this layout and grant access for this run.")
                meta["relaySkill"]=skill_catalog.layout_review(self,session,project,d["skillReview"],prompt)
                private=True
            if skill_message:
                meta.update(relaySkillMessage=skill_message,memoryOff=True)
                private=True
            if creative_draft is not None:
                meta.update(creativeDraft=creative_draft,creativeVersion=(session or {}).get("_version",0),memoryOff=True)
                private=origin=="desktop"
            if vault_question is not None:
                meta={"vaultQuestion": vault_question, "vaultVersion": session["_version"], "memoryOff": True}
                private=True
            if utility:
                meta.update(chatUtility=utility, memoryOff=True)
                if origin == "desktop":
                    meta["chatUtilityVersion"] = session.get("_version", 0)
                    private = True
            if clipboard:
                check(origin=="desktop" and self.desktop_session(actor) and not self.offline
                      and project==projects.OWNER and mode=="chat" and not retrying
                      and not (files or links or targets or branch or search or d.get("due")),
                      "Use clipboard commands directly in Personal on this PC.")
                meta.update(clipboard=clipboard, clipboardVersion=session.get("_version",0), memoryOff=True)
                private=True
            if help_overview:
                check(not self.stopping.is_set(), "Relay is restarting.")
                if paired:
                    from access import active_paired_session

                    check(active_paired_session(self, actor), "The paired connection expired.")
                    overview_scope = "paired"
                else:
                    project_spaces.require_current(self, session, project, session.get("_version", 0))
                    overview_scope = "offline" if self.offline else "project" if named else "personal"
                grounding_start = time.perf_counter()
                overview_answer, revision = relay_commands.capability_overview(overview_scope)
                meta.update(capabilityOverview=overview_scope, capabilityRevision=revision, memoryOff=True,
                            helpTiming=dict(submit_to_queue_ms=round((now - help_submitted_at) * 1000, 2),
                                            queue_wait_ms=0, gpu_wait_ms=0,
                                            grounding_ms=round((time.perf_counter() - grounding_start) * 1000, 2)))
                private = origin == "desktop" and not named
            if setting:
                check(origin=="desktop" and (triage or capabilities or not self.offline) and project==projects.OWNER and mode=="chat"
                      and not (files or links or targets or branch or search or d.get("due")),
                      "Change Relay settings directly in Personal.")
                meta["relaySetting"]=session.get("_version",0)
                if capabilities:
                    meta.update(capabilities=True, helpSubmittedAt=help_submitted_at, memoryOff=True)
                if triage:
                    meta["githubTriage"]=True
                private=True
            if automatic:
                check(creative_render is not None and paired or self.desktop_session(actor),
                      "Start ComfyUI from the original authorized session.")
                if not paired:
                    private=True
                    meta["owner"]=actor
                if creative_render is not None:
                    meta["creativeRender"]=dict(creative_render,version=creative_presets.VERSION)
                if movie:
                    meta.update(shotFrames=frames,movieInputs=hashes)
                    if not board and not files:
                        meta.update(movie_jobs.story_source(self,topic,actor,prompt))
                    subject=prompt
                    if meta.get("movieSource"):
                        story=movie_jobs._source_text(self,topic,actor,meta["movieSource"])
                        meta["sourceHash"]=hashlib.sha256(story.encode()).hexdigest()
                        subject+="\n"+story
                    if media_studio is not None:
                        meta["mediaStudio"]=media_studio
                        meta["movieAce"]=media_studio["include_music"]
                        meta["movieNarration"]=media_studio["include_narration"]
                        default_voice=movie_jobs.auto_narrator("") if meta["movieNarration"] else ""
                    else:
                        default_voice=(movie_jobs.auto_narrator(prompt) if routed_key is not None
                                       and "movieScore" not in d and not soundtrack and not board else "")
                        choice="narrated" if default_voice else d.get("movieScore")
                        meta.update(movie_jobs.soundtrack_choice(self,subject,choice,soundtrack))
                    if meta.get("movieNarration"):
                        meta["movieVoice"]=d.get("movieVoice",default_voice or "qwen")
                    if not board:
                        meta["directMovie"]=True
                    # Pin the model at submission. Missing quality in a saved job is legacy Wan Standard.
                    quality=d.get("movieQuality")
                    if "reuseMovie" in d:
                        prior=movie_jobs.previous_movie(self,topic,actor,d["reuseMovie"])
                        previous_quality=prior.get("movieQuality","standard")
                        check(quality is None or quality==previous_quality,
                              "Reuse matching shots only at the same video quality.")
                        quality=previous_quality
                        meta["reuseMovie"]=d["reuseMovie"]
                    elif quality is None:
                        limits=getattr(self.studio,"hardware_limits",None)
                        quality=comfy_runtime.default_movie_quality(limits) if limits else comfy_runtime.default_movie_quality()
                    if quality and quality!="standard":
                        meta["movieQuality"]=quality
                    check(board or model or media_studio,"Select a local chat model in Settings to plan the shots.")
                elif files:
                    meta["initialFrame"]=hashlib.sha256(raw).hexdigest()
                if seconds:
                    meta["videoSeconds"]=seconds
            if paper:
                meta["paper"]=True
            if question:
                meta["question"]=question
                private=True
            if routed_key is not None and mode=="chat" and not setting:
                meta["personalAuto"]=True
            if search or research_from:
                check(session and not named and not paired and not self.offline and mode in ("chat","docx","pptx","xlsx"),
                      "Start web research in Personal on this PC.")
                if deep:
                    meta["deepResearch"]=True
                if related:
                    meta["relatedTopic"]=related
                if research_from:
                    meta["researchFrom"]=research_from
                    if source_request:
                        meta["sourceRequest"]=source_request
                else:
                    meta["webQuery"]=search
                    if academic:
                        meta["academicSearch"]=True
                    if article:
                        meta["wikipedia"]=True
                private=True
            if named:
                meta["spaceFiles"]=inputs
            if not project_spaces.memory_enabled(self,project):
                meta["memoryOff"]=True
            if calculation:
                meta["printLogSha256"]=inputs[0]["sha256"] if named else hashlib.sha256(raw).hexdigest()
            if report:
                meta["printLogReport"]=dict(name=files[0],sha256=hashlib.sha256(raw).hexdigest())
                private=True
                model=""
            if ratio:
                meta["textRatio"]=True
                model=""
            if label_version:
                meta["labelVersion"]=label_version
            if origin=="desktop" and mode in ("chat","agent") and not d.get("ignoreStyle"):
                meta["replyStyle"]=preferences.get(self,project)
            routed_capability = orchestrator.capability_route(d)
            if routed_capability:
                meta["capabilityRoute"] = dict(routed_capability, version=session.get("_version", 0))
            if revision_request:
                meta["visualRevision"] = revision_request
            if self.offline:
                meta["offline"]=True
            access=None
            if mode=="music":
                meta.update(owner=actor,music=music)
                private=True
                model="ACE Music V1 Flash"
            elif image_edit:
                meta["imageEdit"]=image_edit
                private=True
            elif branch:
                check(actor and (paired or self.desktop_session(actor)),"Sign in before branching a chat.")
                meta["branch"]=branch
                private=project==projects.OWNER
            elif document:
                meta.update(owner=actor,document=document)
                private=True
            elif want_open is not None:
                grant=self.one("SELECT * FROM workbook_grant WHERE project=?",project)
                check(grant.get("enabled"),"Enable verified workbook copies in Local settings.")
                fingerprint=hashlib.sha256(raw).hexdigest()
                check(not workbook_source_sha or fingerprint==workbook_source_sha,
                      "The print log changed since the previous analysis. Attach the current file.")
                self.register_artifact(files[0],project,fingerprint)
                artifact=self.one("SELECT id,revision FROM artifacts WHERE normalized=?",files[0].casefold())
                meta.update(owner=actor,workbook=dict(source=files[0],sha256=fingerprint,open=want_open,
                    project=project,actor=actor,revision=grant["revision"],artifact=artifact,
                    chart=projects.workbook_chart_requested(prompt)))
                private=True
            elif mode=="desktop":
                check(self.desktop_session(session["id"]),DESKTOP_EXPIRED)
                if is_live:
                    project_spaces.require_current(self,session,project,session.get("_version",0))
                    gpu=self.gpu.status()
                    check(not self.running and not any(gpu[k] for k in ("paused","busy","waiting","closed"))
                          and not self.one("""SELECT 1 FROM jobs WHERE state IN ('running','applying')
                                            OR (state='queued' AND due<=?) LIMIT 1""",now),
                          "Live Desktop needs an idle PC queue. Finish other tasks and resume GPU work first.")
                self.desktop.start(session["id"],d.get("window"),topic,jid,
                                   d.get("desktopAuto",False),d.get("desktopScope","window"),
                                   guide=d.get("desktopGuide",False),version=session.get("_version",0))
                if is_live:
                    task=self.desktop.tasks[jid]
                    meta.update(desktopLive=True,desktopGuide=task.guide,desktopScope=task.choice.scope)
                meta["owner"]=session["id"]
                meta["desktop_planner"]=self.pref("agent_model") or self.pref("model")
                private=True
                model=meta["vision_model"]
            elif session and not named and mode!="launch":
                owner=session["id"]
                source=topic if topic!=jid else "draft-"+str(d.get("draft",""))
                access=self.grants.get((owner,source))
                if access and (access.roots or access.auto):
                    meta.update(owner=owner,**access.snapshot(targets))
                    private=True
            if coding is not None:
                import repository_coding
                check(private and access and mode=="code","Reconnect the repository in this chat.")
                meta["repository"]=repository_coding.prepare(self,session,coding)
                if not model_handoff.declined(prompt):
                    meta["handoff"]="Programming task"
            marker=assistant_profiles.prepare(self,session,project,(session or {}).get("_version",0),d,meta)
            if marker:
                meta["assistantProfile"]=marker
                private=True
            if mode in (*documents.FORMATS,"xlsx") and d.get("saveCopy") is False:
                meta["draftOnly"]=True
            if (origin=="desktop" and mode=="chat" and len(files)==1 and not retrying and not d.get("due")
                    and not (image_edit or calculation or links or targets or branch or document or "revision" in meta)
                    and want_open is None and not meta.get("memoryOff") and self.desktop_session(actor)):
                fingerprint=inputs[0]["sha256"] if named else hashlib.sha256(raw).hexdigest()
                probe=learning.prepare(self,session,project,session.get("_version",0),prompt,files[0],fingerprint)
                if probe:
                    meta["learningProbe"]=probe
            check(not targets or "revision" in meta,"Choose the files again under File access.")
            # Save an opt-in with its new chat, never independently of a failed submission.
            try:
                with self.db:
                    self.sql("BEGIN")
                    if origin=="desktop":
                        meta["roleMap"]=role_registry.bind(self)
                        if (topic==jid and mode in ("chat","agent") and not (retrying or marker or links or targets or branch)
                                and not meta.get("memoryOff") and not meta.get("temporary")
                                and ("printLogSha256" in meta or "learningProbe" in meta or
                                     mode=="chat" and meta.get("deepResearch") and not
                                     (files or article or academic or research_from or source_request))):
                            scope=learning.review_scope(self,session,project,session.get("_version",0))
                            if scope:
                                meta["evidenceScope"]=scope
                        if (not self.offline and not named and not setting and not utility and not clipboard and not ratio and not calculation and not report
                                and not d.get("due") and not marker and not branch and want_open is None
                                and not source_request and not any(Path(f).suffix.lower() in IMAGE_TYPES for f in files)):
                            reason=model_handoff.reason(prompt,mode,len(files),research=bool(search or research_from))
                            if (not reason and planned_reasoning and mode in ("chat","docx","pptx","xlsx")
                                    and not model_handoff.declined(prompt)):
                                reason="Local task planning"
                            if reason:
                                meta["handoff"]=reason
                        if mode=="desktop" and not is_live and not meta.get("memoryOff"):
                            scope=desktop_learning.prepare(self,session,project,session.get("_version",0),jid)
                            if scope:
                                meta["desktopLearning"]=scope
                        if (mode in ("chat","agent") and not marker and not retrying and not (search or research_from) and not setting and not utility and not clipboard and not d.get("due")
                                and not (files or targets or links or branch or document or ratio or "revision" in meta)
                                and self.desktop_session(actor)):
                            meta["reviewDepth"]=self.pref("review_depth") or "standard"
                            if routed_key is not None and mode=="chat" and not (self.offline or named or "handoff" in meta):
                                meta.update(orchestrator.auto_context(self,actor,topic,prompt))
                            if topic==jid and not meta.get("memoryOff") and review.plan(prompt).kinds:
                                scope=learning.review_scope(self,session,project,session.get("_version",0))
                                if scope:
                                    meta["reviewScope"]=scope
                    if private:
                        self.sql("INSERT OR IGNORE INTO pc_topics VALUES(?)",topic)
                    if coding is not None and coding.get("journal") is True:
                        import repository_journal

                        meta["repairGoal"] = repository_journal.register(
                            self, session, jid, topic, prompt, meta["repository"],
                            handoff_task=coding.get("handoffTaskId"),
                        )
                    self.sql("""INSERT INTO jobs(id,topic,prompt,files,mode,option,created,due,state,model,modified,context,
                        project,origin,actor,request_id,request_hash) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                        jid,topic,"Repository repair" if "repairGoal" in meta else prompt,
                        json.dumps(files),mode,option,now,due,"queued",model,now,json.dumps(meta),
                        project,origin,actor,request_id,request_hash)
                    if help_overview:
                        publication_start = time.perf_counter()
                        self.update(jid, state="done", answer=overview_answer, plan=None)
                        published = round((time.time() - help_submitted_at) * 1000, 2)
                        meta["helpTiming"].update(
                            publication_ms=round((time.perf_counter() - publication_start) * 1000, 2),
                            submit_to_first_publish_ms=published, submit_to_publish_ms=published)
                        self.update(jid, context=json.dumps(meta))
                    if memory_chat and not (image_edit or ratio or want_open is not None):
                        reply=learning.remember_chat(self,self.job(jid))
                        if reply:
                            self.update(jid,state="done",answer=reply)
                    if remember:
                        self.remember_desktop(session["id"],topic)
                if due <= now and not help_overview:
                    self.gpu.yield_idle()
            except Exception:
                task=self.desktop.tasks.pop(jid,None)
                # Roll back a new permission, but keep an existing full grant if
                # a follow-up could not be queued.
                if task and task.automatic and not task.live and not (task.choice.entire and d.get("desktopAuto")=="continue"):
                    self.desktop.revoke(task.choice.owner,topic)
                raise
            if access and topic==jid:
                self.grants[owner,topic]=self.grants.pop((owner,source))
        self.wake.set()
        return dict(topic=topic,id=jid)

    def start(self):
        if not self.offline and isinstance(self.studio,Studio):
            self.planner=task_planning.decide
            self.print_watch_thread=threading.Thread(target=recurrences.watch_prints,args=(self,),daemon=True)
            self.print_watch_thread.start()
            self.reflex_thread=threading.Thread(target=recurrences.watch_reflexes,args=(self,),daemon=True)
            self.reflex_thread.start()
        self.thread=threading.Thread(target=self.worker,daemon=True)
        self.thread.start()
        if not self.offline and self.mcp.path.is_file():
            threading.Thread(target=refresh_mcp, args=(self.mcp,), daemon=True).start()

    def free_idle_vram(self, session):
        check(not self.offline, "The offline profile keeps its configured models loaded.")
        try:
            with self.gpu.reserve("manual-vram-release", "maintenance",
                                  blocking=False, cancelled=self.stopping.is_set) as lease:
                with self.lock:
                    check(self.desktop_session(session["id"]), "Use Free VRAM from your signed-in PC.")
                    check(not self.gpu.status()["waiting"] and not self.one(
                        "SELECT 1 FROM jobs WHERE state IN ('running','applying') "
                        "OR (state='queued' AND due<=?) LIMIT 1", time.time()),
                        "Wait for Relay's current work to finish before freeing VRAM.")
                check(self.studio.active is None, "Wait for the LM Studio request to finish.")
                unloaded = 0
                model_error = False

                def waiting():
                    return lease.cancelled() or self.gpu.status()["waiting"] > 0

                try:
                    for name in self.studio.loaded_instances():
                        if waiting() or self.studio.active is not None:
                            break
                        self.studio.unload_instance(name)
                        unloaded += 1
                except (OSError, HTTPException, ValueError):
                    model_error = True
                interrupted = waiting() or self.studio.active is not None
                worker = not interrupted and comfy_runtime.release_idle()
                return {"modelsUnloaded": unloaded, "workerReleaseRequested": worker,
                        "interrupted": interrupted, "modelError": model_error}
        except GPUCancelled as exc:
            raise ValueError("Relay stopped before freeing VRAM.") from exc

    def desktop_session(self, owner):
        return self.one("SELECT id FROM sessions WHERE id=? AND scope='desktop' AND expires>?",owner,time.time())

    def remember_desktop(self, owner, topic):
        """Called under the Relay lock, only after an explicit full-access choice."""
        choice=self.desktop.grants.get((owner,topic))
        check(not choice or choice.entire,"Turn off window access before choosing the entire desktop.")
        self.sql("INSERT OR IGNORE INTO remembered_desktops(owner,topic) VALUES(?,?)",owner,topic)
        if choice:
            choice.remembered=True
        else:
            self.desktop.restore(owner,topic)

    def forget_desktop(self, owner, topic):
        self.sql("DELETE FROM remembered_desktops WHERE owner=? AND topic=?",owner,topic)
        desktop_learning.forget(self,owner,topic)

    def expire_desktop(self, owner=None):
        with self.lock:
            if self.talk_session and self.talk_session.owner==owner:
                self.talk_session.close()
            now=time.monotonic()
            for jid,task in list(self.desktop.tasks.items()):
                if task.choice.owner==owner or task.expires<=now or not self.desktop_session(task.choice.owner):
                    self.desktop.tasks.pop(jid)
                    if getattr(task,"game_control",None):
                        task.game_control.close()
                    self.update(jid,state="failed",error=DESKTOP_EXPIRED,plan=None)
                    if self.running==jid:
                        self.running=None
                        self.interrupt()
            for who,topic in list(self.desktop.grants):
                if who==owner or not self.desktop_session(who):
                    self.desktop.revoke(who,topic)
            self.desktop.choices={k:c for k,c in self.desktop.choices.items()
                                  if c.owner!=owner and c.expires>now}

    def cancel_task(self, jid):
        """Caller holds the Relay lock, which also gates the native input batch."""
        task=self.desktop.tasks.pop(jid,None)
        if getattr(task,"game_control",None):
            task.game_control.close()
        if task and task.automatic and not task.live:
            self.desktop.revoke(task.choice.owner,task.choice.topic)
        self.update(jid,state="cancelled",plan=None)
        if self.running==jid:
            self.running=None
            self.gpu.wake()
            self.interrupt()

    def desktop_step(self,job,live,log,cancelled):
        jid=job["id"]
        practice=None
        is_live=job["context"].get("desktopLive") is True
        guidance=None
        with self.lock:
            task=self.desktop.tasks.get(jid)
        def validate():
            with self.lock:
                if cancelled():
                    raise Stopped()
                check(task and task is self.desktop.tasks.get(jid) and task.expires>time.monotonic()
                      and self.desktop_session(task.choice.owner),DESKTOP_EXPIRED)
                if guidance is not None:
                    if guidance.activity.is_set() is True:
                        stop("You took control")
                        raise Stopped()
                    guidance.check()
                check((task.live is True)==is_live,DESKTOP_EXPIRED)
                if "relaySkill" in job["context"]:
                    skill_catalog.guard_run(self,job)
                    check(task.choice.entire and task.automatic,DESKTOP_EXPIRED)
                if is_live:
                    voice_session=task.voice_session
                    if voice_session is not None:
                        check(voice_session.current() and voice_session.desktop and voice_session.job==jid,DESKTOP_EXPIRED)
                    choice=task.choice
                    check(task.automatic and task.guide is job["context"].get("desktopGuide")
                          and choice.scope==job["context"].get("desktopScope")
                          and choice.owner==job["actor"]==job["context"].get("owner")
                          and choice.topic==job["topic"] and not choice.remembered
                          and self.desktop.grants.get((choice.owner,choice.topic)) is task.guide_grant
                          and (not task.guide_grant or task.guide and choice.entire and task.guide_grant.entire)
                          and job["origin"]=="desktop" and job["project"]==projects.OWNER
                          and not self.offline,DESKTOP_EXPIRED)
                    project_spaces.require_current(self,{"id":choice.owner},projects.OWNER,choice.live_version)
                if task.automatic and not is_live:
                    check(self.desktop.grants.get((task.choice.owner,job["topic"])) is task.choice,
                          DESKTOP_EXPIRED)
        def guard():
            with self.lock:
                talk.checkpoint()
        def commit(send):
            with self.lock:
                talk.checkpoint(sending=True)
                check(not is_live or not task.guide,"Guide cannot send input.")
                control=getattr(task,"game_control",None)
                if control:
                    control.before_input()
                return send()
        def model_chosen(model):
            with self.lock:
                guard()
                talk.selected=model
                self.update(jid,model=model)
        def stop(reason="Escape or Ctrl+Shift+F8"):
            with self.lock:
                if self.running==jid and self.desktop.tasks.get(jid) is task and self.job(jid)["state"]=="running":
                    try:
                        if is_live:
                            log("Stopped · "+reason)
                    finally:
                        self.cancel_task(jid)
        def on_takeover():
            if guidance is not None and guidance.activity.is_set() is True:
                stop("You took control")
            else:
                reason=getattr(guidance,"reason",None)
                stop(reason if isinstance(reason,str) else "Windows guide unavailable")
        talk=desktop_talk.Conversation(self,task,job,live,validate,stop)
        with talk.attach(), (emergency_stop(stop) if task.automatic else nullcontext()):
            if form_control.parse(job["prompt"]) is not None:
                check(not is_live,"Use Desktop for the dedicated practice form command.")
                result=local_form.execute(self,job,guard=guard,commit=commit,stage=live.status,log=log)
            else:
                with self.gpu.reserve(jid,"desktop",cancelled=cancelled,stage=live.status,blocking=not is_live), talk.share_model():
                    guard()
                    if is_live:
                        check(time.monotonic() < task.arm_by,DESKTOP_EXPIRED)
                        target=None if task.choice.entire else task.choice.target
                        check(task.choice.entire or target is not None,DESKTOP_EXPIRED)
                        with live_overlay.watch(target,on_takeover) as guidance:
                            check(time.monotonic() < task.arm_by,
                                  "Live Desktop could not start immediately. Choose the target again.")
                            with live_game_control.attach(self,task,job,validate,stop):
                                result=live_desktop.run(task,self.studio,job,live.status,log,cancelled,
                                                        guard,commit,model_chosen,guidance)
                                guard()
                        guidance=None
                    else:
                        practice=desktop_learning.begin(self,job,task)
                        if practice:
                            job["_desktopLearning"]=practice
                        result=task.run(self.studio,job,live.status,log,cancelled,guard,commit,model_chosen)
            with self.lock:
                guard()
                self.update(jid,answer=result,state="review" if task.review else "done",
                            plan=json.dumps({"kind":"desktop"}) if task.review else None)
                if practice and not task.review:
                    practice.complete()

    def _print_log_source(self,job):
        """Recheck the original print log for both a saved report and a review draft."""
        source=job["context"]["printLogReport"]
        check(job["origin"]=="desktop" and job["project"]==projects.OWNER and self.desktop_session(job["actor"])
              and job["mode"]=="docx" and job["files"]==[source["name"]],
              "Check the print log and send the request from the original PC session.")
        try:
            return projects.ProjectDesk(self,projects.OWNER,inputs=[source]).read(source["name"])
        except (OSError,BadZipFile):
            raise ValueError("The print log changed or is unavailable. Check the attachment.") from None

    def check_workbook(self,job):
        spec=job["context"]["workbook"]
        check(job["origin"]=="desktop" and job["project"]==spec["project"]=="owner"
              and job["actor"]==spec["actor"] and self.desktop_session(job["actor"]),
              "The original PC sign-in expired. Check the output before sending a new request.")
        check(not self.offline or not spec["open"],OFFLINE_LIMIT)
        grant=self.one("SELECT enabled,revision FROM workbook_grant WHERE project='owner'")
        check(grant.get("enabled") and grant["revision"]==spec["revision"],
              "Workbook access changed. Check Local settings and send a new request.")
        row=self.one("SELECT id,revision FROM artifacts WHERE normalized=? AND project='owner' AND sha256=?",
                     spec["source"].casefold(),spec["sha256"])
        check(row==spec["artifact"],"The source changed. Attach it again.")

    def worker(self):
        while not self.stopping.is_set():
            self.wake.clear()
            if not self.process_one() and not self.stopping.is_set():
                learning.idle(self)
                self.shadow_eval.idle()
                if self.improvements:
                    self.improvements.idle()
                self.wake.wait(1.5)

    def _answer_grounded(self,job,actor,cancelled,stage,context,model_status,fallback_status,*,help_reply=False):
        def guard():
            if cancelled():
                raise Stopped()
            project_spaces.require_current(self,actor,projects.OWNER,actor["_version"])

        with self.lock:
            guard()
        timings = {}
        submitted = job["context"].get("helpSubmittedAt", job["created"])
        started = time.perf_counter()
        if help_reply:
            timings.update(submit_to_queue_ms=round((job["created"] - submitted) * 1000, 2),
                           queue_wait_ms=round((job["_started"] - job["created"]) * 1000, 2))
            grounding, answer = context(timings=timings)
            timings["grounding_ms"] = round((time.perf_counter() - started) * 1000, 2)
        else:
            grounding, answer = context()

        def publish(response, *, done=False):
            publication_start = time.perf_counter()
            with self.lock:
                guard()
                if done:
                    self.update(job["id"], state="done", answer=response, plan=None)
                else:
                    self.update(job["id"], answer=response)
                if help_reply:
                    timings.setdefault("submit_to_first_publish_ms", round((time.time() - submitted) * 1000, 2))
                    if done:
                        timings.update(publication_ms=round((time.perf_counter() - publication_start) * 1000, 2),
                                       submit_to_publish_ms=round((time.time() - submitted) * 1000, 2))
                        self.update(job["id"], context=json.dumps(dict(job["context"], helpTiming=timings)))

        if grounding and job["model"]:
            waiting = time.perf_counter()
            with self.gpu.reserve(job["id"],"chat",cancelled=cancelled,stage=stage) as lease:
                with self.lock:
                    guard()
                stage(model_status)
                messages=[{"role":"system","content":grounding},{"role":"user","content":job["prompt"]}]
                studio=self.studio
                generation = time.perf_counter()
                if help_reply:
                    timings["gpu_wait_ms"] = round((generation - waiting) * 1000, 2)
                last = 0

                def model_stage(message):
                    if help_reply and message in ("Reasoning through your request", "Writing response"):
                        timings.setdefault("model_first_token_ms", round((time.perf_counter() - generation) * 1000, 2))
                    stage(message)

                def progress(content, *_):
                    nonlocal last
                    if help_reply and (response := visible(content)):
                        now = time.perf_counter()
                        first = round((now - generation) * 1000, 2)
                        timings.setdefault("model_first_token_ms", first)
                        timings.setdefault("model_first_visible_ms", first)
                        if now - last >= 0.18:
                            publish(response)
                            last = now

                if isinstance(studio,Studio):
                    previous = studio.stage, studio.fast, studio.budget
                    studio.stage,studio.fast,studio.budget=model_stage,help_reply,384 if help_reply else 2048
                try:
                    reply,reason=studio.generate(job["model"],messages,[],progress,lease.cancelled)
                    content=reply.get("content") if isinstance(reply,dict) else None
                    if (reason == "stop" or help_reply and reason == "length") and isinstance(content,str):
                        if response := visible(content):
                            answer = response
                except (OSError,HTTPException,ValueError,KeyError,IndexError,TypeError):
                    stage(fallback_status)
                finally:
                    if isinstance(studio, Studio):
                        studio.stage,studio.fast,studio.budget=previous
                    if help_reply:
                        timings["generation_ms"] = round((time.perf_counter() - generation) * 1000, 2)
        publish(answer, done=True)

    def _run_chat_utility(self, job, cancelled, stage, *, model_reserved=False):
        def guard():
            if cancelled():
                raise Stopped()
            actor = job["actor"]
            if job["origin"] == "paired":
                check(job["project"] == projects.workspace(False, {"id": actor}) and self.one(
                    "SELECT 1 FROM sessions WHERE id=? AND scope!='desktop' AND expires>?",
                    actor, time.time()), "The paired connection expired.")
            else:
                check(job["origin"] == "desktop" and job["project"] == projects.OWNER
                      and self.desktop_session(actor), DESKTOP_EXPIRED)
                if "chatUtilityVersion" in job["context"]:
                    project_spaces.require_current(
                        self, {"id": actor}, projects.OWNER, job["context"]["chatUtilityVersion"])

        def authorize():
            with self.lock:
                guard()

        def step_started(index,total,label):
            with self.lock:
                guard()
                job["events"].append(f"Step {index} of {total} · {label}")
                self.update(job["id"],events=json.dumps(job["events"]))

        answer, artifact = orchestrator.execute_utility_chain(
            self, job, authorize, cancelled, stage, model_reserved=model_reserved,step_started=step_started)
        with self.lock:
            guard()
            output = None
            if artifact:
                name, content = artifact
                output = self.desk.store(name, content, utility=True)
                self.register_artifact(output, job["project"], hashlib.sha256(content).hexdigest())
            plan = job["context"]["chatUtility"]
            last = plan[-1] if isinstance(plan, (tuple, list)) else plan
            kind = last
            if isinstance(last, dict):
                kind, _ = orchestrator.domain_step(last["tool"], last["arguments"])
            context = self.job(job["id"])["context"]
            if kind=="watch_draft" and isinstance(plan,dict):
                context["chatUtility"]=plan
            if isinstance(last, dict) and last.get("_photo_mesh"):
                if artifact:
                    context["photoMesh"] = dict(name=output,sha256=hashlib.sha256(content).hexdigest())
                elif last.get("_photo_mesh_sha"):
                    context["photoMesh"] = dict(name=last["arguments"]["file"],sha256=last["_photo_mesh_sha"])
            if kind == "route_message":
                if isinstance(last, dict) and last["arguments"].get("clarification") == "music_style":
                    context["toolResult"] = "music_style"
            else:
                context["toolResult"] = kind if kind in {"pc_health", "service_probe", "watch_draft"} else "utility"
            self.update(job["id"], state="done", answer=answer, output=output, plan=None, context=json.dumps(context))

    def _render_job(self, job, cancelled, log, stage):
        movie = job["option"] == "auto-movie"
        with self.gpu.reserve(job["id"], "movie" if movie else "render", cancelled=cancelled, stage=stage) as lease:
            render = movie_jobs if movie else comfy_jobs
            answer, filename = render.execute(self, job, lease.cancelled, log, stage)
            with self.lock:
                if not cancelled():
                    self.update(job["id"], state="done", answer=answer, output=filename, plan=None)

    def _unconfirmed_file_save(self, jid, error):
        with self.lock:
            current=self.job(jid)
            meta=json.dumps(dict(current["context"], unconfirmedFileSave=True))
            state="cancelled" if current["state"]=="cancelled" else "failed"
            self.update(jid,state=state,error=readable(error),plan=None,context=meta)

    def process_one(self):
        self.expire_desktop()
        if not self.offline and not self.stopping.is_set():
            tick_bridge_briefing(self)
        try:
            recurrences.tick(self)
            self.schedule_issue=False
        except (sqlite3.Error, OSError, ValueError, OverflowError):
            # A failed recurrence claim rolls back. Keep manual work available.
            self.schedule_issue=True
        with self.lock:
            if self.stopping.is_set():
                return False
            # Keep pending work in its original profile. A missing flag denotes
            # a normal installation, including all jobs that predate this flag.
            row=self.one("""SELECT id FROM jobs WHERE state='queued' AND due<=?
                         AND coalesce(json_extract(context,'$.offline'),0)=?
                         ORDER BY due,created LIMIT 1""",time.time(),int(self.offline))
            if not row:
                return False
            jid=row["id"]
            job=self.job(jid)
            job["_started"] = time.time()
            self.running=jid
            self.live=live=LiveTask(self.lock)
            self.update(jid, state="running")
        chat_trace = chat_timing.start(job["_started"] - job["created"]) if job["mode"] == "chat" else None
        events=job["events"] if job["mode"]=="desktop" else []
        if job["topic"] != jid and orchestrator.is_user_correction(job["prompt"]):
            learning.friction(job,"user correction","orchestrator.py")
        reservation=ExitStack()
        last=0
        def cancelled():
            return self.running!=jid or self.stopping.is_set()
        def on_progress(s,force=False):
            nonlocal last
            if force or time.monotonic()-last>=0.18:
                with self.lock:
                    if not cancelled():
                        # Forced Chat drafts can end inside indentation or a line break.
                        preserve=force and job["mode"]=="chat" and bool(s.strip())
                        answer = visible(s,trim=not preserve)
                        self.update(jid,answer=answer)
                        if chat_trace is not None and answer.strip():
                            chat_trace.published()
                last=time.monotonic()
        def log(m):
            if job["mode"]=="desktop" and m.startswith("Rechecking ·"):
                learning.friction(job,"desktop verification retry",
                                  "live_desktop.py" if job["context"].get("desktopLive") else "desktop_navigation.py")
            events.append(m)
            if job["mode"]=="desktop":
                del events[:-80]
            with self.lock:
                if not cancelled():
                    fields={"events":json.dumps(events)}
                    if job.get("last_output"):
                        fields["output"]=job["last_output"]
                    self.update(jid,**fields)
        try:
            check(not self.offline or offline_job_allowed(job),OFFLINE_LIMIT)
            recurrences.validate(self,job,starting=True)
            if "printLogGoal" in job["context"]:
                goal_ledger.execute(self,job,cancelled,live.status)
                return True
            if "relaySkillInputs" in job["context"]:
                from skill_execution import execute_folder

                execute_folder(self,job,cancelled,live.status)
                return True
            if "relaySkillMessage" in job["context"]:
                with self.lock:
                    if not cancelled():
                        self.update(jid,state="done",answer=job["context"]["relaySkillMessage"],plan=None)
                return True
            if "creativeDraft" in job["context"]:
                creative_presets.refine(self,job,cancelled,live.status)
                return True
            if "vaultQuestion" in job["context"]:
                knowledge_vault.answer_job(self,job,cancelled,live.status)
                return True
            if "chatUtility" in job["context"]:
                self._run_chat_utility(job, cancelled, live.status)
                return True
            if "clipboard" in job["context"] and operations.clipboard_job(self,job,cancelled,live.status):
                return True
            if job["mode"]=="music":
                with self.gpu.reserve(jid,"render",cancelled=cancelled,stage=live.status) as lease:
                    with comfy_runtime.media_vram(self.studio,lease.cancelled,live.status,
                                                 release=ace_music.released,required_mib=6144,kind="ace"):
                        music_jobs.execute(self,job,lease.cancelled,live.status)
                return True
            if "imageEdit" in job["context"]:
                image_edits.execute(self,job,live.status,log,cancelled)
                return True
            if "relaySetting" in job["context"]:
                with self.lock:
                    if cancelled():
                        raise Stopped()
                    check(job["origin"]=="desktop" and job["project"]==projects.OWNER and job["mode"]=="chat",
                          "Change settings from Personal on the PC.")
                    actor={"id":job["actor"],"_version":job["context"]["relaySetting"]}
                    capabilities=job["context"].get("capabilities")
                    triage=job["context"].get("githubTriage")
                    if not (capabilities or triage):
                        saved=voice_settings.command(self,actor,job["prompt"])
                        check(saved,"Check the available voice settings and try again.")
                        self.update(jid,state="done",answer=saved["message"],plan=None)
                if triage:
                    live.status("Checking open Relay-PC issues on GitHub")
                    self._answer_grounded(job,actor,cancelled,live.status,
                                          lambda: orchestrator.github_triage_context(self,actor,job["prompt"]),
                                          "Answering from GitHub issue triage","Using GitHub issue triage directly")
                elif capabilities:
                    self._answer_grounded(job,actor,cancelled,live.status,
                                          lambda **kw: orchestrator.help_context(job["prompt"], **kw),
                                          "Answering from the bundled Relay guides","Using the bundled guides directly",
                                          help_reply=True)
                return True
            if (job["mode"]=="comfy" and job["option"] in comfy_runtime.OPTIONS
                    or job["mode"] in ("agent","comfy") and comfy_jobs.has_receipt(self,jid)):
                if job["option"] in ("auto-animate","auto-video"):
                    duration=job["context"].get("videoSeconds",1)
                    label=f"{duration} seconds" if duration>1 else "Short preview"
                    log(label+(" · Starting image: "+job["files"][0] if job["files"] else " · From prompt"))
                self._render_job(job, cancelled, log, live.status)
                return True
            if job["mode"]=="comfy" and job["context"].get("labelVersion"):
                plan=self.desk.proposal("comfy",dict(workflow=job["option"],prompt=job["prompt"]))
                check(plan["version"]==job["context"]["labelVersion"],"The workflow changed. Prepare a new label.")
                with self.lock:
                    if not cancelled():
                        self.update(jid,state="review",answer=job["prompt"],plan=json.dumps(plan))
                return True
            if "workbook" in job["context"]:
                def verify_workbook_access():
                    with self.lock:
                        if cancelled():
                            raise Stopped()
                        recurrences.validate(self,job)
                        self.check_workbook(job)
                result,output=operations.execute(self,job,verify_workbook_access,log,live.status)
                with self.lock:
                    verify_workbook_access()
                    self.update(jid,answer=result,output=output,state="done")
                return True
            if job["mode"]=="desktop":
                self.desktop_step(job,live,log,cancelled)
                return True
            if job["mode"]=="code":
                import repository_coding
                with self.gpu.reserve(jid,"agent",cancelled=cancelled,stage=live.status):
                    repository_coding.execute(self,job,live.status,log,cancelled)
                return True
            document="document" in job["context"]
            if document:
                documents.validate(self,job)
                def finish_document(plan):
                    def guard():
                        if cancelled():
                            raise Stopped()
                    answer,output=documents.execute(self,job,plan,guard,log,live.status)
                    with self.lock:
                        guard()
                        self.update(jid,answer=answer,output=output,state="done",plan=None)
                if "edited" in job["context"]["document"]:
                    finish_document(edited_exports.plan(self,job))
                    return True
                if documents.has_receipt(self,jid):
                    finish_document(None)
                    return True
            meta=job["context"]
            if "printLogReport" in meta:
                live.status("Checking the print log and preparing the Word report")
                source=meta["printLogReport"]
                question=evidence.report_question(job["prompt"])
                check(question,"Check the calculation and request a Word document again.")
                result=evidence.verify_print_log(question,source["name"],self._print_log_source(job),
                                                 expected_sha256=source["sha256"])
                check(result and result.status in ("checked","corrected") and result.evidence,
                      result.answer if result else "Could not verify the calculation.")
                log(result.event)
                content="# Print log calculation\n\n"+result.answer
                plan=self.desk.proposal("write_file",dict(name=f"Relay-{jid[:8]}.docx",content=content))
                if document:
                    finish_document(plan)
                else:
                    with self.lock:
                        if cancelled():
                            raise Stopped()
                        self._print_log_source(job)
                        self.update(jid,answer=content,plan=json.dumps(plan),state="review")
                return True
            if "webQuery" in meta or "researchFrom" in meta:
                check(not self.offline and job["origin"]=="desktop" and job["project"]==projects.OWNER
                      and job["mode"] in ("chat","docx","pptx","xlsx") and self.desktop_session(job["actor"]),
                      "Start web research in Personal on this PC.")
                wiki=meta.get("wikipedia")
                trace=reservation.enter_context(web_lookup.diagnostics(live.status))
                def web_cancelled():
                    if cancelled():
                        return True
                    check(not self.offline and self.desktop_session(job["actor"]),
                          "Public research stopped. Sign in on this PC and try again.")
                    return False
                previous=set()
                action=""
                if "researchFrom" in meta:
                    prior=self.job(meta["researchFrom"])
                    check(prior["actor"]==job["actor"] and prior["topic"]==job["topic"]
                          and prior["origin"]=="desktop" and prior["project"]==projects.OWNER
                          and prior["state"]=="done",
                          "Please repeat the public search in this chat.")
                    action,index=meta.get("sourceRequest",("",None))
                    if action=="quote":
                        check(prior["mode"]=="chat" and not prior["files"],"Please paste the public link.")
                        answer=orchestrator.quoted_url(prior["answer"],index)
                        with self.lock:
                            if web_cancelled():
                                raise Stopped()
                            self.update(jid,state="done",answer=answer)
                        return True
                    results=prior["context"].get("webEvidence")
                    check(results and prior["context"].get("webQuery"),"Please repeat the public search in this chat.")
                    meta["webQuery"]=prior["context"]["webQuery"]
                    if action:
                        results=orchestrator.selected_sources(prior["context"],action,index)
                    if action=="read":
                        live.status("Reading the selected public page")
                        results=web_research.gather(results[0]["url"],web_cancelled,live.status,question=job["prompt"])
                    elif meta.get("deepResearch"):
                        previous={row["url"] for row in results}
                    elif job["mode"]=="pptx" and not action:
                        results=web_research.complete_deck_sources(meta["webQuery"],results,web_cancelled,live.status)
                    else:
                        log("Using the previous evidence in this chat")
                    if prior["context"].get("wikipedia") and not meta.get("deepResearch"):
                        meta["wikipedia"]=True
                live.revisions=meta.get("researchUpdates",0)
                live.research=bool(meta.get("personalAuto") and job["mode"]=="chat" and not wiki
                                   and not (job["files"] or action or meta.get("researchFrom")
                                            or "revision" in meta or meta.get("links")))
                if live.research:
                    live.begin(preparing_research=True)
                if meta.get("researchUpdates"):
                    results=meta["webEvidence"]
                    log("Using the same research for your updated request")
                elif meta.get("academicSearch"):
                    log("Looking for a published paper with full text")
                    results=academic_search.gather(meta["webQuery"],web_cancelled,live.status)
                    check(len(results)==1 and results[0].get("kind")=="page" and results[0].get("snippet"),
                          "I couldn't verify the paper's full text. Try another public topic or a direct link.")
                    log("Read passages from the published paper")
                elif meta.get("deepResearch"):
                    log("Reading the requested public pages" if "://" in meta["webQuery"] else
                        "Researching the public topic and checking sources")
                    results=web_research.gather(meta["webQuery"],web_cancelled,live.status,
                                                previous=previous,question=job["prompt"],related=meta.get("relatedTopic",""),
                                                independent=not (wiki or action or orchestrator.single_article(job["prompt"])))
                elif "researchFrom" not in meta:
                    live.status("Finding the Wikipedia article" if wiki else "Searching public sources")
                    log("Checking Wikipedia" if wiki else "Searching the web for public references")
                    lookup=web_lookup.wikipedia if wiki else web_lookup.search
                    results=lookup(meta["webQuery"],web_cancelled)
                if web_cancelled():
                    raise Stopped()
                if not results:
                    raise ValueError(trace.message(wikipedia=bool(wiki)))
                one_article=(job["mode"]=="chat" and meta.get("deepResearch") and not wiki
                             and not job["files"] and orchestrator.single_article(job["prompt"]))
                if one_article:
                    results=results[:1]
                elif meta.get("deepResearch") and not meta.get("researchFrom"):
                    results=orchestrator.requested_sources(job["prompt"],results)
                job["_webResults"]=results
                meta["webEvidence"]=results
                with self.lock:
                    if cancelled():
                        raise Stopped()
                    self.update(jid,context=json.dumps(meta))
                    # A spoken change can arrive after retrieval, while waiting
                    # for the GPU or loading the reasoning model. Keep accepting
                    # it until generation begins, or the task returns a link.
                    redirect=live.research and bool(live.pending)
                    if redirect or one_article:
                        live.end()
                    if job["mode"] == "chat" and not redirect:
                        author = web_research.rendered_author_reply(job["prompt"], results)
                        if author:
                            live.end()
                            self.update(jid,state="done",answer=author)
                            return True
                    if one_article and not redirect:
                        entry=results[0]
                        read=entry.get("kind")=="page"
                        log("Read the article" if read else "Found a search preview only")
                        answer=("I found " if read else "I found a search preview for ")+entry["title"]+"."
                        if not read:
                            answer+=" I couldn't read the full page."
                        answer+=f"\n\nSearch sources\n[1] {entry['title']} — {entry['url']}"
                        self.update(jid,state="done",answer=answer)
                        return True
                    if action in ("show","open"):
                        answer=("Select the link below to open it in your browser." if action=="open" else
                                "Here is the link again." if len(results)==1 else "Here are the links again.")
                        answer+="\n\nSearch sources\n"+"\n".join(
                            f"[{i}] {s['title']} — {s['url']}" for i,s in enumerate(results,1))
                        self.update(jid,state="done",answer=answer)
                        return True
                    if wiki and job["mode"]=="chat" and not re.search(r"\b(?:summari[sz]e|summary|explain|compare|describe)\b",job["prompt"],re.I):
                        entry=results[0]
                        answer=(f"Wikipedia · {entry['title']}\n\n{entry['snippet']}"
                                f"\n\nSearch sources\n[1] {entry['title']} — {entry['url']}")
                        self.update(jid,state="done",answer=answer)
                        return True
                pages=sum(row.get("kind")=="page" for row in results)
                if meta.get("academicSearch"):
                    live.status("Preparing an answer from the paper")
                else:
                    log(f"Sources · {pages} pages read · {len(results)-pages} previews" if meta.get("deepResearch")
                        else f"Using {len(results)} public sources")
                    live.status("Comparing sources and preparing the result")
                if redirect:
                    orchestrator.redirect_research(self,job,live,cancelled)
                    return True
                if (document and job["mode"]=="pptx" and not job["files"] and not action
                        and not orchestrator._NO_WEB.search(job["prompt"])
                        and any(row.get("independent") for row in results)
                        and len(set(web_research.publisher_groups(results).values()))>=2):
                    import presentation_design
                    if presentation_design.allow(job["prompt"], "picture"):
                        import public_pictures
                        documents.validate(self,job)
                        live.status("Checking public pictures and credits")
                        job["_publicPictures"]=public_pictures.acquire(meta["webQuery"],results,web_cancelled)
                        if web_cancelled():
                            raise Stopped()
                        if not job["_publicPictures"]:
                            log("No suitable reusable picture was available for this topic.")
            paths=job["files"]+[f["path"] for f in job["context"].get("targets",[])]
            vision=any(Path(p).suffix.lower() in IMAGE_TYPES for p in paths)
            if job["mode"]!="launch" and not any(job["context"].get(k) for k in ("printLogSha256","textRatio")):
                kind="vision" if vision else job["mode"] if job["mode"] in ("chat","agent") else "document"
                reservation.enter_context(self.gpu.reserve(jid,kind,cancelled=cancelled,stage=live.status))
                if live.research and live.pending:
                    reservation.close()
                    orchestrator.redirect_research(self,job,live,cancelled)
                    return True
                if document:
                    documents.validate(self,job)
            # Recheck both permissions and reference data after any wait.
            recurrences.validate(self,job,starting=True)
            if "assistantProfile" in job["context"]:
                job["_assistant"]=assistant_profiles.context(self,job)
            paired=job["origin"]=="paired"
            if paired:
                check(self.one("SELECT 1 FROM sessions WHERE id=? AND scope!='desktop' AND expires>?",
                               job["actor"],time.time()),"The paired connection expired.")
            if job["context"].get("textRatio"):
                check(job["mode"] in ("chat","agent") and not paths and not job["context"].get("links")
                      and not job["context"].get("branch"),"Check the calculation inputs and try again.")
                answer=self.checked_answer(job["prompt"])
                check(answer is not None,"Check the calculation or job dependencies.")
                with self.lock:
                    if not cancelled():
                        log("Calculated from the numbers in your message")
                        self.update(jid,state="done",answer=answer)
                return True
            project=job["project"]
            if space_files.is_named(project):
                desk=space_files.SpaceDesk(self,job)
            else:
                desk=projects.ProjectDesk(self,project if paired else projects.OWNER,
                                          inputs=job["context"]["document"]["inputs"] if document else meta.get("officeSourceInputs"))
            compact=job["mode"] in ("chat","agent")
            past=self.many("""SELECT prompt,answer FROM jobs WHERE topic=? AND state='done'
                AND (project=? OR (?='owner' AND project='legacy'))
                ORDER BY created DESC,rowid DESC LIMIT ?""",job["topic"],project,project,64 if compact else 8)
            hist=[(row["prompt"],row["answer"]) for row in reversed(past)] if compact else history_window(past)
            if meta.get("gatewayHistory"):
                hist=list(meta["gatewayHistory"])+hist
            if "_clipboardText" in job:
                hist=[]
            if (job["mode"]=="chat" and job["origin"]=="desktop" and project==projects.OWNER
                    and job["actor"] and not meta.get("memoryOff") and not meta.get("links")
                    and not meta.get("recurrence") and not meta.get("webQuery") and not job["files"]):
                recent=self.many("""SELECT mode,state,prompt,error,events FROM jobs
                    WHERE topic=? AND actor=? AND origin='desktop' AND project=? AND created<?
                    ORDER BY created DESC LIMIT 3""",job["topic"],job["actor"],project,job["created"])
                for ix,row in enumerate(recent):
                    if row["mode"]=="desktop" and row["state"]=="failed":
                        outcome=task_planning.desktop_outcome(row["error"],json.loads(row["events"] or "[]"))
                        job["_desktopOutcome"]=outcome
                        hist.insert(max(0,len(hist)-ix),(row["prompt"][:500],outcome))
                        break
                    if row["mode"]!="chat" or row["state"]!="done":
                        break
            if "recurrence" in job["context"]:
                hist=[]
            work=self.work_for(job,cancelled)
            linked=self.linked_context(job)
            check(len(linked)==len(job["context"].get("links",[])),
                  "A linked chat became unavailable. Check the sources and send again.")
            linked.extend(conversations.branch_context(self,job))
            if linked:
                log("Using linked chats · "+", ".join(item["title"] for item in linked))
            if (job["mode"]!="launch" and isinstance(self.studio, Studio) and not self.offline):
                if cancelled():
                    raise Stopped()
                if job["model"] != self.studio.primary_model:
                    job["model"]=self.studio.primary_model
                    self.update(jid,model=job["model"])
            elif job["mode"]!="launch" and vision:
                chosen=select_vision(self.studio,job["model"],job["context"].get("vision_model",""),live.status)
                if cancelled():
                    raise Stopped()
                job["model"]=chosen
                self.update(jid,model=chosen)
                log("Vision model · "+chosen)
            if (isinstance(self.studio, Studio) and self.studio.manage_ora and not self.offline
                    and job["mode"]!="launch" and not any(job["context"].get(k) for k in ("printLogSha256","textRatio"))):
                from qwen_runtime import ensure_resident, start_server
                if start_server(self.studio,cancelled,live.status):
                    ensure_resident(self.studio,cancelled,live.status)
            notes=[] if job["context"].get("memoryOff") else project_spaces.context_notes(self,project)
            job["_chatProjectName"] = project_spaces.chat_project_name(self, job)
            direct = None
            if job["context"].get("reviewDepth") in review.DEPTHS:
                live.status("Checking the request and planning local checks")
                checks=job["_checks"]=review.plan(job["prompt"])
                if job["context"].get("reviewScope"):
                    direct=learning.apply_approved(self,job,log)
                    if direct is None:
                        job["_hints"]=learning.review_hints(self,job,checks.kinds)
            if direct is not None:
                result,plan=direct,None
            else:
                try:
                    if job.get("_webResults") and learning.evidence_guided(self,job):
                        job["_evidenceGuided"]=True
                    with chat_trace.bind() if chat_trace is not None else nullcontext():
                        result,plan=run_job(self.studio,desk,job,hist,[x["value"] for x in notes],on_progress,log,cancelled,work,linked,live)
                except orchestrator.PairedImageRender:
                    from access import active_paired_session

                    reservation.close()
                    with self.lock:
                        if cancelled():
                            raise Stopped()
                        check(active_paired_session(self, job["actor"]), "The paired connection expired.")
                        job["context"]["pairedImage"] = True
                        job.update(mode="comfy", option="auto-image")
                        self.update(jid, mode="comfy", option="auto-image", context=json.dumps(job["context"]))
                    self._render_job(job, cancelled, log, live.status)
                    return True
                except orchestrator.ResearchUpdate:
                    reservation.close()
                    orchestrator.redirect_research(self,job,live,cancelled)
                    return True
            if document:
                finish_document(plan)
                return True
            if "_verification" in job:
                with self.lock, self.db:
                    if cancelled():
                        raise Stopped()
                    self.sql("BEGIN IMMEDIATE")
                    evidence_store.record(self,job,job["_verification"])
                    self.update(jid,state="done",answer=result,plan=None)
                learning.observe_evidence(self,job,verified=job["_verification"])
                return True
            with self.lock:
                if not cancelled():
                    recurrences.validate(self,job)
                    if job["context"].get("capabilityOverview") == "paired":
                        from access import active_paired_session

                        check(active_paired_session(self, job["actor"]), "The paired connection expired.")
                    approved_code.check_result(self,job,log)
                    if "_assistant" in job:
                        check(assistant_profiles.context(self,job)==job["_assistant"],
                              "Profile changed. Check references before sending again.")
                    if (plan and plan["kind"]=="write_file" and work and not plan.get("workbookSource")
                            and not job["context"].get("draftOnly")):
                        saved=work.autosave(plan)
                        if saved:
                            status,filename=saved
                            log(status)
                            self.update(jid,output=filename)
                            plan=None
                    self.update(jid,answer=result,plan=json.dumps(plan) if plan else None,state="review" if plan else "done")
                    if chat_trace is not None and isinstance(result, str) and result.strip():
                        chat_trace.published()
        except (Stopped,GPUCancelled):
            pass
        except UnconfirmedFileSave as e:
            self._unconfirmed_file_save(jid,e)
        except Exception as e:
            if (route := job["context"].get("capabilityRoute")) and isinstance(e, (ValueError, OSError)):
                reservation.close()

                def authorize():
                    if cancelled():
                        raise Stopped()
                    with self.lock:
                        project_spaces.require_current(self, {"id": job["actor"]}, projects.OWNER, route["version"])

                try:
                    e = ValueError(orchestrator.audit_dispatched_failure(
                        self, job, route, e, cancelled, live.status, authorize))
                except (Stopped, GPUCancelled, OSError, ValueError):
                    pass
            with self.lock:
                if not cancelled():
                    approved_code.check_result(self,job,log,failed=True)
                    task=self.desktop.tasks.get(jid)
                    if task and task.automatic and not task.live:
                        # A failed task ends here. Keep the chat's whole-desktop
                        # permission, but never reuse a target from the failed run.
                        if task.choice.entire and self.desktop_session(task.choice.owner):
                            task.choice.target=None
                        else:
                            self.desktop.revoke(task.choice.owner,job["topic"])
                    if isinstance(e,goal_ledger.Blocked):
                        self.sql("UPDATE report_goals SET resolution='blocked' WHERE id=?",jid)
                    detail = ("Repository repair did not finish. Open the repair journal."
                              if job["context"].get("repairGoal") else readable(e))
                    self.update(jid,state="failed",error=detail)
                    learning.command_failed(job)
        finally:
            reservation.close()
            with self.lock:
                if job["mode"]=="desktop" and self.one("SELECT state FROM jobs WHERE id=?",jid).get("state") not in ("review","queued"):
                    self.desktop.tasks.pop(jid,None)
                self.running=None
                self.live=None
            if chat_trace is not None:
                try:
                    with self.lock:
                        final_state = self.one("SELECT state FROM jobs WHERE id=?", jid).get("state")
                    chat_trace.finish(final_state)
                except Exception:
                    pass
        learning.record_friction(self,job)
        learning.observe_evidence(self,job)
        if job["context"].get("learningProbe"):
            learning.completed(self,job)
        if job.get("_reviewFirst") and job["context"].get("reviewScope"):
            learning.review_completed(self,job,job.get("_repaired",()))
        return True

    def interrupt(self):
        if isinstance(self.studio,Studio):
            self.studio.interrupt()

    def progress(self, name, d, pc, session):
        jid=text(d.get("id"),64)
        with self.lock:
            row=self.one("""SELECT id,topic,state,answer,events,modified,model,mode,
                json_extract(context,'$.owner') AS owner,project,
                json_extract(context,'$.desktopLive') AS is_live,
                json_extract(context,'$.desktopScope') AS desktop_scope,
                json_extract(context,'$.desktopGuide') AS guide,
                json_extract(context,'$.vaultCitations') AS vault_citations,
                json_extract(context,'$.repairGoal') AS repair_goal,actor AS repair_actor
                FROM jobs WHERE id=?""",jid)
            check(row and (pc or not self.pc_only(row["topic"])),"Open this chat on your PC.")
            project = row.pop("project")
            check(projects.allowed(projects.workspace(pc,session),project),"Task unavailable.")
            repair_actor = row.pop("repair_actor")
            if row.pop("repair_goal"):
                import repository_journal

                check(pc and repository_journal.can_view(self, session, repair_actor, project), "Task unavailable.")
            owner=row.pop("owner")
            guide=row.pop("guide")
            scope=row.pop("desktop_scope")
            if row.pop("is_live"):
                self.live_status(row,session,guide,scope)
            live=self.live if self.running==jid and row["state"]=="running" else None
            if live and pc:
                desktop_talk.annotate(self,row,session)
            allowed=bool(live and live.accepting and live.revisions<6
                         and "recurrence" not in self.job(jid)["context"] and
                         (not live.research or (pc and self.job(jid)["actor"]==session["id"])) and
                         (not owner or (pc and owner==session["id"])))
            if name=="steer":
                check(allowed,"This response can no longer be steered. Send a follow-up message.")
                if live.research:
                    live.version=session.get("_version",0)
                    live.copy_grant=documents._grant(self)
                note=text(d.get("text"),2000)
                updated=self.one("SELECT prompt FROM jobs WHERE id=?",jid)["prompt"]+"\n\nUpdated instruction: "+note
                check(len(updated)<=12000,"Keep the combined request under 12,000 characters.")
                self.update(jid,prompt=updated)
                live.pending.append(note)
                live.revisions+=1
                live.accepting=False
                live.stage="Applying your instruction"
                if not live.preparing_research:
                    self.interrupt()
                return {}
            row.update(events=json.loads(row["events"]),can_steer=allowed,
                       stage=live.stage if live else "",elapsed=int(time.monotonic()-live.started) if live else 0)
            vault_citations=row.pop("vault_citations")
            if pc and vault_citations is not None:
                row["vaultCitations"]=json.loads(vault_citations)
            renderable=row.pop("mode") in ("agent","comfy")
            if pc and renderable:
                if projects.workspace(pc,session)==projects.OWNER:
                    job=self.job(jid)
                    if job["actor"]==session["id"]:
                        row.update(movie_jobs.live_movie_fields(job["context"]))
                receipt=comfy_jobs.info(self,jid)
                if receipt:
                    row["comfyReceipt"]=receipt
            return row

    def dispatch(self,name,d,scope,session):
        pc=scope=="desktop"
        project=projects.workspace(pc,session)
        named=space_files.is_named(project)
        if name=="performance-lab":
            return self.performance_lab.dispatch(session,pc,project,d)
        if name=="personal-identity":
            return personal_identity.dispatch(self,session,project,pc,d)
        if name=="goal-report":
            return goal_ledger.start(self,session,project,pc,d)
        if name=="assistant-center":
            import assistant_center

            check(d=={}, "Open Today in Relay.")
            return assistant_center.snapshot(self, session, pc=pc)
        if name=="drop_image":
            check(pc and session and project==projects.OWNER and not self.offline and d.keys()=={"url"},
                  "Drop public web images in Personal on this PC.")
            import image_drop
            version=session.get("_version",0)
            with self.lock:
                project_spaces.require_current(self,session,projects.OWNER,version)
            filename,content=image_drop.fetch(d["url"])
            with self.lock:
                project_spaces.require_current(self,session,projects.OWNER,version)
                check(not self.stopping.is_set() and not self.offline,"The request stopped.")
                return dict(name=self.upload(filename,content,projects.OWNER))
        tool_provisioner.require(self,tool_provisioner.ACTIONS.get(name))
        if name=="feature_packs":
            return self.feature_packs.dispatch(session,pc,project,d)
        if name=="voice_settings":
            check(pc,"Change the voice on this PC.")
            return voice_settings.change(self,session,d)
        if name=="desktop_resume":
            check(pc and session and project==projects.OWNER and not self.offline,
                  "Resume desktop tasks on this PC in Personal.")
            return desktop_talk.resume(self,session,d)
        if name=="live_game":
            check(pc and session and project==projects.OWNER and not self.offline,
                  "Use Live game control on this PC in Personal.")
            return live_game_control.dispatch(self,session,d)
        if name=="media_gallery":
            check(pc and not d, "Open the gallery from a signed-in PC.")
            return media_files.gallery(self, session, project)
        if name=="episodic_memory":
            return episodic_memory.dispatch(self,session,pc,project,d)
        if name=="watch-plan":
            import assistant_watch_plan

            return assistant_watch_plan.dispatch(self,session,pc,project,d)
        if name=="event_reflexes":
            return event_reflexes.dispatch(self,session,pc,project,d)
        if name=="quick_actions":
            return quick_actions.dispatch(self,session,pc,project,d)
        if name=="recurrences":
            check(pc and not named,"Open Schedules in Personal on the PC.")
            result=recurrences.dispatch(self,session,d)
            if self.schedule_issue:
                result["delayed"]=True
            return result
        if name=="image_mask":
            check(pc and not self.offline and not named,"Use Personal on the regular PC profile.")
            return image_mask.dispatch(self,session,project,session.get("_version",0),d)
        if name=="assistant_profiles":
            check(pc,"Manage assistant profiles on the PC.")
            return assistant_profiles.dispatch(self,session,project,session.get("_version",0),d)
        if name=="local_form":
            check(pc and not named and not self.offline,"Use the practice window on the PC in Personal.")
            return local_form.dispatch(self,session,d)
        if name=="spaces":
            check(pc,"Manage projects on your PC.")
            state=project_spaces.dispatch(self,session,d)
            if d.get("op") in ("create", "select") and state["version"] != d.get("version"):
                self.project_handoff.invalidate_actor(session["id"])
            if self.github and state["project"]!="owner":
                self.github.revoke(session["id"])
            return state
        if name=="github":
            check(pc and not named and self.github and not self.offline,"GitHub is unavailable in this profile.")
            return self.github.dispatch(session,d)
        if name=="creative-studio":
            return creative_presets.dispatch(self,session,pc,project,d)
        if name=="skill-catalog":
            return skill_catalog.dispatch(self,session,pc,project,d)
        if name=="integration-studio":
            return self.mcp.studio.dispatch(session,pc,project,d)
        if name=="knowledge-vault":
            return knowledge_vault.dispatch(self, session, pc, project, d)
        if name=="library":
            check(pc,"Use the local library on the PC.")
            return library_index.dispatch(self,session,project,session.get("_version",0),d)
        if name=="improvements":
            check(pc and session and project==projects.OWNER and not self.offline and self.improvements,
                  "Open Improve Relay in Personal on the installed PC.")
            with self.lock:
                result=self.improvements.dispatch(session,d)
                result["improvementCount"]=learning.improvement_count(self,session,project,session.get("_version",0))
                return result
        if name=="learning":
            check(pc,"Use project learning on the PC.")
            return learning.dispatch(self,session,project,session.get("_version",0),d)
        if name in ("memory","edit_note","remove_note"):
            check(pc,"Change notes on your PC.")
            return project_spaces.change_note(self,session,project,session.get("_version",0),name,d)
        if name=="delete_media":
            check(pc and session and project==projects.OWNER,"Delete files from Personal on this PC.")
            return media_files.remove(self,session,session.get("_version",0),d)
        if name=="remove_file":
            check(pc and named,"Remove a file from a named project.")
            return space_files.remove(self,session,project,session["_version"],d.get("name"),d.get("id"))
        if name=="display_name":
            value=d.get("value")
            check(pc and self.desktop_session(session.get("id")), "Change the greeting on your PC.")
            check(isinstance(value,str) and len(value)<=40 and value.isprintable(),
                  "Choose a name up to 40 characters.")
            self.persist("display_name",value.strip())
            return {"displayName":value.strip()}
        if name=="reply_style":
            return preferences.dispatch(self,session,project,d)
        if name=="save_crop":
            return crop_sources.save(self,session,project,d.get("source"),d.get("sourceSha256"),d.get("crop"),d.get("name"))
        if name=="code-repair-journal":
            check(pc and project == projects.OWNER and session and self.desktop_session(session["id"])
                  and not self.offline and sys.platform == "win32", "Open the journal in Personal on the Windows PC.")
            import repository_journal

            return repository_journal.dispatch(self, session, d)
        if name=="repository":
            check(pc and project==projects.OWNER and session and self.desktop_session(session.get("id"))
                  and not self.offline and sys.platform=="win32","Use Code with Relay in Personal on the Windows PC.")
            import repository_coding
            return repository_coding.submit(self,session,d)
        if name=="crop_source":
            return {"details":crop_sources.lookup(self,project,text(d.get("name"),110))}
        if name=="tray_draft":
            check(pc and not self.offline and self.tray_drafts, "Open Relay from the Windows command bar.")
            return orchestrator.tray_draft(self,session,d)
        if name=="mesh_settings":
            return self.mesh.settings(self,session,d,PORT)
        if name=="local_api_settings":
            check(pc and not self.offline and not self.stopping.is_set(), "Use Connections in Personal on this PC.")
            project_spaces.require_current(self,session,projects.OWNER,session.get("_version",0))
            operation=d.get("op")
            if operation=="share":
                return {"endpoint":LOCAL+"/v1","key":self.local_api_key.share(session),"model":self.studio.primary_model}
            check(operation=="stop", "Unknown local API setting.")
            self.local_api_key.revoke()
            return {"sharing":False}
        if name=="mcp_settings":
            check(pc and not self.offline and not self.stopping.is_set(), "Use Connections in Personal on this PC.")
            project_spaces.require_current(self,session,projects.OWNER,session.get("_version",0))
            operation=d.get("op")
            if operation=="discover":
                self.mcp.refresh()
            elif operation=="stop":
                self.mcp.set_grant(session,None)
            elif operation=="share":
                check(self.mcp.status()["exports"], "Choose Relay tools to share in the private MCP configuration.")
                token=secrets.token_urlsafe(32)
                self.mcp.set_grant(session,token)
                return self.mcp.status() | {"token":token,"endpoint":LOCAL+"/api/mcp"}
            else:
                check(operation=="status", "Unknown MCP connection setting.")
            return self.mcp.status()
        if name=="connections":
            check(pc and self.desktop_session(session.get("id")),"Use Connections on the PC.")
            op=d.get("op")
            if op=="list":
                topic=d.get("topic") or ""
                draft=d.get("draft") or ""
                with self.lock:
                    if topic:
                        check(not draft and isinstance(topic,str) and self.topic_allowed(topic,project),"Chat unavailable.")
                    elif draft:
                        check(isinstance(draft,str) and re.fullmatch("[0-9a-f]{24}",draft),"Check the selected chat.")
                    scope=topic or "draft-"+draft
                    access=self.grants.get((session["id"],scope)) if draft or topic else None
                    return dict(snapshots=connections.list_snapshots(self,session),
                                folders=access.status()["roots"] if access else [])
            if op=="git-manifest":
                check(project==projects.OWNER,"Switch to Personal to use this feature.")
                from repository_manifest import inspect
                return inspect(self,session,d)
            if op=="git":
                return git_connection.inspect_repository(self,session,{k:v for k,v in d.items() if k!="op"})
            check(op in ("preview","disconnect") and type(d.get("revision")) is int,"Refresh Connections.")
            action=connections.preview if op=="preview" else connections.disconnect
            return action(self,session,d.get("id"),d["revision"])
        if name=="document_access":
            check(pc,"Change document copy access from the PC.")
            return documents.set_enabled(self,session["id"],d.get("enabled"))
        if name=="workbook_access":
            check(pc and self.desktop_session(session.get("id")) and type(d.get("enabled")) is bool,
                  "Change workbook access from your signed-in PC.")
            with self.lock:
                self.sql("""UPDATE workbook_grant SET enabled=?,revision=revision+1
                            WHERE project='owner' AND enabled<>?""",int(d["enabled"]),int(d["enabled"]))
            return {"enabled":d["enabled"]}
        if name in ("thread","remove_topic","desktop_access","access") and d.get("topic"):
            check(self.topic_allowed(text(d["topic"],64),project),"Chat not found.")
        if self.offline:
            check(pc and name not in ("pair","desktop_windows"),OFFLINE_LIMIT)
            check(name!="desktop_access" or d.get("op")=="revoke",OFFLINE_LIMIT)
            check(name!="access" or d.get("op")!="pick",OFFLINE_LIMIT)
        if name=="conversations":
            return conversations.dispatch(self,d,project)
        if name=="gpu":
            check(pc and self.desktop_session(session.get("id")),"Manage the GPU queue from this PC.")
            op=d.get("op","status")
            check(op in ("status","pause","resume"),"Choose a queue action.")
            if op!="status":
                return self.gpu.set_paused(op=="pause")
            state=self.gpu.status()
            if not self.offline:
                try:
                    graphics=snapshot(self.desk.root).get("NVIDIA graphics")
                    if graphics:
                        state["metrics"]={"NVIDIA graphics":graphics}
                except OSError:
                    pass
            return state
        if name=="evidence_cells":
            return evidence_store.cells(self,project,d.get("id"),d.get("row"))
        if name=="edited_export":
            check(pc,"Save edited copies from your PC.")
            return edited_exports.submit(self,session,d)
        if name in ("models","configure","restore_model","calibrate_model","hardware_settings","pair","revoke","memory","remove_note","remove_topic","end_pair","access","desktop_windows","desktop_access"):
            check(pc, "Changes to this setting require the PC.")
        if name=="desktop_access":
            topic=text(d.get("topic"),64)
            op=d.get("op")
            check(op in ("remember","revoke"),"Choose Full access from the Desktop window or review.")
            with self.lock:
                if op=="remember":
                    check(d.get("desktopScope")=="entire" and d.get("desktopAuto") is True
                          and d.get("window") is None,"Choose Entire desktop to remember access.")
                    check(self.desktop_session(session["id"]),DESKTOP_EXPIRED)
                    check(self.pc_only(topic) and self.one(
                        """SELECT 1 FROM jobs WHERE topic=? AND mode='desktop'
                        AND json_extract(context,'$.desktopLive') IS NULL""",topic),
                        "Use Desktop in this chat first.")
                    check(not self.one("SELECT 1 FROM jobs WHERE topic=? AND state IN ('queued','running','review','applying')",topic),
                          "Finish the current task before changing desktop access.")
                    self.remember_desktop(session["id"],topic)
                else:
                    choice=self.desktop.revoke(session["id"],topic)
                    for jid, task in list(self.desktop.tasks.items()):
                        one_shot=task.live and task.choice.owner==session["id"] and task.choice.topic==topic
                        if (task.automatic and (task.choice is choice or one_shot) and
                                self.one("SELECT state FROM jobs WHERE id=?",jid).get("state") in ("running","queued")):
                            self.cancel_task(jid)
                self.sql("""UPDATE jobs SET modified=? WHERE id=(
                    SELECT id FROM jobs WHERE topic=? ORDER BY created DESC LIMIT 1)""",time.time(),topic)
                return {}
        if name=="desktop_windows":
            check(project==projects.OWNER and (not d or (d.keys()=={"live"} and type(d["live"]) is bool)),
                  "Choose Desktop from Personal on the PC.")
            targets=window_control.list_windows()
            with self.lock:
                version=session.get("_version",0)
                project_spaces.require_current(self,session,projects.OWNER,version)
                return self.desktop.offer(session["id"],targets,live_version=version if d.get("live") else None)
        if name=="access":
            return self.file_access(session,d)
        if name in ("progress","steer"):
            return self.progress(name,d,pc,session)
        if name=="thumbnail":
            filename=text(d.get("name"),110)
            if "galleryRevision" in d:
                check(pc and project==projects.OWNER,"Open the selected file in Personal on your PC.")
                raw=media_files.download_gallery_revision(self,session,session["_version"],filename,d["galleryRevision"])
            else:
                raw=space_files.download(self,session,project,session["_version"],filename) if named else projects.read(self,filename,project)
            return {"src":image_url(raw,Path(filename).suffix.lower(),thumbnail=True)}
        if name=="link_candidates":
            search=d.get("search","")
            check(isinstance(search,str) and len(search)<=100,"Search using up to 100 characters.")
            query="""SELECT t.topic,(SELECT substr(prompt,1,85) FROM jobs WHERE topic=t.topic AND
               (project=t.project OR (t.project='owner' AND project='legacy')) ORDER BY created LIMIT 1) title,
               max(t.created) AS ts FROM jobs t WHERE t.state='done' AND t.topic<>?
               AND (instr(lower(t.prompt),lower(?)) OR instr(lower(t.answer),lower(?)))"""
            if not pc:
                query+=" AND t.topic NOT IN (SELECT topic FROM pc_topics)"
            query+=" AND (t.project=? OR (?='owner' AND t.project='legacy'))"
            return {"topics":self.many(query+" GROUP BY t.topic ORDER BY ts DESC LIMIT 100",d.get("topic",""),search,search,project,project)}
        if name=="pc_status":
            if not pc:
                return {"Connection": "This paired browser is connected to Relay."}
            return snapshot(self.desk.root)
        if name=="home":
            return self.home(pc,session,workspace_revisions=d.get("workspaceRevisions") is True)
        if name=="thread":
            tid=text(d.get("topic"),64)
            with self.lock:
                check(pc or not self.pc_only(tid),"Open this chat on your PC.")
                rows=self.thread_data(tid,session,project)
                if not pc:
                    for row in rows:
                        row["links"]=[l for l in row["links"] if not self.pc_only(l["topic"])]
                grant=self.grants.get((session["id"],tid)) if pc and not named else None
                return {"messages":rows,"links":rows[-1]["links"] if rows else [],
                        "desktopAccess":self.desktop.status(session["id"],tid) if pc and not named else None,
                        "access":grant.status() if grant else {"auto":False,"roots":[]}}
        if name=="logout":
            if pc and self.github:
                self.github.revoke(session["id"])
            with self.lock:
                self.expire_desktop(session["id"])
                if pc:
                    self.project_handoff.invalidate_actor(session["id"])
                    recurrences.revoke(self,session["id"])
                    self.clipboard_history.clear(session["id"])
                if not pc:
                    self.voice_turns.close(session["id"])
                    self.creative_reviews.pop(session["id"],None)
                self.sql("DELETE FROM sessions WHERE id=?",session["id"])
                self.grants={k:v for k,v in self.grants.items() if k[0]!=session["id"]}
            return {}
        if name in ("models","configure","restore_model","calibrate_model","hardware_settings"):
            import model_choices
            if name=="hardware_settings":
                check(not self.offline and not named and self.desktop_session(session.get("id")),
                      "Change the hardware tier from Personal on your signed-in PC.")
                check(d.keys()=={"tier"}, "Choose a hardware tier.")
                return model_choices.apply_hardware(self,d["tier"])
            if name=="calibrate_model":
                check(not named and self.desktop_session(session.get("id")),
                      "Calibrate the model from Personal on your signed-in PC.")
                return model_choices.calibrate(self,d.get("model"))
            if name=="configure":
                return model_choices.configure(self,d)
            if name=="restore_model":
                check(self.desktop_session(session.get("id")), "Restore a model from your signed-in PC.")
                return model_choices.restore(self,d.get("role"))
            if "token" in d and d["token"]:
                self.studio.token=text(d["token"],1024)
                check("\n" not in self.studio.token and "\r" not in self.studio.token,"Enter a valid token.")
            result={"models":self.studio.models()}
            if d.get("residency") is True:
                try:
                    result["loaded_models"]=sorted(self.studio.loaded_instances())
                except (OSError,ValueError):
                    result["loaded_models"]=None
            if d.get("details") is True:
                def capture(rows):
                    result["roleMap"]=role_registry.observe(self,rows)
                result.update(model_guide(self.studio,result["models"],observe=capture))
                result["previous"]=model_choices.previous(self)
                if isinstance(self.studio, Studio) and not self.offline:
                    result["primaryModel"]=self.studio.primary_model
                    result["primaryProfile"]=self.studio.primary_profile
                    result["hardware"]=model_choices.apply_hardware(self)
                import model_results
                result["comparisons"]=model_results.recent(ROOT/"local-reports",result["models"])
            return result
        if name=="pair":
            if d.get("op")=="memory":
                with self.lock:
                    project_spaces.require_current(self, session, projects.OWNER, session.get("_version", 0))
                    set_paired_memory(self, text(d.get("id"),64), d.get("enabled"))
                return {}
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
                actor=text(d.get("id"),64)
                self.voice_turns.close(actor)
                if hasattr(self,"creative_reviews"):
                    self.creative_reviews.pop(actor,None)
                revoke_paired_session(self.db,actor)
            return {}
        if name=="previous_sources":
            check(pc and session and named,"Choose previous sources from your signed-in project Chat.")
            return space_files.previous_sources(self,session,project,d)
        if name=="submit":
            if "previousSources" in d:
                check(pc and named and "autoRoute" not in d and "allowDesktopOnce" not in d,
                      "Choose previous sources in the current project Chat.")
                return self.submit(d,session)
            if "skillAuto" in d:
                check(pc and named,"Use this skill selector from an authorized project chat.")
            if pc and named:
                selected=skill_catalog.named_select(self,session,project,d)
                if selected:
                    return selected
                if "skillAuto" in d:
                    d={key:value for key,value in d.items() if key!="skillAuto"}
            if "autoRoute" in d or "allowDesktopOnce" in d:
                check(pc,"Use the PC prompt.")
                return orchestrator.submit(self,session,d)
            if pc and not self.offline and d.get("mode", "chat") == "chat":
                with self.lock:
                    if song := orchestrator.structured_chat_song(self, session, d):
                        return self.submit(song, session, routed_key=projects.request_key(d))
            return self.submit(d,session if pc else None,paired=None if pc else session)
        if name=="remove_topic":
            tid=text(d.get("topic"),64)
            with self.lock:
                check(not self.one("SELECT 1 FROM jobs WHERE topic=? AND state IN ('running','queued','review','applying')",tid),
                      "Cancel unfinished work before deleting the chat.")
                self.sql("DELETE FROM jobs WHERE topic=? AND (project=? OR (?='owner' AND project='legacy'))",tid,project,project)
                self.sql("DELETE FROM pc_topics WHERE topic=?",tid)
                self.desktop.grants={k:v for k,v in self.desktop.grants.items() if k[1]!=tid}
                self.desktop.choices={k:c for k,c in self.desktop.choices.items() if c.topic!=tid}
                self.grants={k:v for k,v in self.grants.items() if k[1]!=tid}
            return {}
        if name=="action":
            op=d.get("action")
            jid=text(d.get("id"),64)
            with self.lock:
                job=self.job(jid)
                check(projects.allowed(project,job["project"]),"Task unavailable.")
                check(pc or not self.pc_only(job["topic"]),"Manage this task on your PC.")
                state=job["state"]
                link_review=None
                if op in ("review_presentation_links","approve_presentation_links"):
                    from presentation_media import claim_link_review, review_links

                    check(pc and project==projects.OWNER,"Review presentation links in Personal on your PC.")
                    if op=="review_presentation_links":
                        check(d.keys()=={"action","id","version"},"Review the displayed presentation draft.")
                        return review_links(self,session,job,d["version"])
                    check(d.keys()=={"action","id","reviewId"},"Approve the displayed presentation links.")
                    link_review=claim_link_review(self,session,job,d["reviewId"])
                    op="approve"
                if job["context"].get("repairGoal"):
                    check(pc and session and session["id"] == job["actor"] and project == projects.OWNER
                          and op in ("cancel", "decline") and (state in ("queued", "running", "review")
                          or (state == "failed" and op == "cancel")), "Review this repair in the journal.")
                    import repository_journal

                    repository_journal.cancel(self, session, job, decline=op == "decline")
                    self.cancel_task(jid)
                    return {}
                if op=="cancel" or op=="decline":
                    check(state in ("queued","running","review"),"Task has already finished.")
                    self.cancel_task(jid)
                    return {}
                check(bool(job["context"].get("offline"))==self.offline,
                      "Switch to the original Relay profile to continue this task.")
                check(not self.offline or offline_job_allowed(job),OFFLINE_LIMIT)
                if job["mode"]=="code":
                    check(pc and session["id"]==job["actor"] and not d.get("allowChat")
                          and op=="approve" and state=="review" and job["plan"],
                          "Review this change in the original PC session or start a new coding task.")
                    import repository_coding
                    repository_coding.approve(self,job)
                    return {}
                if job["mode"]=="desktop":
                    check(op=="approve" and state=="review","Review the latest Desktop step first.")
                    task=self.desktop.tasks.get(jid)
                    check(pc and task and task.choice.owner==session["id"] and self.desktop_session(session["id"]),
                          "Review the step in the original PC session.")
                    check(not self.running or self.running==jid,"Wait for the active task to finish first.")
                    task.approve(d)
                    if d.get("desktopAuto") is True:
                        self.desktop.allow(task,entire=d.get("desktopScope")=="entire")
                    self.update(jid,state="queued",plan=None,due=0)
                    self.wake.set()
                    return {}
                if op=="retry":
                    if job["context"].get("unconfirmedFileSave"):
                        raise UnconfirmedFileSave()
                    check(not job["context"].get("removedMedia"),"A file used by this task was deleted. Send a new request.")
                    check(not any(key in job["context"] for key in ("recurrence","assistantProfile")),
                          "Review the schedule or profile before starting a new task.")
                    check(state in ("failed","cancelled"),"Only stopped jobs can be retried.")
                    check("branch" not in job["context"],"Open the original chat to branch again.")
                    if job["mode"]=="music":
                        check(pc,"Retry music on the PC.")
                        return music_jobs.retry(self,job,session)
                    if job["mode"]=="comfy" and job["option"]=="auto-movie":
                        check(pc,"Resume the movie on the PC.")
                        return movie_jobs.resume(self,job,session["id"])
                    if comfy_jobs.has_receipt(self,jid):
                        check(pc or job["actor"]==session["id"] and job["context"].get("creativeRender"),
                              "Recheck this render from its original session.")
                        return comfy_jobs.recheck(self,jid,session["id"])
                    if "chatUtility" in job["context"]:
                        check(session["id"]==job["actor"] and self.running!=jid,
                              "Use the original session after the previous task stops.")
                        last=self.one("SELECT id FROM jobs WHERE topic=? ORDER BY created DESC,rowid DESC LIMIT 1",
                                      job["topic"])
                        check(last.get("id")==jid,"This chat has newer work. Send a new request.")
                        self.update(jid,state="queued",due=time.time(),error="",plan=None)
                        self.wake.set()
                        return {"id":jid,"topic":job["topic"]}
                    if any(k in job["context"] for k in ("workbook","document","imageEdit")):
                        check(pc and session["id"]==job["actor"],"Use the original PC session.")
                        last=self.one("SELECT id FROM jobs WHERE topic=? ORDER BY created DESC,rowid DESC LIMIT 1",
                                      job["topic"])
                        check(last.get("id")==jid and not self.one("""SELECT 1 FROM jobs WHERE topic=?
                              AND state IN ('running','queued','review','applying')""",job["topic"]),
                              "This chat has newer or unfinished work. Check existing copies before starting a new request.")
                        model=job["model"]
                        if "imageEdit" in job["context"]:
                            image_edits.read_inputs(self,job)
                        elif "workbook" in job["context"]:
                            self.check_workbook(job)
                        else:
                            documents.validate(self,job)
                            if job["context"].get("handoff") and not documents.has_receipt(self,jid):
                                # The previous attempt's temporary instance may already be unloaded.
                                model=job["context"]["roleMap"]["roles"]["chat"]["selected"]
                        check(self.running!=jid,"Wait for the previous task to stop.")
                        self.update(jid,state="queued",due=time.time(),error="",plan=None,model=model)
                        self.wake.set()
                        return {"id":jid,"topic":job["topic"]}
                    # Retry a literal public study search in a fresh chat, including pre-upgrade
                    # searches. Never replay a grant, an attachment or a later action.
                    meta=job["context"]
                    if (pc and job["origin"]=="desktop" and job["actor"]==session["id"]
                            and job["project"]==projects.OWNER and job["mode"]=="chat"
                            and meta.get("personalAuto") and meta.get("webQuery")
                            and not (job["files"] or meta.get("links") or meta.get("researchFrom")
                                     or meta.get("researchUpdates") or meta.get("targets"))):
                        study=orchestrator._study_topic(orchestrator._request(job["prompt"]))
                        if study:
                            data=dict(mode="chat",prompt=job["prompt"])
                            return self.submit(data,session,retrying=True,search=study,academic=True,
                                               deep=True,routed_key=projects.request_key(data))
                    if (pc and state=="failed" and job["mode"]=="chat" and job["origin"]=="desktop"
                            and job["actor"]==session["id"] and job["project"]==project
                            and not (job["files"] or meta.get("targets") or meta.get("links"))
                            and job["error"].startswith(("This request leaves too little reply space",
                                                        "The request exceeded the model's context window"))):
                        previous=self.one("""SELECT id FROM jobs WHERE topic=? AND project=? AND state='done'
                                             AND created<? ORDER BY created DESC,rowid DESC LIMIT 1""",
                                          job["topic"],project,job["created"])
                        if previous:
                            # The existing branch path carries scoped excerpts only.
                            return self.submit(dict(mode="chat",prompt=job["prompt"],
                                branch=dict(id=previous["id"],include=True)),session,retrying=True)
                    check(not self.pc_only(job["topic"]),"For a PC file task, check access and send again in this chat.")
                    return self.submit(dict(links=job["context"].get("links",[]),
                        **{k:job[k] for k in ("prompt","mode","files","option")}),session if pc else None,
                        paired=None if pc else session,retrying=True)
                check(state=="review" and op=="approve" and job["plan"],"This request is no longer waiting for approval.")
                if "printLogReport" in job["context"]:
                    check(pc and session["id"]==job["actor"],"Approve this report in the original PC session.")
                    self._print_log_source(job)
                if source:=job["plan"].get("workbookSource"):
                    check(pc and project==projects.OWNER and session["id"]==job["actor"]
                          and job["mode"]=="xlsx" and job["files"]==[source["name"]],
                          "Approve the workbook in the original PC session.")
                kind=job["plan"]["kind"]
                check(not self.offline or kind in ("write_file","pc_write"),OFFLINE_LIMIT)
                if kind=="comfy":
                    check(pc and not d.get("allowChat"),"Approve this render on the signed-in PC.")
                    return comfy_jobs.start(self,jid,session["id"])
                grant=self.grants.get((session["id"],job["topic"])) if pc else None
                if kind=="pc_write":
                    check(pc and grant and job["context"].get("owner")==session["id"],
                          "File access has expired. Decline and request the change again on the original PC.")
                    grant.require(job["plan"]["revision"])
                if d.get("allowChat") is True:
                    check(pc and kind in ("pc_write","write_file"),"Only file saves can be approved for a chat.")
                    grant_revision=(grant.revision,grant.auto_revision) if grant else None
                self.update(jid,state="applying")
                self.presentation_link_reviews.pop(jid,None)
            filename=None
            try:
                if kind=="pc_write":
                    with self.lock:
                        check(self.grants.get((session["id"],job["topic"])) is grant,"Access expired.")
                        status,filename=grant.apply(job["plan"])
                else:
                    with self.lock:
                        if source:
                            current=self.one("SELECT id,revision FROM artifacts WHERE normalized=?",source["name"].casefold())
                            check("artifact" not in source or current==source["artifact"],
                                  "The source changed after review. Attach the current file.")
                            projects.ProjectDesk(self,projects.OWNER,inputs=[source]).read(source["name"])
                        plan = job["plan"]
                        mode = job["mode"]
                        extension = Path(plan["name"]).suffix.lower()
                        links = ()
                        if link_review is not None:
                            from presentation_media import confirmed_links

                            links = confirmed_links(self, session, self.job(jid), link_review)
                        verify_save = (pc and project == projects.OWNER and job["origin"] == "desktop"
                                       and kind == "write_file" and (mode, extension) in {
                                           ("docx", ".docx"), ("xlsx", ".xlsx"), ("pptx", ".pptx"), ("agent", ".txt"),
                                       })
                        verified_saves: list[VerifiedFileSave] = []
                        if verify_save:
                            status,filename=self.desk.perform(
                                plan,literal_links=links,on_verified_save=verified_saves.append)
                            if not filename or len(verified_saves) != 1:
                                raise UnconfirmedFileSave()
                            self._register_reviewed_save(filename, project, verified_saves[0])
                        elif links:
                            status,filename=self.desk.perform(plan,literal_links=links)
                        else:
                            status,filename=self.desk.perform(plan)
                        if filename:
                            if not verify_save:
                                self.register_artifact(filename,project,hashlib.sha256(self.desk.read(filename)).hexdigest())
                            # Keep the new copy protected until this approval finishes.
                            fields = {"output": filename}
                            if verify_save and mode == "docx":
                                context = self.job(jid)["context"]
                                receipt = self.one(
                                    "SELECT id,revision,sha256 FROM artifacts WHERE name=? AND project=?",
                                    filename, project)
                                if not receipt or receipt["sha256"] != verified_saves[0].sha256:
                                    raise UnconfirmedFileSave()
                                context["approvedOutput"] = receipt
                                fields["context"] = json.dumps(context)
                            self.update(jid,**fields)
                if d.get("allowChat") is True:
                    with self.lock:
                        live=self.grants.get((session["id"],job["topic"]))
                        if live is grant and (live is None or (live.revision,live.auto_revision)==grant_revision):
                            self.file_access(session,dict(topic=job["topic"],op="auto",enabled=True))
                            self.sql("INSERT OR IGNORE INTO pc_topics VALUES(?)",job["topic"])
                answer=job["answer"] or (job["plan"]["content"] if job["plan"]["kind"]=="write_file" else "")
                self.update(jid,state="done",output=filename,answer=(answer+"\n\n"+status).strip(),plan=None,
                            events=json.dumps(job["events"]+["Approved on "+("PC" if pc else "paired device")]))
            except UnconfirmedFileSave as e:
                self._unconfirmed_file_save(jid,e)
            except Exception as e:
                if kind=="write_file" and filename:
                    # Publication returned but registration or the job receipt failed.
                    self._unconfirmed_file_save(jid,UnconfirmedFileSave())
                    return {}
                err="The action could not be confirmed. Check ComfyUI on your PC before resubmitting." if job["plan"]["kind"]=="comfy" else readable(e)
                self.update(jid,state="failed",error=err,plan=None)
            return {}
        raise ValueError("Unknown request.")

    def close(self, worker_timeout=1):
        self.stopping.set()
        self.feature_packs.close()
        self.shadow_eval.close(worker_timeout)
        talk_session.shutdown(self)
        self.voice_turns.shutdown()
        if self.github:
            self.github.close()
        self.gpu.close()
        self.interrupt()
        self.wake.set()
        if self.reflex_thread:
            self.reflex_thread.join(min(worker_timeout, 0.2))
        if self.print_watch_thread:
            self.print_watch_thread.join(min(worker_timeout, 0.2))
        if self.thread:
            self.thread.join(worker_timeout)
        if not self.thread or not self.thread.is_alive():
            self.db.close()


STATIC={"/":"index.html","/app.js":"app.js","/dictation.js":"dictation.js","/style.css":"style.css","/icons.js":"icons.js","/logo.svg":"logo.svg","/ridge.svg":"ridge.svg"}
STATIC.update({"/"+name:name for name in ("links.js","drafts.js","access.js","access.css","voice-modes.js","voice-modes.css","desktop.css")})
STATIC.update({"/"+name:name for name in ("assistant-center.js","assistant-center.css")})
STATIC["/connections.js"]="connections.js"
STATIC["/device-connections.js"]="device-connections.js"
STATIC["/integration-studio.js"]="integration-studio.js"
STATIC["/recovery-center.js"]="recovery-center.js"
STATIC.update({"/shell-layout.js":"shell-layout.js","/shell-layout.css":"shell-layout.css"})
STATIC["/device-connections.css"]="device-connections.css"
STATIC.update({"/"+name:name for name in ("mobile.css","mobile-viewport.js","connection.js")})
STATIC.update({"/render-receipt.js":"render-receipt.js","/render-receipt.css":"render-receipt.css",
               "/code-repair-journal.js":"code-repair-journal.js"})
STATIC.update({"/"+name:name for name in ("project-handoff.js","project-handoff-entry.js")})
STATIC.update({"/"+name:name for name in ("model-roles.js","model-roles.css","second-opinion.js","second-opinion.css")})
STATIC.update({"/"+name:name for name in ("project-spaces.js","project-spaces.css","temporary-chat.js","temporary-chat.css")})
STATIC.update({"/library.js":"library.js","/library.css":"library.css","/knowledge-vault.js":"knowledge-vault.js"})
STATIC["/creative-studio.js"]="creative-studio.js"
STATIC["/skills.js"]="skills.js"
STATIC.update({"/local-form.js":"local-form.js","/local-form.css":"local-form.css"})
STATIC.update({"/image-mask.js":"image-mask.js","/image-mask.css":"image-mask.css"})
STATIC.update({"/"+name:name for name in ("assistant-profiles.js","assistant-profiles.css","recurrences.js","recurrences.css")})
STATIC.update({"/"+name:name for name in ("read-aloud.js","voice-preview.js","video-frame.js","video-frame.css")})
STATIC.update({"/learning.js":"learning.js","/learning.css":"learning.css"})
STATIC.update({"/"+name:name for name in ("analysis.js","analysis.css","code-check.js")})
STATIC.update({"/gpu.js":"gpu.js","/gpu.css":"gpu.css"})
STATIC.update({"/"+name:name for name in ("evidence.js","evidence.css","verified-chart.js","verified-chart.css")})
STATIC.update({"/"+name:name for name in ("conversations.js","conversations.css","workpanel.js","workpanel.css","message-list.js")})
STATIC.update({"/crop.js":"crop.js","/crop.css":"crop.css","/ocr-reading.js":"ocr-reading.js","/canvas-content.js":"canvas-content.js"})
STATIC.update({"/"+name:name for name in ("appearance.js","appearance.css","formatted.css","formatted.js","reply-style.js","visual-3d-studio.js")})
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

def local_system_request(r):
    return (r.client is not None and r.client.host == "127.0.0.1"
            and r.headers.get("host", "").lower() == f"127.0.0.1:{PORT}"
            and r.headers.get("origin", "").lower() in ("", LOCAL)
            and not any(header in r.headers for header in (
                "forwarded", "x-forwarded-for", "x-forwarded-host",
                "x-forwarded-proto", "tailscale-user-login")))


_BRIDGE_API = re.compile(r"/api/bridges/([a-z_]+)/(config|status|action|inspect)")
_BRIEFING_WINDOWS = {"morning": ("00:00", "12:00"), "evening": ("12:00", "24:00")}


def tick_bridge_briefing(core, now=None):
    if os.getenv("RELAY_OFFLINE", "0") != "0":
        return
    name = "scheduled_briefing"
    now = now or datetime.now().astimezone()
    clock = now.strftime("%H:%M")
    day = now.date().isoformat()
    period = "morning" if clock < "12:00" else "evening"
    claim = "bridge.briefing." + period
    try:
        with core.lock:
            settings = orchestrator.bridge_settings(core, name)
            if not settings[period] or clock < settings[period] or core.pref(claim) == day:
                return
            attempt = (claim, day, settings)
            previous, retry_at = core.briefing_attempt
            started = time.monotonic()
            if previous == attempt and started < retry_at:
                return
            # A transient failure may retry without tying up the job loop.
            core.briefing_attempt = (attempt, started + 60)
        result = {"period": period, "date": day} | orchestrator.briefing_snapshot(
            core, period, as_of=now, entity_id=settings["smart_home_entity"])
        with core.lock:
            if (core.stopping.is_set() or core.pref(claim) == day
                    or orchestrator.bridge_settings(core, name) != settings):
                return
            # Persist the completed snapshot and its daily claim together.
            core.sql("INSERT OR REPLACE INTO prefs VALUES (?,?), (?,?)",
                     core.pref_key("bridge.briefing.latest"), json.dumps(result), core.pref_key(claim), day)
    except (sqlite3.Error, OSError, ValueError):
        # A briefing cannot stop the normal job worker. Explicit runs remain available.
        return


def bridge_request(core, session, name, op, data):
    check(name in {"google_home_bridge", "bambu_printer_bridge", "bluetooth_audio_switcher",
                   "scheduled_briefing", "comfy_ace_studio", "slicer_inspector",
                   "bambu_print_studio"}, "Unknown local bridge.")
    check(not core.offline and os.getenv("RELAY_OFFLINE", "0") == "0", OFFLINE_LIMIT)
    with core.lock:
        check(core.desktop_session(session["id"]), DESKTOP_EXPIRED)
        project_spaces.require_current(core, session, projects.OWNER, session.get("_version", 0))
        if op != "config":
            tool_provisioner.require(core,TOOL_PACK.get(name))
        if op == "config":
            fields = orchestrator.BRIDGE_SETTINGS.get(name, {})
            check(fields and data.keys() <= fields.keys(), "Check the settings supported by this bridge.")
            check(all(isinstance(value, str) and len(value) <= 4096 and not any(c in value for c in "\x00\r\n")
                      for value in data.values()), "Provide valid bridge settings as strings.")
            if name == "scheduled_briefing":
                for period, (start, end) in _BRIEFING_WINDOWS.items():
                    value = data.get(period, "")
                    check(not value or (re.fullmatch(r"[0-9]{2}:[0-5][0-9]", value) and start <= value < end),
                          f"Choose a local {period} time in HH:MM format.")
            core.persist("bridge." + name, json.dumps(data))
            if name == "bambu_printer_bridge":
                core.print_watchdog.reset()
            return {"saved": True}
    if name == "bambu_print_studio":
        arguments = dict(data)
        confirmed = arguments.pop("confirm", False)
        check(type(confirmed) is bool, "Use a boolean confirmation flag.")
        action = arguments.setdefault("action", "inspect" if op == "inspect" else "sync")
        check(isinstance(action, str) and (op, action) in {("inspect", "inspect"), ("inspect", "preflight"),
                                                          ("action", "sync"), ("action", "open")},
              "Use inspect for inspection or preflight, or action for sync or opening a slicer.")
        filename = arguments.get("file")
        check(action == "sync" or isinstance(filename, str), "Supply the uploaded print filename.")
        job = {"files": [filename] if filename else [], "project": projects.OWNER}
        result, _ = orchestrator.print_studio_action(core, job, arguments, confirmed=confirmed)
        return result
    if name == "slicer_inspector":
        check(op == "inspect" and isinstance(data.get("file"), str), "Supply the uploaded 3MF or G-code filename.")
        return orchestrator.inspect_slicer_attachment(core, {"files": [data["file"]], "project": projects.OWNER}, data)
    if name == "comfy_ace_studio":
        if op == "status":
            from comfy_ace_studio import check_preflight

            check(not data, "Studio status takes an empty JSON object.")
            report = check_preflight(core.desk.root)
            return {"ready": report.ready, "vram_free_mib": report.vram_free_mib}
        check(op == "action", "Choose studio status or action.")
        arguments = dict(data)
        confirmed = arguments.pop("confirm", False)
        request_id = arguments.pop("requestId", None)
        check(type(confirmed) is bool, "Use a boolean confirmation flag.")
        plan, visualizer = orchestrator.studio_plan(arguments)
        if not confirmed:
            return {"status": "review", "plan": plan, "visualizer": visualizer}
        check(isinstance(request_id, str) and re.fullmatch(r"[a-f0-9]{32}", request_id),
              "Supply a unique 32-character hexadecimal requestId to queue the studio bundle.")
        # The request fingerprint covers all render inputs so a retry can only reuse the same job.
        fingerprint = digest(json.dumps(arguments, sort_keys=True))
        step = {"tool": name, "arguments": dict(arguments, _confirmed=True)}
        submission = orchestrator._UtilitySubmission({"prompt": plan["concept"], "mode": "chat"}, step)
        return core.submit(submission, session, routed_key=(request_id, fingerprint))
    if op == "status":
        check(not data, "Status takes an empty JSON object.")
        return orchestrator.bridge_action(core, name, {})
    check(op == "action", "Choose bridge status, configuration or action.")
    arguments = dict(data)
    confirmed = arguments.pop("confirm", False)
    check(type(confirmed) is bool, "Use a boolean confirmation flag.")
    return orchestrator.bridge_action(core, name, arguments, confirmed=confirmed)


class PhoneSetup:
    """Run one private Serve setup at a time and expose only structured progress."""

    def __init__(self):
        self.lock = threading.Lock()
        self.progress = {"state": "idle"}

    def request(self, start):
        with self.lock:
            if start and self.progress["state"] not in ("starting", "approval"):
                self.progress = {"state": "starting"}
                threading.Thread(target=self.run, daemon=True).start()
            return dict(self.progress)

    def update(self, state, **details):
        with self.lock:
            self.progress = {"state": state, **details}

    def run(self):
        executable = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Tailscale" / "tailscale.exe"
        if os.name != "nt" or not executable.is_file():
            self.update("failed", message="Install Tailscale on your Windows PC and sign in, then try again.")
            return
        options = {"cwd": executable.parent, "creationflags": subprocess.CREATE_NO_WINDOW}

        def status(*args):
            result = subprocess.run([str(executable), *args, "--json"], stdin=subprocess.DEVNULL,
                                    capture_output=True, check=True, timeout=10, **options)
            return json.loads(result.stdout)

        try:
            node = status("status")
            origin = "https://" + (node.get("Self") or {}).get("DNSName", "").rstrip(".").lower()
            if node.get("BackendState") != "Running" or not HOSTS.fullmatch(origin):
                self.update("failed", message="Connect Tailscale on this PC and enable its private DNS name, then try again.")
                return
            host = origin.removeprefix("https://") + ":443"

            def serving(config):
                # The CLI tracks foreground Phone.cmd sessions separately from persistent Serve.
                active = False
                for entry in (config, *(config.get("Foreground") or {}).values()):
                    if (entry.get("AllowFunnel") or {}).get(host):
                        raise ValueError("Turn off Tailscale Funnel on HTTPS port 443 before pairing.")
                    listener = (entry.get("TCP") or {}).get("443", {})
                    handlers = (entry.get("Web") or {}).get(host, {}).get("Handlers", {})
                    if listener.get("HTTPS") and handlers.get("/", {}).get("Proxy", "").rstrip("/") == LOCAL:
                        active = True
                    elif listener or handlers:
                        raise ValueError("Tailscale is already using HTTPS port 443. Check Serve settings before pairing.")
                return active

            if not serving(status("serve", "status")):
                deadline = time.monotonic() + 300
                approval = self.enable(executable, options, deadline)
                active = serving(status("serve", "status"))
                if approval and not active:
                    # Some tailnets print the link and exit instead of waiting for approval.
                    while time.monotonic() < deadline:
                        node = (status("status").get("Self") or {})
                        if "https" in (node.get("CapMap") or node.get("Capabilities") or ()):
                            if not serving(status("serve", "status")):
                                self.enable(executable, options, deadline)
                            active = serving(status("serve", "status"))
                            break
                        time.sleep(2)
                if not active:
                    raise ValueError("Tailscale Serve did not confirm the Relay address. Check Tailscale and try again.")
            self.update("ready", origin=origin)
        except ValueError as exc:
            if isinstance(exc, (json.JSONDecodeError, UnicodeError)):
                self.update("failed", message="Could not read Tailscale status. Check Tailscale and try again.")
            else:
                self.update("failed", message=str(exc))
        except (OSError, subprocess.SubprocessError):
            self.update("failed", message="Tailscale Serve could not start. Check that Tailscale is connected and you have permission to use Serve.")

    def enable(self, executable, options, deadline):
        # --bg lets Serve continue after this setup process exits. The CLI can wait for browser approval.
        with subprocess.Popen([str(executable), "serve", "--bg", LOCAL], stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                              encoding="utf-8", errors="replace", **options) as process:
            timeout = threading.Timer(max(0, deadline - time.monotonic()), process.kill)
            timeout.daemon = True
            timeout.start()
            approval = None
            try:
                for line in process.stdout:
                    for candidate in re.findall(r'https://[^\s<>"\x27]+', line):
                        url = candidate.rstrip(".,);]")
                        if len(url) <= 2048 and urlsplit(url).netloc.lower() in ("tailscale.com", "login.tailscale.com"):
                            approval = url
                            self.update("approval", approval=approval)
                if process.wait():
                    if approval:
                        raise ValueError("Tailscale approval did not finish. Complete approval and try again.")
                    raise subprocess.CalledProcessError(process.returncode, process.args)
                return approval
            finally:
                timeout.cancel()


def system_restart(core, force, request_restart):
    with core.lock:
        if core.stopping.is_set():
            return JSONResponse({"error": "Relay is already restarting."}, 503)
        if not force:
            jobs = core.many("SELECT id,mode,state FROM jobs "
                             "WHERE state IN ('running','applying') ORDER BY created")
            gpu = core.gpu.status()
            if gpu["busy"] and not jobs:
                jobs.append({"mode": gpu["kind"], "state": "running"})
            elif not jobs and core.studio.active is not None:
                jobs.append({"mode": "model", "state": "running"})
            if jobs:
                return JSONResponse({"error": "Relay has active work.", "activeJobs": jobs}, 409)
        core.stopping.set()
    return JSONResponse({"instance": core.desktop_epoch}, 202,
                        headers={"Connection": "close"}, background=BackgroundTask(request_restart))


def refresh_mcp(bridge):
    try:
        bridge.refresh()
    except (OSError, ValueError):
        # An invalid optional configuration cannot prevent Relay from starting.
        pass


def call_mcp_export(core, session, name, arguments):
    with core.lock:
        check(not core.stopping.is_set() and core.desktop_session(session["id"]), DESKTOP_EXPIRED)
        project_spaces.require_current(core,session,projects.OWNER,session.get("_version",0))
    tool_provisioner.require(core,tool_provisioner.MCP_EXPORTS.get(name))
    if name=="library_search":
        return core.dispatch("library",{"op":"search","q":arguments["query"]},"desktop",session)
    if name=="desktop_windows":
        # Viewing titles does not create, invalidate or return a browser's window grants.
        return {"windows":[target.name for target in window_control.list_windows()]}
    if name=="print_inspect":
        return bridge_request(core,session,"bambu_print_studio","inspect",arguments)
    if name=="office_export":
        return core.submit({"mode":arguments["format"],"prompt":arguments["prompt"],"saveCopy":True,
                            "requestId":arguments["requestId"]},session)
    if name=="media_preview":
        return bridge_request(core,session,"comfy_ace_studio","action",arguments)
    raise ValueError("Unknown MCP export.")


async def mcp_response(core, request):
    if not local_system_request(request):
        return Response(status_code=403)
    if core.offline or core.stopping.is_set():
        return Response(status_code=503)
    session=core.mcp.authenticate(request.headers.get("authorization",""))
    if not session or not core.desktop_session(session["id"]):
        return Response(status_code=401,headers={"WWW-Authenticate":"Bearer"})
    project_spaces.require_current(core,session,projects.OWNER,session.get("_version",0))
    if request.method!="POST":
        return Response(status_code=405,headers={"Allow":"POST"})
    if request.headers.get("content-type","").split(";",1)[0]!="application/json":
        return Response(status_code=415)
    protocol=request.headers.get("mcp-protocol-version")
    if protocol and protocol not in mcp_bridge.PROTOCOLS:
        return Response(status_code=400)
    raw=await bounded(request,mcp_bridge.MAX_MESSAGE)
    try:
        message=json.loads(raw)
    except (ValueError, RecursionError):
        return JSONResponse({"jsonrpc":"2.0","id":None,"error":{"code":-32700,"message":"Invalid JSON"}},400)
    exports=core.mcp.status()["exports"]

    def run_export(name,args):
        check(core.mcp.authenticate(request.headers.get("authorization","")) is session,
              "The MCP access key changed.")
        return call_mcp_export(core,session,name,args)

    reply=await run_in_threadpool(mcp_bridge.rpc_response,message,exports,run_export,"1.0")
    return JSONResponse(reply) if reply is not None else Response(status_code=202)


def make_app(core, request_restart=None):
    import project_handoff_http

    # Bind the served HTML and scripts to this server version for its lifetime.
    # A working PC can keep using its current client during a source upgrade.
    assets={url:(TYPES[Path(name).suffix],(ROOT/"web"/name).read_bytes()) for url,name in STATIC.items()}
    phone_setup = PhoneSetup()
    async def respond(r:Request):
        bound=None
        try:
            path=r.url.path
            if path in ("/v1/models","/v1/chat/completions"):
                return await local_api_gateway.respond(core,r,local_system_request,bounded,
                    satellite_identity=lambda: core.mesh.authenticate(core,r,"inference",PORT).session)
            if path.startswith("/v1/mesh/"):
                return await mesh_nodes.respond(core,r,bounded,PORT)
            if path=="/api/mesh_settings" and not local_system_request(r):
                return JSONResponse({"error": "Manage satellite keys on the PC."},403)
            if path=="/api/mcp":
                return await mcp_response(core,r)
            bridge = _BRIDGE_API.fullmatch(path)
            if (bridge or path in ("/api/health", "/api/system/restart", "/api/system/phone-setup")) and not local_system_request(r):
                return JSONResponse({"error": "Use Relay on your PC."}, 403)
            if path=="/api/health" and r.method=="GET":
                if core.stopping.is_set():
                    return JSONResponse({"error": "Relay is restarting."}, 503)
                return JSONResponse({"instance": core.desktop_epoch})
            if request_restart and core.stopping.is_set():
                return JSONResponse({"error": "Relay is restarting. Reload in a moment."}, 503)
            if core.offline:
                check(secure_scope(r)=="desktop",OFFLINE_LIMIT)
            if path.startswith("/guide/") and r.method=="GET":
                guide_scope = path.removeprefix("/guide/")
                allowed = (("offline",) if core.offline else ("personal", "project")) if (
                    secure_scope(r) == "desktop") else ("paired",)
                guide = relay_commands.capability_guide_html(guide_scope) if guide_scope in allowed else None
                return HTMLResponse(guide) if guide is not None else Response(status_code=404)
            if path=="/samples/print-log.csv" and r.method=="GET":
                sample=ROOT/"docs"/"samples"/"print-log.csv"
                if sample.is_file():
                    return Response(sample.read_bytes(),media_type="text/csv")
                return Response(status_code=404)
            if path in assets and r.method=="GET":
                # Only static content can be seen before login. No database or paths here.
                mime,raw=assets[path]
                if core.github and not core.offline and path=="/" and secure_scope(r)=="desktop":
                    script=b'<script src="/app.js" defer></script>'
                    raw=raw.replace(script,b'<script src="/github-issues.js" defer></script>'+script)
                response=Response(raw,media_type=mime)
                if path=="/" and r.headers.get("host")==f"127.0.0.1:{PORT}" and not (
                        r.headers.get("tailscale-user-login") or r.headers.get("x-forwarded-for")):
                    response.headers["X-Relay-Mode"]="offline" if core.offline else "online"
                    if core.update_probe and r.headers.get("x-relay-probe")==core.update_probe:
                        response.headers["X-Relay-Probe"]=core.update_probe
                return response
            if core.improvements and (core.improvements.handoff or
                    core.update_probe and core.improvements.pending.exists()):
                return JSONResponse({"error":"Relay is restarting. Reload in a moment."},503)
            if path=="/github-issues.js" and r.method=="GET" and core.github and not core.offline:
                check(secure_scope(r)=="desktop","Use the PC browser.")
                return Response((ROOT/"web"/"github-issues.js").read_bytes(),media_type="application/javascript")
            if path=="/local-form" and r.method=="GET":
                check(not core.offline and secure_scope(r)=="desktop","Use the practice window on the PC.")
                return Response(local_form.HTML,media_type="text/html")
            if not path.startswith("/api/") or r.method!="POST":
                return Response(status_code=404)
            handoff = project_handoff_http.ROUTES.get(path)
            if handoff and not local_system_request(r):
                return project_handoff_http.failure("unavailable")
            check(r.headers.get("x-relay")=="1" and r.headers.get("origin"),"Use the Relay app.")
            scope=secure_scope(r)
            name=path[5:]
            token=r.headers.get("authorization","")
            session=core.auth(scope,token[7:]) if token.startswith("Bearer ") else {}
            def expired():
                return not session or core.auth(scope,token[7:]).get("id")!=session["id"]
            if not session and name!="login":
                return JSONResponse({"error":"Please unlock Relay."},401)
            if handoff:
                return await project_handoff_http.respond(r, core, scope, session, handoff,
                                                          bounded=bounded, expired=expired)
            if name=="transcribe":
                tool_provisioner.require(core,"voice")
                check(r.headers.get("content-type")=="application/octet-stream","Expected recorded audio.")
                identifier=r.query_params.get("talk")
                samples=await bounded(r,MAX_AUDIO_BYTES if identifier is None else 640000)
                if expired():
                    return JSONResponse({"error":"Please unlock Relay."},401)
                if scope=="desktop":
                    bound=project_spaces.begin_request(core,session,r.headers,name)
                if identifier is not None:
                    check(scope!="desktop" and not core.offline,"Use this recording in paired Talk.")
                    return JSONResponse(await voice_turns.recorded(core.voice_turns,session,identifier,samples,
                                                                    lambda clip: transcribe(clip,cpu_first=True),r))
                return JSONResponse({"text":await run_in_threadpool(transcribe,samples)})
            if name=="import_snapshot":
                check(scope=="desktop" and core.desktop_session(session["id"]),"Use Connections on the PC.")
                check(r.headers.get("content-type")=="application/octet-stream","Select one local export.")
                filename=r.query_params.get("name","")
                content=await bounded(r,snapshots.MAX_BYTES)
                if expired():
                    return JSONResponse({"error":"Please unlock Relay."},401)
                bound=project_spaces.begin_request(core,session,r.headers,name)
                return JSONResponse(await run_in_threadpool(connections.import_snapshot,core,session,filename,content))
            if name=="quick-share" and r.headers.get("content-type")=="application/octet-stream":
                content=await bounded(r,SIZES)
                if expired():
                    return JSONResponse({"error":"Please unlock Relay."},401)
                return JSONResponse(await run_in_threadpool(mesh_coordinator.quick_share,core,session,scope,
                    r.query_params.get("destination",""),r.query_params.get("name",""),content))
            if name=="upload":
                filename=r.query_params.get("name","")
                content=await bounded(r,SIZES)
                if expired():
                    return JSONResponse({"error":"Please unlock Relay."},401)
                if scope=="desktop":
                    bound=project_spaces.begin_request(core,session,r.headers,name)
                project=projects.workspace(scope=="desktop",session)
                if space_files.is_named(project):
                    saved=await run_in_threadpool(space_files.upload,core,session,project,session["_version"],filename,content)
                else:
                    saved=await run_in_threadpool(core.upload,filename,content,project)
                return JSONResponse({"name":saved})
            check(r.headers.get("content-type","").split(";")[0]=="application/json","Expected JSON.")
            body=await bounded(r,320000 if name=="edited_export" else 96000)
            try:
                d=json.loads(body)
            except (json.JSONDecodeError,UnicodeDecodeError):
                return JSONResponse({"error":"Request body is not valid JSON."},400)
            check(isinstance(d,dict),"Expected a JSON object.")
            if name=="login":
                return JSONResponse(core.login(scope,d.get("code"),r.headers.get("user-agent","")))
            if expired():
                return JSONResponse({"error":"Please unlock Relay."},401)
            if name=="status":
                return JSONResponse({"connected": True})
            if name=="events":
                async def connection_events():
                    # No job content travels on this stream. Snapshots retain their
                    # own actor, project and version checks.
                    while not core.stopping.is_set() and not await run_in_threadpool(expired):
                        yield b"event: ready\ndata: {}\n\n"
                        await asyncio.sleep(5)

                return StreamingResponse(connection_events(), media_type="text/event-stream",
                                         headers={"X-Accel-Buffering": "no"})
            if name=="system/phone-setup":
                if core.offline:
                    return JSONResponse({"error": OFFLINE_LIMIT}, 403)
                start = d.get("start", False)
                check(type(start) is bool, "Expected a boolean start flag.")
                return JSONResponse(phone_setup.request(start))
            if name=="system/restart":
                if request_restart is None:
                    return JSONResponse({"error": "Restart is unavailable in this server."}, 503)
                force=d.get("force",False)
                check(type(force) is bool,"Expected a boolean force flag.")
                return await run_in_threadpool(system_restart,core,force,request_restart)
            if scope=="desktop":
                bound=project_spaces.begin_request(core,session,r.headers,name)
            if name=="recovery":
                result=await run_in_threadpool(core.recovery.dispatch,scope,session,d,request_restart is not None)
                if result.get("restart"):
                    return JSONResponse(result,202,headers={"Connection":"close"},background=BackgroundTask(request_restart))
                return JSONResponse(result)
            if name=="quick-share":
                check(not core.offline,OFFLINE_LIMIT)
                return JSONResponse(await run_in_threadpool(mesh_coordinator.quick_settings,core,session,scope,d))
            if name=="services/wake":
                return JSONResponse(await run_in_threadpool(mesh_coordinator.service_wake,core,session,scope,d))
            if name.startswith("connections/"):
                return JSONResponse(await run_in_threadpool(connections.devices,core,session,scope,name,d))
            if bridge:
                return JSONResponse(await run_in_threadpool(bridge_request,core,session,*bridge.groups(),d))
            if name=="free_vram":
                check(scope=="desktop" and core.desktop_session(session["id"]),
                      "Use Free VRAM from your signed-in PC.")
                return JSONResponse(await run_in_threadpool(core.free_idle_vram,session))
            if name=="analysis":
                check(scope=="desktop","Use table analysis on the PC.")
                return JSONResponse(await table_service.respond(core,session,r,d))
            if name=="library" and d.get("op")=="ocr":
                check(scope=="desktop","Use the local library on the PC.")
                tool_provisioner.require(core,"voice")
                return JSONResponse(await library_ocr.respond(core,session,r,d))
            if name=="canvas_rewrite":
                check(scope=="desktop","Rewrite Canvas text on your PC.")
                project,version,messages=orchestrator.canvas_rewrite(core,session,d)
                return JSONResponse(await temporary_chat.respond_messages(core,session,r,project,version,messages))
            if name=="temporary_chat":
                check(scope=="desktop","Use temporary chat on your PC.")
                return JSONResponse(await temporary_chat.respond(core,session,r,d))
            if name=="format_dictation":
                tool_provisioner.require(core,"voice")
                return JSONResponse(await core.voice.format(r,d,core.studio,core.pref("model"),core.stopping))
            if name=="speak":
                tool_provisioner.require(core,"voice")
                verify_device = None if scope=="desktop" else lambda: not expired()
                return Response(await speech_service.respond(core,session,r,d,authorize_paired=verify_device),
                                media_type="audio/wav")
            if name=="voice_preview":
                tool_provisioner.require(core,"voice")
                check(scope=="desktop","Preview voices on this PC.")
                return JSONResponse(await voice_settings.preview(core,session,r,d))
            if name=="desktop_talk":
                tool_provisioner.require(core,"desktop")
                tool_provisioner.require(core,"voice")
                check(scope=="desktop" and not core.offline and projects.workspace(True,session)==projects.OWNER,
                      "Use desktop conversation in Personal on this PC.")
                return JSONResponse(await desktop_talk.respond(core,session,r,d))
            if name in talk_session.ROUTES or name in ("talk_pause","talk_interrupt"):
                if scope!="desktop":
                    tool_provisioner.require(core,"voice")
                    if name=="talk_start":
                        check(sys.platform=="win32" and SPEECH_MODEL.is_file(),"Check the local speech model on this PC.")
                    return JSONResponse(await voice_turns.respond(core.voice_turns,session,name,d,r))
                check(name in talk_session.ROUTES and not core.offline and projects.workspace(True,session)==projects.OWNER,
                      "Use Talk with Relay in Personal on this PC.")
                if name=="talk_start":
                    tool_provisioner.require(core,"voice")
                    check(sys.platform=="win32" and SPEECH_MODEL.is_file(),"Check the local speech model on this PC.")
                return JSONResponse(await talk_session.respond(core,session,r,name,d))
            if name=="second_opinion":
                check(scope=="desktop", "Request a second opinion on your PC.")
                return JSONResponse(await second_opinion.review(core,session,r,d))
            if name=="mesh-preview":
                from bambu_print_studio import visual_preview

                filename=text(d.get("name"),110)
                extension=Path(filename).suffix.lower()
                check(extension in (".stl",".3mf"),"Choose an STL or 3MF file.")
                project=projects.workspace(scope=="desktop",session)
                if space_files.is_named(project):
                    raw=await run_in_threadpool(space_files.download,core,session,project,session["_version"],filename,d.get("id"))
                else:
                    raw=await run_in_threadpool(projects.read,core,filename,project)
                result=await run_in_threadpool(visual_preview,raw,extension)
                if expired():
                    return JSONResponse({"error":"Please unlock Relay."},401)
                return JSONResponse(result)
            if name=="download":
                filename=text(d.get("name"),110)
                project=projects.workspace(scope=="desktop",session)
                if "receiptJob" in d:
                    check(d.keys() == {"name", "receiptJob"} and scope=="desktop" and project==projects.OWNER,
                          "Open the reviewed copy in Personal on your PC.")
                    b=await run_in_threadpool(projects.read_reviewed_document,core,session,filename,
                                              text(d["receiptJob"],64))
                elif "galleryRevision" in d:
                    check(scope=="desktop" and project==projects.OWNER,"Open the selected file in Personal on your PC.")
                    b=await run_in_threadpool(media_files.download_gallery_revision,core,session,session["_version"],
                                              filename,d["galleryRevision"])
                elif "workspaceRevision" in d:
                    check(scope=="desktop" and project==projects.OWNER,"Open the selected file in Personal on your PC.")
                    b=await run_in_threadpool(media_files.download_personal_revision,core,session,session["_version"],
                                              filename,d["workspaceRevision"])
                elif space_files.is_named(project):
                    b=await run_in_threadpool(space_files.download,core,session,project,session["_version"],filename,d.get("id"))
                elif project==projects.OWNER and Path(filename).suffix.lower() in media_files._GALLERY_VIDEO:
                    b=await run_in_threadpool(media_files.download_personal_video,core,filename)
                elif project==projects.OWNER and music_jobs.OUTPUT.fullmatch(filename):
                    b=await run_in_threadpool(music_jobs.download,core,filename)
                else:
                    b=await run_in_threadpool(projects.read,core,filename,project)
                return Response(b,media_type="application/octet-stream",
                                headers={"Content-Disposition":"attachment; filename*=UTF-8''"+quote(filename,safe="")})
            return JSONResponse(await run_in_threadpool(core.dispatch,name,d,scope,session))
        except Exception as exc:
            return JSONResponse({"error":readable(exc)},400)
        finally:
            if bound:
                project_spaces.end_request(core,bound)
    async def safe_response(r):
        response=await respond(r)
        local_media=(r.method=="GET" and r.url.path=="/" and response.status_code==200
                     and response.headers.get("X-Relay-Mode") in ("offline","online"))
        response.headers.update({"Cache-Control":"no-store","X-Content-Type-Options":"nosniff","X-Frame-Options":"DENY",
              "Content-Security-Policy":"default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'",
              "Referrer-Policy":"no-referrer","Permissions-Policy":"camera=(), microphone=(), geolocation=()"})
        paired_mic=False
        if not core.offline and r.method=="GET" and r.url.path=="/" and response.status_code==200:
            try:
                paired_mic=secure_scope(r).startswith("https://")
            except ValueError:
                pass
        if local_media or paired_mic:
            response.headers["Content-Security-Policy"]+="; media-src blob:"
            response.headers["Permissions-Policy"]="camera=(), microphone=(self), geolocation=()"
        return response
    return Starlette(routes=[Route("/api/mcp",safe_response,methods=["GET","POST","DELETE"]),
                             Route("/{path:path}",safe_response,methods=["GET","POST"])])

def startup_home(arguments):
    if not arguments:
        return Path(os.environ.get("LOCALAPPDATA",str(Path.home()/".local"/"share")))/"RelayPC"
    root=Path(os.environ.get("LOCALAPPDATA",""))
    if arguments!=["--live-preview"] or not root.is_absolute():
        sys.exit("Use the standard Relay launcher or Start Live Preview.cmd on Windows.")
    return root/"RelayDevelopment"/"LivePreview"/"RelayPC"


def restart_process():
    argv = [sys.executable, *sys.orig_argv[1:]]
    env = dict(os.environ, RELAY_BROWSER_RESTART="1")
    if os.name == "nt":
        subprocess.Popen(argv, env=env, creationflags=subprocess.CREATE_NEW_CONSOLE)
    else:
        os.execve(sys.executable, argv, env)


def listen_for_relay(restarting):
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        if os.name == "nt":
            srv.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        else:
            srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        deadline = time.monotonic() + (15 if restarting else 0)
        while True:
            try:
                srv.bind(("127.0.0.1", PORT))
                break
            except OSError:
                if time.monotonic() >= deadline:
                    raise
                time.sleep(0.25)
        srv.listen(64)
        return srv
    except BaseException:
        srv.close()
        raise


def serve():
    home=startup_home(sys.argv[1:])
    previous_restart=os.environ.pop("RELAY_BROWSER_RESTART","")=="1"
    try:
        srv=listen_for_relay(previous_restart)
    except OSError:
        if sys.argv[1:]==["--live-preview"]:
            sys.exit("Port 8765 is busy. Stop the running copy before starting the preview.")
        sys.exit("Port 8765 is busy. If Relay is already running, open "+LOCAL+" in your browser.")
    core=Relay(home)
    import model_choices
    model_choices.load_primary(core)
    if not core.offline:
        model_choices.apply_hardware(core)
    core.studio.manage_ora = not core.offline
    core.studio.ora_cold_route = core.studio.manage_ora
    if not core.offline and not sys.argv[1:] and os.name=="nt" and (ROOT/".git").exists():
        try:
            from source_improvements import Controller
            core.improvements=Controller(core,ROOT,lambda:setattr(server,"should_exit",True))
            core.update_probe=os.environ.pop("RELAY_UPDATE_PROBE","")
        except Exception:
            print("Improve Relay is unavailable. Check Git and the source installation.")
    core.start()
    print("\n    RELAY    |    Local assistant\n\nOpen "+LOCAL+
          "\nFor the PC unlock code, open Show connection code from the Relay tray icon.\n"
          "Keep this window open. Ctrl+C stops Relay.\nLocal files: "+str(core.desk.files)+"\n")
    if not previous_restart and not core.offline and not os.getenv("RELAY_NO_BROWSER"):
        threading.Timer(1,lambda:webbrowser.open(LOCAL+"/")).start()
    restarting=False

    async def request_restart():
        nonlocal restarting
        restarting=True
        server.should_exit=True

    tray_worker=None

    def change_from_tray(restart):
        nonlocal restarting
        result=system_restart(core,False,request_restart)
        if result.status_code!=202:
            return "Relay has active work. Finish it before closing or restarting."
        restarting=restart
        server.should_exit=True
        return ""

    try:
        server=uvicorn.Server(uvicorn.Config(make_app(core,request_restart),host="127.0.0.1",port=PORT,workers=1,
             http="h11",ws="none",proxy_headers=False,access_log=False,log_level="warning",
             server_header=False,limit_concurrency=35,timeout_keep_alive=6,timeout_graceful_shutdown=10))
        no_tray = os.getenv("RELAY_NO_TRAY") == "1"
        if os.name == "nt" and not (no_tray and os.getenv("RELAY_NO_BROWSER")):
            from noca_win.tray import Drafts, start as start_tray

            tray_mode = "window" if no_tray else "connection" if core.offline or sys.argv[1:] else "full"
            if tray_mode == "full":
                core.tray_drafts = Drafts()
            tray_worker = start_tray(LOCAL, core.tray_drafts, core.stopping, change_from_tray,
                                     core.desk.tray_hotkey(), lambda: core.pin, mode=tray_mode)
        server.run(sockets=[srv])
    finally:
        backup = restarting and not (core.improvements and core.improvements.handoff) and core.recovery.due()
        try:
            core.close(worker_timeout=10 if restarting else 1)
            if tray_worker:
                tray_worker.join(2)
        finally:
            srv.close()
    if core.improvements and core.improvements.handoff and not core.thread.is_alive():
        from source_update import supervise
        supervise(*core.improvements.handoff)
    elif restarting:
        if backup and not any(t and t.is_alive() for t in (core.thread,core.reflex_thread,core.print_watch_thread)):
            core.recovery.finish_safely()
        restart_process()


if __name__=="__main__":
    serve()
