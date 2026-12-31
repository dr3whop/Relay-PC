"""Read local Git branch pointers from one existing, explicitly granted PC folder.

The granted-folder preview reads refs directly. Source-update checkpoints use
local Git only on Relay's own checkout, outside the granted-folder API.
"""
from contextlib import contextmanager
from html import escape
import os
from pathlib import Path
import re
import stat
import subprocess
from tempfile import TemporaryDirectory
import time
from uuid import uuid4

from desk import check
import workspace_files as fs


def _git(root, *args, index=None):
    env = {key: value for key, value in os.environ.items() if not key.upper().startswith("GIT_")}
    if index is not None:
        env["GIT_INDEX_FILE"] = str(index)
    env.update(GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="never")
    return subprocess.run(
        ["git", "-C", str(root), "-c", "core.fsmonitor=false", "-c", "core.hooksPath=" + os.devnull, *args],
        env=env, timeout=15, stdin=subprocess.DEVNULL, capture_output=True, check=True,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    ).stdout.rstrip(b"\r\n")


def merged_pr_summary(root, search=""):
    """Read the saved main tracking ref without a network request."""
    tracking = "refs/remotes/origin/main"
    refs = _git(root, "rev-parse", "HEAD", tracking).splitlines()
    if len(refs) != 2:
        raise ValueError("Missing saved Git references.")
    merged = []
    terms = {word.casefold() for word in re.findall(r"[A-Za-z0-9]+", search)[:12] if len(word) > 2}
    limit = "120" if terms else "12"
    for line in _git(root, "log", "--first-parent", "-n", limit, "--format=%h%x09%s", tracking).splitlines():
        item = re.fullmatch(rb"([0-9a-f]+)\t([^\x00-\x1f]{1,180}) \(#([0-9]{1,8})\)", line)
        if item:
            commit, title, number = item.groups()
            if _CHANGELOG_PRIVATE.search(title) or _SECRET_CONTENT.search(title):
                continue
            merged.append({"pr": int(number), "commit": commit.decode(), "title": title.decode("utf-8", "replace")})
    if terms:
        ranked = []
        for row in merged:
            words = set(re.findall(r"[a-z0-9]+", row["title"].casefold()))
            score = len(words & terms)
            if score >= min(2, len(terms)):
                ranked.append((score,row))
        ranked.sort(key=lambda item: item[0],reverse=True)
        merged = [row for _,row in ranked]
    return {"matches_saved_main": refs[0] == refs[1], "merged_prs": merged[:5],
            "history_source": "Local origin/main tracking ref. Refresh with the normal GitHub sync."}


_PRIVATE_PATH = re.compile(
    rb"(?:^|/)(?:local-reports(?:/|$)|(?:\.env(?:\.[^/]*)?|\.?tokens?(?:\.[^/]*)?|"
    rb"\.git-credentials|(?:credentials|secrets)\.(?:json|ya?ml|toml)|id_(?:rsa|ed25519))(?:/|$))",
    re.IGNORECASE,
)
_SECRET_CONTENT = re.compile(
    rb"(?:\b(?:gh[pousr]_|github_pat_)[a-zA-Z0-9_]{20,}\b|"
    rb"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY-----|"
    rb"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b)"
)


_CHANGELOG_TOPICS = (
    ("Voice & Media", re.compile(
        r"\b(?:voice|audio|talk|speech|spoken|dictation|whisper|narration|music|comfyui|ltx|"
        r"video|movie|cinematic|image|photo|tts|stt)\b", re.IGNORECASE)),
    ("Desktop & Mobile", re.compile(
        r"\b(?:desktop|mobile|iphone|android|clipboard|macros?|screen|overlay|telemetry|"
        r"pairing|ergonomics|ui)\b", re.IGNORECASE)),
    ("AI & Reasoning", re.compile(
        r"\b(?:ai|reasoning|models?|qwen|ora|planning|memory|chromadb|retrieval|research|"
        r"handoffs?|inference|prompts?)\b", re.IGNORECASE)),
)
_CHANGELOG_PRIVATE = re.compile(
    rb"[/\\@]|[\x00-\x1f\x7f]|"
    rb"(?<!\w)\.(?:env|git-credentials|token)(?!\w)|"
    rb"(?<!\w)(?:local-reports|id_rsa|id_ed25519|localhost)(?!\w)|"
    rb"\b[\w.-]+\.(?:local|lan|internal)\b|"
    rb"\b(?:\d{1,3}\.){3}\d{1,3}\b|(?:[0-9a-f]{0,4}:){2,}[0-9a-f]{0,4}(?!\w)|"
    rb"\b(?:desktop|laptop)-[a-z0-9]{5,}\b|"
    rb"\b(?:bearer\s+\S+|(?:token|secret|password|api[-_ ]?key|authorization)\s*[:=])|"
    rb"\b(?:sk[-_]|xox[baprs]-|glpat-|AIza|eyJ)[a-z0-9_.-]{12,}\b|"
    rb"(?<![\w-])(?=[\w-]*\d)[a-z0-9_-]{24,}(?![\w-])",
    re.IGNORECASE,
)


