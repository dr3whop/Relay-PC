"""Serialized, recoverable ComfyUI shots and one local MP4 publication."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from hashlib import sha256
import json
import os
import re
from pathlib import Path
import subprocess
import sys
import time
from threading import Event

import ace_music
import comfy_assets
import comfy_jobs
import comfy_receipts
import comfy_runtime
from desk import SIZES, check
from gpu_queue import has_vram_headroom
import ltx_auto
import movie_edit
import movie_plan
import movie_sound
import operations
import projects
from vision_images import IMAGE_TYPES
import workspace_files as files


_CHANGED = "The cinematic request or a saved shot changed. Check the originals before starting again."
_UNKNOWN = "Submission was not confirmed. Check ComfyUI. Relay will not submit that shot again."
_STOP = "Stopped working on the movie. A submitted shot may still finish in ComfyUI."


def resume(core, job, actor):
    """An explicit retry resumes this job, including accepted shots, under the same session."""
    comfy_jobs._authorize(core, job, actor)
    check(core.running != job["id"] and not core.one(
        "SELECT 1 FROM jobs WHERE topic=? AND state IN ('queued','running','review','applying')",
        job["topic"]), "Wait for the current task to finish.")
    movie = job["context"].get("movie", {})
    check(all(s.get("promptId") for s in movie.get("shots", []) + list(movie.get("stills", {}).values())), _UNKNOWN)
    core.update(job["id"], state="queued", due=time.time(), error="")
    core.wake.set()
    return dict(id=job["id"], topic=job["topic"])


_SCORES = ("suspense", "adventure", "drama")


def score_choices(core):
    """Optional, owner-installed instrumentals. No path or file data leaves the PC."""
    folder = core.desk.root / "MovieScores"
    try:
        if folder.is_dir():
            with files._folder(folder) as root:
                return [key for key in _SCORES if (root / (key+".wav")).is_file()
                        and files._regular((root / (key+".wav")).lstat())]
    except (OSError, ValueError):
        pass
    return []


def _score(core, key):
    check(key in _SCORES, "Choose a local movie score.")
    with files._folder(core.desk.root / "MovieScores") as root:
        data = files._read(root / (key+".wav"), SIZES, full=True)[0]
    movie_edit.validate_wav(data)
    return data


_FULL_SILENCE = re.compile(
    r"\b(?:silent (?:(?:short|movie|cinematic) )?(?:film|movie|trailer|video|clip|cut|version)"
    r"|(?:keep|make) (?:it|the (?:film|movie|trailer|video|clip|cut)) silent"
    r"|(?:in|with) (?:total |complete )?silence|(?:silence|silent|mute)(?=\s*(?:$|[.,!?]))"
    r"|mute (?:it|the audio|the sound)|(?:no|without) (?:a )?(?:audio|sound))\b", re.I)


def explicit_silence(prompt):
    """Recognize silence for the whole cut, independently of the music choice."""
    return bool(_FULL_SILENCE.search(prompt))


def _silent(prompt):
    return explicit_silence(prompt) or bool(re.search(
        r"\b(?:no|without) (?:a )?(?:music|soundtrack|score)\b", prompt, re.I))


def auto_narrator(prompt):
    """Respect a request for a silent or instrumental cut in Personal Auto."""
    if _silent(prompt) or re.search(r"\b(?:instrumental|music only|score only|"
                                    r"(?:no|without) (?:a )?(?:voice\w*|narrat\w*))\b", prompt, re.I):
        return ""
    return movie_sound.installed()


def soundtrack_choice(core, prompt, choice, attached):
    if choice in ("ace", "ace-narrated"):
        check(not attached, "Use ACE Music or your attached soundtrack.")
        return dict(movieAce=True, movieNarration=choice == "ace-narrated")
    if choice == "narrated":
        check(not attached, "Use local narration or your attached soundtrack.")
        return dict(movieNarration=True)
    if attached or choice == "silent":
        check(not attached or choice is None, "Use the attached WAV or a local score.")
        return {}
    choices = score_choices(core)
    if choice is None:
        if not choices or _silent(prompt):
            return {}
        if re.search(r"\b(?:thriller|horror|mystery|spy|espionage|danger|crime|attack|suspense|noir)\b", prompt, re.I):
            choice = "suspense"
        elif re.search(r"\b(?:adventure|explore|journey|fantasy|comedy|playful|upbeat|chase)\b", prompt, re.I):
            choice = "adventure"
        else:
            choice = "drama"
        if choice not in choices:
            return {}
    check(choice in choices, "Choose an available local movie score or Silent.")
    return dict(movieScore=choice, scoreHash=sha256(_score(core, choice)).hexdigest())


def inputs(names, frames):
    check(isinstance(frames, list) and len(frames) in (5,6) and all(isinstance(f, str) for f in frames),
          "Choose a starting image or leave each shot blank.")
    images = {f for f in frames if f}
    sounds = [f for f in names if Path(f).suffix.lower() == ".wav"]
    check(len(sounds) <= 1 and len(names) == len(set(names)) and set(names) == images.union(sounds)
          and all(Path(f).suffix.lower() in IMAGE_TYPES for f in images),
          "Choose up to six shot images and one optional WAV soundtrack.")
    return sounds[0] if sounds else None


def _soundtrack(core, job):
    meta = job["context"]
    sound = inputs(job["files"], meta["shotFrames"])
    if meta.get("movieAce"):
        check(meta["movieAce"] is True and not sound and not meta.get("movieScore"), _CHANGED)
    audio = None
    if meta.get("movieScore"):
        audio = _score(core, meta["movieScore"])
        check(not sound and sha256(audio).hexdigest() == meta["scoreHash"],
              "The local score changed. Select a soundtrack again.")
    for name in job["files"]:
        raw = projects.read(core, name, projects.OWNER)
        check(sha256(raw).hexdigest() == meta["movieInputs"].get(name),
              "A starting frame or soundtrack changed. Reattach the correct file.")
        if name == sound:
            movie_edit.validate_wav(raw)
            audio = raw
    return audio


def _ace_score(movie, stopped, stage, *, studio=False):
    """Request only an instrumental. The director's brief or fixed premise stays local."""
    plan = movie["plan"]
    brief = (movie["direction"]["music"] if "direction" in movie
             else f'{plan["title"]}. {plan["premise"]}')
    caption = "Cinematic instrumental, no vocals. Build to a closing title and resolve cleanly. " + brief
    stage("Preparing ACE Music after the final shot")
    comfy_assets.check_media_disk_space(directory=comfy_runtime.home() / "ACE-Music" / "library")
    if not studio:
        comfy_runtime.release_idle()
    check(not stopped(), _STOP)
    raw = ace_music.generate(caption, 30, "", stopped, stage, seed=movie["aceSeed"],
                             **({"owned": True} if studio else {}))
    check(not stopped(), _STOP)
    check(movie_edit.validate_wav(raw) >= 28, "ACE Music returned less than 28 seconds. Resume the movie to retry.")
    return raw


