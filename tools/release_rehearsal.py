"""Rehearse a reviewed, local Relay commit. Never run a server or installer.

Use the existing virtual environment. The default retains no files. --keep
creates one new archive under local-reports, and --verify compares that exact
archive with a fresh build. Neither option accepts an arbitrary input path.
"""
import argparse
from contextlib import closing
from hashlib import sha256
import io
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import stat
import subprocess
import sys
import sysconfig
import tempfile
from types import SimpleNamespace
from zipfile import ZipFile, ZipInfo

ROOT = Path(__file__).absolute().parents[1]
if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))
from tools.offline_assets import _local

_OID = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})")
_MAX_FILE = 8 * 1024**2
_MAX_TREE = 64 * 1024**2
_REQUIRED = frozenset({
    ".gitignore", ".gitattributes", "Start.cmd", "Check.cmd", "FIRST_SESSION.html",
    "CHANGELOG.md", "requirements.txt", "bootstrap.py", "relay.py", "projects.py",
    "space_files.py", "web/index.html", "web/app.js", "tools/required_tests.json",
    "tools/patch_report.py", "tools/offline_assets.py", "docs/RELEASES.md",
})
# In addition to the exact reviewed exceptions in the committed .gitignore,
# reject runtime folders, logs, profiles and arbitrary new binary assets.
_PUBLIC = re.compile(
    r"(?:\.gitattributes|\.gitignore|Lucide-LICENSE\.txt|requirements\.txt|voice_en\.txt|"
    r"[\w -]+\.(?:md|py|cmd|html)|test_[\w-]+\.js|"
    r"(?:tests|tools)/[\w-]+\.py|tools/required_tests\.json|"
    r"noca_win/(?:[\w-]+\.(?:md|py)|LICENSE|NOTICE)|"
    r"web/(?:[\w-]+\.(?:html|css|js|svg)|relay\.ico)|"
    r"\.github/(?:(?:ISSUE_TEMPLATE/)?[\w-]+\.md|workflows/check\.yml)|"
    r"docs/(?:[\w-]+\.md|previews/[\w-]+\.html|samples/(?:README\.md|"
    r"print-log\.(?:csv|xlsx)|clear\.png|covered\.png|label-card\.json)))", re.ASCII)
_CHECKS = ("clean_commit", "reproducible_zip", "extracted_bytes", "offline_core",
           "legacy_migration", "interrupted_job", "project_isolation", "stopped_copy",
           "restored_uploads", "legacy_rollback")
_PENDING = ("full_test_suite", "dependency_install", "previous_release_binary", "real_profile",
            "live_offline_runtime", "browser_accessibility", "privacy_review", "optional_phone")


class RehearsalError(ValueError):
    """Messages are fixed. Do not return local paths or Git/child diagnostics."""


def _require(ok, message):
    if not ok:
        raise RehearsalError(message)


def _git(root, *args, stdin=b""):
    git = shutil.which("git.exe" if os.name == "nt" else "git")
    _require(git, "A local Git installation is required.")
    env = {k: os.environ[k] for k in ("SystemRoot", "WINDIR", "PATH", "TEMP", "TMP") if k in os.environ}
    env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_TERMINAL_PROMPT="0",
               GIT_ALLOW_PROTOCOL="", GIT_NO_LAZY_FETCH="1")
    p = subprocess.run([git, "--no-optional-locks", "--no-replace-objects", "--no-lazy-fetch",
                        "-c", "core.fsmonitor=false", *args], cwd=root, env=env, input=stdin,
                       stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=30)
    _require(not p.returncode, "Git could not read the local commit. Use a complete, ordinary clone.")
    return p.stdout


def _name(name):
    _require(isinstance(name, str) and len(name) <= 150 and _PUBLIC.fullmatch(name)
             and not any(part.startswith(" ") or re.fullmatch(
                 r"(?:aux|prn|nul|con|com\d|lpt\d) *(?:\..*)?", part, re.I)
                         for part in name.split("/")), "Unexpected or unsafe release path.")