def generate_changelog_summary(limit=30):
    """Return grouped Markdown for up to limit non-merge subjects in Relay's checkout.

    Subjects with path or credential indicators are omitted. Repeated subjects
    appear once. Git failures raise ValueError without including command output.
    """
    if type(limit) is not int or limit < 0:
        raise ValueError("Changelog limit must be a nonnegative integer.")
    if limit == 0:
        return ""

    try:
        history = _git(Path(__file__).resolve().parent, "log", "--no-merges",
                       "--format=%s", "--max-count=" + str(limit), "HEAD", "--")
    except (OSError, subprocess.SubprocessError):
        raise ValueError("Could not read Relay's Git history.") from None

    groups = {
        "AI & Reasoning": [],
        "Voice & Media": [],
        "Desktop & Mobile": [],
        "Developer & Infrastructure": [],
    }
    seen = set()
    for raw in history.split(b"\n"):
        if _CHANGELOG_PRIVATE.search(raw) or _SECRET_CONTENT.search(raw):
            continue
        subject = raw.decode("utf-8", errors="replace").strip()
        if not subject or subject.casefold() in seen:
            continue
        seen.add(subject.casefold())
        category = next((heading for heading, pattern in _CHANGELOG_TOPICS if pattern.search(subject)),
                        "Developer & Infrastructure")
        safe_subject = re.sub(r"([*_~\[\]\x60])", r"\\\1", escape(subject, quote=False))
        groups[category].append("- " + safe_subject)

    sections = [
        "### " + heading + "\n\n" + "\n".join(subjects) + "\n"
        for heading, subjects in groups.items() if subjects
    ]
    return "\n".join(sections)


def check_pr_readiness(root, base="origin/main", *, require_clean=False):
    """Check local branch history and the index. Return the checked HEAD or raise ValueError.

    Use require_clean just before publishing to ensure tracked changes are
    committed and the branch has a diff. Untracked files stay outside the check.
    """
    root = Path(root).resolve()
    try:
        if Path(os.fsdecode(_git(root, "rev-parse", "--show-toplevel"))).resolve() != root:
            raise ValueError("Run PR readiness from the root of the checkout.")
        _git(root, "symbolic-ref", "--quiet", "HEAD")
        head = _git(root, "rev-parse", "--verify", "HEAD^{commit}").decode("ascii")
        base_commit = _git(root, "rev-parse", "--verify", "--end-of-options",
                           base + "^{commit}").decode("ascii")
        fork = _git(root, "merge-base", base_commit, head).decode("ascii")
        if _git(root, "ls-files", "--unmerged", "-z"):
            raise ValueError("Resolve merge conflicts before publishing.")

        staged = ("diff", "--cached", head)
        published = ("log", "--format=", "--diff-merges=first-parent", base_commit + ".." + head)
        options = ("--no-renames", "--no-ext-diff", "--no-textconv", "--no-color")
        for command in (staged, published):
            paths = _git(root, *command, *options, "--name-only", "-z", "--diff-filter=ACMT", "--")
            if any(_PRIVATE_PATH.search(path) or _SECRET_CONTENT.search(path)
                   for path in paths.split(b"\0")):
                raise ValueError("Remove private paths from the index and branch history before publishing.")
            patch = _git(root, *command, *options, "--text", "--unified=0", "--diff-filter=ACMT", "--")
            if any(_SECRET_CONTENT.search(line[1:]) for line in patch.split(b"\n")
                   if line.startswith(b"+")):
                raise ValueError("Remove credential material from the index and branch history before publishing.")

        try:
            _git(root, *staged, "--check", "--")
            _git(root, "diff", "--check", fork, head, "--")
        except subprocess.CalledProcessError:
            raise ValueError("Fix whitespace errors or conflict markers in the staged or branch diff.") from None

        if require_clean:
            if _git(root, "status", "--porcelain=v1", "--untracked-files=no", "--ignore-submodules=none"):
                raise ValueError("Commit all tracked changes before publishing.")
            if not _git(root, "diff", "--name-only", "-z", fork, head, "--"):
                raise ValueError("The branch has no changes to publish.")
        if _git(root, "rev-parse", "--verify", "HEAD^{commit}").decode("ascii") != head:
            raise ValueError("HEAD changed during validation. Run the PR check again.")
    except (OSError, subprocess.SubprocessError, UnicodeError):
        raise ValueError("Could not verify the current Git branch, base or index.") from None
    return head


