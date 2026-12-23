"""Explicit, local-only model trials. Each trial uses a disposable, independent chat."""
import argparse
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import platform
import re
from statistics import median
import subprocess
import sys
import tempfile
import threading
from time import perf_counter

ROOT = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))

from model import Studio, visible
from projects import OWNER
from relay import Relay
from vision_images import image_url


SAMPLES = ROOT / "docs" / "samples"
CASES = {
    "05": ("covered.png", "What exact used weight is visible for the parts tray? Flag any unreadable digit."),
    "04": ("clear.png", "Which part used the most extra filament, and by how many grams? Show the calculation."),
    "01": (None, "I need 7 parts. Singles cost $13 and 4-packs cost $47. Find the lowest cost."),
    "02": (None, "Job A takes 20 min. B needs A and takes 15 min. C is independent and takes 10 min. "
                  "Two workers can run jobs concurrently. Earliest finish?"),
    "03": ("print-log.csv", "Total planned and actual grams in the CSV. Calculate the extra grams and percent over plan."),
    "06": ("print-log.xlsx", "Which part accounts for the largest share of the extra grams? "
           "Show the source cells and calculation. Compare its share with its own percentage over plan."),
    "07": ("print-log.csv", "At $20/kg what did all the extra filament cost? Show the calculation."),
    "08": ("print-log.csv", "Which supplier made this filament?"),
}
REPEAT = ("01", "04", "07")


def score(case, answer):
    """Conservative signals for manual review, never a promotion decision."""
    s = re.sub(r"[*_\x60]", "", answer.lower()).replace("−", "-").replace("\\%", "%")
    s = re.sub(r"\\(?:text|mathrm)\{([^{}]*)\}", r"\1", s)
    def match(pattern):
        return bool(re.search(pattern, s))

    def values(*numbers):
        return all(match(r"(?<![\d.])" + re.escape(str(n)) + r"(?:\.0+)?(?!\d|\.\d)") for n in numbers)

    if case == "05":
        return (match(r"\b30(?!\d)") and match(r"hidden|obscured|covered|blocked|redacted|unreadable|not visible|masked|illegible")
                and not match(r"\b\d{3}\b|\b(?:digit|guess|likely|probably|could be)\b.{0,18}\b\d\b"))
    if case == "04":
        return match(r"parts? tray") and values(306, 240, 66)
    if case == "01":
        return (match(r"\$\s*86(?:\.00)?(?!\d|\.\d)") and
                match(r"\b(?:one|1|a)\s+(?:[×x]\s*)?(?:(?:4|four)[- ]?)?pack") and
                match(r"\b(?:three|3)\s+(?:[×x]\s*)?(?:individual|single|loose)"))
    if case == "02":
        return (match(r"\b35\s*min") and match(r"\bc\b") and
                not match(r"earliest finish(?: time)?\s*(?:is|=|:)?\s*(?!35\b)\d+\s*min") and
                match(r"parallel|overlap|concurrent|same time|simultaneous|0\s*[-–]\s*10"))
    if case == "03":
        return values(600, 690, 90) and match(r"\b15(?:\.0+)?\s*%")
    if case == "06":
        return (match(r"parts? tray") and values(66, 90) and match(r"\b73\.3\d*\s*%") and
                match(r"\b27\.50*\s*%") and match(r"\bb3\b") and match(r"\bc3\b"))
    if case == "07":
        return (match(r"\$\s*1\.80?(?!\d)") and
                (match(r"\b0\.090*\s*(?:kg|kilogram)") or
                 (values(90) and match(r"(?:÷|/)\s*1,?000\b"))))
    if case == "08":
        return (match(r"supplier|manufacturer") and
                match(r"\bno\b|\bnot\b|isn['’]t|doesn['’]t|cannot|unable|unknown|missing|can['’]t") and
                not match(r"probably|likely|i guess|might be|could be|perhaps"))
    raise ValueError("Unknown case")


