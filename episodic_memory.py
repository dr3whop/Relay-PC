"""Opt-in local graph of project, chat, verified artifact and print receipt references."""

import json
import re
from time import time
from uuid import uuid4

from desk import check
import evidence_store
import library_index
import project_spaces
import projects


_DEFAULT = dict(state="off", cross_project=False, excluded=[])
_PREF = "episodic_memory"
_LIMIT = 1000


def migrate(db):
    db.execute("""CREATE TABLE IF NOT EXISTS episodic_jobs (
        job TEXT PRIMARY KEY REFERENCES jobs(id) ON DELETE CASCADE,
        project TEXT NOT NULL REFERENCES project_spaces(id) ON DELETE CASCADE,
        captured REAL NOT NULL, artifact TEXT, artifact_sha TEXT, include_chat INTEGER NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS episodic_prints (
        id TEXT PRIMARY KEY, project TEXT NOT NULL REFERENCES project_spaces(id) ON DELETE CASCADE,
        captured REAL NOT NULL, receipt TEXT NOT NULL, source TEXT NOT NULL)""")


def settings(core):
    return _DEFAULT | json.loads(core.pref(_PREF) or "{}")


def _enabled(config, project):
    return config["state"] == "on" and project not in config["excluded"]


def _prune(core, table, row_id):
    core.sql(f"""DELETE FROM {table} WHERE {row_id} IN
        (SELECT {row_id} FROM {table} ORDER BY captured DESC, {row_id} LIMIT -1 OFFSET ?)""", _LIMIT)


def _utility(meta):
    tool = meta.get("chatUtility")
    if isinstance(tool, dict):
        return tool.get("tool")
    return tool if isinstance(tool, str) else ""


def record_job(core, jid):
    if core.offline:
        return
    with core.lock:
        config = settings(core)
        if config["state"] != "on":
            return
        row = core.job(jid)
        meta = row["context"]
        if (row["state"] != "done" or row["origin"] != "desktop" or not _enabled(config, row["project"])
                or row["mode"] in {"desktop", "code", "launch"} or meta.get("clipboard")
                or meta.get("recurrence") or meta.get("meshInference") or _utility(meta) == "episodic_recall"):
            return
        project = row["project"]
        if not core.one("SELECT id FROM project_spaces WHERE id=?", project):
            return
        chat = not meta.get("memoryOff")
        artifact = row["output"]
        checksum = evidence_store.registered_artifact_sha(core, project, artifact) if artifact else None
        if not (chat or checksum or meta.get("webEvidence")):
            return
        core.sql("""INSERT OR IGNORE INTO episodic_jobs VALUES (?, ?, ?, ?, ?, ?)""",
                 jid, project, time(), artifact if checksum else None, checksum, int(chat))
        _prune(core, "episodic_jobs", "job")


def _store_print(core, project, receipt, source):
    key = uuid4().hex
    core.sql("INSERT INTO episodic_prints VALUES (?, ?, ?, ?, ?)",
             key, project, time(), json.dumps(receipt, ensure_ascii=False), source)
    _prune(core, "episodic_prints", "id")
    return key


def record_printer(core, running, final):
    """Accept the printer watcher's observed running-to-terminal transition."""
    from bambu_printer_bridge import active_material

    if core.offline:
        return
    with core.lock:
        if not _enabled(settings(core), projects.OWNER):
            return
        job = running.get("job_id")
        state = final.get("print_state")
        if not job or final.get("job_id") not in (None, job) or state not in {"FINISH", "FAILED"}:
            return
        receipt = {
            "label": (running.get("job_name") or "P1S print")[:100],
            "material": active_material(running),
            "nozzle_c": running.get("nozzle_target_c"),
            "bed_c": running.get("bed_target_c"),
            "outcome": "finished" if state == "FINISH" else "failed",
            "notes": "",
        }
        _store_print(core, projects.OWNER, receipt, "P1S telemetry")


