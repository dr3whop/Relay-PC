"""Compile or test selected Python sources in a fresh Windows AppContainer.

Test code and candidate code share a Python interpreter. A passing result is
feedback for review, never an authorization decision or proof of safety.
"""
from collections import Counter
from contextlib import ExitStack
from hashlib import sha256
import ctypes as C
import json
import keyword
import os
from pathlib import Path
import re
import secrets
import stat
import subprocess
import sys
from tempfile import TemporaryDirectory
import threading
import time
from zipfile import ZipFile

import code_worker
import ocr_worker as sandbox


_BUSY = threading.Lock()
_MAX_BYTES = 2 * 1024 * 1024
_MAX_CASE_BYTES = 8192
_MAX_CASE_ID = 512
_UNAVAILABLE = "The isolated Python trial could not be verified. No alternative runner was used."
_RESERVED = re.compile(r"(?:con|aux|nul|prn|com[0-9]|lpt[0-9]|__pycache__|__main__)", re.I)
_RUNTIME = {name.lower() for name in sys.stdlib_module_names} | {"__init__", "sitecustomize", "usercustomize"}


def validate_path(path):
    """Require an importable, relative Python module outside the runtime namespace."""
    message = "Use a relative Python path like helpers/maths.py without devices or standard library names."
    if type(path) is not str or len(path) > 180 or not path.isascii() or not path.endswith(".py"):
        raise ValueError(message)
    parts = path[:-3].split("/")
    if parts[0].lower() in _RUNTIME or any(
            not p.isidentifier() or keyword.iskeyword(p) or _RESERVED.fullmatch(p)
            or (p.lower() == "__init__" and p != "__init__") for p in parts):
        raise ValueError(message)
    return path


def package_initializers(paths):
    """Return initializer paths for the authorized caller to check within its grant."""
    if type(paths) not in (tuple, list) or len(paths) > 32:
        raise ValueError("Choose up to 32 selected Python paths.")
    packages = set()
    for path in paths:
        parents = validate_path(path).split("/")[:-1]
        packages.update("/".join(parents[:i]) + "/__init__.py" for i in range(1, len(parents) + 1))
    return tuple(sorted(packages))


def _sources(path, source, files, test, *, required_initializers=()):
    validate_path(path)
    if type(files) is not dict or len(files) >= 32 or type(test) is not str or (test and test not in files):
        raise ValueError("Choose up to 31 extra Python files, including the selected test.")
    selected, modules = {}, set()
    left = _MAX_BYTES
    for name, text in [(path, source), *files.items()]:
        validate_path(name)
        if type(text) is not str or len(text) > left or "\0" in text:
            raise ValueError("Choose Python text files totaling at most 2 MiB.")
        raw = text.encode("utf-8")
        left -= len(raw)
        if left < 0:
            raise ValueError("Choose Python text files totaling at most 2 MiB.")
        if not name.endswith("/__init__.py"):
            modules.add(name[:-3].lower())
        selected[name] = raw
    initializers = package_initializers(tuple(selected))
    packages = {name.removesuffix("/__init__.py").lower() for name in initializers}
    if (len({p.lower() for p in selected}) != len(files) + 1
            or len(packages) != len(initializers) or modules.intersection(packages)):
        raise ValueError("Choose distinct Python paths with consistent package names.")
    if (type(required_initializers) is not tuple or len(required_initializers) > len(initializers)
            or any(type(name) is not str or name not in initializers for name in required_initializers)):
        raise ValueError("Package initializers must belong to the selected Python paths.")
    if any(name not in selected for name in required_initializers):
        raise ValueError("Select the existing package initializer as a supporting file, or review the diff.")
    for name in initializers:
        selected.setdefault(name, b"")
    return selected


