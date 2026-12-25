"""Stopped-app transaction and independent recovery copy. Standard library only."""
from contextlib import closing
from hashlib import sha256
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import socket
import sqlite3
import subprocess
import sys
import time
from tempfile import TemporaryDirectory

_SUFFIXES = {".py", ".cmd", ".js", ".html", ".css", ".svg", ".json"}
_CHANGED = "The source changed. Review a fresh proposal before installing."
_BACKUP = "The previous version could not be verified. Check the local recovery folder."


def require(ok, message=_BACKUP):
    if not ok:
        raise ValueError(message)


def digest(raw):
    return sha256(raw).hexdigest()


def stamp(files):
    return digest(json.dumps({k:digest(v) for k,v in files.items()}, sort_keys=True).encode())


def plain(path):
    require(not path.is_symlink() and not getattr(path, "is_junction", lambda: False)())
    return path


def path_in(root, name):
    require(type(name) is str and name and "\\" not in name and ":" not in name)
    path = plain(root)
    for segment in name.split("/"):
        require(segment not in ("", ".", "..") and not segment.endswith((" ", ".")))
        path = plain(path / segment)
    require(path.resolve().is_relative_to(root.resolve()))
    return path


def tracked(root):
    # Use only the local index as the inventory. No remote or working-tree add.
    env = {key: value for key, value in os.environ.items() if not key.upper().startswith("GIT_")}
    raw = subprocess.run(["git", "-C", str(root), "ls-files", "--cached", "-z"], check=True,
                         env=env, timeout=10, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
    names = raw.decode("utf-8").rstrip("\0").split("\0")
    require({"relay.py", "tools/required_tests.json", "web/app.js", "source_update.py"} <= set(names), _CHANGED)
    require(len(names) == len({n.casefold() for n in names}), _CHANGED)
    out, left = {}, 64*1024*1024
    for name in names:
        file = path_in(root, name)
        info = file.stat()
        require(file.is_file() and info.st_nlink == 1 and info.st_size <= left, _CHANGED)
        out[name] = file.read_bytes()
        left -= len(out[name])
    return out


def sources(files):
    return {name:raw.decode("utf-8") for name,raw in files.items()
            if Path(name).suffix.lower() in _SUFFIXES and len(raw) <= 1024*1024 and b"\0" not in raw}


def put(file, raw):
    temp = file.with_name(".relay-" + secrets.token_hex(12) + ".tmp")
    try:
        with temp.open("xb") as output:
            output.write(raw)
            output.flush()
            os.fsync(output.fileno())
        # Do not reuse timestamp-based bytecode after a same-size edit.
        if file.suffix == ".py" and file.exists() and int(temp.stat().st_mtime) == int(file.stat().st_mtime):
            os.utime(temp, (time.time(), time.time()+2))
        os.replace(temp, plain(file))
        require(file.read_bytes() == raw)
    finally:
        temp.unlink(missing_ok=True)


def record(path, data):
    put(path, json.dumps(data, sort_keys=True).encode())


def read(path):
    return json.loads(plain(path).read_bytes())


def revision(base, key):
    require(type(key) is str and re.fullmatch("[a-f0-9]{32}", key))
    return path_in(base, key)


def status(base):
    file = plain(base / "status.json")
    return read(file) if file.exists() else dict(active="", state="idle", message="")


def tree(folder, contents):
    for name, raw in contents.items():
        target = path_in(folder, name)
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("xb") as stream:
            stream.write(raw)


def verify(folder, contents):
    require(all(path_in(folder, name).read_bytes() == raw for name, raw in contents.items()), _CHANGED)


def freeze(root, profile, base, files, changes, report, summary, diff, explanation=None, *, checkpoint=False):
    """Seal an independent recovery program and exact tested bytes outside both trees."""
    require(files and changes and changes.keys() <= sources(files).keys())
    require(stamp(tracked(root)) == stamp(files), _CHANGED)
    previous = status(base)["active"]
    if previous:
        require(read(revision(base, previous)/"plan.json")["after"] == stamp(files), _CHANGED)
    slot = revision(base, secrets.token_hex(16))
    slot.mkdir()
    tree(slot/"before", files)
    tree(slot/"after", changes)
    verify(slot/"before", files)
    verify(slot/"after", changes)
    put(slot/"recover.py", files["source_update.py"])
    record(slot/"plan.json", dict(root=str(root), profile=str(profile), previous=previous,
           before=stamp(files), after=stamp(files | changes), names=sorted(changes),
           report=report, summary=summary, diff=diff, explanation=explanation, checkpoint=checkpoint))
    return slot


def inventory(folder):
    require(plain(folder).is_dir())
    result = {}
    for item in folder.iterdir():
        if plain(item).is_dir():
            result[item.name] = inventory(item)
        else:
            require(item.is_file())
            with item.open("rb") as stream:
                h = sha256()
                for block in iter(lambda: stream.read(1024*1024), b""):
                    h.update(block)
                result[item.name] = h.hexdigest()
    return result


def check_idle(profile):
    with closing(sqlite3.connect(plain(profile/"relay.sqlite3").as_uri()+"?mode=ro",uri=True,timeout=2)) as db:
        require(db.execute("PRAGMA quick_check").fetchone() == ("ok",))
        require(not db.execute("SELECT 1 FROM jobs WHERE state IN ('running','applying','queued','review') LIMIT 1").fetchone(),
                "Finish outstanding jobs and reviews first.")


def preserve(profile, dest):
    check_idle(profile)
    before = inventory(profile)
    shutil.copytree(profile, dest)
    require(before == inventory(dest) == inventory(profile))
    with TemporaryDirectory(dir=dest.parent) as tmp:
        scratch = Path(tmp)/"profile"
        shutil.copytree(dest, scratch)
        check_idle(scratch)
    return before


def restore_profile(profile, slot):
    archive = slot/"profile"
    expected = read(slot/"inventory.json")
    require(inventory(archive) == expected)
    # Work in a sibling directory on the same volume. Never discard newer data.
    with TemporaryDirectory(dir=profile.parent) as tmp:
        clone = Path(tmp)/"RelayPC"
        shutil.copytree(archive, clone)
        require(inventory(clone) == expected)
        saved = slot/("preserved-"+secrets.token_hex(8))
        if profile.exists():
            os.replace(plain(profile), saved)
        try:
            os.replace(clone, profile)
        except BaseException:
            if saved.exists() and not profile.exists():
                os.replace(saved, profile)
            raise


def kit_plan(slot, profile, before, after):
    """Only update preexisting, matching entries for changed web assets."""
    manifest = profile.parent/"RelayDevelopment"/"kit"/"manifest.json"
    names = [n for n in after if n.startswith("web/")]
    if not names or not manifest.exists():
        return
    original = path_in(profile.parent, "RelayDevelopment/kit/manifest.json").read_bytes()
    data = json.loads(original.decode("utf-8-sig"))
    for name in names:
        entry = data["assets"]["web-"+name[4:]]
        require(entry["location"]=="web" and entry["path"]==name[4:] and
                entry["sha256"] == digest(before[name]), _CHANGED)
        entry["sha256"] = digest(after[name])
    put(slot/"manifest.before", original)
    put(slot/"manifest.after", (json.dumps(data, indent=2)+"\n").encode())


def switch(root, profile, slot, plan, forward):
    # Validate the entire old/new pair, including targets of an interrupted write.
    files = tracked(root)
    names = plan["names"]
    require(names and set(names) <= sources(files).keys())
    old = {n:path_in(slot/"before",n).read_bytes() for n in names}
    new = {n:path_in(slot/"after",n).read_bytes() for n in names}
    require(stamp(files | old) == plan["before"] and stamp(files | new) == plan["after"], _CHANGED)
    require(all(files[n] in (old[n], new[n]) for n in names), _CHANGED)
    targets = [(path_in(root,n),old[n],new[n]) for n in names]
    if (slot/"manifest.before").exists():
        targets.append((path_in(profile.parent,"RelayDevelopment/kit/manifest.json"),
                        plain(slot/"manifest.before").read_bytes(), plain(slot/"manifest.after").read_bytes()))
    for path, a, b in targets:
        current = path.read_bytes()
        require(current in (a,b), _CHANGED)
        target = b if forward else a
        if current != target:
            put(path, target)
    require(stamp(tracked(root)) == plan["after" if forward else "before"], _CHANGED)


def free_port():
    with socket.socket() as s:
        if os.name == "nt":
            s.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        s.bind(("127.0.0.1", 8765))


def start(root, probe=False):
    free_port()
    token = secrets.token_hex(24)
    env = dict(os.environ, RELAY_UPDATE_PROBE=token if probe else "")
    command = [sys.executable,"-E","-s","-B","-u",str(root/"relay.py")]
    if not probe:
        subprocess.Popen(command, cwd=root, env=env)
        return
    from source_checks import probe_server
    good = 0
    def healthy():
        nonlocal good
        client = HTTPConnection("127.0.0.1",8765,timeout=2)
        try:
            client.request("GET","/",headers={"X-Relay-Probe":token})
            r = client.getresponse()
            require(r.status == 200 and r.getheader("X-Relay-Probe")==token and r.read())
            good += 1
        except OSError:
            good = 0
        finally:
            client.close()
        return good >= 4
    probe_server(command,root,env,healthy)


def supervise(slot, undo=False):
    """Called from the original, already loaded program after DB and socket close."""
    base = slot.parent
    plan = read(slot/"plan.json")
    root, profile = Path(plan["root"]), Path(plan["profile"])
    state = status(base)
    expected = slot.name if undo else plan["previous"]
    require(state["active"] == expected)
    free_port()
    writing = launched = False
    try:
        if os.name=="nt":
            # Load the original launcher before swapping any on-disk code.
            import source_checks
            import tools.offline_container
        files = tracked(root)
        require(stamp(files) == plan["after" if undo else "before"], _CHANGED)
        if undo:
            require(inventory(slot/"profile") == read(slot/"inventory.json"))
            preserve(profile, slot/("pre-rollback-"+secrets.token_hex(8)))
        else:
            new = {n:path_in(slot/"after",n).read_bytes() for n in plan["names"]}
            require(stamp(files | new) == plan["after"], _CHANGED)
            verify(slot/"before",files)
            record(slot/"inventory.json", preserve(profile, slot/"profile"))
            kit_plan(slot, profile, files, new)
            if plan.get("checkpoint"):
                from git_connection import _git, source_checkpoint

                tag = source_checkpoint(root, allow_verified_edits=bool(expected))
                require(stamp(tracked(root)) == plan["before"], _CHANGED)
                plan["gitCheckpoint"] = tag
                plan["gitCheckpointCommit"] = _git(root, "rev-parse", "--verify",
                                                  "refs/tags/" + tag + "^{commit}").decode("ascii")
                record(slot/"plan.json", plan)
        record(base/"pending.json", dict(slot=slot.name, undo=undo))
        writing = True
        switch(root,profile,slot,plan,not undo)
        if undo:
            restore_profile(profile,slot)
        if not undo:
            launched = True
            start(root,probe=True)
    except BaseException:
        free_port()
        if writing:
            switch(root,profile,slot,plan,undo)
            if launched:
                restore_profile(profile,slot)
        record(base/"status.json", dict(active=expected,state="failed",message=(
            "Startup failed. Relay restored the previous version and profile."
            + (" Git checkpoint " + plan["gitCheckpoint"] + "." if plan.get("gitCheckpoint") else "")
            if launched else
            "The stopped backup or update check failed. The previous version is unchanged.")))
        (base/"pending.json").unlink(missing_ok=True)
        start(root)
        return
    record(base/"status.json", dict(active=plan["previous"] if undo else slot.name,
           state="reverted" if undo else "active",
           message="Restored the prior version and profile. The newer profile was preserved separately."
                   if undo else plan["report"]+" Installed and passed startup checks."
                   + (" Git checkpoint " + plan["gitCheckpoint"] + "." if plan.get("gitCheckpoint") else "")))
    (base/"pending.json").unlink(missing_ok=True)
    if undo:
        start(root)


def rescue(slot):
    """Manual stopped-app recovery also works when the updated UI cannot load."""
    base = slot.parent
    plan = read(slot/"plan.json")
    root, profile = Path(plan["root"]), Path(plan["profile"])
    free_port()
    pending = base/"pending.json"
    require((read(pending)["slot"] if pending.exists() else status(base)["active"]) == slot.name)
    require(inventory(slot/"profile") == read(slot/"inventory.json"))
    switch(root,profile,slot,plan,False)
    restore_profile(profile,slot)
    record(base/"status.json",dict(state="reverted",active=plan["previous"],
                                 message="Restored the previous version and profile from the recovery copy."))
    pending.unlink(missing_ok=True)


if __name__=="__main__":
    if Path(__file__).name!="recover.py" or sys.argv[1:]!=["--restore-stopped"]:
        sys.exit("Use the recovery copy for a stopped installation.")
    rescue(Path(__file__).resolve().parent)
