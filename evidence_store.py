"""Bounded, project-scoped evidence for completed read-only print-log answers."""
from dataclasses import asdict
from decimal import Decimal, localcontext
import json
from hashlib import sha256
from pathlib import Path
from zipfile import BadZipFile

from desk import check, directory, regular, safe_name
import evidence
import projects
import space_files
import workbook


_LIMIT = 12
_CHANGED = "The print log changed. Check the attachment and ask again."


def migrate(db):
    """Use the caller's migration transaction. Deleting a job also deletes its evidence."""
    db.execute("""CREATE TABLE IF NOT EXISTS print_log_evidence (
        job_id TEXT PRIMARY KEY REFERENCES jobs(id) ON DELETE CASCADE,
        project TEXT NOT NULL, stamp TEXT NOT NULL, snapshot TEXT NOT NULL)""")


def registered_artifact_sha(core, project, name):
    if space_files.is_named(project):
        row = core.one("SELECT sha256 FROM space_files WHERE project=? AND name=?", project, name)
    else:
        row = core.one("SELECT sha256 FROM artifacts WHERE project=? AND name=?", project, name)
    return row.get("sha256")


def verify_registered_artifact(core, project, name, expected):
    if not expected or registered_artifact_sha(core, project, name) != expected:
        return False
    try:
        raw = space_files.read(core, project, name) if space_files.is_named(project) else projects.read(core, name, project)
        return sha256(raw).hexdigest() == expected
    except (OSError, ValueError, BadZipFile):
        return False


def _decimal(value):
    if isinstance(value, Decimal) and value.is_finite():
        return format(value, "f")
    raise ValueError("Expected a finite decimal amount.")


def _stamp(core, project, name):
    """Cheap change indicator for polling. Always authorize before touching a path."""
    safe_name(name, {".csv", ".xlsx"})
    if space_files.is_named(project):
        return space_files.stamp(core, project, name)
    check(projects.can_read(core, name, project), _CHANGED)
    artifact = core.one("SELECT id,revision FROM artifacts WHERE normalized=?", name.casefold())
    path = directory(core.desk.files) / name
    check(regular(path), _CHANGED)
    st = path.lstat()
    return json.dumps([artifact.get("id"), artifact.get("revision"), st.st_dev, st.st_ino,
                       st.st_size, st.st_mtime_ns, st.st_ctime_ns])


def _read(core, project, source, stamp):
    # Never rely on the metadata shortcut for actual cell data.
    name = source.name
    raw = space_files.read(core, project, name) if space_files.is_named(project) else projects.read(core, name, project)
    ext = Path(name).suffix.lower()
    rows = workbook.inspect_log(raw, ext, expected_sha256=source.sha256)
    check(rows[-1].row == source.last_row and source.sheet == ("CSV" if ext == ".csv" else "Report")
          and _stamp(core, project, name) == stamp, _CHANGED)
    return rows


def _preview(rows, selected):
    if selected and selected > _LIMIT + 1:
        return (*rows[:_LIMIT - 1], rows[selected - 2])
    return rows[:_LIMIT]


def _amounts(row):
    return evidence.Amounts(f"B{row.row}", f"C{row.row}", row.planned, row.used,
                            row.used - row.planned, row.row, row.part)


def record(core, job, verification):
    """The worker supplies a typed result and owns the completion transaction."""
    if verification is None:
        return
    check(type(verification) is evidence.Verification, "Expected a verified print-log result.")
    if verification.evidence is None:
        return
    facts = verification.evidence
    check(verification.status in ("checked", "corrected") and type(facts) is evidence.Evidence
          and type(facts.source) is evidence.Source, "Expected a checked or corrected result.")
    source = facts.source
    project, jid = job["project"], job["id"]
    with core.lock:
        stored = core.one("""SELECT prompt,files FROM jobs WHERE id=? AND project=?
                            AND state IN ('running','done') AND mode IN ('chat','agent')""", jid, project)
        check(stored and json.loads(stored["files"]) == job["files"] == [source.name]
              and evidence.parse_question(stored["prompt"]) == facts.request,
              "This result does not match the original task.")
        stamp = _stamp(core, project, source.name)
        rows = _read(core, project, source, stamp)
        with localcontext() as context:
            context.prec = 40
            expected = evidence._calculate(facts.request, source, workbook.compute_differences(rows))
            check(evidence._matches(expected, facts) and verification.answer == evidence._answer(expected),
                  "The figures do not match the original cells.")
            result = asdict(verification)
            preview = _preview(rows, facts.selected.row if facts.selected else None)
            result["evidence"]["rows"] = [asdict(_amounts(row)) for row in preview]
        snapshot = json.dumps(result, default=_decimal, allow_nan=False, separators=(",", ":"))
        core.sql("""INSERT INTO print_log_evidence VALUES(?,?,?,?)
                    ON CONFLICT(job_id) DO NOTHING""", jid, project, stamp, snapshot)
        saved = core.one("SELECT project,stamp,snapshot FROM print_log_evidence WHERE job_id=?", jid)
        check(saved == dict(project=project, stamp=stamp, snapshot=snapshot),
              "This task already has a different verification.")


def _lookup(core, project, jid):
    if not isinstance(jid, str) or not isinstance(project, str):
        return None
    row = core.one("""SELECT e.snapshot,e.stamp,j.files FROM print_log_evidence e
                      JOIN jobs j ON j.id=e.job_id AND j.project=e.project
                      WHERE e.job_id=? AND e.project=? AND j.state='done'""", jid, project)
    if not row:
        return None
    result = json.loads(row["snapshot"])
    name = result["evidence"]["source"]["name"]
    if json.loads(row["files"]) != [name]:
        return None
    return result, row["stamp"]


def public(core, project, jid):
    """Return only the authorized answer and bounded snapshot, with a freshness hint."""
    with core.lock:
        item = _lookup(core, project, jid)
        if not item:
            return None
        result, stamp = item
        try:
            result["current"] = _stamp(core, project, result["evidence"]["source"]["name"]) == stamp
        except (OSError, ValueError):
            result["current"] = False
        return result


def cells(core, project, jid, row):
    """Read only literal B/C values. Zero requests a bounded sample of the totals' source rows."""
    stale = {"current": False}
    with core.lock:
        item = _lookup(core, project, jid)
        if not item or type(row) is not int:
            return stale
        result, stamp = item
        facts = result["evidence"]
        source = evidence.Source(**facts["source"])
        if row != 0 and not 2 <= row <= source.last_row:
            return stale
        try:
            if _stamp(core, project, source.name) != stamp:
                return stale
            rows = _read(core, project, source, stamp)
        except (ValueError, OSError, BadZipFile):
            return stale
        chosen = (rows[row - 2],) if row else _preview(rows, (facts["selected"] or {}).get("row"))
        values = []
        for entry in chosen:
            values.extend([dict(cell=f"B{entry.row}", value=_decimal(entry.planned)),
                           dict(cell=f"C{entry.row}", value=_decimal(entry.used))])
        return dict(current=True, source=asdict(source), cells=values, truncated=not row and len(rows) > _LIMIT)
