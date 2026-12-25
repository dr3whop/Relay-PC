"""Create and restore a portable snapshot of a stopped Relay profile.

Run this file for a default backup, or use --help for backup, verify and restore.
Recognized state is selected by name. Pass --source or RELAY_DATA_DIR for custom
profiles. Config JSON is sanitized. Prompts and databases can contain private
content and are copied as data, so keep the resulting archives private.
"""

import argparse
from contextlib import closing
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path, PureWindowsPath
import re
import shutil
import sqlite3
import stat
import tempfile
from uuid import uuid4
import zipfile


MANIFEST = "manifest.json"
VERSION = 1
CHUNK_SIZE = 1024 * 1024
REDACTED = "[REDACTED]"
STATE_DIRS = {
    "config", "configs", "data", "state", "profile", "profiles", "prompts",
    "saved_prompts", "schedules", "memory", "learning", "chroma", "chromadb",
    "chroma_db", "index", "indexes",
}
EXCLUDED_DIRS = {
    ".git", ".venv", "venv", "models", "model_weights", "checkpoints",
    "outputs", "input", "inputs", "logs", "node_modules", "__pycache__", "backups",
}
STATE_NAMES = {
    "config", "settings", "preferences", "connections", "prompt", "prompts",
    "saved_prompts", "schedule", "schedules", "scheduler", "memory", "learning",
    "chroma", "chromadb", "chroma_db", "relay", "relay_config", "relay_settings",
}
SQLITE_SUFFIXES = {".db", ".sqlite", ".sqlite3"}
CHROMA_DIRS = {"chroma", "chromadb", "chroma_db"}
CHROMA_FILES = {
    "header.bin", "data_level0.bin", "length.bin", "link_lists.bin",
    "index_metadata.pickle", "index_metadata.json",
}
SECRET_KEYS = {
    "auth", "authorization", "proxyauthorization", "password", "passphrase",
    "passwd", "pwd", "apikey", "key", "pin", "token", "secret", "credentials",
    "credential", "cookie", "cookies", "setcookie", "bearer", "clientsecret",
    "privatekey", "signingkey", "encryptionkey", "pairingcode", "accesskey",
    "secretkey", "sessionid", "secrets", "authheaders",
}
SECRET_SUFFIXES = (
    "apikey", "password", "passphrase", "secret", "privatekey", "accesskey",
    "token", "tokens", "pin", "pairingcode", "authorization", "credential",
    "credentials", "pinhash", "pinsalt", "secretkey", "apikeys", "tokenhash",
)
TOKEN_SETTINGS = {
    "maxtokens", "maxnewtokens", "maxoutputtokens", "maxinputtokens", "mintokens",
    "minnewtokens", "contexttokens", "numtokens", "stoptokens", "reservedtokens",
}
INLINE_SECRET = re.compile(
    r"(?i)(\bbearer\s+)[a-z0-9._~+/=-]+|"
    r"(\b(?:https?|postgres(?:ql)?|redis|mysql|mongodb(?:\+srv)?)://)[^/\s?#]*:[^/\s?#]*@|"
    r"([?&](?:api[_-]?key|[a-z_]*token|pin|password|secret|sig|signature|code)=)[^&#\s]+|"
    r"\b(?:gh[pousr]_[a-z0-9_]{16,}|github_pat_[a-z0-9_]{16,}|"
    r"sk-(?:proj-|ant-)?[a-z0-9_-]{16,}|hf_[a-z0-9]{16,})\b"
)


def default_state_dir():
    """Locate a local profile without searching unrelated folders."""
    if location := os.environ.get("RELAY_DATA_DIR"):
        return Path(location).expanduser()
    script_dir = Path(__file__).resolve().parent
    candidates = []
    if local := os.environ.get("LOCALAPPDATA"):
        candidates.extend((Path(local) / "Relay", Path(local) / "Relay-PC"))
    candidates.extend((Path.home() / ".relay", script_dir / "data", script_dir))
    return next(
        (path for path in candidates if path.is_dir() and next(_state_files(path), None)),
        script_dir,
    )


def default_backup_dir():
    game_drive = Path("E:/")
    if os.name == "nt" and game_drive.is_dir():
        return game_drive / "Relay-Backups"
    return Path.home() / "Relay-Backups"


