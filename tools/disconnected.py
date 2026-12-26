"""Run the Windows offline trial with disposable files and no network capabilities."""
import argparse
from datetime import datetime, timezone
import json
import os
import re
from pathlib import Path
import shutil
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from tools import offline_assets as assets
from tools.offline_container import isolated
from tools.offline_trace import NetworkTrace


REQUIRED = frozenset({"local_assets","access","chat","covered","clear","document","workbook","owner_documents",
                      "local_connections","crop","conversation","edited_copies","evidence","queue","roles","review","ratios",
                      "project","temporary","library","learning","analysis","pdf","untrusted","offline_review"})


def _validated(phase, result, *, voice=False):
    keys = REQUIRED | ({"prior_outputs"} if phase=="restart" else set())
    if voice:
        keys = keys | {"dictation"}
    if (phase not in ("first","restart") or not isinstance(result,dict) or result.keys()!=keys
            or any(value is not True for value in result.values())):
        raise ValueError("A required workload check was missing or failed.")
    return result


# Separate calibration job. Windows must reject the reserved documentation
# address with WSAEACCES, and the observer must still see that failed call.
CALIBRATE = """
import socket,sys
with socket.socket() as server, socket.socket() as client:
    server.bind(('127.0.0.1',0))
    server.listen()
    client.settimeout(2)
    client.connect(server.getsockname())
with socket.socket() as probe:
    probe.settimeout(2)
    sys.exit(0 if probe.connect_ex(('192.0.2.1',9)) == 10013 else 1)
"""


def _environment(root):
    system = Path(os.environ["SystemRoot"])
    return dict(SYSTEMROOT=system, WINDIR=system, COMSPEC=system/"System32"/"cmd.exe",
                PATH=os.pathsep.join(map(str, (system/"System32",system))),
                USERPROFILE=root, LOCALAPPDATA=root, APPDATA=root, TEMP=root, TMP=root,
                RELAY_OFFLINE="1", RELAY_NO_BROWSER="1", RELAY_BUNDLE=root/"kit",
                RELAY_TEST_OWNER="1")


def _interpreter(root):
    """Reuse the local CPython standard library without user packages or state."""
    source = Path(sys.base_prefix)
    target = root / "python"
    target.mkdir()
    for file in [source/"python.exe",source/"pythonw.exe",*source.glob("*.dll")]:
        shutil.copyfile(file,target/file.name)
    for name in ("DLLs","Lib"):
        shutil.copytree(source/name, target/name,
                        ignore=shutil.ignore_patterns("__pycache__","site-packages","idlelib","test","tests"))
    # CPython 3.12.4+ uses a Windows user-only ACL for mode 0700 which
    # excludes the container SID. Keep the parent ACL in this copy only.
    _copy(ROOT,"tools/offline_temp.py",target/"Lib"/"sitecustomize.py")
    return target/"python.exe"


def _copy(source, name, target):
    path = assets._file(source,name)
    target.parent.mkdir(parents=True, exist_ok=True)
    with path.open("rb") as incoming, target.open("xb") as outgoing:
        shutil.copyfileobj(incoming, outgoing, 4*1024**2)


def _stage(source, root):
    """Copy reviewed source and independent asset bytes. Never grant access to originals."""
    assets._local(root)
    kit = root/"kit"
    manifest = json.loads(assets._file(source,"manifest.json").read_text("utf-8-sig"),
                          object_pairs_hook=assets._unique)
    check = assets.check_bundle(source,_candidate=manifest)
    if not check.ready:
        raise ValueError("Original kit failed verification. " + check.report())
    if check.models["chat"] != check.models["vision"]:
        raise ValueError("Select one model for both roles in this test kit.")
    locations = {"backends":Path.home()/".lmstudio"/"extensions"/"backends",
                 "models":Path.home()/".lmstudio"/"models","kit":source,
                 "web":ROOT/"web","speech":ROOT/"AI Model"}
    for item in manifest["assets"].values():
        name = item["path"]
        place = item.get("location","kit")
        if place in ("web","speech"):
            dest = root/locations[place].name/name
        else:
            item.update(location="kit",path=place+"/"+name)
            dest = kit/item["path"]
        _copy(locations[place], name, dest)
    _copy(source,assets.LOCK,kit/assets.LOCK)
    for wheel in (source/"wheelhouse").iterdir():
        _copy(source/"wheelhouse",wheel.name,kit/"wheelhouse"/wheel.name)
    (kit/"manifest.json").write_text(json.dumps(manifest),encoding="utf-8")
    modules = ("access bootstrap comfy_jobs comfy_receipts comfy_runtime comfy_auto comfy_assets ltx_auto movie_plan movie_edit movie_jobs movie_sound movie_voice web_lookup web_pages web_research academic_search connections crop_sources git_connection gpu_queue snapshots desk desktop desktop_apps desktop_browser desktop_model "
               "live_desktop live_overlay live_game live_game_control tile_advisor tile_reader tile_capture desktop_talk talk_session orchestrator self_routing_audit model_handoff image_drop paper_dialog "
               "desktop_learning desktop_navigation desktop_plan desktop_sequences desktop_stop dictation_format "
               "conversations document_operations edited_exports edits evidence evidence_store model model_choices model_results operations preferences projects profile_preflight relay role_registry second_opinion speech status text_ratios "
               "project_spaces space_files temporary_chat source_passages library_index library_ocr ocr_worker dated_comparison learning review approved_code patch_sources vision_images vision_models voice_service window_capture_fallback window_control "
               "table_analysis analysis_exports code_worker table_service pdf_copy "
               "local_form form_control "
               "local_speech neural_voice speech_service voice_settings relay_commands "
               "assistant_profiles recurrences "
               "image_mask media_files ace_music music_jobs "
               "checked_planning task_planning paper_export presentation_media presentation_export presentation_design public_pictures output_names spreadsheet_export "
               "workbook workspace_files noca_win/__init__ noca_win/inputs noca_win/native "
               "tools/offline_assets tools/offline_engine tools/offline_workload")
    for name in [*(x+".py" for x in modules.split()), "requirements.txt",
                 "docs/samples/clear.png","docs/samples/covered.png","docs/samples/print-log.csv"]:
        _copy(ROOT,name,root/name)
    return check.fingerprint


