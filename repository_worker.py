"""Compile or test selected Python sources in a fresh Windows AppContainer.

Test code and candidate code share a Python interpreter. A passing result is
feedback for review, never an authorization decision or proof of safety.
"""
from contextlib import ExitStack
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


def _sources(path, source, files, test):
    validate_path(path)
    if type(files) is not dict or len(files) >= 32 or type(test) is not str or (test and test not in files):
        raise ValueError("Choose up to 31 extra Python files, including the selected test.")
    selected, packages, modules = {}, set(), set()
    left = _MAX_BYTES
    for name, text in [(path, source), *files.items()]:
        validate_path(name)
        if type(text) is not str or len(text) > left or "\0" in text:
            raise ValueError("Choose Python text files totaling at most 2 MiB.")
        raw = text.encode("utf-8")
        left -= len(raw)
        if left < 0:
            raise ValueError("Choose Python text files totaling at most 2 MiB.")
        parts = name[:-3].split("/")
        packages.update("/".join(parts[:i]) for i in range(1, len(parts)))
        if parts[-1] != "__init__":
            modules.add(name[:-3].lower())
        selected[name] = raw
    if (len({p.lower() for p in selected}) != len(files) + 1
            or len({p.lower() for p in packages}) != len(packages)
            or modules.intersection(p.lower() for p in packages)):
        raise ValueError("Choose distinct Python paths with consistent package names.")
    for package in packages:
        selected.setdefault(package + "/__init__.py", b"")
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
_RUNNER = r"""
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

def run(path, test):
    compile(zipimport.zipimporter("sources.zip").get_data(path), path, "exec", dont_inherit=True)
    if not test:
        return True, 0, "Python syntax passed. No tests ran."
    sys.path.append("sources.zip")
    suite = unittest.defaultTestLoader.loadTestsFromModule(importlib.import_module(module(test)))
    result = unittest.TestResult()
    suite.run(result)
    count = result.testsRun
    if result.failures or result.errors:
        return False, count, (result.failures or result.errors)[0][1]
    if not count:
        return False, 0, "No tests ran. Use a unittest.TestCase with test methods."
    if result.skipped or result.expectedFailures or not result.wasSuccessful():
        return False, count, "At least one test was skipped or had an unexpected result."
    candidate = sys.modules.get(module(path))
    if getattr(candidate, '__file__', '').replace('\\', '/') != 'sources.zip/' + path:
        return False, count, "Tests must import the selected module."
    return True, count, "All selected tests passed."

def main():
    key, path, test = json.loads(sys.stdin.buffer.read(1024))
    out = sys.stdout.buffer
    sys.stdout = sys.stderr = Discard()
    try:
        passed, count, detail = run(path, test)
    except BaseException:
        passed, count, detail = False, 0, traceback.format_exc(limit=-5)
    out.write(json.dumps([key, passed, count, detail[-3000:]]).encode('ascii'))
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


def check_candidate(path, source, files, test, *, cancelled=None):
    """Return passed, count and bounded diagnostics. Never retry outside the job."""
    sources = _sources(path, source, files, test)
    if not _BUSY.acquire(blocking=False):
        raise ValueError("The Python trial worker is busy.")
    try:
        # Reject noise, stale replies and ordinary print-based false positives.
        key = secrets.token_hex(16)
        payload = json.dumps([key, path, test]).encode("ascii")
        code, output = _isolated(sources, payload, cancelled)
        if code or len(output) > 40000:
            raise ValueError
        frame = json.loads(output.decode("ascii"))
        if type(frame) is not list or len(frame) != 4 or frame[0] != key:
            raise ValueError
        _, passed, count, detail = frame
        if (type(passed) is not bool or type(count) is not int or not 0 <= count <= 100000
                or (not test and count) or (test and passed and not count)
                or type(detail) is not str or not 0 < len(detail) <= 3000):
            raise ValueError
        return dict(passed=passed, count=count, output=detail.encode("utf-8", "replace").decode("utf-8"))
    except InterruptedError:
        raise InterruptedError("Python trial stopped.") from None
    except TimeoutError:
        raise TimeoutError("Python trial timed out.") from None
    except (ValueError, OSError, RecursionError, subprocess.SubprocessError):
        raise ValueError(_UNAVAILABLE) from None
    finally:
        _BUSY.release()