def _review(files):
    _require(_REQUIRED <= files.keys() and len(files) <= 1024, "Incomplete or oversized source tree.")
    _require(len({name.lower() for name in files}) == len(files), "Case collision in release paths.")
    for name in files:
        _name(name)
    rules = [s for s in files[".gitignore"].decode("utf-8-sig").splitlines() if s and not s.startswith("#")]
    _require(rules and rules[0] == "*" and all(s.startswith("!/") for s in rules[1:]),
             "Expected the reviewed project allowlist.")
    allowed = [s[2:] for s in rules[1:] if not s.endswith("/")]
    _require(len(allowed) == len(files) and set(allowed) == files.keys(),
             "Committed files and reviewed .gitignore exceptions differ.")


def snapshot(root, expected=None, *, worktree=False, select=None):
    """Read commit objects, never package bytes from the working directory."""
    root = _local(root)
    git = _local(root / ".git")
    if worktree and git.is_file():
        common = _local(Path(os.fsdecode(_git(root, "rev-parse", "--path-format=absolute", "--git-common-dir").strip())))
    else:
        common = git
    _require(common.is_dir() and not any((common / p).exists() for p in (
        "commondir", "objects/info/alternates", "info/grafts")), "Use a complete, ordinary local clone.")
    commit = _git(root, "rev-parse", "--verify", "HEAD^{commit}").strip().decode("ascii")
    _require(_OID.fullmatch(commit) and (expected is None or expected == commit),
             "Choose the exact full commit at HEAD.")
    tree = _git(root, "ls-tree", "-rlz", "--full-tree", commit).split(b"\0")
    _require(not tree[-1] and 1 < len(tree) <= 1025, "Invalid source tree.")
    rows, index, total = [], [], 0
    for record in tree[:-1]:
        meta, name = record.decode("ascii").split("\t", 1)
        include = select is None or select(name)
        if select is None:
            _name(name)
        mode, kind, oid, size = meta.split()
        _require(mode == "100644" and kind == "blob" and _OID.fullmatch(oid),
                 "Only ordinary, non-executable source files are supported.")
        size = int(size)
        total += size
        _require(0 <= size <= _MAX_FILE and total <= _MAX_TREE, "Source exceeds package limits.")
        if include:
            rows.append((name, oid, size))
        index.append(f"{mode} {oid} 0\t{name}\0".encode())
    _require(_git(root, "ls-files", "--stage", "-z") == b"".join(index),
             "The index differs from HEAD. Finish or review staged changes first.")
    raw = _git(root, "cat-file", "--batch", stdin=b"".join((r[1]+"\n").encode() for r in rows))
    stream, files = io.BytesIO(raw), {}
    for name, oid, size in rows:
        _require(stream.readline() == f"{oid} blob {size}\n".encode(), "Incomplete Git object.")
        body = stream.read(size)
        _require(name not in files and len(body) == size and stream.read(1) == b"\n",
                 "Missing or duplicate source data.")
        files[name] = body
    _require(not stream.read(1), "Unexpected Git data.")
    if select is None:
        _review(files)
    else:
        _require({"relay.py", "web/index.html"} <= files.keys() and len({n.casefold() for n in files}) == len(files),
                 "Incomplete or conflicting app inventory.")
    for name, body in files.items():
        path = _local(root / name)
        info = path.lstat()
        _require(stat.S_ISREG(info.st_mode) and info.st_size <= 2*len(body)
                 and not getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_OFFLINE,
                 "Check the local source files.")
        raw = path.read_bytes()
        # Git for Windows may check out LF text as CRLF. Compare with the
        # committed bytes even if assume-unchanged or a stale index hides edits.
        _require(raw == body or (b"\0" not in body and b"\r" not in body and
                                raw == body.replace(b"\n", b"\r\n")),
                 "The working files differ from HEAD. Review local changes first.")
    return commit, files


