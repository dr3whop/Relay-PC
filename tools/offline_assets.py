"""Preflight a reviewed, local Relay kit using only the Python standard library."""
from dataclasses import dataclass, field
import hashlib
import json
import os
from pathlib import Path, PureWindowsPath
import platform
import re
import stat
import sysconfig
from tempfile import NamedTemporaryFile

REQUIREMENTS = Path(__file__).resolve().parents[1] / "requirements.txt"
LOCK = "requirements-win.lock"
PLATFORM = sysconfig.get_platform().replace("-", "_")
PYTHON = platform.python_version()
# Only the disconnected test child receives a parent-pinned sandbox path.
_pinned_root = None
_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}")
_PIN = re.compile(r"([A-Za-z0-9][A-Za-z0-9_.-]*)==([a-zA-Z0-9.+!_-]+)((?:\s+--hash=sha256:[0-9A-Fa-f]{64})+)")
_DIRECT = re.compile(r"([\w.-]+)>=([0-9.]+)(?:,<([0-9.]+))?")


@dataclass
class BundleCheck:
    known: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)
    invalid: list[str] = field(default_factory=list)
    mismatches: list[str] = field(default_factory=list)
    pins: dict[str, str] = field(default_factory=dict)
    models: dict[str, str] = field(default_factory=dict)
    # Regenerate the installer input. Never give pip arbitrary lockfile options.
    install_lines: list[str] = field(default_factory=list)
    fingerprint: str = ""

    @property
    def ready(self):
        return bool(self.fingerprint and not (self.missing or self.invalid or self.mismatches))

    def report(self):
        return "\n".join(label + " " + ", ".join(values) for label, values in (
            ("Missing", self.missing), ("Invalid", self.invalid), ("Mismatched", self.mismatches)
        ) if values)


def _unique(items):
    result = dict(items)
    if len(result) != len(items):
        raise ValueError("Duplicate key")
    return result


def _name(package):
    return re.sub(r"[-_.]+", "-", package).lower()


