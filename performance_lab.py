"""Synthetic performance workloads on Relay's idle GPU lane."""
from contextlib import contextmanager
from dataclasses import dataclass
from hashlib import sha256
from io import BytesIO
import json
from math import ceil, isfinite
from pathlib import Path
import platform
import re
from shutil import which
import subprocess
from statistics import median
from threading import Event, Thread
from time import monotonic, perf_counter, time
from wave import open as open_wave

from access import active_paired_session
from desk import check
from gpu_queue import Busy, Cancelled
from model import ORA, Stopped, Studio, visible
import project_spaces
import system_watchdog


_KEY = "performance.lab.v1"
_MAX_RUNS = 8
_RESTORE = "performance.lab.restore.v1"
_TUNABLE = {"eval_batch_size", "flash_attention", "offload_kv_cache_to_gpu"}
_CHAT = (("Return only the sum of 17 and 26.", "43"),
         ("Return only the English name of the color of a clear daytime sky.", "blue"),
         ("Return only the third item in this list: lamp, tray, spool, tube.", "spool"))
_AUDIO = "Relay is checking speech playback with a fixed local sample."
_VIDEO = "A blue cube turns slowly on a neutral gray workbench in even light."
_VIDEO_SEED = 19460623
_OPTIONS = {"context_length", "eval_batch_size", "flash_attention", "num_experts", "offload_kv_cache_to_gpu"}


@dataclass(frozen=True)
class Scenario:
    label: str
    timeout: int
    metric: str


SCENARIOS = {"routes": Scenario("Warm routing replay", 160, "Pass-1 p95"),
             "chat": Scenario("Warm chat", 95, "First visible token p95"),
             "speech": Scenario("Local speech", 30, "WAV preparation time"),
             "video": Scenario("Five-second image-to-video", 420, "Verified render time")}


def migrate(db):
    db.execute("""CREATE TABLE IF NOT EXISTS paired_performance (
                   session_id TEXT PRIMARY KEY REFERENCES sessions(id) ON DELETE CASCADE)""")


def paired_allowed(core, actor):
    return active_paired_session(core, actor) and bool(core.one(
        "SELECT session_id FROM paired_performance WHERE session_id=?", actor))


def percentile(values):
    """Nearest-rank p95 uses every measured sample, including slow outliers."""
    values = sorted(values)
    return values[ceil(.95 * len(values)) - 1] if values else None


def _fingerprint(value):
    return sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _number(value):
    try:
        value = float(value)
    except (ValueError, TypeError):
        return None
    return value if isfinite(value) and value >= 0 else None


