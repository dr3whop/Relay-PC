"""One owner approval, at most one POST, one verified ComfyUI image or video.

start() consumes an approved review. The normal worker calls execute() instead
of generating a fresh prompt. An explicit recheck() can only revisit a known
ID or reconcile an interrupted file publication. No restart submits again.
"""
from contextlib import ExitStack
from hashlib import sha256
from http.client import HTTPConnection, HTTPException
import json
import os
from pathlib import Path
import re
import sqlite3
import tempfile
import time

import comfy_assets
import comfy_receipts as receipts
import comfy_runtime
from desk import SIZES, check, safe_name
import operations
from output_names import available_name, descriptive_name, matches_name
import projects
from vision_images import IMAGE_TYPES, validate_image
import workspace_files as files


_OWNER = "Use the original signed-in PC session for this render."
_OFFLINE = "ComfyUI is unavailable in offline mode."
_UNKNOWN = "Submission could not be confirmed. Check the ComfyUI queue before requesting another render."
_CHANGED = "The approved workflow changed. Prepare a new request."
_OUTPUT_CHANGED = "The reserved image is missing or changed. Check Relay Files. Relay will not replace it."
_LABEL_NODES = frozenset(("EmptyImage", "SolidMask", "ImageCompositeMasked", "TextOverlay"))
_LABEL_ERROR = "Choose a label workflow with one text overlay, local image inputs and a single saved image."
_LOCAL_NODES = frozenset((
    "CheckpointLoaderSimple", "CLIPTextEncode", "EmptyLatentImage", "KSampler", "KSamplerAdvanced",
    "VAEDecode", "SaveImage", "PreviewImage", "VAELoader", "LoraLoader",
)) | _LABEL_NODES


def migrate(db):
    db.execute("""CREATE TABLE IF NOT EXISTS comfy_jobs (
        job_id TEXT PRIMARY KEY REFERENCES jobs(id) ON DELETE CASCADE,
        actor TEXT NOT NULL, project TEXT NOT NULL, port INTEGER NOT NULL,
        workflow TEXT NOT NULL, workflow_version TEXT NOT NULL, plan_hash TEXT NOT NULL,
        output_node TEXT NOT NULL, prompt_id TEXT, seed TEXT,
        output TEXT UNIQUE COLLATE NOCASE, output_sha256 TEXT, file_id TEXT,
        state TEXT NOT NULL CHECK (state IN ('approved','submitting','pending','unresolved',
                                            'failed','cancelled','publishing','saved')),
        UNIQUE(port,prompt_id))""")


def _receipt(core, jid):
    return core.one("SELECT * FROM comfy_jobs WHERE job_id=?", jid)


def has_receipt(core, jid):
    return bool(_receipt(core, jid))


def _recoverable(op):
    return bool(op.get("prompt_id") and op["state"] in ("pending", "unresolved", "publishing", "saved"))


def info(core, jid):
    """Only for an already authorized job. Do not include actor, port or prompt text."""
    with core.lock:
        op = _receipt(core, jid)
        if not op:
            return None
        state = op["state"]
        stopped = core.one("SELECT state FROM jobs WHERE id=?", jid)["state"] in ("cancelled", "failed")
        if stopped and state == "submitting":
            state = "unresolved"
        return dict(state=state, promptId=op["prompt_id"], workflow=op["workflow"],
                    workflowVersion=op["workflow_version"], seed=op["seed"],
                    output=op["output"] if state == "saved" else None,
                    canRecheck=stopped and _recoverable(op))


def paired_image(job):
    """Only the server's paired still-image route can grant this worker access."""
    return (job["origin"] == "paired" and job["mode"] == "comfy" and job["option"] == "auto-image"
            and not job["files"] and job["context"].get("pairedImage") is True
            and job["project"] == projects.workspace(False, {"id": job["actor"]}))