def story_source(core, topic, actor, prompt):
    """Resolve a short, explicit follow-up only against the preceding owner text turn."""
    if (len(prompt) > 220 or ":" in prompt or "\n" in prompt or not re.search(
            r"\b(?:what we (?:just )?discussed|(?:that|this|the previous|the above|my last) "
            r"(?:story|book|novel|synopsis|screenplay|premise|plot|script)|based on (?:that|it))\b", prompt, re.I)):
        return {}
    row = core.one("SELECT id FROM jobs WHERE topic=? ORDER BY created DESC, rowid DESC LIMIT 1", topic)
    check(row, "Paste the story with your movie request.")
    return {"movieSource": row["id"]}


def _source_text(core, topic, actor, jid):
    last = core.job(jid)
    check(last["topic"] == topic, _CHANGED)
    check(last["mode"] == "chat" and last["state"] == "done" and last["actor"] == actor
          and last["project"] == projects.OWNER and last["origin"] == "desktop"
          and not last["context"].get("removedMedia") and not last["context"].get("offline"),
          "Paste the story into Cinematic clip in Personal.")
    return last["prompt"][:4800] + "\n" + last["answer"][:6000]


def previous_movie(core, topic, actor, jid):
    """Only confirmed shots from a finished cut in this PC session and conversation."""
    check(isinstance(jid, str) and len(jid)==24, _CHANGED)
    prior = core.job(jid)
    comfy_jobs._authorize(core, prior, actor)
    check(prior["topic"] == topic and prior["state"] == "done" and prior["mode"] == "comfy"
          and prior["option"] == "auto-movie" and prior["output"] == f"Relay-render-{jid}.mp4"
          and not prior["context"].get("removedMedia"), _CHANGED)
    meta = prior["context"]
    movie = meta.get("movie", {})
    check(movie.get("output") and movie.get("port") == comfy_runtime.port()
          and len(movie["shots"]) == len(movie_plan.validate(movie["plan"])["shots"]), _CHANGED)
    return meta