# A small pure-Python standard library for unittest and typical utility
# modules. Never stage site-packages, user paths, extra DLLs or entire trees.
_LIBRARY = """
__future__ _collections_abc _pydecimal _weakrefset abc argparse ast base64
bisect calendar collections/__init__ collections/abc contextlib contextvars
copy copyreg csv dataclasses datetime decimal difflib dis enum fnmatch fractions
functools genericpath gettext heapq importlib/__init__ importlib/_abc
importlib/machinery importlib/util inspect io ipaddress json/__init__
json/decoder json/encoder json/scanner keyword linecache locale numbers ntpath
opcode operator os pathlib posixpath pprint random re/__init__ re/_casefix
re/_compiler re/_constants re/_parser reprlib signal stat statistics string
struct textwrap token tokenize traceback types typing unittest/__init__
unittest/case unittest/loader unittest/main unittest/result unittest/runner
unittest/signals unittest/suite unittest/util urllib/__init__ urllib/parse
warnings weakref
""".split()


def _stage(root, sources):
    # No user path is ever created on the host. Package names are ZIP keys.
    library = Path(sys.base_prefix).resolve(strict=True) / "Lib"
    with ZipFile(root / "stdlib.zip", "x") as archive:
        for module in _LIBRARY:
            path = library / (module + ".py")
            info = path.lstat()
            if (not stat.S_ISREG(info.st_mode) or path.resolve(strict=True) != path
                    or info.st_size > 1024 * 1024 or getattr(info, "st_file_attributes", 0) & 1024):
                raise OSError(_UNAVAILABLE)
            archive.writestr(module + ".py", path.read_bytes())
    with ZipFile(root / "sources.zip", "x") as archive:
        for name, raw in sources.items():
            archive.writestr(name, raw)


# Fixed bootstrap. Untrusted modules load only after isolation and runtime
# checks. Ignore ordinary prints and keep test diagnostics separate from stdout.
_RUNNER = f"MAX_CASE_BYTES = {_MAX_CASE_BYTES}\nMAX_CASE_ID = {_MAX_CASE_ID}\n" + r"""
import sys
if not (sys.flags.isolated and sys.flags.no_site and sys.flags.dont_write_bytecode
        and len(sys.path) == 1 and sys.path[0].casefold() == sys.prefix.casefold() + '\\lib'):
    sys.exit(2)
sys.path.append("stdlib.zip")
import importlib, io, json, traceback, unittest, zipimport

class Discard(io.TextIOBase):
    def write(self, text):
        return len(text)

def module(path):
    return path[:-3].removesuffix('/__init__').replace('/', '.')

class CaseResult(unittest.TestResult):
    def __init__(self):
        super().__init__()
        self.case_ids = []
        self.case_bytes = 2
        self.completed = 0

    def _record(self, kind, test):
        if self.case_ids is None:
            return
        try:
            name = test.id()
        except Exception:
            self.case_ids = None
            return
        if type(name) is not str or not 0 < len(name) <= MAX_CASE_ID:
            self.case_ids = None
            return
        entry = [kind, name]
        self.case_bytes += len(json.dumps(entry)) + 2
        if self.case_bytes > MAX_CASE_BYTES:
            self.case_ids = None
        else:
            self.case_ids.append(entry)

    def startTest(self, test):
        super().startTest(test)
        self._record("case", test)

    def stopTest(self, test):
        super().stopTest(test)
        self.completed += 1

    def addSubTest(self, test, subtest, err):
        super().addSubTest(test, subtest, err)
        self._record("subtest", subtest)

def run(path, test, collect):
    compile(zipimport.zipimporter("sources.zip").get_data(path), path, "exec", dont_inherit=True)
    if not test:
        return True, 0, "Python syntax passed. No tests ran.", None
    sys.path.append("sources.zip")
    test_module = importlib.import_module(module(test))
    loader = unittest.defaultTestLoader
    suite = loader.loadTestsFromModule(test_module)
    planned = None
    if collect:
        try:
            planned = suite.countTestCases()
        except Exception:
            pass
    result = CaseResult() if collect else unittest.TestResult()
    suite.run(result)
    count = result.testsRun
    candidate = sys.modules.get(module(path))
    origin = getattr(candidate, '__file__', None)
    imported = type(origin) is str and origin.replace('\\', '/') == 'sources.zip/' + path
    cases = None
    if (collect and count and type(planned) is int and count == planned == result.completed
            and imported and not (loader.errors or result.shouldStop or result.errors or result.skipped
                                  or result.expectedFailures or result.unexpectedSuccesses)):
        cases = result.case_ids
    if result.failures or result.errors:
        return False, count, (result.failures or result.errors)[0][1], cases
    if not count:
        return False, 0, "No tests ran. Use a unittest.TestCase with test methods.", None
    if result.skipped or result.expectedFailures or not result.wasSuccessful():
        return False, count, "At least one test was skipped or had an unexpected result.", None
    if not imported:
        return False, count, "Tests must import the selected module.", None
    return True, count, "All selected tests passed.", cases

def main():
    key, path, test, collect = json.loads(sys.stdin.buffer.read(1024))
    out = sys.stdout.buffer
    sys.stdout = sys.stderr = Discard()
    try:
        passed, count, detail, cases = run(path, test, collect)
    except BaseException:
        passed, count, detail, cases = False, 0, traceback.format_exc(limit=-5), None
    frame = [key, passed, count, detail[-3000:], cases]
    raw = json.dumps(frame).encode("ascii")
    if len(raw) > 40000:
        frame[3] = detail[-2500:]
        raw = json.dumps(frame).encode("ascii")
    out.write(raw)
    out.flush()
main()
"""