def _run(container, command, trace, timeout):
    proc = container.start(command, _environment(container.root), trace)
    deadline = time.monotonic()+timeout
    answered = set()
    code = None
    while time.monotonic()<deadline:
        code = container.wait(proc,0.05)
        if code is not None:
            break
        for request in container.root.glob("owner-*.request"):
            if request in answered:
                continue
            if not re.fullmatch(r"owner-[0-9a-f]{16}\.request",request.name):
                raise ValueError("Invalid listener request.")
            answer=request.with_suffix(".answer")
            if answer.exists():
                # Requests from the first process stay in the isolated folder.
                answered.add(request)
                continue
            from tools.offline_engine import windows_listener
            nonce, port=json.loads(assets._file(container.root,request.name).read_text("ascii"))
            if nonce!=request.stem[6:]:
                raise ValueError("Mismatched listener observation.")
            if type(port) is not int or not 1024 <= port <= 65535:
                raise ValueError("Unexpected local engine port.")
            pid = windows_listener(port)
            if pid is not None and not container.contains(pid):
                raise ValueError("Port owned by a process outside the test.")
            tmp = request.with_suffix(".response")
            with tmp.open("x",encoding="ascii") as stream:
                json.dump([nonce,pid],stream)
            tmp.replace(answer)
            answered.add(request)
    if code is None:
        raise TimeoutError("Isolated process exceeded the trial time limit.")
    if code:
        raise ValueError(f"Isolated process returned {code:#x}.")


def _control():
    with isolated() as box, NetworkTrace(job=box.job) as trace:
        _run(box, [_interpreter(box.root),"-I","-B","-c",CALIBRATE], trace, 30)
        time.sleep(0.5)  # Allow Windows to retire the job's console host.
    evidence = trace.report()
    if (evidence["external"] != 1 or evidence["loopback"] != 1 or evidence["lost"]
            or evidence["dns"] or evidence["issues"]):
        raise ValueError("The observer missed a control or reported an unexpected event.")
    return True


def run(source, report, *, voice=False):
    import workspace_files
    report["controls"] = _control()
    print("Windows blocked the external control and the trace saw both controls.",flush=True)
    with isolated() as box, workspace_files._folder(box.root):
        root = box.root
        python = _interpreter(root)
        report["environment"] = _stage(source,root)
        if voice:
            # Generate only the built-in synthetic phrase. Never open a microphone.
            # Synthesis has its own separate worker_trace measurement.
            from tools.speech_probe import PHRASE
            from local_speech import synthesize
            if not (root/"AI Model"/"ggml-small.en-q5_1.bin").is_file():
                raise ValueError("The dictation trial requires the verified local speech model.")
            with (root/"fixture.pcm").open("xb") as sample:
                sample.write(synthesize(PHRASE)[44:])
        trace = NetworkTrace(job=box.job)
        try:
            with trace:
                try:
                    for phase in ("first","restart"):
                        report["phase"]=phase
                        print("Starting trial",phase,flush=True)
                        _run(box, [python,"-E","-s","-B","-X","utf8","-m",
                                   "tools.offline_workload",phase],trace,900)
                        result = json.loads((root/(phase+".json")).read_text("utf-8"))
                        report[phase] = _validated(phase,result,voice=voice)
                        print(phase, sorted(result),flush=True)
                finally:
                    time.sleep(0.75)
        except Exception:
            diagnostic = root/"diagnostic.txt"
            if diagnostic.exists():
                # Only a synthetic, isolated failure. No raw data in the saved report.
                print(diagnostic.read_text("utf-8")[-1600:],file=sys.stderr)
            raise
        finally:
            report["network"] = trace.report()
            if report["network"]["status"]=="FAIL":
                report["status"]="FAIL"
        if report["network"]["status"] != "PASS":
            raise ValueError("The Windows network observation did not pass.")
        report["phase"]="complete"


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--voice",action="store_true",help="Check synthetic speech with the local dictation model.")
    parser.add_argument("kit",type=Path,nargs="?",default=os.getenv("RELAY_BUNDLE") or
                        Path(os.environ["LOCALAPPDATA"])/"RelayDevelopment"/"kit")
    args=parser.parse_args()
    report = {"version":1,"status":"INCOMPLETE"}
    path=ROOT/"local-reports"/datetime.now(timezone.utc).strftime("disconnected-%Y%m%dT%H%M%S%fZ.json")
    path.parent.mkdir(exist_ok=True)
    try:
        run(assets._local(args.kit),report,voice=args.voice)
        report["status"]="PASS"
        return 0
    except Exception as exc:
        report["error"]=type(exc).__name__
        print(str(exc), file=sys.stderr)
        return 1
    finally:
        path.write_text(json.dumps(report,indent=2)+"\n",encoding="utf-8")
        print("Private report",path.name,report["status"],report.get("network",""))


if __name__=="__main__":
    sys.exit(main())
