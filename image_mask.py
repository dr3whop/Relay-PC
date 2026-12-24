"""Fill one rectangle on a verified local render. No prompt or model request.

All coordinates are source pixels. A repeated request is bound to the same
destination. Recheck may finish recording a published copy, never create one.
"""
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import re
import tempfile

from PIL import Image, ImageChops

import comfy_jobs
import comfy_receipts
import crop_sources
from desk import SIZES, check, safe_name
import operations
import project_spaces
import projects
from vision_images import _DECODE, validate_image
import workspace_files as files


_REQUEST = "Choose a saved PNG render and a rectangle inside the image."
_SOURCE = "The original render is unavailable or changed. Check the image and its receipt."
_OUTPUT = "The masked copy is missing or changed. Relay will not replace it."
_FORMAT = "Choose a single upright, 8-bit RGB or RGBA PNG up to 2,048 pixels per side."
_STOP = "Masking stopped. Recheck the copy before saving again."
_HASH = re.compile("[0-9a-f]{64}")
_ID = re.compile("[0-9a-f]{24}")
_COLOR = re.compile("#[0-9a-fA-F]{6}")


def migrate(db):
    db.execute("""CREATE TABLE IF NOT EXISTS image_masks (
        output TEXT PRIMARY KEY COLLATE NOCASE, job_id TEXT NOT NULL REFERENCES comfy_jobs(job_id) ON DELETE CASCADE,
        actor TEXT NOT NULL, source TEXT NOT NULL, source_sha256 TEXT NOT NULL,
        source_binding TEXT NOT NULL, rect TEXT NOT NULL, color TEXT NOT NULL,
        changed INTEGER NOT NULL, output_sha256 TEXT NOT NULL, file_id TEXT NOT NULL,
        stage TEXT, output_id TEXT, output_revision INTEGER,
        state TEXT NOT NULL CHECK(state IN ('publishing','saved')))""")
    db.execute("CREATE INDEX IF NOT EXISTS masks_by_job ON image_masks(job_id,actor)")