def package(commit, files):
    """Canonical, uncompressed ZIP. No timestamps, host paths or user metadata."""
    _require(_OID.fullmatch(commit), "Invalid commit identifier.")
    _review(files)
    buf = io.BytesIO()
    with ZipFile(buf, "w", allowZip64=False) as archive:
        archive.comment = ("Relay-PC "+commit).encode("ascii")
        for name in sorted(files):
            entry = ZipInfo("Relay-PC/"+name, (1980, 1, 1, 0, 0, 0))
            entry.create_system = 3
            entry.external_attr = 0o100644 << 16
            archive.writestr(entry, files[name])
    return buf.getvalue()


def _install(raw, commit, files, stage):
    # Compare all bytes before parsing. No user-provided member ever supplies
    # a filesystem path. Never merge into an existing installation.
    _require(package(commit, files) == raw, "Archive does not match the reviewed commit.")
    target = _local(stage) / "Relay-PC"
    target.mkdir()
    with ZipFile(io.BytesIO(raw)) as archive:
        for name, expected in files.items():
            body = archive.read("Relay-PC/"+name)
            _require(body == expected, "Archive member mismatch.")
            path = target / name
            path.parent.mkdir(exist_ok=True, parents=True)
            with path.open("xb") as stream:
                stream.write(body)
    _require(_inventory(target) == {name: sha256(body).digest() for name, body in files.items()},
             "Installed bytes differ from the source package.")
    return target


def _inventory(folder):
    result = {}
    for path in _local(folder).rglob("*"):
        info = _local(path).lstat()
        if stat.S_ISDIR(info.st_mode):
            continue
        _require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1, "Expected an ordinary file.")
        result[path.relative_to(folder).as_posix()] = sha256(path.read_bytes()).digest()
    return result


def _stopped_copy(folder, dest):
    before = _inventory(folder)
    shutil.copytree(folder, dest, symlinks=True)
    _require(before == _inventory(dest) == _inventory(folder), "Stopped profile copy mismatch.")
    return before


