"""Bounded integer-only Python checks for copied differences. No file inputs.

The worker parses an AST and interprets a small allowlist. It never executes
the supplied source as Python bytecode. Only the fixed interpreter below can
run, and only after the job and AppContainer token are checked.
"""
import ast
from contextlib import ExitStack
import ctypes as C
from difflib import unified_diff
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
from tempfile import TemporaryDirectory
import threading
import time

import ocr_worker as sandbox
from bootstrap import LOCAL_TOOLS, ensure_local_tool


MAX_SOURCE = 2048
MAX_ROWS = 4096
MAX_VALUE = 1_000_000_000
_TIME = 6
_MEMORY = 128 * 1024 * 1024
_BUSY = threading.Lock()
_UNAVAILABLE = "The isolated Python checker is unavailable. No code was run outside isolation."
_ERRORS = {
    b"syntax": "Check the Python syntax.",
    b"unsupported": "Use integer arithmetic, sum(differences), len(differences) or a single loop over differences.",
    b"arithmetic": "Check for division by zero, an undefined variable or an integer outside the supported range.",
    b"limit": "The calculation exceeded the step or depth limit.",
}


# No supplied text is interpolated into this command. _ast is built into
# CPython. PyCF_ONLY_AST requests a parse tree and produces no bytecode.
_INTERPRETER = r"""
import sys
import _ast as ast

def require(ok):
    if not ok:
        raise ValueError

def integer(value):
    require(type(value) is int)
    if not -(2**63) <= value < 2**63:
        raise OverflowError
    return value

def name(node):
    require(type(node) is ast.Name and node.id[0].isalpha() and len(node.id) <= 40)
    require(node.id not in ('differences', 'print', 'sum', 'len'))
    return node.id

def input_list(node):
    return type(node) is ast.Name and node.id == 'differences'

def operator(node):
    require(type(node) in (ast.Add, ast.Sub, ast.Mult, ast.FloorDiv, ast.Mod))
    return type(node)

def expression(node, depth=0):
    if depth > 24:
        raise RecursionError
    if type(node) is ast.Constant:
        return integer(node.value)
    if type(node) is ast.Name:
        return name(node)
    if type(node) is ast.UnaryOp and type(node.op) in (ast.USub, ast.UAdd):
        return (ast.Sub if type(node.op) is ast.USub else ast.Add, 0, expression(node.operand, depth+1))
    if type(node) is ast.BinOp:
        return (operator(node.op), expression(node.left, depth+1), expression(node.right, depth+1))
    if type(node) is ast.Call:
        require(type(node.func) is ast.Name and node.func.id in ('sum', 'len'))
        require(not node.keywords and len(node.args) == 1 and input_list(node.args[0]))
        return totals[node.func.id]
    raise ValueError

def assignment(node):
    if type(node) is ast.Assign and len(node.targets) == 1:
        return name(node.targets[0]), expression(node.value)
    if type(node) is ast.AugAssign:
        target = name(node.target)
        return target, (operator(node.op), target, expression(node.value))
    raise ValueError

def evaluate(expr):
    global budget
    budget -= 1
    if budget < 0:
        raise RecursionError
    if type(expr) is int:
        return expr
    if type(expr) is str:
        return values[expr]
    op, left, right = expr
    a, b = evaluate(left), evaluate(right)
    if op is ast.Add:
        return integer(a+b)
    if op is ast.Sub:
        return integer(a-b)
    if op is ast.Mult:
        return integer(a*b)
    if op is ast.FloorDiv:
        return integer(a//b)
    if op is ast.Mod:
        return integer(a%b)
    raise ValueError

def run(source, differences):
    tree = compile(source, '<calculation>', 'exec', flags=ast.PyCF_ONLY_AST, dont_inherit=True)
    require(tree.body and type(tree.body[-1]) is ast.Expr and len(tree.body) <= 32)
    result = tree.body[-1].value
    if type(result) is ast.Call and type(result.func) is ast.Name and result.func.id == 'print':
        require(len(result.args) == 1 and not result.keywords)
        result = result.args[0]
    final = expression(result)
    instructions = []
    loop = False
    for node in tree.body[:-1]:
        if type(node) is ast.For:
            require(not loop and not node.orelse and input_list(node.iter) and len(node.body) <= 32)
            loop = True
            # Validate every statement, including a loop with no input rows.
            instructions.append((name(node.target), [assignment(stmt) for stmt in node.body]))
        else:
            instructions.append((None, [assignment(node)]))
    for variable, block in instructions:
        for value in (differences if variable else (None,)):
            if variable:
                values[variable] = value
            for target, expr in block:
                values[target] = evaluate(expr)
    return evaluate(final)

try:
    require(sys.flags.isolated and sys.flags.no_site and sys.flags.dont_write_bytecode)
    require(len(sys.path) == 1 and sys.path[0].casefold() == sys.prefix.casefold() + '\\lib')
    line, text = sys.stdin.buffer.read(65537).split(b'\n', 1)
    differences = tuple(int(item) for item in line.split())
    require(len(differences) <= 4096 and all(abs(item) <= 1000000000 for item in differences))
    require(0 < len(text) <= 2048)
    totals = {'sum':sum(differences), 'len':len(differences)}
    values, budget = {}, 100000
    print('ok', run(text.decode('ascii'), differences))
except SyntaxError:
    print('syntax')
except RecursionError:
    print('limit')
except (ArithmeticError, KeyError):
    print('arithmetic')
except ValueError:
    print('unsupported')
"""