def _runtime():
    cli = Path.home()/".lmstudio"/"bin"/"lms.exe"
    build = None
    if cli.is_file():
        try:
            result = subprocess.run([str(cli), "--version"], capture_output=True, text=True, timeout=2,
                                    check=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            match = re.fullmatch(r"CLI commit: ([0-9a-f]{7,40})", result.stdout.strip())
            if match:
                build = match[1]
        except (OSError, subprocess.SubprocessError):
            pass
    return {"python": platform.python_version(), "lmStudioCli": build}


def _sample(executable):
    gpu = []
    if executable:
        for row in system_watchdog._query_nvidia(
                executable, "name,driver_version,memory.used,temperature.gpu,power.draw") or ():
            if len(row) == 5:
                name, driver, mem, temp, watts = row
                gpu.append((str(name)[:80], str(driver)[:32], _number(mem), _number(temp), _number(watts)))
    psutil = system_watchdog.psutil
    try:
        if psutil:
            cpu = _number(psutil.cpu_percent(interval=None))
            ram = _number(psutil.virtual_memory().percent)
        else:
            host, memory, _, _ = system_watchdog._fallback_host()
            cpu, ram = _number(host["usage_percent"]), _number(memory["used_percent"])
    except (AttributeError, OSError):
        cpu = ram = None
    return gpu, cpu, ram


@contextmanager
def samples():
    rows = []
    stop = Event()
    executable = which("nvidia-smi")

    def collect():
        while not stop.is_set() and len(rows) < 600:
            rows.append(_sample(executable))
            stop.wait(.75)

    worker = Thread(target=collect, name="Relay benchmark counters", daemon=True)
    worker.start()
    try:
        yield rows
    finally:
        stop.set()
        worker.join(3)


def _telemetry(rows):
    def peak(values):
        return max((value for value in values if value is not None), default=None)

    gpus = [gpu for sample, _, _ in rows for gpu in sample]
    return {"gpu": sorted({gpu[0] for gpu in gpus}), "drivers": sorted({gpu[1] for gpu in gpus}),
            "peakVramMiB": peak(gpu[2] for gpu in gpus), "peakTempC": peak(gpu[3] for gpu in gpus),
            "peakPowerW": peak(gpu[4] for gpu in gpus), "peakCpuPercent": peak(cpu for _, cpu, _ in rows),
            "peakRamPercent": peak(ram for _, _, ram in rows), "samples": len(rows)}


def route_sample(studio, cancelled):
    from self_test_runner import SHADOW_CASES, replay_routes

    cases = []
    for _ in range(4):
        cases.extend(replay_routes(studio, ORA, cancelled=cancelled)["cases"])
    times = [case["milliseconds"] for case in cases]
    chains = [case for case in cases if len(case["expected"]) > 1]
    return _fingerprint(SHADOW_CASES), {
        "medianMs": median(times), "p95Ms": percentile(times), "samples": len(times),
        "passed": sum(row["outcome"] == "match" for row in cases), "total": len(cases),
        "chainsPassed": sum(row["outcome"] == "match" for row in chains), "chainsTotal": len(chains),
        "chainP95Ms": percentile([row["milliseconds"] for row in chains]), "coldLoadMs": None,
    }


def chat_sample(studio, cancelled):
    firsts, totals, passed, token_rates = [], [], 0, []
    for index, (prompt, expected) in enumerate((_CHAT[0], *_CHAT, *_CHAT, *_CHAT)):
        started = perf_counter()
        first = []

        def progress(chunk):
            if not first and visible(chunk).strip():
                first.append(round((perf_counter()-started)*1000))

        reply, finish = studio.generate(ORA, [{"role": "user", "content": prompt}], [],
                                       progress, cancelled)
        if cancelled():
            raise Cancelled()
        elapsed = round((perf_counter()-started)*1000)
        if index == 0:
            continue
        totals.append(elapsed)
        if first:
            firsts.append(first[0])
        usage = reply.get("usage", {})
        if isinstance(usage, dict):
            rate = _number(usage.get("tokens_per_second"))
            if rate is not None:
                token_rates.append(rate)
        content = visible(reply["content"]).strip(" .!").casefold()
        passed += finish == "stop" and content == expected
    return _fingerprint(_CHAT), {
        "medianMs": median(firsts) if firsts else None, "p95Ms": percentile(firsts),
        "medianTotalMs": median(totals), "samples": len(firsts), "passed": passed, "total": len(totals),
        "tokensPerSecond": median(token_rates) if token_rates else None, "coldLoadMs": None,
    }


def speech_sample(core, cancelled):
    import local_speech
    import voice_settings

    voice = voice_settings.settings(core)
    started = perf_counter()
    raw = local_speech.synthesize(_AUDIO, cancelled=cancelled, voice=voice["voice"], speed=voice["speed"])
    with open_wave(BytesIO(raw), "rb") as audio:
        frames, rate = audio.getnframes(), audio.getframerate()
        check(frames > 0 and rate > 0, "The speech worker returned an empty fixture.")
        check(bool(audio.readframes(frames).strip(b"\0")), "The speech worker returned silence.")
    if cancelled():
        raise Cancelled()
    elapsed = round((perf_counter()-started)*1000)
    return _fingerprint([_AUDIO, voice["voice"], voice["speed"]]), {
        "medianMs": elapsed, "p95Ms": elapsed, "frames": frames, "sampleRate": rate,
        "audioSeconds": frames/rate, "passed": 1, "total": 1, "samples": 1,
    }


def video_sample(core, cancelled):
    """Render a fixed frame only on the configured local, isolated worker."""
    import av
    from PIL import Image, ImageDraw
    import comfy_auto
    import comfy_jobs
    import comfy_receipts
    import comfy_runtime

    check(comfy_runtime.has_vram_headroom(12288),
          "A video run needs 12 GiB free VRAM with Ora still resident.")
    check(comfy_runtime.worker_status()["state"] == "idle", "Start the idle local ComfyUI worker first.")
    port = comfy_runtime.port()
    stats = comfy_runtime.request("/system_stats")
    args = comfy_runtime._worker_args(stats)
    expected = comfy_runtime._runtime_args(port, create=False)
    flags = {"--use-sage-attention", "--use-pytorch-cross-attention"}
    check(args and Path(args[0]).name == "main.py"
          and [arg for arg in args[1:] if arg not in flags] == expected[1:]
          and sum(arg in flags for arg in args) <= 1, "Use Relay's dedicated local ComfyUI folders.")
    attention = ("sage-requested" if "--use-sage-attention" in args else
                 "pytorch-requested" if "--use-pytorch-cross-attention" in args else "default")
    fixture = BytesIO()
    frame = Image.new("RGB", (832,480), (125,125,125))
    ImageDraw.Draw(frame).rectangle((312,145,519,335), fill=(25,85,210))
    frame.save(fixture, "PNG")
    raw = fixture.getvalue()
    if cancelled():
        raise Cancelled()
    source = comfy_runtime._source(raw, ".png")
    root = comfy_runtime.home() / "ComfyRuntime"
    result = None
    submitted = False
    try:
        graph = comfy_auto.build(comfy_runtime.request("/object_info", timeout=15), "animate",
                                 _VIDEO, _VIDEO_SEED, source, video_seconds=5)
        data = {"prompt": graph}
        key = _fingerprint([sha256(raw).hexdigest(), stats["system"]["comfyui_version"],
                            json.loads(json.dumps(data).replace(source, "benchmark.png"))])
        if cancelled():
            raise Cancelled()
        start = perf_counter()
        submitted = True
        accepted = comfy_jobs._post(port, json.dumps(data, allow_nan=False).encode())
        check(accepted.state == "pending" and accepted.prompt_id, "The video submission could not be confirmed.")
        result = comfy_receipts.poll(accepted.prompt_id, port=port, cancelled=cancelled,
                                      timeout=380, interval=2, video=True, seconds=5, fps=16, movie_shot=True)
        if cancelled():
            raise Cancelled()
        clip = result.image
        check(result.state == "verified" and clip and clip.seed == _VIDEO_SEED,
              "The worker did not verify the five-second fixture.")
        with av.open(BytesIO(clip.raw)) as container:
            decoded = list(container.decode(video=0))
            check(len(decoded) == 80 and all(frame.width==832 and frame.height==480 for frame in decoded),
                  "The rendered frame count or size differs from the fixture.")
        elapsed = round((perf_counter()-start)*1000)
        check(comfy_runtime.release_render(port), "ComfyUI held memory after the benchmark.")
        return key, {"medianMs": elapsed, "p95Ms": elapsed, "samples": 1, "passed": 1, "total": 1,
                     "frames": 80, "width": 832, "height": 480, "attentionFlag": attention}
    finally:
        # A verified output is read back and compared before removing the fixture copy.
        if result and result.state == "verified" and result.image:
            clip = result.image
            output = (root / "output" / clip.subfolder / clip.name)
            if output.is_file() and output.resolve() == output and output.is_relative_to(root/"output"):
                if output.stat().st_size == len(clip.raw) and sha256(output.read_bytes()).hexdigest() == clip.sha256:
                    output.unlink()
        image = root / "input" / Path(source).name
        if ((not submitted or result and result.state in ("verified", "failed", "cancelled"))
                and image.is_file() and image.resolve() == image):
            image.unlink()


def _same_workload(left, right):
    keys = ("scenario", "fixture", "model", "system", "runtime", "gpu", "drivers")
    return all(left.get(k) == right.get(k) for k in keys) and left.get("fixture") is not None


def compare(baseline, candidate):
    """Only report compatible, successful trials with enough scored samples."""
    if not baseline or not candidate or not _same_workload(baseline, candidate):
        return None
    base, current = baseline["metrics"], candidate["metrics"]
    minimum = {"routes": 28, "chat": 9, "speech": 3, "video": 3}[baseline["scenario"]]
    if any(m["samples"] < minimum or m["passed"] != m["total"] or m.get("chainsPassed") != m.get("chainsTotal")
           or not m.get("p95Ms") for m in (base, current)):
        return None
    return {"p95BeforeMs": base["p95Ms"], "p95AfterMs": current["p95Ms"],
            "speedup": round(base["p95Ms"] / current["p95Ms"], 3)}


def compatible_profiles(baseline, candidate):
    if not baseline or not candidate or baseline["scenario"] != "routes" or candidate["scenario"] != "routes":
        return False
    comparison = compare(baseline, candidate)
    if not comparison or comparison["speedup"] <= 1:
        return False
    previous, proposed = baseline["config"], candidate["config"]
    changed = {key for key in previous.keys() | proposed.keys() if previous.get(key) != proposed.get(key)}
    return bool(changed and previous.keys() == proposed.keys() and changed <= _TUNABLE)


def _settings(studio):
    loaded = studio.loaded_instances()
    check(set(loaded) == {ORA} and loaded[ORA]["model"] == ORA, "Leave only Ora resident.")
    return loaded[ORA]


def _replace(studio, settings):
    active = studio.loaded_instances()
    check(not active or set(active) == {ORA}, "Leave only Ora resident.")
    if ORA in active:
        studio.unload_instance(ORA)
    studio.restore_instance(ORA, settings)
    check(_settings(studio) == settings, "LM Studio did not verify the requested profile.")


class PerformanceLab:
    def __init__(self, core):
        self.core = core
        self.queued = None
        previous = self.read()
        if previous["state"] in ("queued", "running"):
            self.save("interrupted", previous["scenario"])

    def read(self):
        try:
            previous = json.loads(self.core.pref(_KEY) or "{}")
        except ValueError:
            previous = {}
        if not isinstance(previous, dict):
            previous = {}
        runs = previous.get("runs")
        return {"state": previous.get("state", "idle"), "scenario": previous.get("scenario"),
                "runs": runs[:_MAX_RUNS] if isinstance(runs, list) else []}

    def save(self, state, scenario, receipt=None):
        previous = self.read()
        runs = previous["runs"]
        if receipt:
            runs = [receipt, *runs][:_MAX_RUNS]
        self.core.persist(_KEY, json.dumps({"state": state, "scenario": scenario, "runs": runs}))

    def view(self, session, pc, project):
        core = self.core
        if pc:
            project_spaces.require_current(core, session, "owner", session.get("_version", 0))
        else:
            check(not core.offline and paired_allowed(core, session["id"]), "This benchmark summary is private.")
        state = self.read()
        if not pc:
            ready = state["runs"][0] if state["runs"] else None
            return {"state": state["state"], "recent": {k: ready[k] for k in ("scenario", "completed", "metrics")}
                    if ready else None, "manage": False}
        recent = state["runs"][0] if state["runs"] else None
        baseline = next((row for row in state["runs"][1:] if recent and _same_workload(row, recent)), None)
        managed = getattr(core.studio, "manage_ora", True)
        return state | {"manage": not core.offline, "comparison": compare(baseline, recent),
                        "metricLabel": SCENARIOS[recent["scenario"]].metric if recent else None,
                        "canApply": not core.offline and not managed and compatible_profiles(baseline, recent),
                        "canRestore": not core.offline and not managed and bool(core.pref(_RESTORE)),
                        "scenarios": {name: spec.label for name, spec in SCENARIOS.items()}}

    def _change_profile(self, session, op):
        core = self.core
        from source_improvements import _foreground

        def authorize():
            project_spaces.require_current(core, session, "owner", session.get("_version", 0))
            check(not _foreground(core) and studio.active is None and not core.gpu.status()["waiting"],
                  "Wait for current Relay work before changing the profile.")

        studio = core.studio
        check(isinstance(studio, Studio) and studio.primary_model == ORA and not studio.manage_ora,
              "The standard Ora launcher manages its own profile. Keep the current settings.")
        with core.gpu.reserve("performance-profile", "apply measured profile", blocking=False,
                              cancelled=core.stopping.is_set):
            with core.lock:
                authorize()
                if op == "apply":
                    runs = self.read()["runs"]
                    candidate = runs[0] if runs else None
                    baseline = next((row for row in runs[1:] if candidate and _same_workload(row, candidate)), None)
                    check(compatible_profiles(baseline, candidate) and not core.pref(_RESTORE),
                          "No faster compatible measured profile is available.")
                    prior = {"model": ORA, **baseline["config"]}
                    after = {"model": ORA, **candidate["config"]}
                else:
                    recovery = json.loads(core.pref(_RESTORE) or "{}")
                    check(recovery, "There is no measured profile to restore.")
                    prior, after = recovery["applied"], recovery["previous"]
            check(_settings(studio) == prior, "The active model settings changed. Run a fresh comparison.")
            with core.lock:
                authorize()
                if op == "apply":
                    recovery = {"applied": after, "previous": prior}
                    core.persist(_RESTORE, json.dumps(recovery))
            try:
                _replace(studio, after)
                with core.lock:
                    authorize()
                    if op == "restore":
                        core.persist(_RESTORE, "")
            except (OSError, ValueError, RuntimeError):
                _replace(studio, prior)
                if op == "apply":
                    core.persist(_RESTORE, "")
                raise ValueError("The proposed settings could not be verified. The previous profile was restored.") from None

    def dispatch(self, session, pc, project, data):
        core = self.core
        if data in ({"op": "apply"}, {"op": "restore"}):
            check(pc and not core.offline and project == "owner", "Change profiles from Personal on the PC.")
            self._change_profile(session, data["op"])
            return self.view(session, pc, project)
        with core.lock:
            if data == {"op": "status"}:
                return self.view(session, pc, project)
            check(pc and not core.offline and project == "owner" and not core.stopping.is_set(),
                  "Run or share benchmarks from Personal on the PC.")
            project_spaces.require_current(core, session, "owner", session.get("_version", 0))
            op = data.get("op")
            if op == "run":
                kind = data.get("scenario")
                check(data.keys() == {"op", "scenario"} and isinstance(kind, str) and kind in SCENARIOS,
                      "Choose a fixed benchmark.")
                shadow = core.shadow_eval
                check(not shadow.task and not shadow.queued and self.queued is None,
                      "A benchmark is already waiting or running.")
                check(core.studio.primary_model == ORA, "Start the resident Ora model before benchmarking.")
                self.queued = (dict(id=session["id"], _version=session.get("_version", 0)), kind, monotonic())
                self.save("queued", kind)
                core.wake.set()
            elif op == "cancel":
                check(data.keys() == {"op"} and self.read()["state"] in ("queued", "running"),
                      "No Lab benchmark is active.")
                if self.queued:
                    self.queued = None
                    self.save("cancelled", self.read()["scenario"])
                else:
                    core.shadow_eval.stop.set()
            else:
                identifier = data.get("id")
                check(op in ("share", "unshare") and data.keys() == {"op", "id"} and
                      type(identifier) is str and active_paired_session(core, identifier),
                      "Choose an active paired browser.")
                if op == "share":
                    core.sql("INSERT OR IGNORE INTO paired_performance VALUES(?)", identifier)
                else:
                    core.sql("DELETE FROM paired_performance WHERE session_id=?", identifier)
            return self.view(session, pc, project)

    def run(self, actor, kind, queued_at, cancelled):
        core = self.core
        started = monotonic()

        def stop():
            return cancelled() or monotonic() - started >= SCENARIOS[kind].timeout

        try:
            with core.gpu.reserve("performance-lab", kind, idle=True, blocking=False, cancelled=stop) as lease:
                with core.lock:
                    if lease.cancelled():
                        raise Cancelled()
                    project_spaces.require_current(core, actor, "owner", actor["_version"])
                    self.save("running", kind)
                wait = round((monotonic()-queued_at)*1000)
                loaded = core.studio.loaded_instances()
                check(set(loaded) == {ORA} and loaded[ORA]["model"] == ORA, "Leave only Ora resident.")
                config = {key: value for key, value in loaded[ORA].items()
                          if key in _OPTIONS and type(value) in (bool, int)}
                runtime = _runtime()
                with samples() as counters:
                    if kind in ("routes", "chat"):
                        client = Studio(core.studio.port)
                        client.token = core.studio.token
                        client.primary_model = ORA
                        client.primary_profile = dict(core.studio.primary_profile)
                        client.hardware_limits = core.studio.hardware_limits
                        client.ora_cold_route = False
                        if kind == "routes":
                            fixture, metrics = route_sample(client, lease.cancelled)
                        else:
                            from task_planning import _watch

                            with _watch(client, lease.cancelled, started + SCENARIOS[kind].timeout):
                                fixture, metrics = chat_sample(client, lease.cancelled)
                    elif kind == "speech":
                        fixture, metrics = speech_sample(core, lease.cancelled)
                    else:
                        fixture, metrics = video_sample(core, lease.cancelled)
                if lease.cancelled():
                    raise Cancelled()
                check(set(core.studio.loaded_instances()) == {ORA}, "Resident model readiness changed.")
                receipt = {"scenario": kind, "fixture": fixture, "model": ORA, "config": config,
                           "system": platform.platform(), "runtime": runtime, "completed": time(), "queueMs": wait,
                           "metrics": metrics, **_telemetry(counters)}
                with core.lock:
                    if lease.cancelled():
                        raise Cancelled()
                    project_spaces.require_current(core, actor, "owner", actor["_version"])
                    self.save("complete", kind, receipt)
        except (Busy, Cancelled, Stopped):
            with core.lock:
                if not core.stopping.is_set():
                    self.save("cancelled", kind)
        except (OSError, RuntimeError, ValueError):
            with core.lock:
                if not core.stopping.is_set():
                    self.save("interrupted" if stop() else "unavailable", kind)