def _authorized_actor(core, job, actor):
    from access import active_paired_session

    if not isinstance(actor, str) or job["actor"] != actor:
        return False
    studio = job["context"].get("creativeRender")
    paired_studio = (isinstance(studio,dict) and job["origin"]=="paired" and job["mode"]=="comfy"
                     and job["option"] in ("auto-image","auto-video","auto-animate")
                     and job["project"]==projects.workspace(False,{"id":actor}))
    if paired_image(job) or paired_studio:
        return active_paired_session(core, actor)
    return (job["project"] == projects.OWNER and job["origin"] == "desktop"
            and job["mode"] in ("comfy", "agent") and core.desktop_session(actor))


def _authorize(core, job, actor):
    check(not core.offline and not core.desk.offline and os.getenv("RELAY_OFFLINE") != "1"
          and not job["context"].get("offline"), _OFFLINE)
    check(_authorized_actor(core, job, actor), _OWNER)
    check(re.fullmatch("[a-f0-9]{24}", job["id"]), "Invalid render ID.")


def _label_card(graph, prompt_node, output_node, text):
    """Trace the entire label graph from SaveImage, rejecting paths, cycles and unused nodes."""
    sizes = {}
    visiting = set()

    def source(link, mask=False):
        check(type(link) is list and len(link) == 2 and receipts._identifier(link[0])
              and type(link[1]) is int and link[1] == 0, _LABEL_ERROR)
        key = link[0]
        check(key in graph and key not in visiting, _LABEL_ERROR)
        kind, values = graph[key]["class_type"], graph[key]["inputs"]
        check(kind in _LABEL_NODES and (kind == "SolidMask") == mask, _LABEL_ERROR)
        if key in sizes:
            return sizes[key]
        visiting.add(key)
        if kind == "EmptyImage":
            check(set(values) == {"width", "height", "batch_size", "color"} and
                  type(values["color"]) is int and 0 <= values["color"] <= 0xFFFFFF, _LABEL_ERROR)
            size = values["width"], values["height"]
        elif kind == "SolidMask":
            check(set(values) == {"width", "height", "value"} and type(values["value"]) in (int, float)
                  and 0 <= values["value"] <= 1, _LABEL_ERROR)
            size = values["width"], values["height"]
        elif kind == "ImageCompositeMasked":
            check(set(values) == {"destination", "source", "mask", "x", "y", "resize_source"}
                  and type(values["resize_source"]) is bool, _LABEL_ERROR)
            size = source(values["destination"])
            stripe = source(values["source"])
            check(source(values["mask"], mask=True) == stripe, _LABEL_ERROR)
            area = size if values["resize_source"] else stripe
            for offset, length, limit in zip((values["x"], values["y"]), area, size):
                check(type(offset) is int and 0 <= offset <= limit - length, _LABEL_ERROR)
        else:
            check(key == prompt_node and set(values) == {
                "images", "text", "font_size", "color", "position", "align", "outline"
            } and values["text"] == text and type(values["font_size"]) in (int, float)
                  and 0.5 <= values["font_size"] <= 50 and type(values["outline"]) is bool
                  and type(values["color"]) is str and re.fullmatch("#[0-9a-fA-F]{6}", values["color"])
                  and values["position"] in ("top", "bottom") and values["align"] in ("left", "center", "right"),
                  _LABEL_ERROR)
            size = source(values["images"])
        visiting.remove(key)
        sizes[key] = size
        return size

    save = graph[output_node]["inputs"]
    check(set(save) == {"images", "filename_prefix"} and graph[prompt_node]["class_type"] == "TextOverlay",
          _LABEL_ERROR)
    source(save["images"])
    check(prompt_node in sizes and len(sizes) + 1 == len(graph), _LABEL_ERROR)