def source_checkpoint(root, *, allow_verified_edits=False):
    """Tag the tracked source without moving HEAD or modifying the working index."""
    if Path(os.fsdecode(_git(root, "rev-parse", "--show-toplevel"))).resolve() != root.resolve():
        raise ValueError("Relay must be installed at the root of a local Git checkout.")
    head = _oid(_git(root, "rev-parse", "--verify", "HEAD").decode("ascii"))
    if not head:
        raise ValueError("Relay has no local Git commit to checkpoint.")
    dirty = _git(root, "status", "--porcelain=v1", "--untracked-files=no", "--ignore-submodules=none")
    if dirty:
        # The caller has already verified every tracked byte against its last
        # successful installation. Refuse staged changes even in that case.
        if not allow_verified_edits or any(line[:1] != b" " or line[1:2] != b"M" for line in dirty.splitlines()):
            raise ValueError("Commit or set aside local source changes before installing an improvement.")
        with TemporaryDirectory(prefix="relay-checkpoint-") as folder:
            index = Path(folder) / "index"
            _git(root, "read-tree", head, index=index)
            _git(root, "add", "--update", "--", ".", index=index)
            tree = _git(root, "write-tree", index=index).decode("ascii")
            head = _git(root, "-c", "user.name=Relay", "-c", "user.email=relay@localhost",
                        "-c", "commit.gpgSign=false", "commit-tree", tree, "-p", head,
                        "-m", "Checkpoint verified local Relay source", index=index).decode("ascii")
    tag = "relay-checkpoint-" + time.strftime("%Y%m%dT%H%M%SZ", time.gmtime()) + "-" + uuid4().hex[:8]
    _git(root, "update-ref", "refs/tags/" + tag, head, "0" * len(head))
    if _git(root, "rev-parse", "--verify", "refs/tags/" + tag).decode("ascii") != head:
        raise ValueError("The local Git checkpoint could not be verified.")
    return tag


MAX_REFS = 80
MAX_VISITS = 512
MAX_PACKED = 1024 * 1024
_MAX_DEPTH = 8
_ACCESS = "Choose a folder explicitly granted to this chat on your signed-in PC."
_LAYOUT = "Choose an ordinary local repository with a .git directory. Linked worktrees, submodules and reftables are unsupported."
_INVALID = "Unsupported or incomplete Git metadata. Finish any Git operation and retry."
_LARGE = "This repository exceeds the local branch preview limits."
_OID = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})")


def _grant(core, session, data):
    owner = session.get("id") if isinstance(session, dict) else None
    check(isinstance(owner, str) and core.desktop_session(owner), _ACCESS)
    check(isinstance(data, dict) and set(data) <= {"root", "topic", "draft"}, _ACCESS)
    topic, draft = data.get("topic"), data.get("draft")
    check(topic in ("", None) or isinstance(topic, str), _ACCESS)
    if topic:
        check(draft in ("", None) and re.fullmatch("[0-9a-f]{24}", topic)
              and core.topic_allowed(topic, "owner"), _ACCESS)
    else:
        check(isinstance(draft, str) and re.fullmatch("[0-9a-f]{24}", draft), _ACCESS)
        topic = "draft-" + draft
    grant = core.grants.get((owner, topic))
    check(grant is not None, _ACCESS)
    root = grant.root(data.get("root"))
    check(root.get("full") is False, _ACCESS)
    return grant, root


def _branch(name):
    # Branch names are display values only. Never join a string from HEAD or
    # packed-refs to a filesystem path, even after validating it.
    check(0 < len(name) <= 255 and name.isprintable() and not name.startswith("-")
          and ".." not in name and "@{" not in name and not re.search(r"[ ~^\[]", name)
          and all(fs._valid(part) and not part.startswith(".") and not part.endswith(".lock")
                  for part in name.split("/")), _INVALID)
    return name


def _oid(value):
    check(_OID.fullmatch(value) and value.strip("0"), _INVALID)
    return value


