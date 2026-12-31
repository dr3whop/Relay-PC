"""Diagnose Relay, ComfyUI and Windows logs with read-only Python metadata.

Run log_doctor.py LOGFILE, or pipe stderr into log_doctor.py -. Use the same
Python interpreter that launched the application to examine its environment.
Reports include commands as argument lists. Nothing in the report is executed.
"""

import argparse
from dataclasses import asdict, dataclass, field
import importlib.metadata as metadata
import json
import os
from pathlib import Path, PureWindowsPath
import re
import sys


PACKAGES = {
    "ctranslate2": "ctranslate2",
    "faster_whisper": "faster-whisper",
    "pywhispercpp": "pywhispercpp",
    "torch": "torch",
    "torchvision": "torchvision",
    "torchaudio": "torchaudio",
    "xformers": "xformers",
    "numpy": "numpy",
    "cv2": "opencv-python",
    "pil": "Pillow",
    "yaml": "PyYAML",
    "safetensors": "safetensors",
    "onnxruntime": "onnxruntime",
    "chromadb": "chromadb",
}
NATIVE_PACKAGES = {
    "ctranslate2", "faster-whisper", "pywhispercpp", "torch", "torchvision",
    "torchaudio", "xformers", "numpy", "onnxruntime",
}
ANSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
FRAME = re.compile(r'^\s*File "([^"]+)", line (\d+)(?:, in (.+))?\s*$')
EXCEPTION = re.compile(
    r"^\s*((?:[A-Za-z_]\w*\.)*[A-Za-z_]\w*(?:Error|Exception|Interrupt)|"
    r"Error|Exception|SystemExit):(?:\s*(.*))?$"
)
MISSING_MODULE = re.compile(r"No module named ['\"]([A-Za-z_]\w*(?:\.\w+)*)['\"]")
DLL_NAME = re.compile(r"(?i)(?<![\w.-])([\w.-]+\.dll)\b")
DLL_ERROR = re.compile(
    r"(?i)DLL[^\r\n]*(?:load failed|not found|missing|could not be found|not a valid)|"
    r"(?:could not (?:load|find)|failed to load|unable to load|error loading|"
    r"cannot load|can't load|cannot find)[^\r\n]*\.dll\b|"
    r"(?:WinError\s*|Windows error(?: code)?:?\s*)(?:126|127|193|1114|14001)\b|"
    r"\b0xc0000135\b|the specified module could not be found"
)
CUDA_ERROR = re.compile(
    r"(?i)torch not compiled with CUDA enabled|"
    r"CUDA[^\r\n]*(?:out of memory|driver version is insufficient|no kernel image|"
    r"invalid device function|version mismatch|not available|not compiled|"
    r"initialization error|driver initialization failed|not compatible)|"
    r"detected CUDA version[^\r\n]*mismatches|"
    r"(?:found no|no) NVIDIA driver"
)
C_RUNTIME_DLL = re.compile(r"(?i)(?:vcruntime|msvcp|concrt|ucrtbase)[\w.-]*\.dll")
CUDA_DLL = re.compile(r"(?i)(?:nvcuda|cudart|cudnn|cublas|cufft|nvrtc)[\w.-]*\.dll")
REQUIREMENT = re.compile(
    r"(?i)\b([a-z0-9][a-z0-9_.-]*)\s*"
    r"(===|==|~=|>=|<=|!=|>|<)\s*"
    r"([0-9][a-z0-9.!+*_-]*(?:\s*,\s*(?:===|==|~=|>=|<=|!=|>|<)\s*"
    r"[0-9][a-z0-9.!+*_-]*)*)\s+(?:is required|is needed|requirement)"
)
PIP_CONFLICT = re.compile(
    r"(?i)\brequires\s+([a-z0-9][a-z0-9_.-]*)\s*"
    r"(===|==|~=|>=|<=|!=|>|<)\s*"
    r"([0-9][a-z0-9.!+*_-]*(?:\s*,\s*(?:===|==|~=|>=|<=|!=|>|<)\s*"
    r"[0-9][a-z0-9.!+*_-]*)*)"
    r"\s*,\s*but (?:you have|(?:it|that) is not installed)"
)
WINDOWS_CRASH = re.compile(
    r"(?i)Windows fatal exception:\s*([^\r\n]+)|"
    r"(?:Exception code\s*:\s*)?(0xc0000005|0xc0000409|0xc0000374)\b"
)


