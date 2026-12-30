"""Bind reviewed skill inputs to the existing report and desktop adapters."""
from hashlib import sha256
from pathlib import Path
import os
import json
import secrets
from tempfile import TemporaryDirectory

from desk import check, safe_name
from file_organizer import plan_folder_organization
import goal_ledger
from model import Stopped
import projects
import workbook
import workspace_files


def inputs(core,row,project,pc,data):
    recipe=row["recipe"]
    check(type(data) is dict,"Review this skill's typed inputs.")
    if recipe=="print":
        check(data.keys()=={"file"},"Choose one print log from this workspace.")
        return {"file":safe_name(data["file"],goal_ledger.EXTENSIONS)}
    check(pc and project==projects.OWNER,"Use this skill in Personal on the PC.")
    if recipe=="folder":
        check(data.keys()=={"folder"} and type(data["folder"]) is str,"Choose a local folder for a read-only plan.")
        folder=Path(workspace_files.directory_root(data["folder"]))
        profile=core.desk.root.resolve()
        check(not folder.is_relative_to(profile) and folder not in profile.parents,
              "Choose a folder outside the Relay profile.")
        stamp=folder.lstat()
        return {"folder":str(folder),"device":stamp.st_dev,"inode":stamp.st_ino}
    check(recipe=="layout" and not data,"Review the saved layout in Desktop.")
    return {}


def review_layout(row):
    from desktop_navigation import _preset_path,quick_layout_prompt

    spec=row["config"]
    path=_preset_path(spec["preset"])
    check(path.is_file() and not path.is_symlink() and path.stat().st_size<=65536
          and sha256(path.read_bytes()).hexdigest()==spec["sha256"],
          "The saved layout changed. Capture a new verified layout.")
    prompt=quick_layout_prompt(spec["preset"],exact=True)
    check(prompt.rsplit(" | ",1)[-1]==spec["sha256"],"The reviewed workspace preset changed.")
    return prompt


def trial(row):
    recipe=row["recipe"]
    if recipe=="print":
        fixture=Path(__file__).resolve().parent/"docs"/"samples"/"print-log.xlsx"
        rows=workbook.inspect_log(fixture.read_bytes(),".xlsx")
        result=goal_ledger.report_values(rows,workbook.compute_differences(rows))
        check(result["parts"]>0,"The verification fixture did not contain any print rows.")
        return {"verified":True,"steps":len(goal_ledger.STEPS),"message":"Read the fixture and checked its report totals."}
    if recipe=="folder":
        with TemporaryDirectory(prefix="relay-skill-folder-") as folder:
            sample=Path(folder)/"sample.txt"
            sample.write_text("Disposable organizer test.",encoding="utf-8")
            planned=plan_folder_organization(folder,apply=False)
            check(planned["dry_run"] is True and planned["moves"] and
                  not planned["completed_moves"] and sample.is_file() and len(list(Path(folder).iterdir()))==1,
                  "The organizer preview did not pass its read-only check.")
        return {"verified":True,"steps":1,"message":"The disposable fixture produced a plan and kept the original in place."}
    review_layout(row)
    return {"verified":True,"steps":1,"message":"The saved layout matched its receipt. Desktop authorization is still required."}


def suggest(core,recipe):
    from model import Studio,visible
    from skill_catalog import RECIPES

    label,steps,output,_=RECIPES[recipe]
    model=core.pref("model")
    check(model,"Select a local chat model before drafting skill details.")
    fields={"name":{"type":"string","maxLength":60},"description":{"type":"string","maxLength":240}}
    schema={"type":"json_schema","json_schema":{"name":"skill_description","strict":True,
            "schema":{"type":"object","properties":fields,"required":list(fields),"additionalProperties":False}}}
    prompt=[{"role":"system","content":"Propose a short name and purpose for this verified reusable procedure. "
             "Describe its input and output. Use only the existing steps, with no paths, names of files, grants or new actions."},
            {"role":"user","content":json.dumps({"input":label,"steps":steps,"output":output})}]
    with core.gpu.reserve(secrets.token_hex(12),"chat",cancelled=core.stopping.is_set,timeout=10) as lease:
        studio=core.studio
        if isinstance(studio,Studio):
            studio.fast,studio.budget=True,144
        reply,reason=studio.generate(model,prompt,[],lambda *_:None,lease.cancelled,response_format=schema)
    check(reason=="stop" and isinstance(reply,dict),"The suggestion did not finish. Enter the details manually.")
    try:
        result=json.loads(visible(reply.get("content","")))
    except (ValueError,TypeError):
        raise ValueError("Enter the details manually or request another suggestion.") from None
    check(type(result) is dict and result.keys()==fields.keys(),"Check the suggested name and purpose.")
    return result


def execute_folder(core,job,cancelled,stage):
    from skill_catalog import guard_run

    def guard():
        if cancelled():
            raise Stopped()
        guard_run(core,job)
        folder=Path(workspace_files.directory_root(values["folder"]))
        stamp=folder.lstat()
        check((stamp.st_dev,stamp.st_ino)==(values["device"],values["inode"]),
              "The reviewed folder was replaced. Review it again.")
        return folder

    values=job["context"]["relaySkillInputs"]
    with core.lock:
        folder=guard()
    stage("Inspecting the reviewed folder without moving files")
    with os.scandir(folder) as entries:
        for index,_ in enumerate(entries):
            check(index<2500,"Choose a smaller folder with fewer than 2,500 entries.")
    result=plan_folder_organization(folder,apply=False)
    check(result["dry_run"] is True and not result["completed_moves"],
          "The organizer did not return a verified preview.")
    with core.lock:
        guard()
        answer=f"Dry run proposed {len(result['moves'])} moves and reported {len(result['errors'])} errors. No files were moved."
        context=job["context"] | {"relaySkillReceipt": {"moves":len(result["moves"]),"errors":len(result["errors"])}}
        core.update(job["id"],state="done",answer=answer,plan=None,context=json.dumps(context))
