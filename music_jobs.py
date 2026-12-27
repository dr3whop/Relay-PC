"""Standalone ACE Music generation for the signed-in Personal workspace."""
from hashlib import sha256
import json
import os
import re
import time

import ace_music
import comfy_assets
import comfy_runtime
from desk import check, SIZES
import operations
import project_spaces
import projects
import workspace_files as files


OUTPUT = re.compile(r"Relay-music-[a-f0-9]{24}\.wav", re.I | re.ASCII)
_BYTES_PER_SECOND = 48000 * 2 * 2
_MAX_WAV = 44 + 600 * _BYTES_PER_SECOND
_CHANGED = "This music request or its output changed. Check Relay Files before trying again."
_STOP = "Music stopped. Sign in to the original Personal workspace to try again."


_SOUND_AND_LYRICS = re.compile(r"Sound:[ \t]*(.+?)\r?\nLyrics:[ \t]*(.+)", re.I | re.S)
_LYRIC_SECTION = re.compile(r"\[(?:verse|chorus|bridge|intro|outro|hook)(?:[ -]+\d+)?\][ \t]*(?:\r?\n)", re.I)


_STYLE_TAG = re.compile(r"[\w][\w &'\u2019-]{0,79}")
_TEMPO_TAG = re.compile(r"(?:[2-9]\d|[12]\d\d|300)\s*bpm", re.I)
_STYLE_DIRECTIVE = re.compile(
    r"^(?:please|can|could|would|will|i|how|what|why|make|create|generate|compose|"
    r"produce|render|write|draft|refine|rewrite|edit|use|turn|add|change|remove|"
    r"show|give|check|explain|list|compare|recommend|find|play|run|set|tell|describe|"
    r"analy[sz]e|need|want|looking|help|do|don't|never)\b", re.I)


def style_tags_only(text):
    """Recognize a pasted tempo-tag list before selecting any recording action."""
    if not 1 <= len(text) <= 500 or "\n" in text or "\r" in text:
        return False
    tags = [value.strip() for value in text.rstrip(".\u2026").split(",")]
    return (3 <= len(tags) <= 16 and not _TEMPO_TAG.fullmatch(tags[0])
            and sum(bool(_TEMPO_TAG.fullmatch(value)) for value in tags) == 1
            and all(_STYLE_TAG.fullmatch(value) and not _STYLE_DIRECTIVE.match(value) for value in tags))


def structured_song(core, actor, data):
    """Read an explicit song form or a lyrics-only continuation of the preceding song."""
    prompt = data.get("prompt")
    if not isinstance(prompt, str):
        return None
    prompt = prompt.strip()
    if match := _SOUND_AND_LYRICS.fullmatch(prompt):
        return dict(prompt=match[1].strip(), musicLyrics=match[2].strip())
    topic = data.get("topic")
    if not isinstance(topic, str) or not topic or not _LYRIC_SECTION.match(prompt):
        return None
    last = core.one("""SELECT actor, project, origin, state, mode, prompt, context FROM jobs
                       WHERE topic=? ORDER BY created DESC, rowid DESC LIMIT 1""", topic)
    if (not last or last["actor"] != actor or last["project"] != projects.OWNER
            or last["origin"] != "desktop" or last["state"] != "done" or last["mode"] != "music"):
        return None
    previous = json.loads(last["context"]).get("music", {})
    return dict(prompt=last["prompt"], musicLyrics=prompt, musicSeconds=previous.get("seconds", 30))


def prepare(core, session, data):
    check(session and projects.workspace(True, session) == projects.OWNER and not core.offline,
          "Use Create music in Personal on this PC.")
    project_spaces.require_current(core, session, projects.OWNER, session.get("_version", 0))
    check(data.keys() <= {"mode", "topic", "requestId", "prompt", "musicLyrics", "musicSeconds"},
          "Use Create music with a description and optional lyrics only.")
    seconds = data.get("musicSeconds", 30)
    prompt, lyrics = data.get("prompt"), data.get("musicLyrics", "")
    check(type(seconds) is int and 5 <= seconds <= 600, "Choose 5 to 600 whole seconds of music.")
    check(isinstance(prompt, str) and prompt.strip() and len(prompt) <= 2000,
          "Describe the music in 1 to 2,000 characters.")
    check(isinstance(lyrics, str) and len(lyrics) <= 6000, "Use up to 6,000 characters of lyrics.")
    check(all(c.isprintable() or c in "\r\n\t" for c in prompt+lyrics),
          "Remove control characters from the music description and lyrics.")
    return dict(seconds=seconds, lyrics=lyrics.strip())


def retry(core, job, session):
    project_spaces.require_current(core, session, projects.OWNER, session.get("_version", 0))
    check(job["actor"] == session["id"] == job["context"].get("owner")
          and job["origin"] == "desktop" and job["project"] == projects.OWNER, _STOP)
    check(core.running != job["id"] and not core.one(
        "SELECT 1 FROM jobs WHERE topic=? AND state IN ('queued','running','review','applying')",
        job["topic"]), "Wait for the current task to finish.")
    core.update(job["id"], state="queued", due=time.time(), error="")
    core.wake.set()
    return dict(id=job["id"], topic=job["topic"])