@contextmanager
def _pin(path, *, protect_contents=False):
    # Deny rename/delete while the Windows file is checked and read. Open
    # reparse points themselves and never recall offline file content.
    if os.name != "nt":
        yield
        return
    # Read access also makes FILE_SHARE_READ exclude concurrent data writers.
    access = 0x80000000 if protect_contents else 0x80
    handle = fs._kernel.CreateFileW(str(path), access, 1, None, 3, 0x00300000, None)
    if handle == fs.wt.HANDLE(-1).value:
        raise fs.ctypes.WinError(fs.ctypes.get_last_error())
    try:
        yield
    finally:
        fs._kernel.CloseHandle(handle)


def _read(path, limit=1024):
    with _pin(path):
        info = path.lstat()
        check(fs._regular(info) and not getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_OFFLINE,
              _INVALID)
        check(info.st_size <= limit, _LARGE)
        raw, size = fs._read(path, limit)
        check(len(raw) == size, _INVALID)
    return raw.decode("utf-8").removesuffix("\n").removesuffix("\r")


def _packed(folder):
    result = {}
    try:
        text = _read(folder / "packed-refs", MAX_PACKED)
    except FileNotFoundError:
        return result
    check(text.count("\n") < 20_000, _LARGE)
    for line in text.splitlines():
        if not line or line.startswith(("#", "^")):
            continue
        value, space, ref = line.partition(" ")
        check(space and ref.startswith("refs/"), _INVALID)
        if ref.startswith("refs/heads/"):
            branch = _branch(ref[len("refs/heads/"):])
            check(branch not in result, _INVALID)
            result[branch] = _oid(value)
    return result


def _loose(folder, refs):
    # Scan only refs/heads, with bounded depth and visit count. A matching
    # loose branch takes precedence over an older packed value.
    visits = 0

    def walk(parts):
        nonlocal visits
        check(len(parts) <= _MAX_DEPTH, _LARGE)
        with fs._folder(folder, ["refs", "heads", *parts]) as current, os.scandir(current) as items:
            for item in items:
                visits += 1
                check(visits <= MAX_VISITS, _LARGE)
                branch = _branch("/".join([*parts, item.name]))
                info = item.stat(follow_symlinks=False)
                check(fs._plain(info), _INVALID)
                if stat.S_ISDIR(info.st_mode):
                    walk([*parts, item.name])
                else:
                    # Windows DirEntry does not provide a reliable link count.
                    # _read checks the actual file and its opened handle.
                    check(stat.S_ISREG(info.st_mode), _INVALID)
                    refs[branch] = _oid(_read(current / item.name))

    walk([])


def _inspect(root):
    try:
        with fs._folder(root, allow_drive=False) as base:
            info = (base / ".git").lstat()
            check(stat.S_ISDIR(info.st_mode) and fs._plain(info), _LAYOUT)
        with fs._folder(root, [".git"], allow_drive=False) as folder:
            for unsupported in ("commondir", "reftable"):
                try:
                    (folder / unsupported).lstat()
                except FileNotFoundError:
                    continue
                raise ValueError(_LAYOUT)
            head = _read(folder / "HEAD")
            branch = None
            if head.startswith("ref: refs/heads/"):
                branch = _branch(head[len("ref: refs/heads/"):])
            else:
                _oid(head)
            refs = _packed(folder)
            _loose(folder, refs)
            check(_read(folder / "HEAD") == head, _INVALID)
    except (FileNotFoundError, NotADirectoryError):
        raise ValueError(_LAYOUT) from None
    except (OSError, UnicodeError):
        raise ValueError("Could not read Git metadata. Check local access and UTF-8 branch names.") from None
    names = sorted(refs, key=lambda name: (name != branch, name))
    return dict(branch=branch, detached=branch is None, commit=head if branch is None else refs.get(branch),
                refs=[dict(name=name, commit=refs[name]) for name in names[:MAX_REFS]],
                truncated=len(names) > MAX_REFS)


def inspect_repository(core, session, data):
    """Inspect just the root ID in the caller's own topic or draft. Keep no cache."""
    with core.lock:
        grant, root = _grant(core, session, data)
        revision = grant.revision
        result = _inspect(root["path"])
        current, selected = _grant(core, session, data)
        check(current is grant and selected is root, _ACCESS)
        grant.require(revision)
        return dict(id=root["id"], kind="git", project="owner", capability="read",
                    target=Path(root["path"]).name, last_access=time.time(), **result)