def _exercise(root):
    """Exercise actual schema upgrades, static assets and file readers. No worker."""
    from relay import Relay, make_app
    import projects
    import project_spaces as spaces
    import space_files
    root.mkdir()  # Never open a pre-existing profile, even on a repeated probe.

    def require(ok):
        _require(ok, "Synthetic profile recovery check failed.")

    def core(path):
        return closing(Relay(path, SimpleNamespace(port=1234)))

    def login(app):
        return app.auth("desktop", app.login("desktop", app.pin)["token"])

    def integrity(app):
        require(app.db.execute("PRAGMA integrity_check").fetchall()[0][0] == "ok")
        require(not app.many("PRAGMA foreign_key_check"))
        require(app.db.execute("PRAGMA user_version").fetchone()[0] == projects.VERSION)

    with core(root/"fresh") as app:
        home = app.home(True, login(app))
        require(app.offline and app.thread is None and not home["items"] and not home["files"])
        require(make_app(app).routes)
        integrity(app)

    # No current migration code or new tables are used to create the legacy input.
    old = root/"legacy"
    (old/"Files").mkdir(parents=True)
    (old/"Files"/"same.txt").write_bytes(b"personal")
    with closing(sqlite3.connect(old/"relay.sqlite3", isolation_level=None)) as db:
        db.executescript("""
            CREATE TABLE notes(id TEXT PRIMARY KEY,value TEXT);
            INSERT INTO notes VALUES('before','legacy note');
            CREATE TABLE jobs(id TEXT PRIMARY KEY, topic TEXT, prompt TEXT, files TEXT,
                mode TEXT, option TEXT, created REAL, due REAL, state TEXT, model TEXT,
                answer TEXT DEFAULT '', events TEXT DEFAULT '[]', plan TEXT, output TEXT,
                error TEXT DEFAULT '', modified REAL);
            INSERT INTO jobs(id,topic,prompt,files,mode,created,due,state,answer,modified)
                VALUES ('old','old','old question','[]','chat',1,1,'done','saved answer',1),
                       ('paused','paused','interrupted','[]','desktop',2,2,'running','',2);
        """)
    live, backup = root/"upgrade", root/"backup"
    baseline = _stopped_copy(old, live)
    with core(live) as app:
        integrity(app)
        require(app.job("paused")["state"] == "failed" and app.job("paused")["plan"] is None)
        require(app.job("old")["project"] == projects.LEGACY and app.thread is None)
        user = login(app)
        selection = spaces.dispatch(app, user, dict(op="create", name="Workshop", version=0))
        project, version = selection["project"], selection["version"]
        space_files.upload(app, user, project, version, "same.txt", b"project")
        spaces.change_note(app, user, project, version, "memory", {"value":"project note"})
        app.persist("model", "synthetic")
    protected = _stopped_copy(live, backup)
    # Simulate a bad change after the backup. Neither the rollback nor the
    # restored installation is opened against this damaged profile.
    (live/"Files"/"same.txt").write_bytes(b"changed after backup")
    restored = root/"restored"
    require(_stopped_copy(backup, restored) == protected)
    for _ in range(2):
        with core(restored) as app:
            integrity(app)
            require(app.job("old")["answer"] == "saved answer" and app.job("paused")["state"] == "failed")
            require(app.pref("model") == "synthetic" and app.thread is None)
            user = login(app)
            personal = app.home(True, user)
            require([n["value"] for n in personal["notes"]] == ["legacy note"])
            require(projects.read(app, "same.txt", projects.OWNER) == b"personal")
            state = spaces.dispatch(app, user, dict(op="select", project=project, version=0))
            named = app.home(True, user)
            require([n["value"] for n in named["notes"]] == ["project note"] and not named["items"])
            require(space_files.download(app, user, project, state["version"], "same.txt") == b"project")
    require(_inventory(backup) == protected and (live/"Files"/"same.txt").read_bytes() == b"changed after backup")
    rollback = root/"rollback"
    require(_stopped_copy(old, rollback) == baseline)
    with closing(sqlite3.connect((rollback/"relay.sqlite3").as_uri()+"?mode=ro", uri=True)) as db:
        require(db.execute("PRAGMA user_version").fetchone()[0] == 0)
        require(db.execute("SELECT answer FROM jobs WHERE id='old'").fetchone()[0] == "saved answer")
        require([r[1] for r in db.execute("PRAGMA table_info(notes)")] == ["id", "value"])
    require(_inventory(old) == _inventory(rollback) == baseline)


def _child():
    # Defense in depth for this trusted local smoke test. This is not the
    # Windows offline trace, a sandbox, or permission to execute unknown ZIPs.
    denied = []

    def audit(event, args):
        if event.startswith(("socket.", "subprocess.", "os.startfile", "os.exec", "os.spawn", "os.system")):
            denied.append(event)
            raise PermissionError("External action forbidden during rehearsal.")

    sys.addaudithook(audit)
    import relay
    _require(Path(relay.__file__).resolve() == Path(sys.argv[2])/"relay.py", "Wrong source loaded.")
    _exercise(Path(os.environ["LOCALAPPDATA"])/"rehearsal")
    _require(not denied, "External action attempted during rehearsal.")
    print("PASS")