def file_limit(record):
    """Keep the normal upload and attachment limit. Large results are download-only."""
    if (record.get("project") == projects.OWNER and record.get("sha256")
            and OUTPUT.fullmatch(record["name"])):
        return _MAX_WAV
    return SIZES


@files._errors
def download(core, name):
    with core.lock:
        record = core.one("SELECT name,project,sha256 FROM artifacts WHERE normalized=?", name.casefold())
        if file_limit(record) == SIZES:
            return projects.read(core, name, projects.OWNER)
        check(name == record["name"], _CHANGED)
        with files._folder(core.desk.files) as folder:
            raw = files._read(folder/name, _MAX_WAV, full=True)[0]
        check(sha256(raw).hexdigest() == record["sha256"], _CHANGED)
        return raw


@files._errors
def execute(core, job, cancelled, stage):
    """Run under the GPU reservation. Only a completed, verified file is published."""
    jid, actor, meta = job["id"], job["actor"], job["context"]
    name = f"Relay-music-{jid}.wav"
    check(OUTPUT.fullmatch(name) and job["project"] == projects.OWNER and job["origin"] == "desktop"
          and job["mode"] == "music" and meta.get("owner") == actor and not meta.get("offline")
          and not job["files"], _CHANGED)
    spec = meta["music"]

    def stopped():
        return (cancelled() or core.offline or core.desk.offline or os.getenv("RELAY_OFFLINE") == "1"
                or not core.one("""SELECT 1 FROM sessions s LEFT JOIN project_selections p ON p.actor=s.id
                                 WHERE s.id=? AND s.scope='desktop' AND s.expires>?
                                 AND coalesce(p.project,'owner')='owner'""", actor, time.time()))

    def guard():
        check(not stopped(), _STOP)
        current = core.job(jid)
        check(current["state"] == "running" and all(current[k] == job[k] for k in
              ("prompt", "context", "actor", "mode", "project", "origin", "files")), _CHANGED)

    def finish(path):
        receipt = meta["musicOutput"]
        check(operations._file_id(path) == receipt["identity"]
              and sha256(files._read(path, _MAX_WAV, full=True)[0]).hexdigest() == receipt["digest"], _CHANGED)
        guard()
        style = "With lyrics" if spec["lyrics"] else "Instrumental"
        answer = f'ACE Music V1 Flash · {style} · {receipt["seconds"]:g} seconds · 48 kHz stereo WAV'
        with core.db:
            core.sql("BEGIN IMMEDIATE")
            core.register_artifact(name, projects.OWNER, receipt["digest"])
            core.update(jid, output=name, answer=answer, state="done", plan=None)

    with core.lock, files._folder(core.desk.files) as folder:
        guard()
        path = folder/name
        check(not core.one("SELECT 1 FROM artifacts WHERE normalized=?", name.casefold()), _CHANGED)
        if "musicOutput" in meta and os.path.lexists(path):
            # A previous worker renamed the verified file before the job commit.
            return finish(path)
        files._require_absent(path)

    comfy_assets.cleanup_stale_media_temp(directory=folder)
    comfy_assets.check_media_disk_space(directory=folder)
    comfy_assets.check_media_disk_space(directory=comfy_runtime.home() / "ACE-Music" / "library")
    stage("Checking ACE Music on this PC")
    ace_music.preflight()
    check(not stopped(), _STOP)
    comfy_runtime.release_idle()
    check(not stopped(), _STOP)
    raw = ace_music.generate(job["prompt"], spec["seconds"], spec["lyrics"], stopped, stage,
                             seed=int(jid[:8], 16) % (2**31-1) + 1)
    check(not stopped(), _STOP)
    # The adapter returns canonical PCM16 WAV. Report the actual length, including an early ending.
    check(isinstance(raw, bytes) and 44 < len(raw) <= _MAX_WAV and len(raw) % 4 == 0
          and raw[:4] == b"RIFF" and int.from_bytes(raw[4:8], "little") == len(raw)-8
          and raw[8:16] == b"WAVEfmt " and raw[36:40] == b"data"
          and int.from_bytes(raw[40:44], "little") == len(raw)-44,
          "ACE Music returned an invalid WAV.")
    stage("Verifying music and saving in Relay Files")
    digest = sha256(raw).hexdigest()
    with (files._folder(core.desk.files) as folder,
          comfy_assets.media_temp_directory(directory=folder) as scratch):
        comfy_assets.check_media_disk_space(directory=folder)
        path = folder/name
        temp = scratch / "music.tmp"
        with temp.open("xb") as stream:
            files._write(stream, raw)
        with core.lock:
            guard()
            check(sum(f["size"] for f in core.desk.listing())+len(raw) <= 512*1024*1024,
                  "Make room in Relay Files before saving music.")
            files._require_absent(path)
            check(not core.one("SELECT 1 FROM artifacts WHERE normalized=?", name.casefold()), _CHANGED)
            check(sha256(files._read(temp, _MAX_WAV, full=True)[0]).hexdigest() == digest, _CHANGED)
            meta["musicOutput"] = dict(identity=operations._file_id(temp), digest=digest,
                                       seconds=round((len(raw)-44)/_BYTES_PER_SECOND, 2))
            core.update(jid, context=json.dumps(meta))
            guard()
            operations._publish(temp, path)
            finish(path)