def _isolated(sources, payload, cancelled):
    end = time.monotonic() + 10
    sandbox._deadline(end, cancelled)
    if os.name != "nt" or C.sizeof(sandbox.P) != 8:
        raise OSError(_UNAVAILABLE)
    k = C.WinDLL("kernel32", use_last_error=True)
    u = C.WinDLL("userenv", use_last_error=True)
    a = C.WinDLL("advapi32", use_last_error=True)
    api, check = sandbox._api, sandbox._check
    P, D = sandbox.P, sandbox.D
    with ExitStack() as resources:
        sid, identity = sandbox._identity(resources, k, u, a)
        root = Path(resources.enter_context(TemporaryDirectory(prefix="relay-trial-")))
        job = api(k, "CreateJobObjectW", P, P, sandbox.T)(None, None)
        check(job)
        resources.callback(api(k, "CloseHandle", D, P), job)
        # Keep the single-process, CPU, memory and kill-on-close limits. Also
        # block clipboard, desktop, external UI handles and system UI changes.
        set_info = api(k, "SetInformationJobObject", D, P, D, P, D)
        limits = code_worker._job_limits()
        check(set_info(job, 9, C.byref(limits), C.sizeof(limits)))
        ui = D(0xff)
        check(set_info(job, 4, C.byref(ui), C.sizeof(ui)))
        sandbox._temporary_paths(k, root, identity)
        command = code_worker._copy_runtime(root)[:-1] + [_RUNNER]
        _stage(root, sources)
        sandbox._grant(k, a, sandbox._system(k), sid, root, compiling=False)
        sandbox._deadline(end, cancelled)
        return sandbox._execute(k, job, sid, root, command, payload, end, cancelled, max_output=40000)


def _case_digest(cases, count):
    if (type(cases) is not list or not cases or any(
            type(entry) is not list or len(entry) != 2 or entry[0] not in ("case", "subtest")
            or type(entry[1]) is not str or not 0 < len(entry[1]) <= _MAX_CASE_ID for entry in cases)
            or sum(entry[0] == "case" for entry in cases) != count):
        raise ValueError
    canonical = json.dumps(sorted(cases)).encode("ascii")
    if len(canonical) > _MAX_CASE_BYTES:
        raise ValueError
    return sha256(canonical).hexdigest()


def _additional_subtests(before, after):
    baseline, candidate = Counter(before), Counter(after)
    extra = candidate.keys() - baseline.keys()
    return (bool(extra) and all(kind == "subtest" for kind, _ in extra)
            and all(candidate[entry] == count for entry, count in baseline.items()))


