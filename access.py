"""Per-chat, desktop-only file grants. No grant survives a Relay restart."""
from hashlib import sha256
import os
from pathlib import Path
import secrets
import subprocess
import sys
import threading
import time
from desk import OFFICE, SIZES, check, make_file
import workspace_files as fs
from edits import inspect_bytes, replace_text


def phone_pairing_urls(lan_ipv4, tailscale_dns, port):
    """Format detected addresses. LAN URLs are for diagnostics only."""
    return {
        "tailscale": f"https://{tailscale_dns}/" if tailscale_dns else None,
        "lan": tuple(f"http://{ip}:{port}/" for ip in lan_ipv4),
    }


def prepare_pairing_audit(db):
    db.execute("""CREATE TABLE IF NOT EXISTS pairing_audit (
        event_id INTEGER PRIMARY KEY,
        device_label TEXT NOT NULL CHECK(device_label IN ('iPhone','iPad','Android','Phone browser')),
        connection_type TEXT NOT NULL CHECK(connection_type IN ('LAN','Tailscale')),
        timestamp REAL NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS paired_memory (
        session_id TEXT PRIMARY KEY REFERENCES sessions(id) ON DELETE CASCADE)""")
    db.execute("""CREATE TABLE IF NOT EXISTS paired_facts (
        session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
        slot TEXT NOT NULL, fact TEXT NOT NULL, updated REAL NOT NULL,
        PRIMARY KEY(session_id,slot))""")


def active_paired_session(core, actor):
    return bool(core.one("SELECT 1 FROM sessions WHERE id=? AND scope!='desktop' AND expires>?",
                         actor, time.time()))


def paired_memory_shared(core, actor):
    """Use the live session grant, never a request-provided workspace."""
    return bool(actor and core.one(
        """SELECT 1 FROM paired_memory m JOIN sessions s ON s.id=m.session_id
           WHERE s.id=? AND s.scope!='desktop' AND s.expires>?""", actor, time.time()))


def set_paired_memory(core, actor, enabled):
    check(type(enabled) is bool, "Choose whether to share saved Personal facts.")
    check(core.one("SELECT 1 FROM sessions WHERE id=? AND scope!='desktop' AND expires>?",
                   actor, time.time()), "This paired browser is unavailable.")
    if enabled:
        core.sql("INSERT OR IGNORE INTO paired_memory(session_id) VALUES(?)", actor)
    else:
        core.sql("DELETE FROM paired_memory WHERE session_id=?", actor)


def paired_facts(core, actor):
    return core.many("""SELECT slot,fact FROM paired_facts WHERE session_id=?
                        ORDER BY updated DESC,slot""", actor)


def save_paired_fact(core, actor, slot, fact):
    core.sql("""INSERT INTO paired_facts VALUES(?,?,?,?) ON CONFLICT(session_id,slot)
                DO UPDATE SET fact=excluded.fact,updated=excluded.updated""",
             actor, slot, fact, time.time())
    core.sql("""DELETE FROM paired_facts WHERE session_id=? AND slot IN
                (SELECT slot FROM paired_facts WHERE session_id=?
                 ORDER BY updated DESC,slot LIMIT -1 OFFSET 128)""", actor, actor)


def forget_paired_fact(core, actor, slot):
    core.sql("DELETE FROM paired_facts WHERE session_id=? AND slot=?", actor, slot)


def pairing_device_label(user_agent):
    """Map an untrusted browser hint to a fixed set of display labels."""
    user_agent = user_agent.lower()
    for label in ("iPhone", "iPad", "Android"):
        if label.lower() in user_agent:
            return label
    return "Phone browser"


def save_paired_session(db, *, session_id, token_hash, scope, created, expires,
                        device_label, connection_type):
    """Store a phone session and its credential-free audit event atomically."""
    if scope == "desktop":
        raise ValueError("Pairing requires a phone session.")
    db.execute("SAVEPOINT save_paired_session")
    try:
        db.execute("INSERT INTO sessions VALUES(?,?,?,?,?)",
                   (session_id, token_hash, scope, created, expires))
        db.execute("""INSERT INTO pairing_audit(device_label,connection_type,timestamp)
                      VALUES(?,?,?)""", (device_label, connection_type, created))
    except BaseException:
        db.execute("ROLLBACK TO save_paired_session")
        raise
    finally:
        db.execute("RELEASE save_paired_session")


def recent_pairing_events(db):
    return [
        dict(device_label=label, connection_type=connection, timestamp=timestamp)
        for label, connection, timestamp in db.execute(
            """SELECT device_label,connection_type,timestamp FROM pairing_audit
               ORDER BY event_id DESC LIMIT 100""")
    ]


def revoke_paired_session(db, session_id):
    """Invalidate only the remote bearer token identified by this session ID."""
    return db.execute("DELETE FROM sessions WHERE id=? AND scope!='desktop'",
                      (session_id,)).rowcount == 1