def _probe(target, root):
    home = root/"profiles"
    home.mkdir()
    env = {k: str(home) for k in ("TEMP", "TMP", "TMPDIR", "HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA")}
    env.update(RELAY_OFFLINE="1", RELAY_NO_BROWSER="1")
    if os.name == "nt":
        # Some Windows libraries expand %SystemDrive%\ProgramData while
        # importing. Keep scratch caches out of the package and user profile.
        env.update(SystemRoot=os.environ["SystemRoot"], WINDIR=os.environ["SystemRoot"],
                   SystemDrive=str(home), ProgramData=str(home))
    # Only the fixed rehearsal harness comes from the reviewing checkout.
    # The application, web assets and migrations must come from the installed ZIP.
    cmd = ("import sys,runpy; sys.path.insert(0, sys.argv[2]); sys.path.extend(sys.argv[3:]); "
           "runpy.run_path(sys.argv[1])['_child']()")
    p = subprocess.run([sys.executable, "-I", "-B", "-S", "-c", cmd, str(Path(__file__).absolute()),
                        str(target), sysconfig.get_path("purelib"), sysconfig.get_path("platlib")],
                       cwd=home, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                       stderr=subprocess.DEVNULL, timeout=60)
    _require(not p.returncode and p.stdout.strip() == b"PASS",
             "The installed source or profile checks failed. Check local dependencies and migration tests.")


def _keep(folder, name, raw):
    folder.mkdir(exist_ok=True)
    _local(folder)
    staged = None
    try:
        with tempfile.NamedTemporaryFile(dir=folder, delete=False) as f:
            staged = Path(f.name)
            f.write(raw)
            f.flush()
            os.fsync(f.fileno())
        _require(staged.read_bytes() == raw, "Local package write mismatch.")
        # Never replace a previously tested package, even in a concurrent run.
        if os.name == "nt":
            staged.rename(folder/name)
        else:
            os.link(staged, folder/name)
    finally:
        if staged is not None:
            staged.unlink(missing_ok=True)


def rehearse(root=ROOT, *, expected=None, keep=False, verify=False):
    _require(not (keep and verify), "Choose keep or verify.")
    commit, files = snapshot(root, expected)
    raw = package(commit, files)
    folder, name = root/"local-reports", "Relay-PC-"+commit+".zip"
    if verify:
        source = _local(folder/name)
        _require(source.is_file() and source.stat().st_nlink == 1 and source.stat().st_size == len(raw),
                 "Saved archive type or size mismatch.")
        original = source.stat()
        raw = source.read_bytes()
    base = _local(Path(tempfile.gettempdir()))
    with tempfile.TemporaryDirectory(prefix="relay-release-", dir=base) as scratch:
        stage = Path(scratch)
        target = _install(raw, commit, files, stage)
        _probe(target, stage)
        _require(_inventory(target) == {n:sha256(b).digest() for n,b in files.items()},
                 "The installation changed during its checks.")
    _require(snapshot(root, commit) == (commit, files), "Source changed during rehearsal.")
    if keep:
        _keep(folder, name, raw)
    if verify:
        retained = _local(folder/name)
        now = retained.stat()
        _require(os.path.samestat(original, now) and now.st_nlink == 1 and now.st_size == len(raw)
                 and retained.read_bytes() == raw, "Saved archive changed during rehearsal.")
    return dict(status="PASS", commit=commit, sha256=sha256(raw).hexdigest(),
                files=len(files), bytes=len(raw), archive="kept" if keep else "verified" if verify else "discarded",
                checked=list(_CHECKS), pending=list(_PENDING))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--commit", help="Require an exact full HEAD commit ID")
    output = parser.add_mutually_exclusive_group()
    output.add_argument("--keep", action="store_true", help="Keep a new ZIP in local-reports")
    output.add_argument("--verify", action="store_true", help="Recheck this commit's saved ZIP")
    args = parser.parse_args(argv)
    try:
        print(json.dumps(rehearse(expected=args.commit, keep=args.keep, verify=args.verify)))
    except RehearsalError as exc:
        parser.exit(1, f"Release rehearsal failed. {exc}\n")
    except FileExistsError:
        parser.exit(1, "Archive already exists. Use --verify to check it without overwriting.\n")
    except (OSError, ValueError, subprocess.SubprocessError):
        parser.exit(1, "Release rehearsal failed. Check the local clone, package and Python environment.\n")


if __name__ == "__main__":
    main()