def _workflow(core, job):
    plan = job["plan"]
    check(type(plan) is dict and set(plan) == {"kind", "name", "content", "node", "version"}
          and plan["kind"] == "comfy" and type(plan["content"]) is str
          and 0 < len(plan["content"].strip()) <= 8000
          and (job["mode"] != "comfy" or plan["name"] == job["option"]), _CHANGED)
    safe_name(plan["name"], {".json"})
    graph, version, node = core.desk.flow_data(plan["name"], plan["content"])
    check(plan["version"] == version and plan["node"] == node, _CHANGED)
    outputs = []
    for key, item in graph.items():
        kind, inputs = item["class_type"], item["inputs"]
        check(type(kind) is str and kind in _LOCAL_NODES, "Choose a supported local text-to-image workflow.")
        if kind == "SaveImage":
            outputs.append(key)
            prefix = inputs.get("filename_prefix", "ComfyUI")
            check(type(prefix) is str and re.fullmatch(r"[A-Za-z0-9_-][A-Za-z0-9 _-]{0,63}", prefix),
                  "Use a plain filename prefix in SaveImage.")
        if kind in ("EmptyLatentImage", "EmptyImage", "SolidMask"):
            check(all(type(inputs.get(k)) is int and 1 <= inputs[k] <= 2048 for k in ("width", "height")),
                  "Use whole image and mask dimensions between 1 and 2,048 pixels.")
        if kind in ("EmptyLatentImage", "EmptyImage"):
            check(type(inputs.get("batch_size")) is int and inputs["batch_size"] == 1,
                  "Choose a workflow that generates one image.")
    check(len(outputs) == 1 and receipts._identifier(outputs[0]), "Choose a single SaveImage output.")
    if any(item["class_type"] in _LABEL_NODES for item in graph.values()):
        _label_card(graph, node, outputs[0], plan["content"])
    binding = sha256(json.dumps(plan, sort_keys=True).encode()).hexdigest()
    return graph, binding, outputs[0]


def _queue(core, job):
    core.update(job["id"], state="queued", due=time.time(), error="")
    return {"id": job["id"], "topic": job["topic"]}


def start(core, jid, actor):
    """Call only from the explicit PC approval branch while still in review."""
    with core.lock, core.db:
        core.sql("BEGIN IMMEDIATE")
        job = core.job(jid)
        _authorize(core, job, actor)
        check(job["state"] == "review" and not has_receipt(core, jid), "This review is no longer pending.")
        _, binding, output_node = _workflow(core, job)
        port = comfy_runtime.external_port()
        core.sql("""INSERT INTO comfy_jobs
            (job_id,actor,project,port,workflow,workflow_version,plan_hash,output_node,state)
            VALUES(?,?,?,?,?,?,?,?,'approved')""", jid, actor, job["project"], port,
                 job["plan"]["name"], job["plan"]["version"], binding, output_node)
        result = _queue(core, job)
    core.wake.set()
    return result


def recheck(core, jid, actor):
    """Explicit recovery only. There is no transition back to approved."""
    with core.lock, core.db:
        core.sql("BEGIN IMMEDIATE")
        job, op = core.job(jid), _receipt(core, jid)
        _authorize(core, job, actor)
        check(op and op["actor"] == actor and op["project"] == job["project"], _OWNER)
        check(job["state"] in ("failed", "cancelled") and core.running != jid,
              "Wait for the current check to finish.")
        check(_recoverable(op), "No confirmed render can be checked. Inspect the ComfyUI queue first.")
        check(not core.one("""SELECT 1 FROM jobs WHERE topic=? AND state IN ('queued','running','review','applying')""",
                           job["topic"]), "Finish the current task before checking this render.")
        result = _queue(core, job)
    core.wake.set()
    return result


def _post(port, body):
    """No redirects, alternate hosts, retries or global queue interrupts."""
    conn = HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        conn.request("POST", "/prompt", body, {"Content-Type": "application/json"})
        with conn.getresponse() as response:
            return receipts.acknowledge(response.status, response.read(150001))
    except (HTTPException, OSError):
        return receipts.Receipt("unresolved", None, _UNKNOWN)
    finally:
        conn.close()


def _claim(core, job, op, guard):
    graph, binding, node = _workflow(core, job)
    check(binding == op["plan_hash"] and node == op["output_node"]
          and op["workflow"] == job["plan"]["name"] and op["workflow_version"] == job["plan"]["version"],
          _CHANGED)
    body = json.dumps({"prompt": graph}, allow_nan=False).encode()
    check(len(body) <= SIZES, "Use a smaller local workflow.")
    # Commit the irreversible boundary before any network I/O. An interrupted
    # process on either side of POST must leave a non-repeatable submission.
    with core.db:
        core.sql("BEGIN IMMEDIATE")
        guard()
        claim = core.sql("""UPDATE comfy_jobs SET state='submitting'
                            WHERE job_id=? AND state='approved' AND prompt_id IS NULL""", job["id"])
        check(claim.rowcount == 1, _UNKNOWN)
        core.update(job["id"], plan=None)
    return body


