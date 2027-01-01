"""Exercise Relay with simulated services. Never publish logs or test inputs."""
from collections import Counter
from contextlib import chdir, contextmanager, redirect_stderr, redirect_stdout
from datetime import datetime
from hashlib import sha256
from importlib import metadata
import io
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
from time import perf_counter, perf_counter_ns
import unittest
from uuid import uuid4

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def test_ids(suite):
    """Capture IDs before unittest replaces executed tests with None."""
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            yield from test_ids(item)
        else:
            yield item.id()


class Checks(unittest.TestResult):
    """Only record IDs and result codes, including fixture and subtest errors."""
    def __init__(self):
        super().__init__()
        self.passed = []

    def addSuccess(self, test):
        super().addSuccess(test)
        self.passed.append((test.id(), "PASS"))

    def outcomes(self):
        yield from self.passed
        for group, status in ((self.errors, "ERROR"), (self.failures, "FAIL"),
                              (self.skipped, "SKIP"), (self.expectedFailures, "EXPECTED FAILURE")):
            for case, _ in group:
                yield getattr(case, "test_case", case).id(), status
        for case in self.unexpectedSuccesses:
            yield case.id(), "UNEXPECTED SUCCESS"


def summarize(required_ids, discovered_ids, outcomes):
    """Require a matching, unique successful execution for every discovered case."""
    required, discovered = Counter(required_ids), Counter(discovered_ids)
    observed = Counter()
    results = {}
    for name, status in outcomes:
        observed[name] += 1
        results[name] = status
    missing = set(required) - set(discovered)
    duplicates = {n for counts in (required, discovered) for n, count in counts.items() if count > 1}
    incomplete = {n for n in set(discovered) | set(observed) if observed[n] != discovered[n]}
    passed = sum(results.get(n) == "PASS" for n in discovered.keys() - duplicates - incomplete)
    total = len(set(discovered) | set(required))
    ok = bool(required and discovered and not duplicates and not incomplete and passed == total)
    return dict(ok=ok, passed=passed, total=total, missing=missing, duplicates=duplicates,
                incomplete=incomplete, results=results)