def _matching_shot(core, job, movie, index):
    meta = job["context"]
    if not meta.get("reuseMovie") or "direction" in movie:
        return None
    prior = previous_movie(core, job["topic"], job["actor"], meta["reuseMovie"])
    check(prior.get("movieQuality") == meta.get("movieQuality"), _CHANGED)
    source = prior["movie"]
    frame = meta["shotFrames"][index]
    for i, prompt in enumerate(source["plan"]["shots"]):
        old = prior["shotFrames"][i]
        if (prompt == movie["plan"]["shots"][index]
                and prior["movieInputs"].get(old) == meta["movieInputs"].get(frame)):
            item = source["shots"][i]
            check(item.get("digest") and item.get("promptId"), _CHANGED)
            return item.copy()
    return None


def _submit(core, movie, item, graph, seed, save, guard, log, label, kind):
    body = json.dumps({"prompt": graph}, allow_nan=False).encode()
    check(len(body) <= SIZES and graph["90"]["class_type"] == kind, _CHANGED)
    comfy_assets.check_media_disk_space(directory=comfy_runtime.home() / "ComfyRuntime")
    item.update(seed=seed, graph=sha256(body).hexdigest(), promptId=None)
    save()
    guard()
    port = movie["port"]
    result = comfy_jobs._post(port, body)
    check(result.state == "pending" and result.prompt_id, result.message)
    rows = movie["shots"] + list(movie.get("stills", {}).values())
    check(not any(r["promptId"] == result.prompt_id for r in rows)
          and not core.one("SELECT 1 FROM comfy_jobs WHERE port=? AND prompt_id=?", port, result.prompt_id),
          _CHANGED)
    item["promptId"] = result.prompt_id
    # Keep a late acknowledgment even after Stop. No other action is authorized by it.
    save(ack=True)
    log(label + " · accepted by ComfyUI · " + result.prompt_id)


def _references(core, job, movie, save, guard, stage, stopped, log):
    """Render each new composition once. Continue returning actors from verified footage."""
    quality = job["context"].get("movieQuality")
    direction = movie.get("direction", {"cast":[[] for _ in movie["plan"]["shots"]]})
    frames, anchors = {}, {}
    for index, cast in enumerate(direction["cast"]):
        guard()
        actor = cast[0].casefold() if len(cast) == 1 else None
        anchor = anchors.setdefault(actor, index) if actor else index
        if job["context"]["shotFrames"][index]:
            continue
        if "direction" not in movie and (index < len(movie["shots"]) or _matching_shot(core, job, movie, index)):
            continue
        if anchor != index:
            frames[index] = anchor
            continue
        label = f"Reference image for shot {index+1}"
        stills, key = movie["stills"], str(index)
        if key not in stills:
            stage(label + " · composing the opening frame")
            prompt = movie["plan"]["shots"][index]
            graph, seed = comfy_runtime.prepare_still(core, prompt, guard, stage, stopped,
                                                      **({"quality":quality} if quality else {}))
            stills[key] = {}
            _submit(core, movie, stills[key], graph, seed, save, guard, log, label, "SaveImage")
        row = stills[key]
        guard()
        check(row["promptId"], _UNKNOWN)
        stage(label + " · waiting for ComfyUI")
        result = comfy_receipts.poll(row["promptId"], port=movie["port"], cancelled=stopped,
                                     timeout=12 if "digest" in row else 1800, interval=2, video=False)
        guard()
        check(result.state == "verified", label + " · " + result.message)
        image = result.image
        check(image and image.node_id == "90" and image.seed == row["seed"]
              and result.prompt_id == row["promptId"] and image.graph_hash == row["graph"]
              and sha256(image.raw).hexdigest() == image.sha256 == row.get("digest", image.sha256), _CHANGED)
        row["digest"] = image.sha256
        save()
        frames[index] = image.raw
    return frames