def _secret_key(key):
    normalized = re.sub(r"[^a-z0-9]", "", key.lower())
    return normalized not in TOKEN_SETTINGS and (
        normalized in SECRET_KEYS or normalized.endswith(SECRET_SUFFIXES)
    )


def _redact(value):
    if isinstance(value, dict):
        named_secret = any(
            isinstance(value.get(field), str) and _secret_key(value[field])
            for field in ("name", "key", "header", "env")
        )

        def redact_field(key, item):
            if named_secret and key in {"name", "key", "header", "env"}:
                return item
            if _secret_key(key) or (named_secret and key in {"value", "default", "data"}):
                return REDACTED if item is not None and item != "" else item
            return _redact(item)

        return {key: redact_field(key, item) for key, item in value.items()}
    if isinstance(value, list):
        return [_redact(item) for item in value]
    if isinstance(value, str):
        return INLINE_SECRET.sub(
            lambda match: (next((group for group in match.groups() if group), ""))
            + REDACTED + ("@" if match.group(2) else ""),
            value,
        )
    return value


def _is_link(path):
    info = path.lstat()
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    )


def _state_files(source):
    for root, dirs, files in os.walk(source, onerror=_raise_walk_error):
        directory = Path(root)
        parts = directory.relative_to(source).parts
        normalized = {part.lower().replace("-", "_") for part in parts}
        filenames = {name.lower() for name in files}
        chroma = bool(normalized & CHROMA_DIRS) or "chroma.sqlite3" in filenames
        # Include Chroma's UUID-named segment directories beside its database.
        dirs[:] = sorted(
            name for name in dirs
            if name.lower() not in EXCLUDED_DIRS
            and not name.startswith(".")
            and not _is_link(directory / name)
            and (
                name.lower().replace("-", "_") in STATE_DIRS
                or normalized & STATE_DIRS
                or (chroma and re.fullmatch(r"[0-9a-f-]{36}", name, re.I))
            )
        )
        if not chroma and parts and re.fullmatch(r"[0-9a-f-]{36}", parts[-1], re.I):
            chroma = (directory.parent / "chroma.sqlite3").is_file()
        for name in sorted(files):
            path = directory / name
            stem = path.stem.lower().replace("-", "_")
            suffix = path.suffix.lower()
            logical_name = stem.removeprefix("relay_")
            state_name = stem in STATE_NAMES or logical_name in STATE_NAMES or any(
                logical_name.startswith(prefix) for prefix in
                ("config_", "settings_", "prompt_", "schedule_", "memory_", "learning_", "chroma_")
            )
            selected = (
                suffix == ".json" and (state_name or bool(normalized & STATE_DIRS))
                or suffix in SQLITE_SUFFIXES and (state_name or bool(normalized & STATE_DIRS))
                or suffix in {".txt", ".md", ".jsonl"} and bool(normalized & {"prompts", "saved_prompts"})
                or chroma and name.lower() in CHROMA_FILES
            )
            if selected and not name.startswith(".") and not _is_link(path) and path.is_file():
                yield path


def _raise_walk_error(error):
    raise error


def _copy_sqlite(source, target):
    """Use SQLite's snapshot API so committed WAL records are included."""
    def check_progress(status, _remaining, _total):
        if status in {sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED}:
            raise OSError(f"Database is busy: {source.name}. Stop Relay and retry.")

    with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True, timeout=2)) as src:
        with closing(sqlite3.connect(target)) as dst:
            src.backup(dst, pages=128, progress=check_progress)


def _copy_and_digest(source, destination=None):
    digest = hashlib.sha256()
    size = 0
    while chunk := source.read(CHUNK_SIZE):
        size += len(chunk)
        digest.update(chunk)
        if destination is not None:
            destination.write(chunk)
    return {"sha256": digest.hexdigest(), "size": size}


def _portable_path(name):
    parts = name.split("/")
    if any(
        not part
        or part in {".", ".."}
        or part.endswith((".", " "))
        or re.search(r'[\\:<>|?*"\x00-\x1f]', part)
        or PureWindowsPath(part).is_reserved()
        for part in parts
    ):
        raise ValueError(f"Non-portable archive path: {name!r}")
    return parts