def emit_python_timing(required, names, result, discovery_ns, execution_ns):
    """Summarize existing unittest durations without emitting raw test labels."""
    static_ids = {name for name in required if len(name) <= 160 and
                  re.fullmatch(r"tests(?:\.[A-Za-z_][A-Za-z_0-9]*)+\.test_[A-Za-z_0-9]+", name)}
    static_modules = {name.rsplit(".", 2)[0] for name in static_ids}
    discovered = Counter(names)
    durations = {}
    duplicates = set()
    for label, seconds in getattr(result, "collectedDurations", ()):
        if not isinstance(label, str) or len(label) > 322 or not 0 <= seconds < 10**8:
            continue
        method, separator, rest = label.partition(" (")
        if not separator or not rest.endswith(")"):
            continue
        test_id = rest[:-1]
        module, _, actual_method = test_id.rsplit(".", 2) if test_id.count(".") >= 2 else ("", "", "")
        if (method != actual_method or module not in static_modules or discovered[test_id] != 1
                or not re.fullmatch(r"tests(?:\.[A-Za-z_][A-Za-z_0-9]*)+\.test_[A-Za-z_0-9]+", test_id)):
            continue
        if test_id in durations:
            duplicates.add(test_id)
        durations[test_id] = int(seconds * 10**9)
    modules = Counter()
    tests = {}
    for test_id, ns in durations.items():
        if test_id in duplicates:
            continue
        modules[test_id.rsplit(".", 2)[0]] += ns
        if test_id in static_ids:
            tests[test_id] = ns

    def slowest(items):
        return [[label, ns // 1_000_000] for label, ns in
                sorted(items.items(), key=lambda item: (-item[1], item[0]))[:10]]

    covered = sum(modules.values())
    payload = dict(event="relay_python_slow_tests_v1", discovery_ms=discovery_ns // 1_000_000,
                   execution_ms=execution_ns // 1_000_000, discovered_cases=len(names),
                   timed_cases=len(durations) - len(duplicates), covered_case_ms=covered // 1_000_000,
                   unattributed_ms=(execution_ns - covered) // 1_000_000 if covered <= execution_ns else None,
                   slow_modules=slowest(modules), slow_tests=slowest(tests))
    print(json.dumps(payload, separators=(",", ":")), flush=True)


def run_python(required):
    diagnose = os.getenv("RELAY_CHECK_PYTHON_TIMINGS") == "1"

    @contextmanager
    def optional_clock():
        nonlocal diagnose
        try:
            yield
        except Exception:
            diagnose = False

    loader = unittest.TestLoader()
    with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
        if diagnose:
            with optional_clock():
                start = perf_counter_ns()
        suite = loader.discover(str(ROOT / "tests"), top_level_dir=str(ROOT))
        if diagnose:
            with optional_clock():
                discovery_ns = perf_counter_ns() - start
        names = list(test_ids(suite))
        result = Checks()
        if diagnose:
            with optional_clock():
                start = perf_counter_ns()
        suite.run(result)
        if diagnose:
            with optional_clock():
                execution_ns = perf_counter_ns() - start
    summary = summarize(required, names, result.outcomes())
    if loader.errors or not result.wasSuccessful() or len(names) != result.testsRun:
        summary["ok"] = False
    if diagnose:
        try:
            emit_python_timing(required, names, result, discovery_ns, execution_ns)
        except Exception:
            pass  # Optional diagnostics never decide the check result.
    return summary


def python_failure_ids(result):
    """Report static unittest identifiers without leaking tracebacks or parameter values."""
    failed = set(result["incomplete"]) | set(result["duplicates"]) | set(result["missing"])
    outcomes = result["results"]
    failed.update(name for name, status in outcomes.items() if status != "PASS")
    return [(name, outcomes.get(name, "MISSING")) for name in sorted(failed)
            if re.fullmatch(r"tests(?:\.[A-Za-z_][A-Za-z_0-9]*){2,}", name)]


def run_command(args):
    return subprocess.run(args, check=False, cwd=ROOT, stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                          timeout=120, text=True, encoding="utf-8", errors="replace")


def run_node(required):
    node = shutil.which("node")
    files = sorted((ROOT / "tests").rglob("test*.js"))
    if not node or not files:
        summary = summarize(required, [], [])
        summary["note"] = "Node.js unavailable." if not node else "No Node tests discovered."
        return summary
    try:
        proc = run_command([node, "--test", "--test-reporter=tap", *map(str, files)])
    except (OSError, subprocess.TimeoutExpired):
        return dict(summarize(required, [], []), note="Node tests could not start or timed out.")
    outcomes = []
    for line in proc.stdout.splitlines():
        match = re.fullmatch(r"(not ok|ok) \d+ - (.+?)(?:\s+# (SKIP|TODO)\b.*)?", line)
        if match:
            status, title, skipped = match.groups()
            outcomes.append((title, skipped or ("PASS" if status == "ok" else "FAIL")))
    summary = summarize(required, [name for name, _ in outcomes], outcomes)
    if proc.returncode or not re.search(rf"^# pass {len(outcomes)}$", proc.stdout, re.M):
        summary["ok"] = False
    return summary


def dependencies():
    """Read version constraints locally and run pip's installed-package check."""
    try:
        from packaging.requirements import Requirement
    except ImportError:
        try:
            from pip._vendor.packaging.requirements import Requirement
        except ImportError:
            return False, []
    packages = []
    for raw in (ROOT / "requirements.txt").read_text(encoding="utf-8-sig").splitlines():
        line = raw.partition("#")[0].strip()
        if not line:
            continue
        req = Requirement(line)
        if req.marker and not req.marker.evaluate():
            continue
        try:
            version = metadata.version(req.name)
            ready = req.specifier.contains(version)
        except metadata.PackageNotFoundError:
            version, ready = "missing", False
        packages.append((req.name, version, ready))
    try:
        status = run_command([sys.executable, "-E", "-s", "-B", "-m", "pip", "--isolated",
                              "--disable-pip-version-check", "check"]).returncode
    except (OSError, subprocess.TimeoutExpired):
        status = 1
    return bool(packages and not status and all(p[-1] for p in packages)), packages


def revision():
    """Fingerprint the actual working files even outside a Git checkout."""
    digest = sha256()
    for directory in ("", "noca_win", "web", "tools", "tests"):
        for path in sorted((ROOT / directory).glob("*")):
            if path.is_file() and (path.suffix.lower() in {".py", ".cmd", ".js", ".css", ".html"}
                                   or path.name in {"requirements.txt", "required_tests.json", "voice_en.txt"}):
                digest.update(path.relative_to(ROOT).as_posix().encode("utf-8") + b"\0")
                digest.update(sha256(path.read_bytes()).digest())
    return digest.hexdigest()[:16]


def git_revision():
    """The checkout can be a source archive or a working copy with local edits."""
    git = shutil.which("git")
    if git and (ROOT / ".git").exists():
        try:
            proc = run_command([git, "rev-parse", "--short=12", "--verify", "HEAD"])
            commit = proc.stdout.strip()
            if proc.returncode == 0 and re.fullmatch("[a-f0-9]{12,64}", commit):
                return commit
        except (OSError, subprocess.TimeoutExpired):
            pass
    return "unavailable"


def render_report(summary, environment, template):
    """Insert safe counts and version information into the reviewed patch template."""
    if any(field not in template for field in ("# Relay patch report", "## Checks", "## Learning check",
                                               "## Decision", "rollback steps")):
        raise ValueError("Incomplete patch template")
    ok = all(group["ok"] for group in summary.values()) and environment["deps_ok"]
    lines = [
        "## Simulated checks", "",
        f"**{'PASS' if ok else 'REVIEW'}**  ",
        f"Run {environment['date']} on {platform.system()} with Python {platform.python_version()}  ",
        f"Source fingerprint `{environment['revision']}`"
        f" · {environment['seconds']:.2f} seconds", "",
        f"Git revision {environment.get('commit', 'unavailable')}", "",
        "Live Windows actions, model quality, GPU performance and disconnected startup remain pending.",
        "Keep the original report private. Publish only a reviewed summary.", "",
        "| Suite | Passed | Required cases missing | Duplicate IDs | Incomplete results | Status |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for suite, group in summary.items():
        lines.append(f"| {suite} | {group['passed']}/{group['total']} | {len(group['missing'])} | "
                     f"{len(group['duplicates'])} | {len(group['incomplete'])} | "
                     f"{'PASS' if group['ok'] else 'REVIEW'} |")
    if not ok:
        lines.extend(["", "Check required tests and the installed environment. Run failed suites locally for details."])
        for suite, group in summary.items():
            if group.get("note"):
                lines.append(f"- {suite} — {group['note']}")
            counts = Counter(group["results"].values())
            for kind in ("SKIP", "TODO", "ERROR", "FAIL", "EXPECTED FAILURE", "UNEXPECTED SUCCESS"):
                if counts[kind]:
                    lines.append(f"- {suite} {kind} × {counts[kind]}")
    lines.extend(["", "### Dependency readiness", "",
                  "Version constraints and pip check " + ("passed." if environment["deps_ok"] else "need review."),
                  "", "| Package | Installed | Required version met |", "| --- | --- | --- |"])
    for name, version, ready in environment["packages"]:
        label = version if re.fullmatch(r"[a-zA-Z0-9+_.!-]+", version) else "unknown"
        lines.append(f"| {name} | {label} | {'Yes' if ready else 'No'} |")
    lines.extend(["", "## Change record", ""])
    header, _, fields = template.partition("\n")
    fields = fields.replace("Copy this template to a private location. Publish only a reviewed summary.", "")
    fields = fields.replace("](LEARNING.md)", "](../docs/LEARNING.md)")
    return header + "\n\n" + "\n".join(lines) + "\n" + fields.strip() + "\n"


def write_report(report, date):
    folder = ROOT / "local-reports"
    if folder.is_symlink() or folder.resolve() != folder:
        raise OSError("Unsafe report location")
    folder.mkdir(exist_ok=True)
    path = folder / f"Relay-{date:%Y%m%d-%H%M%S}-{uuid4().hex[:12]}.md"
    with path.open("x", encoding="utf-8") as handle:
        handle.write(report)
    return path


def main():
    print("Checking Relay with simulated services and local packages.", flush=True)
    date = datetime.now().astimezone()
    start = perf_counter()
    phases = dict(dependencies_ms=None, python_ms=None, node_ms=None)

    def timed(key, action, *args):
        before = perf_counter_ns()
        try:
            return action(*args)
        finally:
            phases[key] = (perf_counter_ns() - before) // 1_000_000

    try:
        with chdir(ROOT):
            required = json.loads((ROOT / "tools/required_tests.json").read_text(encoding="utf-8-sig"))
            if not isinstance(required, dict) or any(
                not isinstance(required.get(s), list) or not all(isinstance(n, str) and n.strip()
                                                                 for n in required[s])
                for s in ("python", "node")
            ):
                raise ValueError("Invalid test manifest")
            template = (ROOT / "docs/PATCH_TEMPLATE.md").read_text(encoding="utf-8-sig")
            fingerprint, commit = revision(), git_revision()
            deps_ok, packages = timed("dependencies_ms", dependencies)
            summary = {"Python": timed("python_ms", run_python, required["python"]),
                       "Node": timed("node_ms", run_node, required["node"])}
            for suite, group in summary.items():
                status = "PASS" if group["ok"] else "REVIEW"
                print(f"{suite} {status} | {group['passed']}/{group['total']} passed | "
                      f"{len(group['missing'])} required IDs missing")
                if group.get("note"):
                    print(group["note"])
                if suite == "Python" and not group["ok"] and os.getenv("GITHUB_ACTIONS") == "true":
                    for name, outcome in python_failure_ids(group):
                        print(f"Python {outcome} | {name}")
            print("Dependencies", "PASS" if deps_ok else "REVIEW")
            environment = dict(date=date.isoformat(timespec="seconds"), revision=fingerprint, commit=commit,
                               seconds=perf_counter()-start, packages=packages, deps_ok=deps_ok)
            path = write_report(render_report(summary, environment, template), date)
    except (OSError, ValueError, ImportError, RuntimeError):
        print("INCOMPLETE. Check project files, test imports, local packages and report folder permissions.")
        return 2
    finally:
        try:
            print(json.dumps({"event": "relay_check_phases_v1", **phases}, separators=(",", ":")), flush=True)
        except (OSError, ValueError):
            pass  # Diagnostics must not override the check result.
    print("Saved in", path.relative_to(ROOT))
    if deps_ok and all(group["ok"] for group in summary.values()):
        return 0
    print("Review missing or failed checks locally with unittest discover -v and node --test.")
    return 1


if __name__ == "__main__":
    sys.exit(main())