@dataclass
class PythonFrame:
    path: str
    line: int
    function: str | None


@dataclass
class Traceback:
    frames: list[PythonFrame]
    exception_type: str | None
    message: str


@dataclass
class Finding:
    kind: str
    summary: str
    evidence: str
    packages: dict[str, str | None] = field(default_factory=dict)
    dlls: dict[str, list[str]] = field(default_factory=dict)
    commands: list[list[str]] = field(default_factory=list)


@dataclass
class Diagnosis:
    python_executable: str
    tracebacks: list[Traceback]
    findings: list[Finding]


def parse_tracebacks(log):
    """Parse standalone exceptions and the blocks in a chained Python traceback."""
    traces = []
    frames = None
    for raw_line in ANSI.sub("", log).splitlines():
        # Python ExceptionGroup prefixes its traceback lines with tree bars.
        line = raw_line.lstrip(" \t|+")
        if line.startswith(("Traceback (most recent call last):", "Exception Group Traceback")):
            if frames:
                traces.append(Traceback(frames, None, ""))
            frames = []
        elif frames is not None and (match := FRAME.match(line)):
            frames.append(PythonFrame(match[1], int(match[2]), match[3]))
        elif match := EXCEPTION.match(line):
            traces.append(Traceback(frames or [], match[1], match[2] or ""))
            frames = None
    if frames is not None:
        traces.append(Traceback(frames, None, ""))
    return traces


class _Environment:
    def __init__(self):
        self.python = sys.executable
        self.path = os.environ.get("PATH", "").split(os.pathsep)
        self.distributions = {}

    def distribution(self, name):
        if name not in self.distributions:
            try:
                self.distributions[name] = metadata.distribution(name)
            except metadata.PackageNotFoundError:
                self.distributions[name] = None
        return self.distributions[name]

    def version(self, name):
        dist = self.distribution(name)
        return dist.version if dist is not None else None

    def pip(self, *args):
        return [self.python, "-m", "pip", *args]

    def dll_locations(self, dll, packages):
        candidates = []
        executable_dir = Path(self.python).parent
        candidates.extend((executable_dir, executable_dir / "DLLs", Path.cwd()))
        if system_root := os.environ.get("SystemRoot"):
            candidates.extend((Path(system_root) / "System32", Path(system_root)))
        candidates.extend(Path(path.strip('"')) for path in self.path if path.strip('"').strip())
        matches = [str(path / dll) for path in candidates if _is_file(path / dll)]
        for package in packages:
            dist = self.distribution(package)
            if dist is not None:
                for file in dist.files or ():
                    if file.name.casefold() == dll.casefold():
                        located = dist.locate_file(file)
                        if _is_file(located):
                            matches.append(str(located))
        return list(dict.fromkeys(matches))


def _is_file(path):
    try:
        return path.is_file()
    except OSError:
        return False


def _package_hints(line, traces):
    context = [line]
    for trace in traces:
        if trace.message and trace.message in line:
            context.extend(frame.path for frame in trace.frames)
    names = re.findall(r"[a-z][a-z0-9_-]*", " ".join(context).lower())
    hints = [PACKAGES[name.replace("-", "_")] for name in names if name.replace("-", "_") in PACKAGES]
    for name in DLL_NAME.findall(line):
        stem = PureWindowsPath(name.lower()).stem
        if stem.startswith(("torch", "c10")):
            hints.append("torch")
        elif stem.startswith("ctranslate2"):
            hints.append("ctranslate2")
        elif "whisper" in stem:
            hints.append("pywhispercpp")
    return list(dict.fromkeys(hint for hint in hints if hint in NATIVE_PACKAGES))