def pick_folder():
    # tkinter's native dialog owns its event loop on a separate main thread.
    script = """
import tkinter as tk
from tkinter.filedialog import askdirectory
win = tk.Tk()
win.withdraw()
win.attributes('-topmost', True)
print(askdirectory(parent=win, mustexist=True, title='Choose a folder for this Relay chat'))
win.destroy()
"""
    try:
        return subprocess.run([sys.executable, "-E", "-s", "-X", "utf8", "-c", script],
                              capture_output=True, encoding="utf-8", timeout=180,
                              check=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout.strip()
    except (OSError, subprocess.SubprocessError) as exc:
        raise ValueError("Could not open the folder picker. Paste the folder path instead.") from exc


def drives():
    result = []
    if os.name=="nt" and not hasattr(os,"listdrives"):
        import ctypes
        mask=ctypes.windll.kernel32.GetLogicalDrives()
        paths=[chr(65+i)+":\\" for i in range(26) if mask & (1 << i)]
    else:
        paths=os.listdrives() if os.name=="nt" else ["/"]
    for path in paths:
        try:
            root = fs.directory_root(path, allow_drive=True)
            if Path(root).is_dir():
                result.append(root)
        except (ValueError, OSError):
            continue
    check(result, "No accessible local drives found.")
    return result


class ChatAccess:
    def __init__(self, desk):
        self.lock = threading.RLock()
        self.desk = desk
        self.roots = {}
        self.auto = False
        self.revision = secrets.token_hex(16)
        self.auto_revision = secrets.token_hex(16)

    def status(self):
        with self.lock:
            return {"auto": self.auto, "roots": list(self.roots.values())}

    def change(self, d):
        op = d.get("op")
        if op == "pick":
            return {"path": pick_folder()}
        with self.lock:
            if op == "status":
                return self.status()
            if op == "browse":
                root = self.root(d.get("root"))
                rows = fs.browse(root["path"], d.get("path",""), d.get("offset",0), d.get("search",""))
                return {"items": rows[:400], "more": len(rows)>400}
            if op == "auto":
                enabled = d.get("enabled") is True
                if not enabled or enabled != self.auto:
                    self.auto_revision = secrets.token_hex(16)
                self.auto = enabled
                return self.status()
            if op in ("add","full"):
                full = op == "full"
                check(not full or d.get("confirm") is True, "Confirm access to all local drives on the PC.")
                paths = drives() if full else [fs.directory_root(d.get("path"))]
                if full:
                    self.roots.clear()
                for path in paths:
                    old = [k for k,v in self.roots.items() if os.path.normcase(v["path"]) == os.path.normcase(path)]
                    for key in old:
                        del self.roots[key]
                    key = "f"+secrets.token_hex(3)
                    self.roots[key] = dict(id=key,path=path,write=d.get("write") is True,full=full)
            elif op == "remove":
                self.root(d.get("root"))
                del self.roots[d["root"]]
            elif op == "clear":
                self.roots.clear()
            else:
                raise ValueError("Unknown file access option.")
            self.revision = secrets.token_hex(16)
            self.auto = False
            return self.status()

    def root(self, key, write=False):
        check(isinstance(key,str) and key in self.roots, "Choose a folder granted to this chat.")
        root = self.roots[key]
        check(not write or root["write"], "That folder is read-only. Change access on the PC first.")
        return root

    def require(self, revision):
        check(revision == self.revision, "File access changed. Check this chat’s permissions and send a new request.")

    def snapshot(self, targets):
        with self.lock:
            selected = []
            for item in targets:
                check(isinstance(item,dict), "Choose a file from the folder browser.")
                root = self.root(item.get("root"))
                path = item.get("path")
                fs.preview(root["path"],path,limit=0)
                selected.append(dict(root=root["id"],path=path))
            return dict(revision=self.revision, targets=selected, auto=self.auto, autoRevision=self.auto_revision)

    def apply(self, plan, *, automatic=False, revision=""):
        with self.lock:
            if automatic:
                self.require(revision)
                if not self.auto:
                    return None
            if plan["kind"]=="write_file":
                return self.desk.perform(plan)
            check(plan["kind"]=="pc_write", "Only file writes can use this permission.")
            self.require(plan["revision"])
            folder = self.root(plan["root"], True)["path"]
            path = plan["path"]
            previous = fs.read(folder,path) if plan["expected"] else None
            if previous is not None:
                check(sha256(previous).hexdigest()==plan["expected"],"The file changed. Read it again before editing.")
            raw = build_bytes(plan, previous)
            backup = fs.commit(folder, path, raw, plan["expected"], self.desk.root/"Backups")
            msg = ("Edited " if backup else "Created ")+plan["name"]
            if backup:
                msg += "\nOriginal saved in "+str(self.desk.root/"Backups"/backup)
            return msg, None


def build_bytes(plan, previous):
    ext = Path(plan["path"]).suffix.lower()
    new = plan["content"]
    if plan.get("hex"):
        try:
            replacement = bytes.fromhex(new)
            if previous is None:
                return replacement
            old = bytes.fromhex(plan["before"])
        except ValueError as exc:
            raise ValueError("Use pairs of hexadecimal digits for a binary patch.") from exc
        check(old and previous.count(old)==1, "Specify a unique sequence of original bytes.")
        return previous.replace(old, replacement, 1)
    if previous is not None:
        return replace_text(previous, ext, plan["before"], new)
    if ext in OFFICE or ext in (".csv",".tsv",".json"):
        return make_file(plan["path"],new)
    check(ext != ".pdf", "Use Word or plain text for generated documents, or provide valid PDF bytes.")
    return new.encode("utf-8")


class Work:
    """Only the submitting session's existing grants, checked again on every operation."""
    def __init__(self, grant, meta, authorize):
        self.grant, self.meta, self.authorize = grant, meta, authorize
        self.seen = {}

    def check(self):
        self.authorize()
        self.grant.require(self.meta["revision"])

    def status(self):
        with self.grant.lock:
            self.check()
            status = self.grant.status()
            status["auto"] = status["auto"] and self.meta["auto"] and self.meta.get("autoRevision")==self.grant.auto_revision
            return status

    def read_image(self, root, path):
        with self.grant.lock:
            self.check()
            return fs.read(self.grant.root(root)["path"], path)

    def read(self, root, path, offset=0):
        with self.grant.lock:
            self.check()
            base = self.grant.root(root)["path"]
            check(type(offset) is int and offset>=0, "Invalid file offset.")
            _,size = fs.preview(base,path,limit=0)
            if size<=SIZES:
                raw = fs.read(base,path)
                self.seen[(root,path)] = sha256(raw).hexdigest()
                kind,body = inspect_bytes(raw,Path(path).suffix.lower())
                if kind=="binary":
                    body = raw[offset:offset+1024].hex(" ")
                else:
                    body = body[offset:offset+6000]
            else:
                raw,_ = fs.preview(base,path,limit=6000,offset=offset)
                kind,body = inspect_bytes(raw,"")
            return dict(root=root,path=path,format=kind,size=size,offset=offset,preview=body)

    def tool(self, name, args):
        root, path = args.get("root"), args.get("path")
        with self.grant.lock:
            self.check()
            folder = self.grant.root(root, name in ("file_edit","file_create","file_patch_bytes"))
            base = folder["path"]
            if name=="file_read":
                return self.read(root,path,args.get("offset",0))
            if name=="folder_list":
                rows = fs.browse(base,path,args.get("offset",0),args.get("search",""))
                return dict(items=rows[:40], more=len(rows)>40)
            check(name in ("file_edit","file_create","file_patch_bytes"),"Unsupported file action.")
            check(isinstance(path,str) and path and len(path)<4096, "Choose a file within the granted folder.")
            creating = name=="file_create"
            old = args.get("before","")
            new = args.get("content")
            check(isinstance(old,str) and isinstance(new,str) and len(old)+len(new)<=50000,"Invalid or oversized edit.")
            expected = ""
            previous = None
            if creating:
                path = fs.validate_new(base,path)
            else:
                previous = fs.read(base,path)
                expected = sha256(previous).hexdigest()
                check(self.seen.get((root,path))==expected,"Call file_read with this exact root and path before editing.")
            plan = dict(kind="pc_write",root=root,path=path,name=str(Path(base)/path),revision=self.meta["revision"],
                        content=new,before=old,expected=expected,operation="Create" if creating else "Edit",
                        backup=not creating, hex=name=="file_patch_bytes" or (creating and args.get("hex") is True))
            if creating and not plan["hex"] and Path(path).suffix.lower() in (".csv",".tsv",".json"):
                plan["content"] = make_file(path,new).decode("utf-8")
            build_bytes(plan,previous)
            return plan

    def autosave(self, plan):
        if not self.meta["auto"]:
            return None
        with self.grant.lock:
            self.check()
            if self.meta.get("autoRevision") != self.grant.auto_revision:
                return None
            saved = self.grant.apply(plan, automatic=True, revision=self.meta["revision"])
            if saved and plan["kind"]=="pc_write":
                self.seen.pop((plan["root"],plan["path"]),None)
            return saved

def protect_device_settings(raw, *, decrypt=False):
    """Apply Windows current-user DPAPI without allowing a prompt."""
    import ctypes
    from ctypes import wintypes

    check(sys.platform == "win32", "Save device credentials on Windows.")

    class Blob(ctypes.Structure):
        _fields_ = [("size", wintypes.DWORD), ("data", ctypes.c_void_p)]

    buffer = ctypes.create_string_buffer(raw)
    source = Blob(len(raw), ctypes.addressof(buffer))
    output = Blob()
    crypt = ctypes.windll.crypt32
    apply = crypt.CryptUnprotectData if decrypt else crypt.CryptProtectData
    apply.argtypes = [ctypes.POINTER(Blob), ctypes.c_void_p, ctypes.c_void_p,
                      ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(Blob)]
    apply.restype = wintypes.BOOL
    check(apply(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(output)),
          "Windows could not access the saved device settings.")
    free = ctypes.windll.kernel32.LocalFree
    free.argtypes = [ctypes.c_void_p]
    free.restype = ctypes.c_void_p
    try:
        return ctypes.string_at(output.data, output.size)
    finally:
        if decrypt:
            ctypes.memset(output.data, 0, output.size)
        free(output.data)