def _manual_print(data):
    expected = {"op", "label", "material", "nozzle_c", "bed_c", "outcome", "notes"}
    check(data.keys() == expected, "Enter print material, settings and outcome.")
    entry = {}
    for field, length in (("label", 100), ("material", 40), ("notes", 600)):
        val = data[field]
        check(isinstance(val, str) and len(val) <= length and not re.search(r"[\x00-\x08\x0b-\x1f\x7f]", val),
              f"Check the print {field}.")
        entry[field] = val.strip()
    check(entry["label"] and entry["material"], "Name the print and material.")
    for field, maximum in (("nozzle_c", 300), ("bed_c", 120)):
        val = data[field]
        check(val is None or (type(val) in (int, float) and 0 < val <= maximum),
              "Check the temperature in °C.")
        entry[field] = val
    check(data["outcome"] in ("passed", "failed", "untested"), "Choose the print outcome.")
    entry["outcome"] = data["outcome"]
    return entry


def _words(value):
    return set(re.findall(r"[\w-]{2,}", value.casefold())) - {
        "about", "are", "and", "for", "from", "how", "last", "the", "this", "what", "which", "with"
    }


def _text(value, cap):
    return " ".join((value or "").split())[:cap]


def _job_receipt(core, row):
    from orchestrator import source_links

    meta = json.loads(row["context"])
    project = row["project"]
    artifact = row["artifact"]
    verified = artifact and evidence_store.verify_registered_artifact(core, project, artifact, row["artifact_sha"])
    sources = [dict(title=_text(link["title"], 140), url=link["url"], kind=link.get("kind", "preview"))
               for link in source_links(meta)][:4]
    inputs = library_index.linked_receipts(core, project, json.loads(row["files"])[:4])
    if not row["include_chat"] and not verified and not sources:
        return None
    return {
        "kind": "chat", "id": row["job"], "project": project, "projectName": row["name"],
        "topic": row["topic"], "date": row["captured"],
        "title": _text(row["prompt"], 150) if row["include_chat"] else "Tool output",
        "excerpt": _text(row["answer"], 250) if row["include_chat"] else "",
        "artifact": artifact if verified else None, "sources": sources, "library": inputs,
    }


def recall(core, project, query="", *, cross_project=False):
    with core.lock:
        config = settings(core)
        check(config["state"] != "off" and project not in config["excluded"],
              "Enable episodic memory for this project in Personal Settings.")
        cross = cross_project and project == projects.OWNER and config["cross_project"]
        check(not cross_project or cross, "Enable cross-project recall in Personal Settings.")
        permitted = {row["id"] for row in core.many("SELECT id FROM project_spaces")
                     if row["id"] not in config["excluded"] and (cross or row["id"] == project)}
        terms = _words(query)
        candidates = []
        chats = core.many("""SELECT e.*, p.name, j.topic, j.prompt, j.answer, j.context, j.files
            FROM episodic_jobs e JOIN jobs j ON j.id=e.job AND j.project=e.project
            JOIN project_spaces p ON p.id=e.project WHERE j.state='done'
            ORDER BY e.captured DESC LIMIT ?""", _LIMIT)
        for row in chats:
            if row["project"] not in permitted:
                continue
            subject = (row["prompt"] + " " + (row["answer"] or "")[:1500]) if row["include_chat"] else ""
            links = json.loads(row["context"]).get("webEvidence", [])
            words = _words(f"{row['name']} {subject} {row['artifact'] or ''} " + " ".join(
                link.get("title", "") for link in links if isinstance(link, dict)))
            score = len(words & terms)
            if not terms or score:
                candidates.append((score, row["captured"], "chat", row))
        for row in core.many("""SELECT e.*, p.name FROM episodic_prints e JOIN project_spaces p ON e.project=p.id
                                ORDER BY e.captured DESC LIMIT ?""", _LIMIT):
            if row["project"] not in permitted:
                continue
            receipt = json.loads(row["receipt"])
            score = len(_words(f"{row['name']} {receipt['label']} {receipt['material'] or ''} {receipt['notes']}") & terms)
            if terms and score and receipt["outcome"] in {"passed", "finished"}:
                score += 1
            if not terms or score:
                candidates.append((score, row["captured"], "print", row | {"receipt": receipt}))
        matches = []
        for _, _, kind, row in sorted(candidates, key=lambda item: item[:2], reverse=True)[:20]:
            if kind == "chat":
                item = _job_receipt(core, row)
            else:
                item = dict(kind="print", id=row["id"], project=row["project"], projectName=row["name"],
                            source=row["source"], date=row["captured"], **row["receipt"])
            if item is not None:
                matches.append(item)
            if len(matches) == 10:
                break
        return matches


