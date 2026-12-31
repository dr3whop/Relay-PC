"""Read-only folder health checks and reversible moves within a user folder.

For a trusted folder such as Downloads, call plan_folder_organization(path)
to preview moves. Calling it with apply=True rescans and applies eligible
moves. Keep the returned receipt and pass it to undo_folder_organization to
restore moved files. Undo leaves category directories in place.
"""

from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR, localcontext
import hashlib
import math
import os
from pathlib import Path
import re
import stat
import time


_SIZE = re.compile(
    r"(?<![\w.,+\-])(?P<amount>[+-]?[0-9]+(?:\.[0-9]+)?)\s*"
    r"(?P<unit>bytes?|[kmgt]i?b|b)\b", re.I
)
_SIZE_MULTIPLIERS = {"b": 1, "byte": 1, "bytes": 1}
for _power, _prefix in enumerate("kmgt", 1):
    _SIZE_MULTIPLIERS[_prefix + "b"] = 1000**_power
    _SIZE_MULTIPLIERS[_prefix + "ib"] = 1024**_power

_DAY_SECONDS = 86400
_REPOSITORY_MARKERS = (".git", ".hg", ".svn")
_CATEGORIES = {
    "Documents": {".csv", ".doc", ".docx", ".md", ".odp", ".ods", ".odt", ".pdf",
                  ".ppt", ".pptx", ".rtf", ".txt", ".xls", ".xlsx"},
    "Images": {".avif", ".bmp", ".gif", ".heic", ".jpeg", ".jpg", ".png", ".tiff", ".webp"},
    "Video": {".avi", ".mkv", ".mov", ".mp4", ".webm"},
    "Audio": {".aac", ".flac", ".m4a", ".mp3", ".ogg", ".wav"},
    "Archives": {".7z", ".gz", ".rar", ".tar", ".zip"},
}
_CATEGORY_BY_SUFFIX = {
    suffix: category for category, suffixes in _CATEGORIES.items() for suffix in suffixes
}


def _is_link(info):
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    )


def _is_hidden(path, info):
    return path.name.startswith(".") or bool(
        getattr(info, "st_file_attributes", 0)
        & (stat.FILE_ATTRIBUTE_HIDDEN | stat.FILE_ATTRIBUTE_SYSTEM)
    )


def _file_identity(info):
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns)


def _root(target_dir):
    path = Path(os.path.abspath(target_dir))
    for component in (*reversed(path.parents), path):
        info = component.lstat()
        if _is_link(info) or not stat.S_ISDIR(info.st_mode):
            raise ValueError(f"Expected a directory without links or junctions: {component}")
    return path.resolve(strict=True)


def _is_repository(path):
    for marker in _REPOSITORY_MARKERS:
        try:
            (path / marker).lstat()
        except FileNotFoundError:
            continue
        return True
    return False


def _organization_root(target_dir):
    path = _root(target_dir)
    if path == Path(path.anchor) or path == Path.home().resolve():
        raise ValueError(f"Cannot organize a drive, share, or home root: {path}")

    if os.name == "nt":
        if path == Path(path.anchor) / "Users":
            raise ValueError(f"Cannot organize the user profiles directory: {path}")
        protected_names = ("Windows", "Program Files", "Program Files (x86)",
                           "ProgramData", "$Recycle.Bin", "System Volume Information",
                           "Recovery", "Windows.old")
        protected = [Path(path.anchor) / name for name in protected_names]
        protected.extend(
            Path(os.environ[name]).resolve()
            for name in ("SystemRoot", "ProgramFiles", "ProgramFiles(x86)", "ProgramData")
            if os.environ.get(name)
        )
    else:
        protected = [Path("/") / name for name in
                     ("bin", "boot", "dev", "etc", "lib", "lib64", "opt", "proc",
                      "root", "run", "sbin", "sys", "usr", "var")]
    if any(path.is_relative_to(directory) for directory in protected):
        raise ValueError(f"Cannot organize a system directory: {path}")
    if any(_is_repository(directory) for directory in (path, *path.parents)):
        raise ValueError(f"Cannot organize inside a repository: {path}")
    return path


def _report_error(errors, path, exc):
    errors.append({"path": str(path), "error": str(exc)})


def _entries(directory, errors):
    try:
        return sorted(directory.iterdir())
    except OSError as exc:
        _report_error(errors, directory, exc)
        return []