def _digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _local(path):
    """Reject shares, junctions, symlinks and non-file kit contents."""
    path = Path(path).absolute()
    if str(path).startswith(("\\\\", "//")):
        raise ValueError("Network path")
    if os.name == "nt":
        import ctypes
        if ctypes.windll.kernel32.GetDriveTypeW(path.anchor) not in (2, 3, 5, 6):
            raise ValueError("Local drive required")
    for part in [*reversed(path.parents), path]:
        try:
            entry = part.lstat()
        except PermissionError:
            # An AppContainer can traverse the parent of the staged app but
            # cannot inspect it. Only allow this above the verified app root.
            # Windows must resolve the complete, existing root to itself.
            app = _pinned_root
            if (app is None or os.name != "nt" or part not in app.parents or not path.is_relative_to(app)
                    or ".." in path.parts or app.resolve(strict=True) != app):
                raise
            continue
        if stat.S_ISLNK(entry.st_mode) or getattr(entry, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise ValueError("Linked file")
    return path


def _file(root, relative):
    if not isinstance(relative, str) or not all(
        re.fullmatch(r"[a-zA-Z0-9_. +()-]+", p) and not p.endswith((".", " ")) and not Path(p).is_reserved()
        for p in relative.split("/")
    ):
        raise ValueError("Bad asset path")
    path = _local(root / relative)
    if not path.is_file() or not path.stat().st_size:
        raise ValueError("Empty or invalid asset")
    return path


def _pins(raw):
    # Accept pip-compile's hashes, line continuations and comments. Exclude
    # directives, direct references, interpolation and nested requirements.
    joined = re.sub(r"\\\r?\n", " ", raw.decode("utf-8-sig"))
    pins = {}
    for line in joined.splitlines():
        line = line.partition("#")[0].strip()
        if not line:
            continue
        pin = _PIN.fullmatch(line)
        if not pin or _name(pin[1]) in pins:
            raise ValueError("Expected one exact hashed pin per package")
        pins[_name(pin[1])] = (pin[2], {item.split(":")[1].lower() for item in pin[3].split()})
    if not pins:
        raise ValueError("Empty lock")
    return pins


def _direct_dependencies(requirements, result, pins):
    """Relay uses simple numeric >=min,<max ranges. Reject unrecognized syntax."""
    def version(value):
        numbers = [int(s) for s in value.split(".")]
        while numbers and numbers[-1] == 0:
            numbers.pop()
        return tuple(numbers)

    for line in requirements.read_text("utf-8-sig").splitlines():
        line = line.partition("#")[0].strip()
        if not line:
            continue
        dep = _DIRECT.fullmatch(line)
        if not dep:
            raise ValueError("Unexpected requirements.txt syntax")
        name = _name(dep[1])
        if name not in pins:
            result.missing.append("pin " + name)
            continue
        selected = version(pins[name][0])
        if selected < version(dep[2]) or (dep[3] and selected >= version(dep[3])):
            result.mismatches.append("pin " + name)


def _wheels(root, result, pins, platform_tag):
    directory = _local(root / "wheelhouse")
    seen = set()
    for item in directory.iterdir():
        # One staged wheel per pin on the selected target.
        parts = item.name[:-4].split("-")
        if not item.name.endswith(".whl") or len(parts) not in (5, 6):
            result.invalid.append("unexpected wheelhouse entry")
            continue
        name, version = _name(parts[0]), parts[1]
        if name not in pins or name in seen:
            result.invalid.append("extra or duplicate wheel")
            continue
        seen.add(name)
        tags = parts[-1].split(".")
        if version != pins[name][0] or ("any" not in tags and platform_tag not in tags):
            result.mismatches.append("wheel " + name)
            continue
        path = _file(directory, item.name)
        digest = _digest(path)
        if digest not in pins[name][1]:
            result.invalid.append("wheel " + name)
            continue
        result.known.append("wheel " + name)
        result.install_lines.append(f"{name}=={version} --hash=sha256:{digest}")
    result.missing.extend("wheel " + name for name in sorted(pins.keys() - seen))


def check_bundle(root, platform_tag=PLATFORM, required_roles=("chat", "vision"), *,
                 requirements=REQUIREMENTS, python_version=PYTHON, _candidate=None):
    """Return all detected kit problems. Do not install or start any process."""
    result = BundleCheck()
    label = "manifest.json"
    try:
        root = _local(root)
        manifest = _candidate if _candidate is not None else json.loads(
            _file(root, label).read_text("utf-8-sig"), object_pairs_hook=_unique)
        if (not isinstance(manifest, dict) or manifest["schema"] != 1
                or not isinstance(manifest["assets"], dict) or not isinstance(manifest["models"], dict)):
            raise ValueError("Bad manifest")
        if manifest["platform"] != platform_tag:
            result.mismatches.append("platform (need " + platform_tag + ")")
        if manifest["python"] != python_version:
            result.mismatches.append("Python (need " + python_version + ")")
        if manifest["requirements_sha256"] != _digest(requirements):
            result.mismatches.append("requirements.txt")
        label = LOCK
        lock = _file(root, LOCK).read_bytes()
        if manifest["lock_sha256"] != hashlib.sha256(lock).hexdigest():
            raise ValueError("Wrong lock")
        pins = _pins(lock)
        label = "requirements.txt"
        _direct_dependencies(requirements, result, pins)
        result.pins = {key: version for key, (version, _) in pins.items()}
        label = "wheelhouse"
        _wheels(root, result, pins, platform_tag)
        assets = manifest["assets"]
        # A private, non-portable kit can use installed assets directly.
        # The manifest cannot select arbitrary directories or network paths.
        bases = {"kit":root, "models":Path.home()/".lmstudio"/"models",
                 "backends":Path.home()/".lmstudio"/"extensions"/"backends",
                 "speech":REQUIREMENTS.parent/"AI Model", "web":REQUIREMENTS.parent/"web"}
        paths = set()
        for key, asset in assets.items():
            label = "asset record"
            if not _ID.fullmatch(key) or not isinstance(asset, dict):
                raise ValueError("Invalid asset")
            label = key
            relative = asset["path"]
            location = asset.get("location", "kit")
            path_id = (location, relative.casefold())
            if path_id in paths:
                raise ValueError("Duplicate asset path")
            paths.add(path_id)
            try:
                if _digest(_file(bases[location], relative)) != asset["sha256"]:
                    result.invalid.append(key)
                else:
                    result.known.append(key)
            except FileNotFoundError:
                result.missing.append(key)
            except (ValueError, OSError):
                result.invalid.append(key)
        label = "runtime"
        if not isinstance(manifest["runtime_version"], str) or not manifest["runtime_version"].strip():
            result.invalid.append(label)
        for key in ("runtime", "license"):
            if key not in assets:
                result.missing.append(key)
        for role in required_roles:
            label = role
            if role not in manifest["models"]:
                result.missing.append(role)
                continue
            model = manifest["models"][role]
            if not isinstance(model["id"], str) or not model["id"].strip():
                raise ValueError("Invalid model ID")
            result.models[role] = model["id"]
            for kind in (("weights", "projector") if role == "vision" else ("weights",)):
                label = role + " " + kind
                ref = model.get(kind)
                if ref not in assets:
                    result.missing.append(label)
                elif assets[ref].get("model_id") != model["id"] or assets[ref].get("kind") != kind:
                    result.mismatches.append(label)
        result.fingerprint = hashlib.sha256(lock + f"\n{platform_tag}\n{python_version}".encode()).hexdigest()
    except FileNotFoundError:
        result.missing.append(label)
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
        result.invalid.append(label)
    return result


def _include_web(assets, names):
    """Only explicitly reviewed, single-file JS/CSS assets can be added."""
    existing = {key.casefold():key for key in assets}
    for name in names:
        if (not isinstance(name, str) or not _ID.fullmatch(name) or ".." in name
                or Path(name).suffix not in {".js", ".css"} or PureWindowsPath(name).is_reserved()):
            raise ValueError("Use a single reviewed JavaScript or CSS filename from web.")
        key = "web-" + name
        if not _ID.fullmatch(key):
            raise ValueError("Web asset name is too long.")
        previous = existing.get(key.casefold())
        if previous is not None:
            asset = assets[previous]
            if previous != key or asset.get("location") != "web" or asset.get("path") != name:
                raise ValueError("The new web asset conflicts with an existing record.")
            continue
        existing[key.casefold()] = key
        assets[key] = {"path":name, "location":"web", "sha256":None}


def refresh_web(root, *, requirements=REQUIREMENTS, include_web=(), dry_run=False):
    """Verify the complete candidate kit before replacing the manifest. Never run on launch."""
    root = _local(root)
    path = _file(root, "manifest.json")
    previous = path.read_bytes()
    manifest = json.loads(previous.decode("utf-8-sig"), object_pairs_hook=_unique)
    _include_web(manifest["assets"], include_web)
    folder = REQUIREMENTS.parent / "web"
    changed = []
    reviewed = {}
    for key, asset in manifest["assets"].items():
        if asset.get("location") != "web":
            continue
        name = asset["path"]
        if (key != "web-" + name or "/" in name
                or asset.get("kind") in ("weights", "projector")
                or Path(name).suffix not in {".js", ".css", ".html", ".svg", ".ico"}):
            raise ValueError("Unexpected web manifest entry")
        digest = reviewed[name] = _digest(_file(folder, name))
        if asset["sha256"] != digest:
            asset["sha256"] = digest
            changed.append(name)
    check = check_bundle(root, requirements=requirements, _candidate=manifest)
    if not check.ready:
        raise ValueError(check.report())
    if dry_run or not changed:
        return changed
    candidate = (json.dumps(manifest, indent=2, allow_nan=False) + "\n").encode("utf-8")
    staged = None
    try:
        with NamedTemporaryFile(dir=root, delete=False) as target:
            staged = Path(target.name)
            target.write(candidate)
            target.flush()
            os.fsync(target.fileno())
        # Model checks can take a while. Do not overwrite a concurrent edit or
        # approve a new version of a web file that changed during verification.
        for name, digest in reviewed.items():
            if _digest(_file(folder, name)) != digest:
                raise ValueError("A web file changed during verification. Review it and retry.")
        if _file(root, "manifest.json").read_bytes() != previous:
            raise ValueError("The kit manifest changed during verification. Review it and retry.")
        os.replace(staged, path)
    finally:
        if staged is not None:
            staged.unlink(missing_ok=True)
    return changed


def main(argv=None):
    import argparse
    parser = argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument("--refresh-web", type=Path, required=True, metavar="KIT",
                        help="Update declared local web hashes after reviewing source changes")
    parser.add_argument("--include-web", action="append", default=[], metavar="NAME",
                        help="Add a reviewed JS or CSS file from web. Repeat for each filename.")
    parser.add_argument("--dry-run", action="store_true",
                        help="Verify and report the candidate changes without writing anything")
    args = parser.parse_args(argv)
    try:
        names = refresh_web(args.refresh_web, include_web=args.include_web, dry_run=args.dry_run)
        print("Would update web files" if args.dry_run else "Updated web files", ", ".join(names) or "none")
    except (KeyError, OSError, TypeError, ValueError, AttributeError, RecursionError) as exc:
        parser.exit(1, f"Could not update web hashes. {exc}\n")


if __name__ == "__main__":
    main()