def _ack(core, jid, result):
    # Even if the owner pressed Stop during POST, preserve the confirmed ID.
    with core.lock:
        try:
            changed = core.sql("""UPDATE comfy_jobs SET prompt_id=?,state=?
                                  WHERE job_id=? AND state='submitting' AND prompt_id IS NULL""",
                               result.prompt_id, result.state, jid)
        except sqlite3.IntegrityError as exc:
            # A local service returning the same ID for another job is ambiguous.
            core.sql("UPDATE comfy_jobs SET state='unresolved' WHERE job_id=? AND state='submitting'", jid)
            raise ValueError(_UNKNOWN) from exc
        # Stop can win during the POST. Wake thread polling after a late acknowledgment.
        core.update(jid)
        check(changed.rowcount == 1 and result.state == "pending", result.message)
        return _receipt(core, jid)


def _image_name(job, ext):
    # Only use the owner's request, never the generated workflow text or server filename.
    return descriptive_name(job["prompt"], ext, "Illustration")


def _verify_name(job, op):
    """Accept the exact legacy ID or the numbered subject of this particular image job."""
    check(job["id"] == op["job_id"], _OUTPUT_CHANGED)
    video = op["workflow"] in ("auto-video", "auto-animate")
    name = safe_name(op["output"], {".mp4"} if video else IMAGE_TYPES)
    ext = Path(name).suffix.lower()
    if name != f"Relay-render-{job['id']}{ext}":
        check(not video, _OUTPUT_CHANGED)
        check(matches_name(_image_name(job, ext), name), _OUTPUT_CHANGED)
    return name


def _fps(job):
    return 24 if job["context"].get("creativeRender",{}).get("preset")=="ltx-photo" else 16


def _record(core, folder, op, seconds):
    """Reopen the exact published file, including after interruption. Never recreate it."""
    video = op["workflow"] in ("auto-video","auto-animate")
    name = _verify_name(core.job(op["job_id"]), op)
    ext = Path(name).suffix.lower()
    path = folder / name
    check(path.exists() and operations._file_id(path) == op["file_id"], _OUTPUT_CHANGED)
    data = files._read(path, SIZES, full=True)[0]
    check(sha256(data).hexdigest() == op["output_sha256"], _OUTPUT_CHANGED)
    if video:
        receipts.validate_video(data,seconds=seconds,**({"fps":24} if _fps(core.job(op["job_id"]))==24 else {}))
    else:
        validate_image(data, ext)
    if op["state"] == "publishing":
        with core.db:
            core.sql("BEGIN IMMEDIATE")
            check(not core.one("SELECT 1 FROM artifacts WHERE normalized=?", name.casefold()), _OUTPUT_CHANGED)
            core.register_artifact(name, op["project"], op["output_sha256"])
            core.update(op["job_id"], output=name)
            core.sql("UPDATE comfy_jobs SET state='saved' WHERE job_id=? AND state='publishing'", op["job_id"])
    check(core.one("SELECT 1 FROM artifacts WHERE name=? AND project=? AND sha256=?",
                   name, op["project"], op["output_sha256"]), _OUTPUT_CHANGED)
    return name