def _shot(core, job, movie, index, save, guard, stage, stopped, log, generated=None):
    """Commit intent before network I/O. Only a confirmed ID may enter polling."""
    rows = movie["shots"]
    label = f"Shot {index+1} of {len(movie['plan']['shots'])}"
    port = movie["port"]
    quality = job["context"].get("movieQuality")
    if len(rows) == index and (prior := _matching_shot(core, job, movie, index)):
        rows.append(prior)
        save()
        log(label + " · rechecking the matching shot from the earlier cut")
    if len(rows) == index:
        stage(label + " · preparing camera and subject")
        request = dict(job, option="auto-video", prompt=movie["plan"]["shots"][index],
                       files=[], context={"videoSeconds": 5})
        if quality:
            request["context"]["movieQuality"] = quality
        frame = job["context"]["shotFrames"][index]
        if frame:
            request.update(option="auto-animate", files=[frame])
            request["context"]["initialFrame"] = job["context"]["movieInputs"][frame]
        if generated is None:
            graph, seed = comfy_runtime.prepare(core, request, guard, stage, stopped)
        else:
            graph, seed = comfy_runtime.prepare_motion(core, request["prompt"], generated, guard, stage, stopped,
                                                       **({"quality":quality} if quality else {}))
        rows.append({})
        _submit(core, movie, rows[-1], graph, seed, save, guard, log, label, "SaveVideo")
    guard()
    item = rows[index]
    pid = item["promptId"]
    check(pid, _UNKNOWN)
    stage(label + " · waiting for the 5-second render")
    result = comfy_receipts.poll(pid, port=port, cancelled=stopped, timeout=12 if "digest" in item else 3600,
                                 interval=2, video=True, seconds=5, fps=24 if quality=="ltx" else 16,
                                 movie_shot=True)
    guard()
    if result.state != "verified" and "digest" in item:
        raise ValueError(label + " · Check the original ComfyUI history and output before resuming.")
    check(result.state == "verified", label + " · " + result.message)
    clip = result.image
    check(clip and result.prompt_id == pid and clip.node_id == "90" and clip.seed == item["seed"]
          and clip.graph_hash == item["graph"] and sha256(clip.raw).hexdigest() == clip.sha256
          and item.get("digest", clip.sha256) == clip.sha256, _CHANGED)
    check(all(earlier["digest"] != clip.sha256 for earlier in rows[:index]),
          "ComfyUI returned a duplicate shot. Check the individual renders.")
    return clip


def _publish(core, job, movie, save, guard, raw=None):
    """Hash and bind the staged file before a create-only rename. Reconcile a late interruption."""
    jid = job["id"]
    name = f"Relay-render-{jid}.mp4"
    with files._folder(core.desk.files) as folder, core.lock:
        guard()
        dest = folder / name
        if raw is not None:
            check(0 < len(raw) <= SIZES, "The movie exceeds the Relay Files limit.")
            check(sum(item["size"] for item in core.desk.listing()) + len(raw) <= 512 * 1024 * 1024,
                  "Make room in Relay Files before importing the movie.")
            files._require_absent(dest)
            check(not core.one("SELECT 1 FROM artifacts WHERE normalized=?", name.casefold()), _CHANGED)
            with comfy_assets.media_temp_directory(directory=folder) as scratch:
                temp = scratch / "movie.tmp"
                with temp.open("xb") as stream:
                    files._write(stream, raw)
                check(files._read(temp, SIZES, full=True)[0] == raw, _CHANGED)
                movie["output"] = dict(digest=sha256(raw).hexdigest(), identity=operations._file_id(temp))
                save()
                operations._publish(temp, dest)
        record = movie["output"]
        check(dest.exists() and operations._file_id(dest) == record["identity"]
              and sha256(files._read(dest, SIZES, full=True)[0]).hexdigest() == record["digest"], _CHANGED)
        guard()
        core.register_artifact(name, projects.OWNER, record["digest"])
        core.update(jid, output=name)
        return name


def validate_studio_request(duration_s, include_music, include_narration):
    check(type(duration_s) is int and duration_s == 30, "One-Prompt Media Studio produces a 30-second cut.")
    check(type(include_music) is bool and type(include_narration) is bool, "Choose music and narration as toggles.")


def run_one_prompt_media_studio(prompt, duration_s=30, include_music=True, include_narration=True,
                                *, core, job, cancelled, log, stage):
    """Produce a receipt within the running Personal movie job and its GPU reservation."""
    validate_studio_request(duration_s, include_music, include_narration)
    check(prompt == job["prompt"] and job["context"].get("mediaStudio") == dict(
        duration_s=duration_s, include_music=include_music, include_narration=include_narration), _CHANGED)
    return _execute(core, job, cancelled, log, stage, studio=True)