def _pack(source, differences):
    if (type(source) is not str or len(source) > MAX_SOURCE or not source.isascii()
            or not source.strip() or any(not c.isprintable() and c not in "\r\n\t" for c in source)):
        raise ValueError("Enter up to 2,048 characters of plain ASCII Python.")
    values = tuple(differences) if type(differences) is list and len(differences) <= MAX_ROWS else None
    if values is None or any(type(n) is not int or abs(n) > MAX_VALUE for n in values):
        raise ValueError("Use up to 4,096 whole-number differences from minus one billion to one billion.")
    return (" ".join(map(str, values)) + "\n" + source).encode("ascii")


def _copy_runtime(root):
    """Copy only the running CPython build and its minimal startup codecs."""
    if sys.implementation.name != "cpython" or sys.version_info < (3, 11):
        raise OSError(_UNAVAILABLE)
    base = Path(sys.base_prefix).resolve(strict=True)
    version = f"python{sys.version_info.major}{sys.version_info.minor}"
    startup = ["python.exe", version + ".dll", "vcruntime140.dll", "vcruntime140_1.dll"]
    codecs = ["__init__", "aliases", "utf_8", "mbcs", "ascii", "latin_1"]
    (root / "Lib" / "encodings").mkdir(parents=True)
    for relative in startup + ["Lib/encodings/" + codec + ".py" for codec in codecs]:
        path = base / relative
        details = path.lstat()
        if (not stat.S_ISREG(details.st_mode) or path.resolve(strict=True) != path
                or not 0 < details.st_size < 32 * 1024 * 1024
                or getattr(details, "st_file_attributes", 0) & 1024):
            raise OSError(_UNAVAILABLE)
        shutil.copyfile(path, root / relative)
    (root / (version + "._pth")).write_bytes(b"Lib\n")
    return [root / "python.exe", "-I", "-S", "-B", "-X", "utf8", "-c", _INTERPRETER]


def _job_limits():
    limits = sandbox._limits()
    limits.process_time = 2 * 10_000_000
    limits.memory = limits.total = _MEMORY
    return limits


def _isolated(payload, cancelled, *, prepare=None):
    end = time.monotonic() + (_TIME if prepare is None else 120)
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
        root = Path(resources.enter_context(TemporaryDirectory(prefix="relay-code-")))
        job = api(k, "CreateJobObjectW", P, P, sandbox.T)(None, None)
        check(job)
        resources.callback(api(k, "CloseHandle", D, P), job)
        limits = _job_limits()
        if prepare is not None:
            limits.process_time = 60 * 10_000_000
            limits.memory = limits.total = 768 * 1024 * 1024
        check(api(k, "SetInformationJobObject", D, P, D, P, D)(job, 9, C.byref(limits), C.sizeof(limits)))
        sandbox._temporary_paths(k, root, identity)
        system = sandbox._system(k)
        command = _copy_runtime(root) if prepare is None else prepare(root)
        sandbox._grant(k, a, system, sid, root, compiling=False)
        if prepare is not None:
            sandbox._grant(k, a, system, sid, root / "scratch", compiling=True)
        sandbox._deadline(end, cancelled)
        if prepare is None:
            return sandbox._execute(k, job, sid, root, command, payload, end, cancelled)
        return sandbox._execute(k, job, sid, root, command, payload, end, cancelled, max_output=65536)