def check_candidate(path, source, files, test, *, cancelled=None, required_initializers=(),
                    collect_case_digest=False, expected_case_digest=None,
                    collect_case_evidence=False, expected_case_evidence=None):
    """Check selected sources, optionally collecting or matching executed unittest IDs.

    The caller supplies initializer paths discovered under its existing grant.
    A collected digest is None if the worker cannot establish case identity.
    Optional evidence carries only hashed IDs. New subtests may qualify for review.
    """
    if type(collect_case_digest) is not bool or (expected_case_digest is not None and (
            not test or type(expected_case_digest) is not str
            or not re.fullmatch("[0-9a-f]{64}", expected_case_digest))):
        raise ValueError("Use a valid baseline test identity with a selected test file.")
    if type(collect_case_evidence) is not bool or (expected_case_evidence is not None and (
            expected_case_digest is None or type(expected_case_evidence) is not tuple
            or not 0 < len(expected_case_evidence) <= _MAX_CASE_BYTES
            or not any(type(entry) is tuple and len(entry) == 2 and entry[0] == "case"
                       for entry in expected_case_evidence)
            or any(type(entry) is not tuple or len(entry) != 2 or entry[0] not in ("case", "subtest")
                   or type(entry[1]) is not str or not re.fullmatch("[0-9a-f]{64}", entry[1])
                   for entry in expected_case_evidence))):
        raise ValueError("Use valid baseline test evidence with a selected test file.")
    collect = collect_case_digest or collect_case_evidence or expected_case_digest is not None
    sources = _sources(path, source, files, test, required_initializers=required_initializers)
    if not _BUSY.acquire(blocking=False):
        raise ValueError("The Python trial worker is busy.")
    try:
        # Reject noise, stale replies and ordinary print-based false positives.
        key = secrets.token_hex(16)
        payload = json.dumps([key, path, test, collect]).encode("ascii")
        code, output = _isolated(sources, payload, cancelled)
        if code or len(output) > 40000:
            raise ValueError
        frame = json.loads(output.decode("ascii"))
        if type(frame) is not list or len(frame) != 5 or frame[0] != key:
            raise ValueError
        _, passed, count, detail, cases = frame
        if (type(passed) is not bool or type(count) is not int or not 0 <= count <= 100000
                or (not test and count) or (test and passed and not count)
                or type(detail) is not str or not 0 < len(detail) <= 3000
                or (cases is not None and (not collect or not test or not count))):
            raise ValueError
        digest = _case_digest(cases, count) if cases is not None else None
        evidence = None
        if digest and (collect_case_evidence or expected_case_evidence is not None):
            evidence = tuple((kind, sha256(name.encode("utf-8", "surrogatepass")).hexdigest()) for kind, name in cases)
        expanded = False
        if passed and expected_case_digest is not None and digest != expected_case_digest:
            expanded = bool(evidence and expected_case_evidence and _additional_subtests(expected_case_evidence, evidence))
            if expanded:
                detail = "All selected tests passed and reached additional subtests. Review before saving."
            else:
                passed = False
                detail = "The executed test cases could not be matched to the baseline." if digest is None else (
                    "The executed test cases differ from the baseline.")
        result = dict(passed=passed, count=count, output=detail.encode("utf-8", "replace").decode("utf-8"))
        if collect:
            result["case_digest"] = digest
        if collect_case_evidence:
            result["case_evidence"] = evidence
        if expected_case_evidence is not None:
            result["additional_subtests"] = expanded
        return result
    except InterruptedError:
        raise InterruptedError("Python trial stopped.") from None
    except TimeoutError:
        raise TimeoutError("Python trial timed out.") from None
    except (ValueError, OSError, RecursionError, subprocess.SubprocessError):
        raise ValueError(_UNAVAILABLE) from None
    finally:
        _BUSY.release()