def _json(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


def _artifact(core, name):
    return core.one("SELECT id,revision,project,name,sha256 FROM artifacts WHERE normalized=?", name.casefold())


def _read(path, file_id, digest, failure):
    try:
        check(operations._file_id(path) == file_id, failure)
        raw = files._read(path, SIZES, full=True)[0]
        check(operations._file_id(path) == file_id and sha256(raw).hexdigest() == digest, failure)
        return raw
    except (OSError, ValueError):
        raise ValueError(failure) from None


def _source(core, folder, jid, actor):
    job = core.job(jid)
    comfy_jobs._authorize(core, job, actor)
    receipt = comfy_jobs._receipt(core, jid)
    name = job["output"]
    check(job["state"] == "done" and receipt and isinstance(name, str) and name.endswith(".png")
          and receipt["actor"] == actor and receipt["project"] == projects.OWNER
          and receipt["state"] == "saved" and receipt["output"] == name
          and comfy_receipts._identifier(receipt["prompt_id"])
          and _HASH.fullmatch(receipt["workflow_version"] or "")
          and _HASH.fullmatch(receipt["output_sha256"] or ""), _SOURCE)
    comfy_jobs._verify_name(job, receipt)
    seed = receipt["seed"]
    if receipt["workflow"] == "auto-image" or job["option"] == "auto-image":
        # _automatic binds the generated SaveImage graph itself, not a workflow file.
        check(job["mode"] == "comfy" and job["option"] == receipt["workflow"] == "auto-image"
              and receipt["output_node"] == "90" and receipt["plan_hash"] == receipt["workflow_version"]
              and seed is not None, _SOURCE)
    else:
        safe_name(receipt["workflow"], {".json"})
    check(seed is None or (re.fullmatch(r"0|[1-9][0-9]{0,19}", seed) and int(seed) < 2**64), _SOURCE)
    artifact = _artifact(core, name)
    check(artifact and artifact["name"] == name and artifact["project"] == projects.OWNER
          and artifact["sha256"] == receipt["output_sha256"], _SOURCE)
    raw = _read(folder/name, receipt["file_id"], artifact["sha256"], _SOURCE)
    info = dict(id=jid, source=name, sourceSha256=artifact["sha256"], workflow=receipt["workflow"],
                workflowVersion=receipt["workflow_version"], promptId=receipt["prompt_id"], seed=seed)
    binding = _json(dict(info, artifact=artifact["id"], revision=artifact["revision"],
                         file=receipt["file_id"], node=receipt["output_node"], plan=receipt["plan_hash"]))
    return raw, info, binding


def _inspect(raw):
    check(isinstance(raw, bytes) and 33 <= len(raw) <= SIZES and raw[:8] == b"\x89PNG\r\n\x1a\n"
          and raw[8:16] == b"\0\0\0\rIHDR" and raw[24] == 8 and raw[25] in (2, 6), _FORMAT)
    w, h = int.from_bytes(raw[16:20]), int.from_bytes(raw[20:24])
    check(1 <= w <= 2048 and 1 <= h <= 2048 and w*h > 1, _FORMAT)
    validate_image(raw, ".png")
    with _DECODE, Image.open(BytesIO(raw), formats=("PNG",)) as im:
        im.load()
        check(im.size == (w, h) and im.mode in ("RGB", "RGBA") and im.n_frames == 1
              and not im.is_animated and "transparency" not in im.info and im.getexif().get(274, 1) == 1,
              _FORMAT)
    return w, h


def _box(rect):
    return rect["x"], rect["y"], rect["x"] + rect["width"], rect["y"] + rect["height"]


def _fill(mode, color):
    return tuple(bytes.fromhex(color[1:])) + ((255,) if mode == "RGBA" else ())


def _render(raw, rect, color):
    with _DECODE, Image.open(BytesIO(raw), formats=("PNG",)) as original, \
            Image.new("L", original.size, 0) as mask, Image.new(original.mode, original.size) as copy:
        mask.paste(255, _box(rect))
        copy.paste(original)
        copy.paste(_fill(copy.mode, color), (0, 0, *copy.size), mask)
        with BytesIO() as output:
            copy.save(output, "PNG")
            check(output.tell() <= SIZES, "The new PNG would exceed the 8 MB file limit.")
            return output.getvalue()


def _verify(raw, output, rect, color):
    """Independent pixel check, including RGB changes under transparent alpha."""
    check(_inspect(output) == (rect["sourceWidth"], rect["sourceHeight"]), _OUTPUT)
    with _DECODE, Image.open(BytesIO(raw), formats=("PNG",)) as before, \
            Image.open(BytesIO(output), formats=("PNG",)) as after:
        after.load()
        check(after.size == before.size and after.mode == before.mode and not after.info, _OUTPUT)
        box = _box(rect)
        with after.crop(box) as inside:
            check(inside.getextrema() == tuple((c, c) for c in _fill(after.mode, color)), _OUTPUT)
        with ImageChops.difference(before, after) as diff:
            bounds = diff.getbbox(alpha_only=False)
            check(bounds, "This region already has the selected color. No copy was saved.")
            check(all(a <= b for a, b in zip(box[:2], bounds[:2]))
                  and all(a <= b for a, b in zip(bounds[2:], box[2:])), _OUTPUT)
            # A pixel counts once even if several of its channels changed.
            with diff.crop(box) as patch:
                peak = patch.getchannel(0)
                for i in range(1, len(patch.getbands())):
                    peak = ImageChops.lighter(peak, patch.getchannel(i))
                return patch.width * patch.height - peak.histogram()[0]


def _name(info, rect, color):
    key = sha256(_json(["solid-v1", info["sourceSha256"], rect, color]).encode()).hexdigest()[:24]
    return f"Relay-mask-{info['id']}-{key}.png"


def _lookup(core, jid, name):
    return core.one("SELECT * FROM image_masks WHERE job_id=? AND output=?", jid, name)


def _publish(core, folder, op, gate, *, resume):
    dest = folder/op["output"]
    if op["state"] == "publishing" and not dest.exists():
        check(resume and isinstance(op["stage"], str)
              and re.fullmatch(r"\.relay-mask-[a-z0-9_]+\.tmp", op["stage"]),
              "Publication was interrupted. Retry Save with the same selection and color.")
        temp = folder/op["stage"]
        _read(temp, op["file_id"], op["output_sha256"], _OUTPUT)
        files._require_absent(dest)
        check(not _artifact(core, op["output"]), _OUTPUT)
        gate()
        operations._publish(temp, dest)
    output = _read(dest, op["file_id"], op["output_sha256"], _OUTPUT)
    artifact = _artifact(core, op["output"])
    if op["state"] == "saved":
        check(artifact == dict(name=op["output"], project=projects.OWNER, id=op["output_id"],
                               revision=op["output_revision"], sha256=op["output_sha256"]), _OUTPUT)
    else:
        check(not artifact, _OUTPUT)
    return output


def _stage(core, folder, info, binding, actor, rect, color, png, changed, gate):
    name = _name(info, rect, color)
    files._require_absent(folder/name)
    check(not _artifact(core, name), _OUTPUT)
    check(sum(f["size"] for f in core.desk.listing()) + len(png) <= 512 * 1024**2,
          "Make room in Relay Files before saving this image.")
    stream = tempfile.NamedTemporaryFile(dir=folder, prefix=".relay-mask-", suffix=".tmp", delete=False)
    temp = Path(stream.name)
    claimed = False
    identity = operations._file_id(temp)
    try:
        with stream:
            files._write(stream, png)
        digest = sha256(png).hexdigest()
        _read(temp, identity, digest, _OUTPUT)
        gate()
        core.sql("""INSERT INTO image_masks
                    (output,job_id,actor,source,source_sha256,source_binding,rect,color,changed,
                     output_sha256,file_id,stage,state)
                    VALUES(?,?,?,?,?,?,?,?,?,?,?,?,'publishing')""",
                 name, info["id"], actor, info["source"], info["sourceSha256"], binding,
                 _json(rect), color, changed, digest, identity, temp.name)
        claimed = True
    finally:
        if not claimed and temp.exists() and operations._file_id(temp) == identity:
            temp.unlink(missing_ok=True)


@files._errors
def dispatch(core, session, project, version, data, *, cancelled=None):
    """Original active desktop session, regular Personal profile, exact saved receipt."""
    check(type(data) is dict and isinstance(data.get("id"), str) and _ID.fullmatch(data["id"]), _REQUEST)
    action, jid = data.get("op"), data["id"]
    check((action == "source" and data.keys() == {"op", "id"}) or
          (action == "save" and data.keys() == {"op", "id", "sourceSha256", "rect", "color"}) or
          (action == "recheck" and data.keys() == {"op", "id", "name"}), _REQUEST)

    def authorize():
        check(project == projects.OWNER, "Use Personal on your PC.")
        project_spaces.require_current(core, session, project, version)
        check(not core.stopping.is_set() and not (cancelled and cancelled()), _STOP)

    with core.lock, files._folder(core.desk.files) as folder:
        authorize()
        actor = session["id"]
        raw, info, binding = _source(core, folder, jid, actor)
    w, h = _inspect(raw)
    info.update(sourceWidth=w, sourceHeight=h)

    def gate():
        authorize()
        check(_source(core, folder, jid, actor)[2] == binding, _SOURCE)

    with core.lock, files._folder(core.desk.files) as folder:
        gate()
        if action == "source":
            edits = core.many("""SELECT output AS name,state,color,rect FROM image_masks
                                 WHERE job_id=? AND actor=? ORDER BY rowid DESC LIMIT 20""", jid, actor)
            return dict(info, edits=[dict(row, rect=json.loads(row["rect"])) for row in edits])
        if action == "save":
            check(data["sourceSha256"] == info["sourceSha256"], _SOURCE)
            check(isinstance(data["color"], str) and _COLOR.fullmatch(data["color"]), _REQUEST)
            color, rect = data["color"].lower(), crop_sources._selection(data["rect"])
            check((rect["sourceWidth"], rect["sourceHeight"]) == (w, h), _SOURCE)
            name = _name(info, rect, color)
        else:
            name = data["name"]
            check(isinstance(name, str) and re.fullmatch(r"Relay-mask-"+jid+r"-[a-f0-9]{24}\.png", name), _REQUEST)
        op = _lookup(core, jid, name)
        if action == "recheck":
            check(op and op["actor"] == actor, _OUTPUT)
            rect, color = crop_sources._selection(json.loads(op["rect"])), op["color"]
            check(_COLOR.fullmatch(color) and _name(info, rect, color) == name, _OUTPUT)

    if not op:
        png = _render(raw, rect, color)
        count = _verify(raw, png, rect, color)
    with core.lock, files._folder(core.desk.files) as folder:
        gate()
        existing = _lookup(core, jid, name)
        if not existing:
            check(not op and action == "save", _OUTPUT)
            _stage(core, folder, info, binding, actor, rect, color, png, count, gate)
            existing = _lookup(core, jid, name)
        check(existing["actor"] == actor and existing["output"] == name
              and existing["source"] == info["source"] and existing["source_sha256"] == info["sourceSha256"]
              and existing["source_binding"] == binding and existing["color"] == color
              and existing["rect"] == _json(rect), _SOURCE)
        output = _publish(core, folder, existing, gate, resume=action == "save")
    count = _verify(raw, output, rect, color)
    check(count == existing["changed"], _OUTPUT)
    with core.lock, files._folder(core.desk.files) as folder:
        gate()
        op = _lookup(core, jid, name)
        check(op and op["file_id"] == existing["file_id"] and op["source_binding"] == binding
              and op["output_sha256"] == existing["output_sha256"]
              and _publish(core, folder, op, gate, resume=False) == output, _OUTPUT)
        if op["state"] == "publishing":
            with core.db:
                core.sql("BEGIN IMMEDIATE")
                core.register_artifact(name, projects.OWNER, op["output_sha256"])
                artifact = _artifact(core, name)
                claim = core.sql("""UPDATE image_masks SET state='saved',stage=NULL,output_id=?,output_revision=?
                                    WHERE output=? AND state='publishing'""",
                                 artifact["id"], artifact["revision"], name)
                check(claim.rowcount == 1, _OUTPUT)
    return dict(info, name=name, sha256=op["output_sha256"], verified=True, rect=rect,
                color=color, changedPixels=count, state="saved")