def _regular_files(directory, errors, *, recursive):
    pending = [directory]
    while pending:
        for path in _entries(pending.pop(), errors):
            try:
                info = path.lstat()
            except OSError as exc:
                _report_error(errors, path, exc)
                continue
            if _is_link(info) or _is_hidden(path, info):
                continue
            if stat.S_ISREG(info.st_mode):
                yield path, info
            elif recursive and stat.S_ISDIR(info.st_mode):
                pending.append(path)


def _sha256(path, expected):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        if _file_identity(os.fstat(stream.fileno())) != expected:
            raise OSError("File changed before hashing")
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
        if _file_identity(os.fstat(stream.fileno())) != expected:
            raise OSError("File changed while hashing")
    if _file_identity(path.lstat()) != expected:
        raise OSError("File changed while hashing")
    return digest.hexdigest()


def requested_size_threshold(request):
    """Return the exact inclusive byte floor for one explicit size expression."""
    sizes = list(_SIZE.finditer(request))
    if not sizes:
        return None
    if len(sizes) != 1:
        raise ValueError("Specify one minimum file size, such as 1 MiB.")
    size, = sizes
    prefix = request[:size.start()].rstrip()
    if re.search(r"\b(?:less than|at most|up to|under|below|smaller than)\b$", prefix, re.I):
        raise ValueError("Folder scan filters large files by a minimum size.")
    exclusive = re.search(r"\b(?:over|above|more than|larger than|greater than)\b$", prefix, re.I)
    amount = size["amount"]
    if len(amount) > 30 or amount.startswith("-"):
        raise ValueError("Specify a non-negative file size within the supported range.")
    with localcontext() as context:
        context.prec = 50
        count = Decimal(amount) * _SIZE_MULTIPLIERS[size["unit"].lower()]
        if count > 2**63 - 1:
            raise ValueError("Specify a smaller minimum file size.")
        return int(count.to_integral_value(rounding=ROUND_FLOOR)) + 1 if exclusive else int(
            count.to_integral_value(rounding=ROUND_CEILING))


def scan_directory_health(target_dir, *, large_bytes=100 * 1024**2, stale_days=90):
    """Report regular files at least large_bytes or older than stale_days.

    Age uses last modification time. The recursive scan skips hidden files
    and reparse points. Results are JSON-serializable and file errors are
    reported individually. Only files with a matching size are hashed.
    """
    if not math.isfinite(large_bytes) or large_bytes < 0:
        raise ValueError("large_bytes must be non-negative and finite")
    if not math.isfinite(stale_days) or stale_days < 0:
        raise ValueError("stale_days must be non-negative and finite")
    root = _root(target_dir)
    cutoff = time.time() - stale_days * _DAY_SECONDS
    report = {
        "target_dir": str(root), "large_files": [], "stale_files": [],
        "duplicate_groups": [], "errors": [], "minimum_size_bytes": large_bytes,
        "file_count": 0, "total_bytes": 0,
    }
    by_size = {}
    for path, info in _regular_files(root, report["errors"], recursive=True):
        entry = {"path": str(path), "size_bytes": info.st_size, "modified_at": info.st_mtime}
        report["file_count"] += 1
        report["total_bytes"] += info.st_size
        if info.st_size >= large_bytes:
            report["large_files"].append(entry)
        if info.st_mtime < cutoff:
            report["stale_files"].append(entry)
        by_size.setdefault(info.st_size, []).append((path, _file_identity(info)))

    for size, files in sorted(by_size.items()):
        if len(files) < 2:
            continue
        by_digest = {}
        for path, identity in files:
            try:
                by_digest.setdefault(_sha256(path, identity), []).append(str(path))
            except OSError as exc:
                _report_error(report["errors"], path, exc)
        for digest, paths in sorted(by_digest.items()):
            if len(paths) > 1:
                report["duplicate_groups"].append(
                    {"sha256": digest, "size_bytes": size, "paths": sorted(paths)}
                )
    return report


def _check_category(path, *, create=False):
    if create:
        path.mkdir(exist_ok=True)
    try:
        info = path.lstat()
    except FileNotFoundError:
        if not create:
            return
        raise
    if (_is_link(info) or _is_hidden(path, info) or not stat.S_ISDIR(info.st_mode)
            or _is_repository(path) or info.st_dev != path.parent.stat().st_dev):
        raise OSError(f"Unsafe category directory: {path}")