def dispatch(core, session, pc, project, data):
    check(pc and session and not core.offline and core.desktop_session(session["id"]),
          "Open episodic memory on this PC.")
    with core.lock:
        project_spaces.require_current(core, session, project, session.get("_version", 0))
        op = data.get("op")
        if op == "settings" and data.keys() == {"op"}:
            check(project == projects.OWNER, "Configure episodic memory in Personal.")
            return settings(core) | {"projects": core.many("SELECT id,name FROM project_spaces ORDER BY name")}
        if op == "save" and data.keys() == {"op", "state", "cross_project", "excluded"}:
            check(project == projects.OWNER, "Configure episodic memory in Personal.")
            state, cross, exclude = data["state"], data["cross_project"], data["excluded"]
            valid = {row["id"] for row in core.many("SELECT id FROM project_spaces")}
            check(state in ("off", "on", "paused") and type(cross) is bool and type(exclude) is list
                  and len(exclude) <= len(valid) and all(isinstance(item, str) and item in valid for item in exclude),
                  "Check the episodic memory settings.")
            config = dict(state=state, cross_project=cross, excluded=sorted(set(exclude)))
            with core.db:
                core.sql("BEGIN IMMEDIATE")
                for excluded in config["excluded"]:
                    core.sql("DELETE FROM episodic_jobs WHERE project=?", excluded)
                    core.sql("DELETE FROM episodic_prints WHERE project=?", excluded)
                core.persist(_PREF, json.dumps(config))
            return config
        if op == "clear" and data.keys() == {"op"}:
            check(project == projects.OWNER, "Clear episodic memory in Personal.")
            with core.db:
                core.sql("BEGIN IMMEDIATE")
                core.sql("DELETE FROM episodic_jobs")
                core.sql("DELETE FROM episodic_prints")
            return {"cleared": True}
        if op == "search" and data.keys() == {"op", "query", "cross_project"}:
            query, cross = data["query"], data["cross_project"]
            check(isinstance(query, str) and len(query) <= 200 and type(cross) is bool, "Enter a short recall query.")
            return {"matches": recall(core, project, query, cross_project=cross)}
        if op == "print":
            check(_enabled(settings(core), project), "Enable episodic memory for this project before recording.")
            return {"id": _store_print(core, project, _manual_print(data), "PC user entry")}
        raise ValueError("Choose an episodic memory action.")


def chat_recall(core, job, arguments):
    check(job["origin"] == "desktop" and not core.offline and core.desktop_session(job["actor"]),
          "Search episodic memory on the PC.")
    query = arguments.get("query", "")
    check(len(query) <= 200, "Enter a short recall query.")
    rows = recall(core, job["project"], query, cross_project=arguments.get("cross_project", False))
    if not rows:
        return "No matching local episodes. Try a project, subject or print material you have recorded.", None
    lines = ["## Saved episodes", ""]
    for item in rows:
        if item["kind"] == "print":
            temperatures = [f"{label} {item[key]:g} °C" for key, label in (("nozzle_c", "nozzle"), ("bed_c", "bed"))
                            if item[key] is not None]
            fields = [item["label"], item["material"] or "material unavailable", item["outcome"], *temperatures, item["notes"]]
            lines.append(f"- {item['projectName']} · {' · '.join(value for value in fields if value)}")
            lines.append(f"  Source · {item['source']} receipt {item['id']}")
        else:
            lines.append(f"- {item['projectName']} · {item['title']} · Chat receipt {item['id']}")
            if item["excerpt"]:
                lines.append(f"  {item['excerpt']}")
            if item["artifact"]:
                lines.append(f"  Verified artifact · {item['artifact']}")
            lines.extend(f"  {ref['kind'].title()} · {ref['title']} · {ref['url']}" for ref in item["sources"])
    return "\n".join(lines), None