def _publish(core, folder, op, image, guard, seconds):
    check(image and image.node_id == op["output_node"] and isinstance(image.raw, bytes)
          and 0 < len(image.raw) <= SIZES and image.sha256 == sha256(image.raw).hexdigest()
          and (image.seed is None or type(image.seed) is int and 0 <= image.seed < 2**64),
          "The returned image does not match the approved render.")
    video = op["workflow"] in ("auto-video","auto-animate")
    ext = Path(safe_name(image.name, {".mp4"} if video else IMAGE_TYPES)).suffix.lower()
    if video:
        receipts.validate_video(image.raw,seconds=seconds,**({"fps":24} if _fps(core.job(op["job_id"]))==24 else {}))
    else:
        validate_image(image.raw, ext)
    jid = op["job_id"]
    if core.job(jid)["context"].get("creativeRender"):
        check(image.seed is not None and str(image.seed)==op["seed"] and image.graph_hash==op["plan_hash"],
              "ComfyUI returned a different graph or seed for the reviewed Studio draft.")
    with ExitStack() as cleanup:
        with core.lock:
            guard()
            if video:
                comfy_assets.check_media_disk_space(directory=folder)
                scratch = cleanup.enter_context(comfy_assets.media_temp_directory(directory=folder))
                temp = scratch / "video.tmp"
                stream = temp.open("xb")
            else:
                stream = tempfile.NamedTemporaryFile(dir=folder, prefix=".relay-", suffix=".tmp", delete=False)
                temp = Path(stream.name)
                cleanup.callback(temp.unlink, missing_ok=True)
        with stream:
            files._write(stream, image.raw)
        with core.lock:
            guard()
            check(files._read(temp, SIZES, full=True)[0] == image.raw, "The staged image changed.")
            check(sum(item["size"] for item in core.desk.listing()) + len(image.raw) <= 512 * 1024 * 1024,
                  "Make room in Relay Files before importing this image.")
            name = f"Relay-render-{jid}{ext}"
            if not video:
                def taken(candidate):
                    return (os.path.lexists(folder / candidate)
                            or core.one("SELECT 1 FROM artifacts WHERE normalized=?", candidate.casefold())
                            or core.one("SELECT 1 FROM comfy_jobs WHERE output=?", candidate))
                name = available_name(_image_name(core.job(jid), ext), taken)
            dest = folder / name
            files._require_absent(dest)
            check(not core.one("SELECT 1 FROM artifacts WHERE normalized=?", name.casefold()), _OUTPUT_CHANGED)
            guard()
            claim = core.sql("""UPDATE comfy_jobs SET state='publishing',output=?,output_sha256=?,file_id=?,seed=?
                WHERE job_id=? AND state IN ('pending','unresolved') AND prompt_id=?""",
                name, image.sha256, operations._file_id(temp), str(image.seed) if image.seed is not None else op.get("seed"),
                jid, op["prompt_id"])
            check(claim.rowcount == 1, "Another worker already claimed this image.")
            operations._publish(temp, dest)
            return _record(core, folder, _receipt(core, jid), seconds)


def _automatic(core,job,guard,stage,stopped):
    """Commit the one-attempt boundary before posting the internally built graph."""
    _authorize(core,job,job["actor"])
    video = job["option"] != "auto-image"
    if video:
        guard()
        comfy_assets.cleanup_stale_media_temp(directory=core.desk.files)
        comfy_assets.check_media_disk_space(directory=core.desk.files)
        runtime = comfy_runtime.home() / "ComfyRuntime"
        comfy_assets.check_media_disk_space(directory=runtime)
    graph,seed = comfy_runtime.prepare(core,job,guard,stage,stopped)
    if video:
        comfy_assets.check_media_disk_space(directory=runtime)
    body = json.dumps({"prompt":graph},allow_nan=False).encode()
    binding = sha256(body).hexdigest()
    check(len(body)<=SIZES and graph["90"]["class_type"]==(
        "SaveImage" if job["option"]=="auto-image" else "SaveVideo"),_CHANGED)
    with core.lock,core.db:
        core.sql("BEGIN IMMEDIATE")
        guard()
        actual = core.job(job["id"])
        check(actual["option"]==job["option"] and actual["prompt"]==job["prompt"]
              and actual["files"]==job["files"]
              and all(actual["context"].get(k)==job["context"].get(k) for k in ("initialFrame","videoSeconds","creativeRender"))
              and not has_receipt(core,job["id"]),_CHANGED)
        if studio := actual["context"].get("creativeRender"):
            from creative_presets import recheck_stock_inventory
            recheck_stock_inventory(studio)
        core.sql("""INSERT INTO comfy_jobs
            (job_id,actor,project,port,workflow,workflow_version,plan_hash,output_node,seed,state)
            VALUES(?,?,?,?,?,?,?,?,?,'submitting')""",job["id"],job["actor"],job["project"],
            comfy_runtime.port(),job["option"],binding,binding,"90",str(seed))
    return body