def _move_file(source, destination, identity):
    info = source.lstat()
    if (_is_link(info) or _is_hidden(source, info) or not stat.S_ISREG(info.st_mode)
            or _file_identity(info) != tuple(identity)):
        raise OSError(f"Source changed: {source}")
    if os.name == "nt":
        source.rename(destination)  # Windows fails if the destination already exists.
        return
    # POSIX rename replaces existing destinations. An exclusive hard link
    # preserves the file identity and fails without writing on collision.
    os.link(source, destination, follow_symlinks=False)
    try:
        source.unlink()
    except OSError:
        destination.unlink()
        raise


def plan_folder_organization(target_dir, apply=False):
    """Preview top-level moves into categories, or apply with explicit True.

    Unknown extensions and occupied destinations are skipped. Each completed
    move is recorded with its inverse and original file identity. Keep this
    result to undo moves even when another move failed.
    """
    if not isinstance(apply, bool):
        raise TypeError("apply must be a bool")
    root = _organization_root(target_dir)
    result = {"target_dir": str(root), "dry_run": not apply, "moves": [],
              "completed_moves": [], "skipped": [], "errors": []}
    for source, info in _regular_files(root, result["errors"], recursive=False):
        category = _CATEGORY_BY_SUFFIX.get(source.suffix.lower())
        if category is None:
            continue
        destination = root / category / source.name
        try:
            _check_category(destination.parent)
            if os.path.lexists(destination):
                result["skipped"].append({"path": str(source), "reason": "Destination exists"})
                continue
        except OSError as exc:
            _report_error(result["errors"], source, exc)
            continue
        move = {"source": str(source), "destination": str(destination),
                "undo": {"source": str(destination), "destination": str(source)},
                "identity": list(_file_identity(info))}
        result["moves"].append(move)

    if apply:
        for move in result["moves"]:
            source = Path(move["source"])
            destination = Path(move["destination"])
            try:
                _organization_root(root)
                _check_category(destination.parent, create=True)
                _move_file(source, destination, move["identity"])
            except (OSError, ValueError) as exc:
                _report_error(result["errors"], source, exc)
            else:
                result["completed_moves"].append(move)
    return result


def preview_duplicate_cleanup(target_dir, keep_file):
    """Compare top-level files with a named original. Never propose moves or apply changes."""
    if not keep_file or any(character in keep_file for character in "/\\:"):
        raise ValueError("Name the exact file to keep in the selected folder.")
    root = _organization_root(target_dir)
    result = {"target_dir": str(root), "dry_run": True, "moves": [], "completed_moves": [],
              "skipped": [], "errors": [], "duplicate_candidates": [], "potential_reclaim_bytes": 0}
    inventory = dict(_regular_files(root, result["errors"], recursive=False))
    original = root / keep_file
    if original not in inventory:
        raise ValueError("The file to keep must be a visible regular file in the selected folder.")
    baseline = inventory.pop(original)
    original_identity = _file_identity(baseline)
    digest = _sha256(original, original_identity)
    result["keep_file"] = str(original)
    result["sha256"] = digest
    largest = None
    for path, info in inventory.items():
        identity = _file_identity(info)
        if identity == original_identity:
            result["skipped"].append({"path": str(path), "reason": "Shares the original file identity"})
            continue
        if info.st_size == baseline.st_size:
            try:
                duplicate = _sha256(path, identity) == digest
            except OSError as exc:
                _report_error(result["errors"], path, exc)
                continue
            if duplicate:
                result["duplicate_candidates"].append({"path": str(path), "size_bytes": info.st_size})
                if info.st_nlink == 1:
                    result["potential_reclaim_bytes"] += info.st_size
                continue
        if largest is None or info.st_size > largest["size_bytes"]:
            largest = {"path": str(path), "size_bytes": info.st_size}
    if _file_identity(original.lstat()) != original_identity:
        raise OSError("The original changed during the preview.")
    if largest:
        result["largest_other_file"] = largest
    return result


def undo_folder_organization(receipt):
    """Reverse completed moves from a receipt without replacing any files."""
    root = _organization_root(receipt["target_dir"])
    result = {"restored_files": [], "errors": []}
    for move in reversed(receipt["completed_moves"]):
        source = Path(move["undo"]["source"])
        destination = Path(move["undo"]["destination"])
        try:
            _organization_root(root)
            category = _CATEGORY_BY_SUFFIX.get(destination.suffix.lower())
            if (destination.parent != root or category is None
                    or source != root / category / destination.name
                    or destination.name in ("", ".", "..")):
                raise ValueError("Undo move is outside its original folder or category")
            _check_category(source.parent)
            _move_file(source, destination, move["identity"])
        except (OSError, ValueError) as exc:
            _report_error(result["errors"], source, exc)
        else:
            result["restored_files"].append(str(destination))
    return result