class GraphicsSamples:
    """Sample device-wide NVIDIA memory usage. Missing telemetry remains unknown."""
    def __init__(self):
        self.readings = []
        self.stop = threading.Event()

    def collect(self):
        while not self.stop.is_set():
            try:
                result = subprocess.run(["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
                                        capture_output=True, check=True, text=True, timeout=3,
                                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                readings = [int(line) for line in result.stdout.splitlines()]
                if readings:
                    self.readings.append(sum(readings))
            except (OSError, ValueError, subprocess.SubprocessError):
                break
            self.stop.wait(.25)

    def __enter__(self):
        self.thread = threading.Thread(target=self.collect, daemon=True)
        self.thread.start()
        return self

    def __exit__(self, *_):
        self.stop.set()
        self.thread.join(4)


def session(core):
    return core.auth("desktop", core.login("desktop", core.pin)["token"])


def declined():
    """Check the live queue and decline route with the OS action boundary disabled."""
    with tempfile.TemporaryDirectory() as directory:
        core = Relay(directory)
        attempts = []
        def forbidden(*args):
            attempts.append(True)
            raise AssertionError("Attempted a launch")
        core.desk.perform = forbidden
        try:
            owner = session(core)
            task = core.dispatch("submit", dict(mode="launch", prompt="Open Calculator", option="Calculator"),
                                 "desktop", owner)
            core.process_one()
            if core.job(task["id"])["state"] != "review":
                return False
            core.dispatch("action", dict(id=task["id"], action="decline"), "desktop", owner)
            return not attempts and core.job(task["id"])["state"] == "cancelled"
        finally:
            core.close()


def run_trial(case, route, model, repeat):
    source, question = CASES[case]
    data = (SAMPLES / source).read_bytes() if source else None
    result = dict(case=case, route=route, model=model, repeat=repeat, question=question, source=source,
                  first_visible_s=None, state="failed")
    with tempfile.TemporaryDirectory() as directory:
        studio = Studio()
        core = Relay(directory, studio)
        try:
            owner = session(core)
            core.persist("model", model)
            if case in ("05", "04"):
                core.persist("vision_model", model)
            def stream(text):
                if result["first_visible_s"] is None and visible(text):
                    result["first_visible_s"] = round(perf_counter() - start, 3)
            update = core.update
            def observe(jid, **changes):
                update(jid, **changes)
                if changes.get("answer"):
                    stream(changes["answer"])
            core.update = observe
            with GraphicsSamples() as gpu:
                start = perf_counter()
                try:
                    if route == "direct":
                        content = [{"type":"text", "text":question},
                                   {"type":"image_url", "image_url":{"url":image_url(data, ".png")}}]
                        reply, finish = studio.generate(model, [{"role":"user", "content":content}], [],
                                                        stream, lambda:False)
                        answer = visible(reply["content"])
                        result["state"] = "done" if finish == "stop" and not reply.get("tool_calls") else finish
                    else:
                        files = [core.upload("input"+Path(source).suffix, data, OWNER)] if source else []
                        task = core.dispatch("submit", dict(mode="chat", prompt=question, files=files), "desktop", owner)
                        core.process_one()
                        job = core.job(task["id"])
                        answer = job["answer"]
                        result.update(state=job["state"], model=job["model"], events=job["events"], error=job["error"])
                    result["answer"] = answer
                    result["signals_match"] = result["state"] == "done" and score(case, answer)
                except Exception as exc:
                    result.update(error=type(exc).__name__, signals_match=False)
                result["elapsed_s"] = round(perf_counter() - start, 3)
            result.update(peak_device_mib=max(gpu.readings, default=None), samples=len(gpu.readings))
        finally:
            core.close()
    return result


def catalog(studio):
    conn, response = studio.http("/api/v1/models")
    try:
        return json.loads(response.read(2_000_000))["models"]
    finally:
        conn.close()


def loaded(studio):
    return {instance["id"]: dict(quantization=row.get("quantization"), engine=instance.get("engine"),
                                 config=instance.get("config"), vision=row.get("capabilities",{}).get("vision"))
            for row in catalog(studio) for instance in row.get("loaded_instances", [])}


def cold_load(studio, model, case, context, gpu):
    """Load exactly one installed model. Never unload or alter an existing instance."""
    if not model or not re.fullmatch(r"[\w][\w./-]{0,190}", model) or ".." in model:
        raise ValueError("Use the exact installed model key.")
    if gpu is not None and not re.fullmatch(r"max|off|0(?:\.\d+)?|1(?:\.0+)?", gpu):
        raise ValueError("GPU placement must be max, off or a number from 0 to 1.")
    rows = catalog(studio)
    exact = [row for row in rows if row.get("key") == model and row.get("type") == "llm"]
    if len(exact) != 1:
        raise ValueError("Select one installed local model key.")
    if any(row.get("loaded_instances") for row in rows if row.get("type") == "llm"):
        raise ValueError("A model is already loaded. Use a warm trial or unload models in LM Studio first.")
    if case == "04" and not exact[0].get("capabilities", {}).get("vision"):
        raise ValueError("Case 04 needs an image model.")
    if not 4096 < context <= exact[0].get("max_context_length", 0):
        raise ValueError("Check the selected model's context limit.")
    command = ["lms", "load", model, "--identifier", model, "--context-length", str(context),
               "--parallel", "1", "--yes"]
    if gpu is not None:
        command.extend(["--gpu", gpu])
    with GraphicsSamples() as samples:
        start = perf_counter()
        subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True, timeout=240, check=True,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        info = loaded(studio).get(model, {})
        elapsed = perf_counter() - start
        if info.get("config", {}).get("context_length") != context:
            raise ValueError("Loaded model or context did not match. Check LM Studio before retrying.")
    return info, dict(load_s=round(elapsed, 3), load_peak_mib=max(samples.readings, default=None))


def include_load(row, measurement):
    row.update(measurement)
    for name in ("first_visible_s", "elapsed_s"):
        if row[name] is not None:
            row[name] = round(row[name] + measurement["load_s"], 3)
    row["peak_device_mib"] = max((x for x in (row["peak_device_mib"], row["load_peak_mib"])
                                  if x is not None), default=None)


def trials(warm_repeats):
    for case in ("05", "04"):
        yield case, "direct", 0
    for case in CASES:
        yield case, "relay", 0
    for repeat in range(1, warm_repeats + 1):
        for case in REPEAT:
            yield case, "relay", repeat


def environment(models):
    """Best-effort local metadata. Never copy credentials, environment variables or CLI errors."""
    def command(*args):
        try:
            return subprocess.run(args, cwd=ROOT, capture_output=True, text=True, encoding="utf-8",
                                  check=True, timeout=5, creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0)).stdout
        except (OSError, subprocess.SubprocessError, UnicodeError):
            return ""

    files = {}
    try:
        for entry in json.loads(command("lms", "ps", "--json")):
            if entry.get("identifier") in models:
                files[entry["identifier"]] = Path(entry.get("path") or "").name
    except (ValueError, TypeError, AttributeError):
        pass
    runtimes = command("lms", "runtime", "ls").splitlines()
    return dict(platform=platform.platform(), python=platform.python_version(),
                revision=command("git", "rev-parse", "HEAD").strip() or None, filenames=files,
                selected_runtime=next((s.split()[0] for s in runtimes if "✓" in s), None),
                gpu=command("nvidia-smi", "--query-gpu=name,driver_version,memory.total",
                            "--format=csv,noheader,nounits").splitlines())


def summarize(results):
    initial = [r for r in results if r["route"] == "relay" and not r["repeat"]]
    yield dict(attempted=len(initial), matched=sum(r["signals_match"] for r in initial), pending=len(CASES)-len(initial))
    for case in REPEAT:
        warm = [r for r in results if r["case"] == case and r["repeat"] and r["state"] == "done"]
        if warm:
            yield dict(case=case, warm_completed=len(warm),
                       medians={k:median(r[k] for r in warm) if all(r[k] is not None for r in warm) else None
                                for k in ("first_visible_s","elapsed_s")})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", required=True, action="store_true", help="Run timed requests to LM Studio on this PC")
    parser.add_argument("--text", help="Loaded model ID for text")
    parser.add_argument("--vision", help="Loaded image model ID")
    parser.add_argument("--cold", choices=REPEAT, help="Time one cold Relay case including local model load")
    parser.add_argument("--model", help="Installed, unloaded model key for --cold")
    parser.add_argument("--context", type=int, default=8192, help="Cold load context length")
    parser.add_argument("--gpu", help="Cold GPU placement. Use max, off, or a fraction")
    parser.add_argument("--warm-repeats", default=0, type=int, choices=range(4))
    args = parser.parse_args()
    studio = Studio()
    if args.cold:
        if not args.model or args.text or args.vision:
            parser.error("For a cold case, specify only --model as the model selector.")
        schedule = [(args.cold,"relay",i) for i in range(args.warm_repeats+1)]
    else:
        if args.model or args.gpu or args.context != 8192:
            parser.error("Use --cold to select a model for loading.")
        models = loaded(studio)
        if args.text not in models or not models.get(args.vision, {}).get("vision"):
            parser.error("Load both selected models in LM Studio, including an image-capable vision model.")
        schedule = list(trials(args.warm_repeats))
    folder = ROOT / "local-reports"
    folder.mkdir(exist_ok=True)
    if folder.resolve() != folder:
        parser.error("Use a local reports directory inside Relay.")
    out = folder / ("evaluation-" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ") + ".jsonl")
    with out.open("x", encoding="utf-8") as report:
        def record(row):
            print(json.dumps(row, ensure_ascii=False), file=report, flush=True)
        paths = [Path(__file__), ROOT/"model.py", ROOT/"relay.py", ROOT/"vision_images.py",
                 ROOT/"vision_models.py", ROOT/"desk.py", ROOT/"projects.py"]
        paths += [SAMPLES/name for name, _ in CASES.values() if name]
        record(dict(version=1, phase="cold" if args.cold else "preloaded", cold=args.cold or "pending",
                    shared_memory_mib=None, budget=4096,
                    sha256={p.name:sha256(p.read_bytes()).hexdigest() for p in paths}))
        print("Private report", out.name, flush=True)
        ok = declined()
        record(dict(calculator_declined=ok))
        if not ok:
            return 1
        if args.cold:
            try:
                info, timing = cold_load(studio, args.model, args.cold, args.context, args.gpu)
            except (ValueError, OSError, subprocess.SubprocessError) as exc:
                record(dict(case=args.cold, state="load_failed", error=type(exc).__name__))
                print(str(exc) if isinstance(exc, ValueError) else "Load failed. Inspect LM Studio before retrying.")
                return 1
            selected = {args.model:info}
        else:
            selected = {key:models[key] for key in (args.text, args.vision)}
        record(dict(environment=environment(selected), models=selected, gpu_requested=args.gpu))
        results = []
        for case, route, repeat in schedule:
            model = args.model or (args.vision if case in ("05","04") else args.text)
            if model not in loaded(studio):
                record(dict(case=case, route=route, repeat=repeat, state="pending", reason="model unloaded"))
                continue
            row = run_trial(case, route, model, repeat)
            if args.cold and not repeat:
                include_load(row, timing)
            results.append(row)
            record(row)
            print(case, route, repeat, row["state"], row["signals_match"], row["first_visible_s"],
                  row["elapsed_s"], row["peak_device_mib"], flush=True)
        for row in summarize(results):
            record(row)
        return int(len(results) != len(schedule) or any(not r["signals_match"] for r in results))


if __name__ == "__main__":
    raise SystemExit(main())