def create_backup(source_dir=None, target_dir=None):
    """Return the path to a verified ZIP. On failure, discard the pending ZIP."""
    source = Path(source_dir if source_dir is not None else default_state_dir()).resolve(strict=True)
    if not source.is_dir():
        raise NotADirectoryError(source)
    files = list(_state_files(source))
    if not files:
        raise ValueError(f"No recognized Relay state in {source}")
    target = Path(target_dir if target_dir is not None else default_backup_dir()).resolve()
    target.mkdir(parents=True, exist_ok=True)
    now = datetime.now(timezone.utc)
    final = target / f"Relay-{now:%Y%m%dT%H%M%S%fZ}-{uuid4().hex[:8]}.zip"
    manifest = {"version": VERSION, "created_utc": now.isoformat(), "files": {}}
    with tempfile.TemporaryDirectory(prefix=".relay-backup-", dir=target) as temporary:
        pending = Path(temporary) / "pending.zip"
        with zipfile.ZipFile(pending, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for path in files:
                name = path.relative_to(source).as_posix()
                _portable_path(name)
                with archive.open(name, "w", force_zip64=True) as archived:
                    if path.suffix.lower() == ".json":
                        try:
                            payload = json.loads(path.read_bytes(), object_pairs_hook=_unique_json)
                        except (ValueError, UnicodeError):
                            raise ValueError(f"Invalid JSON in {name}; backup canceled") from None
                        sanitized = REDACTED if _secret_key(path.stem) else _redact(payload)
                        payload = json.dumps(sanitized, indent=2, ensure_ascii=True).encode("utf-8")
                        archived.write(payload)
                        checksum = {"sha256": hashlib.sha256(payload).hexdigest(), "size": len(payload)}
                    else:
                        snapshot = path
                        if path.suffix.lower() in SQLITE_SUFFIXES:
                            snapshot = Path(temporary) / "sqlite-snapshot"
                            _copy_sqlite(path, snapshot)
                        with snapshot.open("rb") as stream:
                            checksum = _copy_and_digest(stream, archived)
                        if snapshot != path:
                            snapshot.unlink()
                manifest["files"][name] = checksum
            archive.writestr(MANIFEST, json.dumps(manifest, indent=2))
        verify_backup(pending)
        os.replace(pending, final)
    return final


def _unique_json(pairs):
    values = {}
    for key, value in pairs:
        if key in values:
            raise ValueError(f"Duplicate JSON field: {key!r}")
        values[key] = value
    return values


def _read_manifest(archive):
    names = set()
    spellings = {}
    for info in archive.infolist():
        parts = _portable_path(info.orig_filename)
        name = info.filename
        if name in names or stat.S_IFMT(info.external_attr >> 16) not in {0, stat.S_IFREG}:
            raise ValueError(f"Duplicate or non-file archive entry: {name!r}")
        names.add(name)
        for length in range(1, len(parts) + 1):
            prefix = "/".join(parts[:length])
            if spellings.setdefault(prefix.casefold(), prefix) != prefix:
                raise ValueError(f"Case collision at {prefix!r}")
    for name in names:
        if any(parent.as_posix() in names for parent in Path(name).parents):
            raise ValueError(f"File and directory collision at {name!r}")
    if MANIFEST not in names:
        raise ValueError("Backup manifest is missing")
    if archive.getinfo(MANIFEST).file_size > 8 * CHUNK_SIZE:
        raise ValueError("Backup manifest is too large")
    manifest = json.loads(archive.read(MANIFEST), object_pairs_hook=_unique_json)
    if not isinstance(manifest, dict) or type(manifest.get("version")) is not int or manifest["version"] != VERSION:
        raise ValueError("Unsupported backup manifest version")
    files = manifest.get("files")
    if not isinstance(files, dict) or not files or set(files) != names - {MANIFEST}:
        raise ValueError("Backup members do not match the manifest")
    for name, entry in files.items():
        if (
            not isinstance(entry, dict) or set(entry) != {"size", "sha256"}
            or type(entry["size"]) is not int or entry["size"] < 0
            or entry["size"] != archive.getinfo(name).file_size
            or not isinstance(entry["sha256"], str)
            or not re.fullmatch(r"[0-9a-f]{64}", entry["sha256"])
        ):
            raise ValueError(f"Invalid manifest record: {name!r}")
    return manifest


def _verify_member(archive, name, expected, destination=None):
    with archive.open(name) as stream:
        if _copy_and_digest(stream, destination) != expected:
            raise ValueError(f"Checksum mismatch: {name!r}")


def verify_backup(zip_path):
    """Return the verified manifest, raising on invalid paths, content or hashes."""
    with zipfile.ZipFile(zip_path) as archive:
        manifest = _read_manifest(archive)
        for name, expected in manifest["files"].items():
            _verify_member(archive, name, expected)
        return manifest


def _check_destination(path, *, directory):
    try:
        if _is_link(path):
            raise ValueError(f"Restore path traverses a link or junction: {path}")
    except FileNotFoundError:
        return False
    if (directory and not path.is_dir()) or (not directory and not path.is_file()):
        raise ValueError(f"Restore path has an incompatible type: {path}")
    return True


def restore_backup(zip_path, target_dir, dry_run=True):
    """Verify and plan a restore. Applying it skips identical files and refuses overwrites."""
    target = Path(os.path.abspath(Path(target_dir).expanduser()))
    with zipfile.ZipFile(zip_path) as archive:
        manifest = _read_manifest(archive)
        files = manifest["files"]
        for name, expected in files.items():
            _verify_member(archive, name, expected)
        for directory in (*reversed(target.parents), target):
            _check_destination(directory, directory=True)

        plan = {"target_dir": str(target), "dry_run": dry_run, "create": [], "unchanged": [], "conflicts": []}
        for name, expected in files.items():
            destination = target
            parts = _portable_path(name)
            for part in parts[:-1]:
                destination /= part
                _check_destination(destination, directory=True)
            destination /= parts[-1]
            if not _check_destination(destination, directory=False):
                plan["create"].append(name)
                continue
            with destination.open("rb") as stream:
                category = "unchanged" if _copy_and_digest(stream) == expected else "conflicts"
            plan[category].append(name)

        if dry_run:
            return plan
        if plan["conflicts"]:
            raise FileExistsError("Restore would overwrite: " + ", ".join(plan["conflicts"]))
        if not plan["create"]:
            return plan

        target.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=".relay-restore-", dir=target) as temporary:
            staging = Path(temporary)
            for index, name in enumerate(plan["create"]):
                with (staging / str(index)).open("wb") as stream:
                    _verify_member(archive, name, files[name], stream)
            installed = []
            try:
                for index, name in enumerate(plan["create"]):
                    destination = target / name
                    for directory in reversed(destination.parents):
                        if directory == target or target in directory.parents:
                            _check_destination(directory, directory=True)
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    # Exclusive creation also works on portable drives without hard links.
                    with destination.open("xb") as output:
                        installed.append(destination)
                        with (staging / str(index)).open("rb") as stream:
                            shutil.copyfileobj(stream, output, CHUNK_SIZE)
            except BaseException:
                for destination in reversed(installed):
                    destination.unlink(missing_ok=True)
                raise
    return plan


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    actions = parser.add_subparsers(dest="action")
    backup = actions.add_parser("backup", help="create a snapshot of a stopped profile")
    backup.add_argument("--source", type=Path)
    backup.add_argument("--target", type=Path)
    verify = actions.add_parser("verify", help="verify the archive manifest and all checksums")
    verify.add_argument("archive", type=Path)
    restore = actions.add_parser("restore", help="preview a restore; --apply writes files")
    restore.add_argument("archive", type=Path)
    restore.add_argument("target", type=Path)
    restore.add_argument("--apply", action="store_true")
    args = parser.parse_args(argv)
    try:
        if args.action == "verify":
            result = verify_backup(args.archive)
        elif args.action == "restore":
            result = restore_backup(args.archive, args.target, dry_run=not args.apply)
        else:
            result = str(create_backup(getattr(args, "source", None), getattr(args, "target", None)))
    except (OSError, ValueError, sqlite3.Error, zipfile.BadZipFile, NotImplementedError, RuntimeError) as error:
        parser.exit(1, f"{error}\n")
    print(json.dumps(result, indent=2))
    return 1 if isinstance(result, dict) and result.get("conflicts") else 0


if __name__ == "__main__":
    raise SystemExit(main())