@files._errors
def execute(core, job, cancelled, log, stage, *, timeout=120):
    """Run in the job worker outside core.lock. Return verified answer and filename."""
    _authorize(core, job, job["actor"])
    op = _receipt(core, job["id"])
    if op and op["state"] in ("publishing","saved"):
        return _execute(core,job,cancelled,log,stage,timeout=timeout)
    number = op["port"] if op else comfy_runtime.port()
    budget = 7168 if job["option"] == "auto-image" else 12288
    with comfy_runtime.media_vram(core.studio,cancelled,stage,release=lambda: comfy_runtime.release_render(number),
                                  required_mib=budget,kind="comfy"):
        return _execute(core,job,cancelled,log,stage,timeout=timeout)


def _execute(core, job, cancelled, log, stage, *, timeout):
    jid, actor = job["id"], job["actor"]

    def stopped():
        return (cancelled() or core.stopping.is_set() or core.offline or core.desk.offline
                or os.getenv("RELAY_OFFLINE") == "1" or not _authorized_actor(core, job, actor)
                or not core.one("""SELECT 1 FROM jobs WHERE id=? AND state='running' AND actor=?
                                   AND project=? AND origin=? AND mode=?
                                   AND coalesce(json_extract(context,'$.offline'),0)=0""",
                                jid, actor, job["project"], job["origin"], job["mode"]))

    def guard():
        check(not stopped(), "Relay stopped checking the render. Check ComfyUI before submitting again.")

    automatic = job["mode"]=="comfy" and job["option"] in comfy_runtime.OPTIONS
    video = automatic and job["option"]!="auto-image"
    body = None
    if automatic:
        timeout = 3600
        if not has_receipt(core,jid):
            body = _automatic(core,job,guard,stage,stopped)
    with core.lock:
        live, op = core.job(jid), _receipt(core, jid)
        _authorize(core, live, actor)
        check(op and op["actor"] == actor and op["project"] == live["project"], _OWNER)
        seconds = live["context"].get("videoSeconds") if video else None
        guard()
        if op["state"] == "approved":
            body = _claim(core, live, op, guard)
    if body is not None:
        stage("Submitting the local render" if automatic else "Submitting the approved local render")
        guard()
        op = _ack(core, jid, _post(op["port"], body))
        guard()
        log("ComfyUI accepted prompt " + op["prompt_id"])
    check(_recoverable(op), _UNKNOWN)
    if op["state"] in ("publishing", "saved"):
        stage("Checking the existing render in Relay Files")
        with files._folder(core.desk.files) as folder, core.lock:
            guard()
            name = _record(core, folder, op, seconds)
    else:
        stage("Waiting for the local ComfyUI video" if video else "Waiting for the local ComfyUI image")
        result = receipts.poll(op["prompt_id"], port=op["port"], cancelled=stopped, timeout=timeout,
                               video=video, seconds=seconds, **({"fps":24} if _fps(live)==24 else {}))
        guard()
        check(result.prompt_id == op["prompt_id"], "ComfyUI returned a different prompt ID.")
        if result.state != "verified":
            with core.lock:
                guard()
                core.sql("""UPDATE comfy_jobs SET state=? WHERE job_id=?
                            AND state IN ('pending','unresolved') AND prompt_id=?""",
                         result.state, jid, op["prompt_id"])
            raise ValueError(result.message)
        stage("Saving and verifying the video" if video else "Saving and verifying the rendered image")
        with files._folder(core.desk.files) as folder:
            name = _publish(core, folder, op, result.image, guard, seconds)
    guard()
    seed = _receipt(core, jid)["seed"]
    summary = (f"Saved {name} in Relay Files. MP4 file structure checked." if video
               else f"Saved and verified {name} in Relay Files.")
    if seconds in (5,10):
        summary += f" Duration {seconds} seconds."
    if seed is not None:
        summary += " Seed " + seed + "."
    log(summary)
    return summary, name