def _missing_module(module, line, env):
    root = module.partition(".")[0]
    package = PACKAGES.get(root.lower())
    package_version = env.version(package) if package else None
    if package and package_version is None:
        return Finding(
            "missing_package", f"{package} is absent from the active Python environment.",
            line, {package: None}, commands=[env.pip("install", package)],
        )
    if package and package_version is not None:
        return Finding(
            "import_mismatch", f"{package} is installed, but {module} failed to import.",
            line, {package: package_version}, commands=[env.pip("show", package), env.pip("check")],
        )
    return Finding(
        "unresolved_module", f"Check the application's requirements for the import {module}.",
        line, commands=[env.pip("check")],
    )


def _native_failure(line, traces, env):
    packages = _package_hints(line, traces)
    dlls = list(dict.fromkeys(dll.lower() for dll in DLL_NAME.findall(line)))
    versions = {name: env.version(name) for name in packages}
    locations = {dll: env.dll_locations(dll, packages) for dll in dlls}
    commands = [env.pip("check")]
    if packages:
        commands.insert(0, env.pip("show", *packages))
    commands.extend(["where.exe", dll] for dll in dlls)

    if any(C_RUNTIME_DLL.fullmatch(dll) and not locations[dll] for dll in dlls):
        architecture = "x86" if sys.maxsize <= 2**32 else os.environ.get("PROCESSOR_ARCHITECTURE", "AMD64")
        architecture = "ARM64" if architecture.upper() == "ARM64" else ("x86" if architecture == "x86" else "x64")
        commands.append([
            "winget", "install", "--exact", "--id", f"Microsoft.VCRedist.2015+.{architecture}",
        ])
        summary = "A Microsoft Visual C++ runtime DLL was not found in the inspected locations."
    elif any(CUDA_DLL.fullmatch(dll) for dll in dlls):
        commands.append(["nvidia-smi"])
        summary = "A CUDA library failed to load. Check the NVIDIA driver and the package's CUDA runtime."
    elif re.search(r"(?i)(?:WinError\s*193|not a valid Win32 application)", line):
        commands.append([env.python, "-c", "import platform, struct; print(platform.machine(), 8 * struct.calcsize('P'))"])
        summary = "A native binary has an incompatible format. Check the Python and wheel architectures."
    elif re.search(r"(?i)(?:WinError\s*127|specified procedure could not be found)", line):
        summary = "A native entry point is unavailable. Check for incompatible DLL versions."
    elif locations and any(not paths for paths in locations.values()):
        summary = "At least one named DLL was not found in the inspected locations."
    else:
        summary = "The Windows loader reported a native-library failure. A dependent DLL may be involved."

    # An absent package can be installed directly when the failing binary belongs to it.
    # Other runtime builds may be pinned by ComfyUI, and require environment-specific repair.
    for package, version in versions.items():
        if version is None and package in {"ctranslate2", "pywhispercpp"}:
            commands.append(env.pip("install", package))
    return Finding("dll_load_failure", summary, line, versions, locations, commands)


def _cuda_failure(line, env):
    packages = {name: env.version(name) for name in ("torch", "torchvision", "torchaudio")}
    commands = [["nvidia-smi"], env.pip("show", *packages), env.pip("check")]
    if "out of memory" in line.lower():
        return Finding(
            "cuda_out_of_memory", "Reduce the workflow's VRAM demand or free GPU memory.",
            line, packages, commands=commands,
        )
    if "not compiled with cuda" in line.lower():
        summary = "The traceback reports a PyTorch build without CUDA support. Match the build to the application and GPU."
    else:
        summary = "The log reports a CUDA driver, runtime or GPU compatibility problem."
    return Finding("cuda_runtime", summary, line, packages, commands=commands)


def diagnose_printer_alert(kind, code=None):
    """Explain observed P1S fault categories without authorizing controls."""
    message = {
        "ams_runout": "Check the reported tray and follow the printer's spool replacement prompt.",
        "ams_feed": "Read the printer's error screen and check the spool and filament path for obstruction.",
        "paused_error": "Read the exact error on the P1S display before choosing whether to resume.",
        "print_failed": "Review the failure in the printer's job history before sending another job.",
        "nozzle_cold": "Compare the nozzle reading with the selected preset and the printer's heater warning.",
        "bed_cold": "Compare the bed reading with the selected plate preset and the printer's heater warning.",
    }.get(kind, "Review the printer display for the reported fault.")
    return f"{message} P1S code {code:08X}." if code else message