_TEST_RUNNER = """
import faulthandler
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest

faulthandler.dump_traceback_later(45, exit=True)
changed, modules = json.load(sys.stdin)
root = Path.cwd() / "candidate"
scratch = str(Path.cwd() / "scratch")
for key in ("TMP", "TEMP", "TMPDIR"):
    os.environ[key] = scratch
tempfile.tempdir = scratch

# Windows Python sets an explicit DACL for mode 0700. AppContainer
# can create directories here only with the disposable scratch ACL.
mkdir = os.mkdir
def mkdir_in_sandbox(path, mode=0o777, *, dir_fd=None):
    if mode == 0o700 and dir_fd is None and Path(os.path.abspath(os.fsdecode(path))).is_relative_to(scratch):
        mode = 0o777
    return mkdir(path, mode, dir_fd=dir_fd)

os.mkdir = mkdir_in_sandbox
with tempfile.TemporaryDirectory():
    pass
os.chdir(root)
for name in changed:
    compile((root / name).read_bytes(), name, "exec", dont_inherit=True)
sys.path[:0] = [str(root), str(root / "tests")]
class RequiredResult(unittest.TextTestResult):
    successes = 0

    def addSuccess(self, test):
        super().addSuccess(test)
        self.successes += 1

class RequiredSuite(unittest.TestSuite):
    def __init__(self, name, suite):
        super().__init__([suite])
        self.name = name
        self.successes = 0

    def run(self, result, debug=False):
        before = result.successes
        super().run(result, debug)
        self.successes = result.successes - before
        return result

loader = unittest.defaultTestLoader
required = [RequiredSuite(name, loader.loadTestsFromName(name)) for name in modules]
suite = unittest.TestSuite(required)
result = unittest.TextTestRunner(verbosity=1, resultclass=RequiredResult).run(suite)
missing = [group.name for group in required if not group.successes]
if missing:
    print("No successful tests in required suites: " + ", ".join(missing), file=sys.stderr)
if not result.wasSuccessful() or not required or missing:
    sys.exit(1)
print("Relay sandbox unit checks passed.")
"""


def _test_runtime(root, cancelled):
    """Copy runtime dependencies without processing .pth files or following links."""
    _copy_runtime(root)
    base = Path(sys.base_prefix).resolve(strict=True)
    packages = Path(sys.prefix) / "Lib" / "site-packages"
    total = 0

    def copy(source, target):
        nonlocal total
        for folder, dirs, files in os.walk(source):
            relative = Path(folder).relative_to(source)
            dirs[:] = [name for name in dirs if name not in {"__pycache__", "site-packages"}
                       and not getattr((Path(folder) / name).lstat(), "st_file_attributes", 0) & 1024
                       and not (Path(folder) / name).is_symlink()]
            for name in files:
                if cancelled():
                    raise InterruptedError("Testing cancelled.")
                path = Path(folder) / name
                info = path.lstat()
                if (path.suffix in {".pth", ".pyc"} or not stat.S_ISREG(info.st_mode)
                        or getattr(info, "st_file_attributes", 0) & 1024):
                    continue
                total += info.st_size
                if total > 1024 * 1024 * 1024:
                    raise ValueError("The copied Python test runtime is too large.")
                dest = target / relative / name
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(path, dest)

    copy(base / "Lib", root / "Lib")
    copy(base / "DLLs", root / "DLLs")
    copy(packages, root / "packages")
    version = f"python{sys.version_info.major}{sys.version_info.minor}"
    (root / (version + "._pth")).write_bytes(b"Lib\nDLLs\npackages\n")
    return [root / "python.exe", "-I", "-S", "-B", "-X", "utf8", "-c", _TEST_RUNNER]


_CORE_PATCH_HUBS = frozenset({
    "orchestrator.py", "conversations.py", "operations.py", "checked_planning.py",
    "model.py", "relay.py", "web/app.js",
})