def execute(core, job, cancelled, log, stage):
    options = job["context"].get("mediaStudio")
    if options is None:
        return _execute(core, job, cancelled, log, stage)
    receipt = run_one_prompt_media_studio(job["prompt"], **options, core=core, job=job,
                                          cancelled=cancelled, log=log, stage=stage)
    summary = [receipt["shot_plan"]["title"], receipt["shot_plan"]["premise"],
               "30 seconds · " + receipt["picture"]]
    if receipt["stems"]:
        summary.append("Audio stems saved in " + str(Path(next(iter(receipt["stems"].values()))).parent))
    summary.extend(receipt["fallback_notes"])
    return "\n\n".join(summary), Path(receipt["final_mp4"]).name


def _studio_receipt(core, job, movie, root, track, narration, mix, notes, animatic, guard):
    destination = core.desk.root / "MediaStudio" / job["id"]
    staged = {"music": track, "narration": narration,
              "mix": mix if mix == root / "mix.wav" else None}
    comfy_assets.check_media_disk_space(directory=destination)
    stems = {}
    with files._folder(destination, create=True) as folder:
        for kind, source in staged.items():
            if source is None or not source.is_file():
                continue
            guard()
            raw = source.read_bytes()
            movie_edit.validate_wav(raw)
            digest = sha256(raw).hexdigest()
            path = folder / f"{kind}-{digest}.wav"
            if not os.path.lexists(path):
                with comfy_assets.media_temp_directory(directory=folder) as scratch:
                    temp = scratch / "stem.wav"
                    temp.write_bytes(raw)
                    operations._publish(temp, path)
            check(files._read(path, SIZES, full=True)[0] == raw, _CHANGED)
            stems[kind] = str(path)
    return dict(final_mp4=str(core.desk.files / f"Relay-render-{job['id']}.mp4"), stems=stems,
                shot_plan=movie["plan"], direction=movie.get("direction"), duration_s=30,
                picture="Storyboard animatic" if animatic else "Verified ComfyUI footage",
                fallback_notes=notes)


@contextmanager
def _parallel_audio(movie, root, voice, music, stopped):
    """Join both media tasks before releasing their parent GPU lease."""
    cancel = Event()

    def stop():
        return cancel.is_set() or stopped()

    if not (voice or music):
        yield None, None
        return
    with ThreadPoolExecutor(max_workers=2, thread_name_prefix="movie-audio") as pool:
        narration = (pool.submit(movie_sound.record, root / "narration.wav", movie_sound.lines(movie), stop,
                                 movie["voice"], mood=movie_sound.narration_mood(movie), parallel=True)
                     if voice else None)
        score = pool.submit(_ace_score, movie, stop, lambda _: None, studio=True) if music else None
        try:
            yield narration, score
        finally:
            cancel.set()


def _publish_draft(core, job, movie, root, python, track, stopped, guard):
    preview = root / "draft.mp4"
    movie_edit.assemble_animatic(python, movie["plan"], preview, soundtrack=track, stopped=stopped, draft=True)
    raw = files._read(preview, SIZES, full=True)[0]
    name = f"Relay-storyboard-{job['id']}.mp4"
    with files._folder(core.desk.files) as folder, core.lock:
        guard()
        with comfy_assets.media_temp_directory(directory=folder) as scratch:
            staged = scratch / "preview.mp4"
            staged.write_bytes(raw)
            operations._publish(staged, folder / name)
        core.register_artifact(name, job["project"], sha256(raw).hexdigest())
    return name


def live_movie_fields(meta):
    movie = meta.get("movie") or {}
    return {key: movie[value] for key, value in (
        ("movieDraft", "draft"), ("shotProgress", "shotProgress"),
    ) if value in movie}