def _missing_file_summary(trace):
    message = trace.message[:512]
    target = re.fullmatch(r"(?:\[Errno 2\] )?No such file or directory: (.+)", message)
    detail = f"Python could not open {target[1]}." if target else "Python could not find the requested file."
    if trace.frames:
        frame = trace.frames[-1]
        filename = PureWindowsPath(frame.path).name[:160]
        detail += f" The traceback points to {filename}, line {frame.line}."
    return detail + " First check that the file exists at the expected path and that the working directory is correct for a relative path."


def diagnose_log(log):
    """Return structured evidence, environment observations and suggested commands."""
    clean_log = ANSI.sub("", log)
    traces = parse_tracebacks(clean_log)
    env = _Environment()
    findings = []
    seen = set()
    event_dll = ""
    for line in clean_log.splitlines():
        line = line.strip()
        if re.match(r"(?i)^Faulting module (?:name|path):", line):
            event_dll = line
        if line in seen:
            continue
        seen.add(line)
        if match := MISSING_MODULE.search(line):
            findings.append(_missing_module(match[1], line, env))
        elif match := REQUIREMENT.search(line) or PIP_CONFLICT.search(line):
            package, operator, version = match.groups()
            package, version = package.lower(), re.sub(r"\s+", "", version)
            findings.append(Finding(
                "version_mismatch", f"The log requires {package}{operator}{version}.",
                line, {package: env.version(package)},
                commands=[env.pip("check"), env.pip("install", package + operator + version)],
            ))
        elif DLL_ERROR.search(line):
            findings.append(_native_failure(line, traces, env))
        elif CUDA_ERROR.search(line):
            findings.append(_cuda_failure(line, env))
        elif WINDOWS_CRASH.search(line):
            evidence = f"{line} ({event_dll})" if event_dll else line
            finding = _native_failure(evidence, traces, env)
            event_dll = ""
            finding.kind = "windows_native_crash"
            finding.summary = "Windows reported a native crash. Use the faulting module and exception code to narrow it down."
            findings.append(finding)
        elif "cannot import name" in line or "numpy.dtype size changed" in line.lower():
            packages = _package_hints(line, traces)
            named_module = re.search(r"\bfrom ['\"]([A-Za-z_]\w*)", line)
            if named_module and (distribution := PACKAGES.get(named_module[1].lower())):
                if distribution not in packages:
                    packages.append(distribution)
            findings.append(Finding(
                "import_mismatch", "The import may be incompatible with the installed package or its dependencies.",
                line, {name: env.version(name) for name in packages},
                commands=[env.pip("check")],
            ))
    if not findings:
        kind = "python_exception" if traces else "unclassified"
        summary = "Review the last Python exception and its frames." if traces else "No recognized failure signature was found."
        if traces and traces[-1].exception_type == "ZeroDivisionError":
            summary = "Python attempted division by zero. Check the divisor before dividing or taking a remainder."
        if traces and traces[-1].exception_type == "FileNotFoundError":
            summary = _missing_file_summary(traces[-1])
        evidence = traces[-1].message if traces else ""
        findings.append(Finding(kind, summary, evidence))
    return Diagnosis(env.python, traces, findings)


def _decode_log(data):
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16", errors="replace")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("mbcs" if os.name == "nt" else "cp1252", errors="replace")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("log", nargs="?", default="-", help="path to stderr log, or - for stdin")
    args = parser.parse_args(argv)
    try:
        data = sys.stdin.buffer.read() if args.log == "-" else Path(args.log).read_bytes()
        report = diagnose_log(_decode_log(data))
    except OSError as error:
        parser.exit(1, f"{error}\n")
    print(json.dumps(asdict(report), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