def preview_patch(files, changes, *, context=3):
    """Summarize proposed UTF-8 replacements without executing them.

    Missing originals are new files. Count changed lines, excluding headers and
    context. Preserve CRLF and show missing final newlines explicitly.
    """
    def lines(raw):
        return re.findall(r"[^\n]*\n|[^\n]+$", raw.decode("utf-8"))

    parts, touched = [], []
    for name, after in sorted(changes.items()):
        before = files.get(name)
        if before == after:
            continue
        diff = unified_diff(lines(before or b""), lines(after),
                            "/dev/null" if before is None else "a/" + name,
                            "b/" + name, n=context)
        added = removed = 0
        for index, line in enumerate(diff):
            if index >= 2:
                added += line.startswith("+")
                removed += line.startswith("-")
            parts.append(line if line.endswith("\n") else line + "\n\\ No newline at end of file\n")
        touched.append(dict(path=name, added=added, removed=removed))

    added = sum(item["added"] for item in touched)
    removed = sum(item["removed"] for item in touched)
    count = len(touched)
    hubs = [item["path"] for item in touched if item["path"].casefold() in _CORE_PATCH_HUBS]
    churn = added + removed
    risk = "high" if hubs or count >= 3 or churn > 200 else (
        "medium" if count == 2 or churn > 40 else "low")
    return dict(diff="".join(parts), files=touched, fileCount=count, added=added,
                removed=removed, coreHubs=hubs, risk=risk)


def proposed_tools(files, changes):
    """Derive package names from new static imports in the reviewed source."""
    def modules(source):
        result = set()
        for node in ast.walk(ast.parse(source)):
            if isinstance(node, ast.Import):
                result.update(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and not node.level and node.module:
                result.add(node.module.split(".")[0])
        return result

    added = set().union(*(modules(data) - modules(files[name]) for name, data in changes.items()))
    return tuple(sorted(name for name, (_, module, _) in LOCAL_TOOLS.items() if module in added))


def install_proposed_tools(packages, cancelled):
    """Install a reviewed list through the fixed installer before sandbox tests."""
    for name in packages:
        if cancelled():
            raise InterruptedError("Tool provisioning cancelled.")
        ensure_local_tool(name)
    if cancelled():
        raise InterruptedError("Tool provisioning cancelled.")


def check_patch(files, changed, modules, *, cancelled):
    """Compile changed Python files and run the named suites inside AppContainer."""
    import json

    def prepare(root):
        command = _test_runtime(root, cancelled)
        (root / "scratch").mkdir()
        for name, data in files.items():
            if cancelled():
                raise InterruptedError("Testing cancelled.")
            path = root / "candidate" / name
            if not path.resolve().is_relative_to(root / "candidate"):
                raise ValueError("Invalid sandbox source path.")
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("xb") as stream:
                stream.write(data)
        return command

    payload = json.dumps([sorted(changed), sorted(modules)]).encode("ascii")
    try:
        status, output = _isolated(payload, cancelled, prepare=prepare)
    except InterruptedError:
        raise
    except (OSError, ValueError, TimeoutError, subprocess.SubprocessError):
        raise ValueError("The isolated unit test worker is unavailable.") from None
    if status:
        return output.decode("utf-8", errors="replace")[-6000:] or "The test process exited without a traceback."
    if not output.rstrip().endswith(b"Relay sandbox unit checks passed."):
        raise ValueError("The isolated unit test worker returned no result.")
    return ""


def check_python(source, differences, *, cancelled=None):
    """Return one integer as text or stop. No execution outside the disposable worker."""
    payload = _pack(source, differences)
    if not _BUSY.acquire(blocking=False):
        raise ValueError("A Python check is already running.")
    try:
        code, output = _isolated(payload, cancelled)
    except InterruptedError:
        raise InterruptedError("Code check stopped.") from None
    except TimeoutError:
        raise TimeoutError("Code check timed out.") from None
    except (ValueError, OSError, subprocess.SubprocessError):
        raise ValueError(_UNAVAILABLE) from None
    finally:
        _BUSY.release()
    if code or len(output) > 32:
        raise ValueError(_UNAVAILABLE)
    answer = output.rstrip(b"\r\n")
    if answer in _ERRORS:
        raise ValueError(_ERRORS[answer])
    if not re.fullmatch(rb"ok (?:0|-?[1-9][0-9]{0,18})", answer) or not -(2**63) <= int(answer[3:]) < 2**63:
        raise ValueError(_UNAVAILABLE)
    return answer[3:].decode("ascii")