def _execute(core, job, cancelled, log, stage, *, studio=False):
    """Run inside Relay's GPU reservation. Never run model-authored nodes, paths or commands."""
    jid, actor = job["id"], job["actor"]
    comfy_jobs._authorize(core, job, actor)
    check(job["mode"] == "comfy" and job["option"] == "auto-movie", _CHANGED)

    def stopped():
        return (cancelled() or core.stopping.is_set() or core.offline or core.desk.offline
                or os.getenv("RELAY_OFFLINE") == "1" or not core.desktop_session(actor)
                or not core.one("""SELECT 1 FROM jobs WHERE id=? AND state='running' AND actor=?
                                AND project='owner' AND origin='desktop' AND mode='comfy' AND option='auto-movie'
                                AND coalesce(json_extract(context,'$.offline'),0)=0""", jid, actor))

    def guard():
        check(not stopped(), _STOP)

    previous = job["context"].get("movie")

    def save(*, ack=False):
        nonlocal previous
        with core.lock:
            if not ack:
                guard()
            current = core.job(jid)
            meta = current["context"]
            check(all(current[k] == job[k] for k in ("actor", "project", "mode", "option", "prompt", "files"))
                  and all(meta.get(k) == job["context"].get(k) for k in (
                      "shotFrames", "movieInputs", "scoreHash", "movieScore", "reuseMovie", "movieSound",
                      "directMovie", "movieNarration", "movieQuality", "movieVoice", "movieAce", "mediaStudio"))
                  and meta.get("movie") == previous, _CHANGED)
            meta["movie"] = movie
            core.update(jid, context=json.dumps(meta))
            previous = json.loads(json.dumps(movie))

    guard()
    audio = _soundtrack(core, job)
    quality = job["context"].get("movieQuality")
    check(quality in (None,"wan","wan-full","ltx"), _CHANGED)
    fps = 24 if quality == "ltx" else 16
    narrate = job["context"].get("movieNarration")
    ace = job["context"].get("movieAce")
    seed = int(jid[:8], 16) % (2**31-1) + 1 if ace else None
    check(not job["context"].get("movieSound"), "Online Sound was retired. Start a new movie with Local narration + music.")
    if previous:
        movie = json.loads(json.dumps(previous))
        movie_plan.validate(movie["plan"])
        check(movie.get("aceSeed") == seed and not (ace and "localScore" in movie), _CHANGED)
        check(len(movie["shots"]) <= len(movie["plan"]["shots"]) and movie["port"] == comfy_runtime.port(), _CHANGED)
    else:
        planning = "Planning five shots and a title"
        if studio and (ace or narrate):
            planning += " with " + " and ".join(name for enabled, name in ((ace, "a score"), (narrate, "narration"))
                                                if enabled)
        stage(planning)
        request = job
        if job["context"].get("movieSource"):
            source = _source_text(core, job["topic"], actor, job["context"]["movieSource"])
            check(sha256(source.encode()).hexdigest() == job["context"]["sourceHash"], _CHANGED)
            request = dict(job, prompt=job["prompt"]+"\nStory material from this chat\n"+source)
        board = movie_plan.storyboard(job["prompt"])
        movie = dict(shots=[], port=comfy_runtime.port())
        if ace:
            movie["aceSeed"] = seed
        if job["context"].get("directMovie"):
            if studio:
                direction, note = movie_plan.studio_direction(core, request, stopped)
                movie["planningNote"] = note
            else:
                direction = movie_plan.direct(core, request, stopped)
            movie.update(plan=direction["plan"], direction=direction, stills={})
        else:
            movie["plan"] = board or movie_plan.plan(core, request, stopped)
            if quality == "ltx":
                movie["stills"] = {}
        save()
    plan = movie["plan"]
    if "direction" in movie:
        check(movie_plan.validate_direction(movie["direction"])["plan"] == plan, _CHANGED)
    if narrate:
        voice = job["context"].get("movieVoice", "qwen")
        check(voice in tuple(movie_sound.VOICES) and movie.get("voice",voice)==voice, _CHANGED)
        movie["voice"] = voice
        if not studio and not ace and "localScore" not in movie:
            choices = score_choices(core)
            mood = movie.get("direction", {}).get("mood")
            choice = soundtrack_choice(core, plan["title"]+" "+plan["premise"],
                                       mood if mood in choices else None, None)
            if not choice and choices:
                choice = soundtrack_choice(core, "", choices[0], None)
            movie["localScore"] = choice
        if movie != previous:
            save()
        if movie.get("localScore"):
            audio = _soundtrack(core, dict(job, context={**job["context"], **movie["localScore"]}))
    count = len(plan["shots"])
    check(len(job["context"]["shotFrames"]) == count, _CHANGED)
    if "output" in movie and not job.get("output"):
        # If a create-only rename never happened, replay the edit from the original IDs.
        with files._folder(core.desk.files) as folder, core.lock:
            dest = folder / f"Relay-render-{jid}.mp4"
            if not os.path.lexists(dest) and not core.one(
                    "SELECT 1 FROM artifacts WHERE normalized=?", dest.name.casefold()):
                del movie["output"]
                save()
    if "output" in movie:
        name = _publish(core, job, movie, save, guard)
    else:
        comfy_assets.cleanup_stale_media_temp()
        comfy_assets.cleanup_stale_media_temp(directory=core.desk.files)
        comfy_assets.check_media_disk_space()
        comfy_assets.check_media_disk_space(directory=core.desk.files)
        runtime = comfy_runtime.home() / "ComfyRuntime"
        comfy_assets.check_media_disk_space(directory=runtime)
        notes = [movie["planningNote"]] if studio and movie.get("planningNote") else []
        use_ace = bool(ace)
        if ace:
            comfy_assets.check_media_disk_space(directory=comfy_runtime.home() / "ACE-Music" / "library")
            stage("Checking the local ACE Music setup")
            try:
                ace_music.preflight()
            except (OSError, ValueError):
                if not studio:
                    raise
                notes.append("ACE Music unavailable. The export has no generated music.")
                use_ace = False
            guard()
        python = Path(sys.executable) if studio else comfy_runtime.interpreter(comfy_runtime.root())
        movie_edit.preflight(python)
        if quality == "ltx" and not studio:
            comfy_runtime.ready(guard,stage)
            guard()
            comfy_runtime.require_ltx(comfy_runtime.request("/object_info",timeout=20))
        use_voice = bool(narrate)
        if use_voice:
            try:
                movie_sound.preflight(voice)
            except (OSError, ValueError):
                if not studio:
                    raise
                notes.append("Local TTS unavailable. The narration script is in the receipt.")
                use_voice = False
            if use_voice:
                movie_sound.lines(movie)
        log(f"{count} shots and a title · " + plan["title"])
        comfy_pending = ace_pending = False

        def release():
            if not studio:
                return (not ace or ace_music.released()) and comfy_runtime.release_render(movie["port"])
            comfy_clear = not comfy_pending or comfy_runtime.release_render(movie["port"])
            ace_clear = not ace_pending or ace_music.released()
            return comfy_clear and ace_clear

        limits = getattr(core.studio,"hardware_limits",None)
        budget = ltx_auto.LEASE_MIB if quality == "ltx" else 11264
        can_overlap_ace = (studio and use_ace and (not limits or limits["workers"]>=2)
                           and has_vram_headroom(budget + 7168))
        with (comfy_runtime.media_vram(core.studio,stopped,stage,release=release,required_mib=budget,kind="movie"),
              comfy_assets.media_temp_directory() as root,
              _parallel_audio(movie, root, studio and use_voice, can_overlap_ace, stopped) as audio_tasks):
            voice_task, ace_task = audio_tasks
            ace_pending = bool(ace_task)
            track = root / "soundtrack.wav" if audio else None
            if audio:
                track.write_bytes(audio)
            if studio and not movie.get("draft"):
                stage("Encoding the 15-second storyboard preview")
                try:
                    movie["draft"] = _publish_draft(core, job, movie, root, python, track, stopped, guard)
                except (OSError, ValueError):
                    guard()
                    notes.append("The quick storyboard could not be encoded. Continued with the full movie.")
                else:
                    save()
            animatic = False
            if studio:
                stage("Preparing ComfyUI video rendering")
                comfy_pending = True
                try:
                    comfy_runtime.ready(guard, stage)
                    if quality == "ltx":
                        comfy_runtime.require_ltx(comfy_runtime.request("/object_info", timeout=20))
                except (OSError, ValueError) as exc:
                    guard()
                    if movie["shots"] or movie.get("stills"):
                        raise
                    notes.append(f"ComfyUI unavailable. Used a storyboard animatic. {exc}")
                    animatic = True
            references = (_references(core, job, movie, save, guard, stage, stopped, log)
                          if not animatic and ("direction" in movie or quality=="ltx") else {})
            paths = []
            shot_started = time.monotonic()
            if studio and not animatic:
                movie["shotProgress"] = dict(complete=0,total=count,eta=None)
                save()
            for index in range(0 if animatic else count):
                guard()
                comfy_assets.check_media_disk_space()
                generated = references.get(index)
                if isinstance(generated, int):
                    stage(f"Matching the returning character from shot {generated+1} for shot {index+1}")
                    target = root / f"reference-{index}.png"
                    movie_edit.continuity_frame(python, paths[generated], target, stopped=stopped, fps=fps)
                    generated = files._read(target, SIZES, full=True)[0]
                clip = _shot(core, job, movie, index, save, guard, stage, stopped, log, generated)
                path = root / f"shot-{index}.mp4"
                path.write_bytes(clip.raw)
                stage(f"Checking motion and exposure in shot {index+1} of {count}")
                try:
                    movie_edit.check_shot(python, path, stopped=stopped, fps=fps,
                                          native=quality in ("wan","wan-full"))
                except ValueError as exc:
                    raise ValueError(f"Shot {index+1} of {count} · {exc}") from None
                movie["shots"][index]["digest"] = clip.sha256
                if studio:
                    movie["shotProgress"] = dict(complete=index+1,total=count,
                                                eta=movie_plan.shot_eta(shot_started,index+1,count,time.monotonic()))
                save()
                paths.append(path)
                log(f"Shot {index+1} of {count} · decoded and checked")
            guard()
            keep_comfy = studio and comfy_runtime.may_keep_media_warm(core.studio,7168 if use_ace and not ace_task else 0)
            if studio and not keep_comfy:
                stage("Confirming ComfyUI released GPU memory")
                comfy_pending = not comfy_runtime.release_render(movie["port"])
                if comfy_pending and not animatic:
                    # A finished worker can finish freeing allocations or exit
                    # between probes. Give the checked handoff one more chance.
                    guard()
                    comfy_pending = not comfy_runtime.release_render(movie["port"])
                if comfy_pending:
                    check(animatic, "ComfyUI GPU memory release is unverified. Retry when its queue is idle.")
                    if use_ace:
                        notes.append("Skipped ACE Music because ComfyUI GPU memory release could not be verified.")
                        use_ace = False
            if use_ace:
                ace_pending = studio
                try:
                    raw = ace_task.result() if ace_task else _ace_score(movie, stopped, stage, studio=studio)
                except (OSError, ValueError):
                    guard()
                    if not studio:
                        raise
                    notes.append("ACE Music could not produce a verified soundtrack. Exported without generated music.")
                else:
                    track = root / "soundtrack.wav"
                    track.write_bytes(raw)
                guard()
                if studio and not comfy_runtime.may_keep_media_warm(core.studio):
                    stage("Confirming ACE Music released GPU memory")
                    ace_pending = not ace_music.released()
                    check(not ace_pending, "ACE Music GPU memory release is unverified. Close its service and retry.")
            mix, narration = track, None
            if use_voice:
                try:
                    if voice_task:
                        voice_task.result()
                    mix = movie_sound.create(python, root, movie, track, guard, stage, stopped,
                                             **({"recorded":True} if voice_task else {}))
                except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
                    guard()
                    if not studio:
                        raise
                    notes.append("Local narration or audio mixing failed. "
                                 "The narration script is in the receipt.")
                else:
                    narration = root / "narration.wav"
            comfy_assets.check_media_disk_space()
            stage("Editing the shots, animating the title and checking playback")
            target = root / "movie.mp4"
            if animatic:
                movie_edit.assemble_animatic(python, plan, target, soundtrack=mix, stopped=stopped, fps=fps)
            else:
                movie_edit.assemble(python, paths, plan["title"], target, soundtrack=mix, stopped=stopped, fps=fps)
            guard()
            _soundtrack(core, job)
            if narrate and movie.get("localScore"):
                _soundtrack(core, dict(job, context={**job["context"], **movie["localScore"]}))
            comfy_assets.check_media_disk_space(directory=core.desk.files)
            if studio:
                stage("Saving the production receipt and audio stems")
                movie["productionReceipt"] = _studio_receipt(
                    core, job, movie, root, track, narration, mix, notes, animatic, guard)
            name = _publish(core, job, movie, save, guard, files._read(target, SIZES, full=True)[0])
    if studio:
        return movie["productionReceipt"]
    score = movie.get("localScore", job["context"]).get("movieScore")
    sound = score.title()+" score" if score else "Attached soundtrack" if audio else "Silent"
    if ace:
        sound = "ACE Music instrumental"
    if narrate:
        sound = movie_sound.VOICES[voice] + " narration" + (" + " + sound if score or ace else "")
    model = {"ltx":"LTX-2.3 · 1280 × 704", "wan":"Wan 2.2 · 720p",
             "wan-full":"Wan 2.2 · 720p · 20 steps"}.get(quality,"Wan 2.2 · 480p")
    summary = (f'{plan["title"]}\n\n{plan["premise"]}\n\n30 seconds · {count} shots and a title · '
               f'{model} at {fps} fps · 1280 × 720 export · {sound}\nFrames and motion checked. Preview to judge the story and likenesses.')
    return summary, name
