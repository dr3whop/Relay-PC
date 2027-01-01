"""Tool descriptions and bounded, read-only input metadata for intent selection."""

import json
import math
import re
from collections import Counter
from functools import lru_cache
from io import BytesIO
from pathlib import PureWindowsPath
from zipfile import BadZipFile, ZipFile


def _tool(purpose, *, output, scope, downstream, **parameters):
    return {
        "purpose": purpose,
        "output": output,
        "scope": scope,
        "downstream": downstream,
        "parameters": {
            "type": "object",
            "properties": {
                name: {"type": kind, "description": description}
                for name, (kind, description) in parameters.items()
            },
            "additionalProperties": False,
        },
    }


_FILE = ("string", "Name of a file already attached to this turn.")
_FOLDER = ("string", "Local folder supplied by the user.")
_FORMAT = ("string", "Requested output format.")
_TEXT = ("string", "Text supplied by the user.")
_URL = ("string", "User-supplied URL.")
TOOLS = {
    "help_overview": _tool(
        "Describe the assistant's overall capabilities in the current workspace, including an overview of how it works with files. "
        "Use individual guidance for a specific workflow and an action tool when work is requested.",
        output="Concise, revision-backed capability overview for the current scope.",
        scope="Reads the bundled guide only. Uses the current PC workspace or paired session.",
        downstream=()),
    "feature_packs_status": _tool(
        "Report enabled Feature Packs and observed status of dependencies, local APIs and saved device checks.",
        output="Pack readiness and enabled state.",
        scope="Read only in Personal on the PC. Change packs in Settings → Feature Packs.",
        downstream=("pc_health",)),
    "shadow_eval_status": _tool(
        "Read saved Shadow replay and Performance Lab routing measurements. Keep their separate workloads and times distinct.",
        source=("string", "Use shadow for Shadow replay, performance_lab for a saved Lab benchmark, or both."),
        output="Measured timestamps, model, matched counts, denominators and p95. Reports the revision when saved.",
        scope="Personal on the PC only. Replays and patch approvals are managed in Improve Relay.",
        downstream=("self_routing_audit", "self_test_runner")),
    "self_routing_audit": _tool(
        "Inspect how Ora selected recent Relay tools or fell back in Personal Auto. "
        "Explain which pass matched, timed out or found no tool. Prepare a review-only registry improvement if explicitly requested.",
        action=("string", "Omit for read-only status, or use the exact value propose only for a requested registry proposal."),
        output="Recent tool IDs, routing passes, outcomes, elapsed times and review status.",
        scope="Current PC session. Stores no prompt text or tool arguments.",
        downstream=("self_test_runner", "self_doc_sync")),
    "self_test_runner": _tool(
        "Run a quick sandboxed contract check for one Relay capability or two linked capabilities.",
        capability=("string", "Exact catalog tool identifier to test."),
        downstream_tool=("string", "Optional exact downstream tool identifier for a two-tool chain."),
        output="Synthetic Pass 1 and Pass 2 selector results and required inputs.",
        scope="Windows AppContainer. Reads staged tool contracts. No device or tool handler runs.",
        downstream=("self_doc_sync",)),
    "self_vram_advisor": _tool(
        "Inspect local GPU VRAM, the resident Ora context setting and idle ComfyUI or ACE workers. "
        "Request idle Relay media cleanup only when the user explicitly asks to free media memory.",
        action=("string", "status for GPU and worker telemetry or cleanup to reclaim verified idle Relay worker memory."),
        output="GPU counters, Ora context setting, worker state and any cleanup result.",
        scope="Personal on the PC. Preserves Ora and externally started workers.",
        downstream=("self_doc_sync",)),
    "self_doc_sync": _tool(
        "Report recently merged Relay pull requests from saved origin/main, installed changelog headings, "
        "shipped guides and the downstream workflows for a Relay capability.",
        capability=("string", "Optional exact catalog tool identifier for linked workflows. Omit for user-facing feature names."),
        search=("string", "Optional short distinctive words from the requested merged PR title."),
        output="Matching saved PR history, checkout parity and relevant shipped guide sections.",
        scope="Reads the installed Relay checkout. No fetch, source edit or publication.",
        downstream=()),
    "maker": _tool("Quick estimates of print time and material use for a sliced job. For detailed slicer preflight, use slicer_inspector.", file=_FILE,
        output="Estimated print duration and material use.", scope="Reads an existing sliced job.",
        downstream=('slicer_inspector', 'filament_tracker')),
    "google_home_bridge": _tool("Read configured smart home sensors and device states through Home Assistant, or prepare a Google Home command or announcement for review.",
                                action=("string", "One of status, state, service, assistant. Status lists entities."),
                                entity_id=("string", "Exact Home Assistant entity ID for state."),
                                service=("string", "Home Assistant service in domain.service form."),
                                data=("object", "Home Assistant service parameters supplied by the user."),
                                command=("string", "Text of the Google Assistant command or broadcast."),
        output="Entity state or a proposed service or announcement.", scope="Uses the configured Home Assistant connection. Device changes require approval.",
        downstream=()),
    "bambu_printer_bridge": _tool("Bambu P1S LAN status and controls. Action status reads progress, temperatures and AMS telemetry. "
                                   "Action watchdog lists active print alerts. Action diagnose explains those alerts and can use material for nozzle advice.",
                                   action=("string", "One of status for telemetry, watchdog for alerts, diagnose for guidance, pause, resume, stop, light_on, light_off."),
                                   material=("string", "User-specified filament for optional nozzle advice when diagnosing alerts."),
        output="Live print and AMS telemetry, watchdog alerts, diagnoses or a proposed control action.",
        scope="Uses the configured LAN printer. Watchdog reads only. Physical controls require approval.",
        downstream=('scheduled_briefing', 'log_doctor', 'nozzle_advisor')),
    "bluetooth_audio_switcher": _tool("See paired Bluetooth headphones, speakers and microphones, connection state and Windows default endpoints. Preview changing the playback or recording device.",
                                       action=("string", "Either status or switch."),
                                       device=("string", "Exact friendly name or Windows endpoint ID for switching."),
                                       direction=("string", "Either playback or capture."),
                                       role=("string", "One of default, communications, all."),
        output="Endpoint and connection status or a proposed endpoint change.", scope="Uses paired Windows endpoints. Switching requires approval.",
        downstream=()),
    "scheduled_briefing": _tool("Build a morning or evening briefing with active prints, print watchdog alerts, spool alerts and queued Relay work, or check daily briefing times and the latest scheduled recap.",
                                 action=("string", "Either run for a fresh recap or status for the schedule and last recap."),
                                 period=("string", "Either morning or evening, if specified."),
        output="Schedule status, the last recap, or a fresh recap.", scope="Reads configured local job and spool sources.",
        downstream=()),
    "comfy_ace_studio": _tool("Preview a combined production when the user requests both original music and visual media. "
                              "The bundle pairs a recording with ComfyUI cover art, a visualizer or both. "
                              "Use music for an audio recording on its own.",
                              concept=("string", "Shared creative concept for music and artwork."),
                              preset=("string", "Named studio mood preset, if specified."),
                              bpm=("integer", "Beats per minute."), seconds=("integer", "Track duration in seconds."),
                              lyrics=("string", "Original lyrics supplied by the user."),
                              seed=("integer", "Reproducibility seed."), visualizer=("boolean", "Include an MP4 visualizer."),
        output="A proposed audio and visual production bundle.", scope="Requires configured local media services. Use original creative material.",
        downstream=()),
    "bambu_print_studio": _tool(
        "Inspect 3MF and G-code print settings and plate geometry, STL mesh dimensions, or OpenSCAD "
        "(.scad) variables. Edit a copy of print parameters or SCAD variables, preflight a Bambu P1S "
        "plate for 95A TPU and first-generation AMS feed safety, sync printer jobs and telemetry, "
        "or prepare a Bambu Studio or OrcaSlicer launch to slice a model. "
        "Choose inspect, edit, preflight, sync or open. Sync needs no attachment.",
        file=_FILE, action=("string", "inspect, edit, preflight, sync or open. Defaults to inspect."),
        plate=("integer", "One-based plate number for preflight. Defaults to 1."),
        ams_mapping=("object", "Map one-based filament IDs to AMS slots 1–4 or external."),
        nozzle_temp=("number", "Replacement nozzle temperature in Celsius."),
        bed_temp=("number", "Replacement bed temperature in Celsius."),
        flow_cap=("number", "Maximum volumetric flow in mm³/s."),
        fan_percent=("number", "Replacement nonzero fan speed in percent."),
        variables=("object", "Replacement values for named OpenSCAD variables."),
        application=("string", "Only for action open: auto, bambu, orca or connect."),
        material=("string", "User-specified filament for geometry-only preflight."),
        feed_route=("string", "Explicit geometry-preflight feed route: ams or external."),
        output="Inspection, edited copy, preflight findings, printer sync report or proposed slicer launch.", scope="Keeps source files intact. Printer sync requires LAN setup and slicer launches require approval.",
        downstream=('nozzle_advisor', 'filament_tracker')),
    "slicer_inspector": _tool("Inspect an attached 3MF slicer project or G-code print file before printing. Report plate settings, temperatures, print time, materials and warnings for a Bambu P1S and first-generation AMS.",
                              file=_FILE, ams_mapping=("object", "Map one-based filament IDs to physical AMS slots 1–4 or external."),
        output="Sliced plate settings, material estimates and safety findings.", scope="Reads existing 3MF or G-code. Does not launch or print.",
        downstream=('filament_tracker', 'nozzle_advisor')),
    "vectorize": _tool("Trace an attached image outline and export an SVG or extruded STL at the stated millimeter thickness.", file=_FILE, format=_FORMAT,
        output="Downloadable SVG outline or extruded STL.", scope="Traces a supplied raster image into a separate file.",
        downstream=('mesh_repair',)),
    "folder_scan": _tool("Inspect a directory for duplicate, large or stale files. Honor an explicit minimum file size.",
        folder=_FOLDER, minimum_size=("string", "Verbatim minimum file size and unit from the request, if supplied."),
        output="Duplicate, large and stale files.",
        scope="Reads the supplied local folder.", downstream=('folder_plan',)),
    "folder_plan": _tool("Draft a folder cleanup. When the user names a file to keep, preview its exact duplicates and preserve that original.",
        folder=_FOLDER, keep_file=("string", "Exact top-level basename explicitly named as the file to keep. Omit for a category move preview."),
        output="Dry-run moves or exact duplicate candidates.",
        scope="Reads the named folder. No changes.", downstream=()),
    "clipboard_history": _tool("Personal PC clipboard and screenshot history. Action list shows recent captures, show reads one, "
                                "clear forgets them, and capture runs local OCR on an attached screenshot with an optional next action on its extracted text. Diagnose uses a stored "
                                "traceback, preflight uses stored dimensions including adjacent OCR results, and research reads a stored public HTTPS link.",
        action=("string", "One of list, show, clear, capture, diagnose, preflight, research. Defaults to list."),
        entry=("string", "Optional exact entry ID from an earlier clipboard history result."),
        file=_FILE,
        next=("string", "For capture only, the explicitly requested next action: diagnose, preflight or research."),
        output="Recent captures, one captured text, or a traceback diagnosis, dimensions check or public page excerpt.",
        scope="Personal PC session only. Local memory expires. Public pages are read only when requested.",
        downstream=('log_doctor', 'bambu_print_studio', 'web')),
    "media_gallery": _tool("List media and exports in the selected PC project gallery, including audio, "
                             "images, videos, print artifacts and Office files.",
        output="Project name and a bounded list of media names, categories and optional Personal download revisions.",
        scope="The signed-in PC's selected project. Open the gallery to preview, download or choose an input for Chat.",
        downstream=('audio_mastering', 'image-question', 'bambu_print_studio', 'file')),
    "mesh_satellite_status": _tool(
        "Read the real current Mesh Satellites key counts and scope counts, including zero when no satellites are configured.",
        output="A read-only count of current mesh keys and each scope.",
        scope="Personal on the PC only. Grant or revoke keys in Connections.",
        downstream=("library", "video", "music")),
    "episodic_recall": _tool(
        "Recall saved project discussions, verified local artifacts, cited research and print receipts by subject or material.",
        query=("string", "Subject, project name, or print material to recall. Omit to list the most recent project episodes."),
        cross_project=("boolean", "Request authorized cross-project recall from Personal. Defaults to false."),
        output="Project and chat references, verified file and research receipts, and observed or user-entered print outcomes.",
        scope="Read-only, opted-in local episodic memory on the PC. Cross-project recall requires a separate setting.",
        downstream=("library", "bambu_print_studio")),
    "event_reflexes": _tool(
        "Read recent opt-in event notifications for newly arrived files, local service changes and the Bambu printer.",
        output="Recent event summaries and pending PC approval notices.",
        scope="Read only in Personal on the PC. Configure watches in Settings and approve changes from the event cards.",
        downstream=("scheduled_briefing", "bambu_printer_bridge", "service_probe")),
    "watch_draft": _tool("Draft a read-only future event notification. Set event to print_finished for current print completion, file_changed for a Workspace filename, or url_changed for a literal HTTPS link. Leave target empty for print_finished.",
        event=("string", "One of file_changed, url_changed, or print_finished."),
        target=("string", "Exact Workspace filename or literal public HTTPS URL; omit for the current print."),
        repeat=("boolean", "Continue watching after the first observed change. Defaults to false."),
        output="Reviewable event and target. Creating or enabling a watch always requires PC approval.",
        scope="Chat can draft a watch. Enable it from signed-in Personal on the PC.", downstream=()),
    "quick_action_deck": _tool("Read the number of pending Quick actions PC reviews for Desktop macros, "
                                "workspace layouts, audio switches or announcements.",
        output="Pending quick-action review count and the location of the drawer.",
        scope="Available in Personal on the PC. Chat reads review status; the drawer handles confirmations.",
        downstream=('bluetooth_audio_switcher', 'google_home_bridge', 'bambu_printer_bridge')),
    "pc_health": _tool("Report CPU usage, GPU temperatures and Windows process resource usage.",
        output="PC readings with sample time and free VRAM, or paired connection status.",
        scope="Read-only. Hardware readings and raw JSON stay on the PC.",
        downstream=()),
    "diagram": _tool("Draw an exportable Mermaid diagram. Preserve every directed edge. To download an available preceding Mermaid draft as-is, use source=previous.",
        source=("string", "Complete Mermaid code, structured diagram JSON, one directed arrow edge per line, or previous for an available preceding draft."),
        output="Exportable Mermaid diagram or flowchart preview.", scope="Produces a diagram from the requested source.",
        downstream=()),
    "video_transcript": _tool("Extract available captions from a video URL and save a Markdown transcript.", url=_URL,
        output="Downloadable Markdown containing available captions.", scope="Requires a supported URL with accessible captions.",
        downstream=()),
    "pdf_markdown": _tool("Extract the text layer of an attached PDF into Markdown.", file=_FILE,
        output="Markdown extracted from the PDF text layer.", scope="Image-only pages require OCR outside this tool.",
        downstream=()),
    "validate_config": _tool(
        "Check whether JSON or YAML configurations can load as supplied. Report syntax errors and locations. "
        "Use file=all to compare attached configurations. Include action=format only to create a requested copy.",
        file=("string", "Exact attached filename for one config, or all to validate attached configs together."),
        text=_TEXT,
        action=("string", "Omit for a report. Use the exact value format for an explicitly requested single-config download."),
        output="File-specific validation findings, or a formatted download for one config when requested.",
        scope="Reads supplied configuration without applying it or changing the original.",
        downstream=()),
    "workbook_cell_audit": _tool(
        "Inspect the stored formula, cached result, literal value or blank state of explicitly named Excel cells. "
        "Use for stored value and formula-cache questions with cell addresses. For general workbook questions use file.",
        file=_FILE,
        cells=("array", "List of 1 to 24 explicitly requested individual Excel cell addresses as strings."),
        worksheet=("string", "Exact requested visible worksheet name. Omit for a workbook with one visible worksheet."),
        output="Cell citations with separate stored formulas, cached results and literal values.",
        scope="Read-only inspection of one XLSX attachment in Personal PC Chat.",
        downstream=()),
    "print_log_totals": _tool(
        "Calculate checked planned, used and overage totals for retained print-log rows. Use this for named row "
        "inclusions or exclusions, including requests for the results of the remaining parts. "
        "Pass exact named parts as string lists in include or exclude. Omit include when keeping every other row.",
        include=("array", "Exact user-named part labels to retain, up to 32 strings."),
        exclude=("array", "Exact user-named part labels to omit, up to 32 strings."),
        output="Retained print-log rows and their checked combined planned, used and overage totals.",
        scope="Read-only calculation from one attached CSV or XLSX in Personal PC Chat.",
        downstream=()),
    "service_probe": _tool("Check whether an explicitly named local service is responding, such as LM Studio or ComfyUI.", url=_URL,
        output="A plain-English summary of the local service response and its HTTP status when available.", scope="Probes an explicitly supplied local service.",
        downstream=()),
    "refine_prompt": _tool("Rewrite a draft prompt into copy-ready instructions without carrying it out.",
        text=("string", "The draft prompt to revise, preserving the user's constraints."),
        output="An actionable revised prompt.", scope="Rewrites the supplied request without executing it.",
        downstream=()),
    "stl_cad_generator": _tool("Build a new downloadable STL from a measured solid shape or render an attached "
                               "OpenSCAD design to STL. Use plate for a flat blank, cylinder for a round solid, "
                               "and box for a rectangular solid or block. Separate this from inspecting printer settings "
                               "or repairing an existing STL or 3MF.",
                               file=_FILE, part=("string", "Supported template name, such as plate, box, cylinder, "
                                                        "mounting_bracket, cable_clip, enclosure, gridfinity_bin, or cylindrical_adapter."),
                               dimensions=("object", "Named real dimensions in millimeters, such as width, depth, height or diameter."),
                               preflight=("boolean", "Check the generated STL against Bambu P1S geometry and filament constraints."),
                               material=("string", "User-specified filament for P1S preflight."),
                               feed_route=("string", "Explicit P1S feed route: ams or external."),
        output="A downloadable STL and optional P1S preflight findings.", scope="Uses supported solid templates or an attached OpenSCAD design.",
        downstream=('mesh_repair', 'bambu_print_studio')),
    "barcode": _tool("Generate a local QR code or barcode from literal supplied text, a link, a supplied "
                      "Tailscale or Relay pairing URL, or explicit Wi-Fi settings. Decode a QR code or barcode "
                      "in an attached image without opening the decoded link. Choose generate or scan. "
                      "For Wi-Fi, supply ssid, password, security and hidden as separate fields; use payload "
                      "only for literal text or a literal link already in the request.",
                      action=("string", "generate or scan."), file=_FILE, payload=_TEXT,
                      format=("string", "QR, Code 128, Code 39, EAN-13, Data Matrix, or PDF417."),
                      ssid=("string", "Exact supplied Wi-Fi network name."),
                      password=("string", "Exact supplied Wi-Fi password, for secured Wi-Fi only."),
                      security=("string", "WPA, WPA2, WEP, or open."),
                      hidden=("boolean", "The user explicitly identified a hidden Wi-Fi network."),
        output="A downloadable code image or decoded text.", scope="Uses only supplied data and keeps decoded links unopened.",
        downstream=()),
    "mesh_repair": _tool("Inspect an uploaded STL or 3MF's actual mesh, including holes, non-manifold edges, "
                         "face winding, watertightness, volume and dimensions. Repair a bounded geometry defect "
                         "on request, exporting 3MF by default. For hypothetical size changes and fit questions, use scale_fit. "
                         "Use scale when asked to save a separate scaled STL. Both use as-oriented P1S dimensions.",
                         file=_FILE, action=("string", "inspect, repair, scale (save a copy), or scale_fit (report only)."),
                         scale_factor=("number", "For scaling, a multiplier explicitly supplied by the user or derived from their percentage."),
                         width_mm=("number", "For scaling, the requested X-axis width in millimeters instead of a multiplier."),
                         format=("string", "Output file type for a repair or save only. Use stl for scaling. Omit for a fit report."),
                         material=("string", "User-specified filament for P1S preflight."),
                         feed_route=("string", "Explicit P1S feed route: ams or external."),
        output="Mesh and P1S preflight findings plus a verified copy for a repair or STL scale.",
        scope="Reads an attached mesh or consumes an STL just created by image tracing. Geometry edits preserve the input.",
        downstream=('bambu_print_studio',)),
    "filament_tracker": _tool("Check whether a particular spool has enough filament left to finish a sliced print job. "
                              "List inventory or compare available grams by spool ID, color or AMS slot with G-code or 3MF consumption.",
                              file=_FILE, color=("string", "Spool color supplied by the user."),
                              spool_id=("string", "Known inventory spool identifier."),
                              material=("string", "Filament type explicitly stated for the selected spool."),
                              ams_slot=("integer", "Exact explicit one-based AMS slot, from 1 to 4."),
                              grams=("number", "Required filament mass in grams."),
        output="Spool inventory or estimated remaining material and shortfall.", scope="Uses local spool records and supplied job estimates.",
        downstream=()),
    "print_bed_packer": _tool("Lay out all attached STL parts on a print bed or minimize the number of plates. "
                              "The attachment list already identifies the parts; supply only bed dimensions if given.",
                              bed_width_mm=("number", "Usable bed width in millimeters."),
                              bed_depth_mm=("number", "Usable bed depth in millimeters."),
        output="Proposed layouts with plate count and fit findings.", scope="Reads attached STL geometry without sending jobs to a printer.",
        downstream=()),
    "nozzle_advisor": _tool("Recommend a nozzle and baseline slicer settings for a named filament material, including detail, "
                           "strength and flexible materials. A concrete settings recommendation uses this tool.",
                           material=("string", "Filament material."),
                           nozzle_mm=("number", "Nozzle diameter in millimeters."),
        output="Nozzle and baseline settings for the specified filament.", scope="Provides recommendations. Applies no settings.",
        downstream=()),
    "comfy_workflow_manager": _tool("Inspect or edit the node graph in a ComfyUI workflow JSON. Review node types, prompts, seeds and model settings.",
                                   file=_FILE, prompt=("string", "Replacement generation prompt."),
                                   seed=("integer", "Replacement seed."),
        output="Workflow findings or a separate edited workflow JSON.", scope="Inspects a supplied graph without running it.",
        downstream=()),
    "audio_mastering": _tool("Analyze the loudness of an attached WAV or MP3 audio recording, or master its levels and fades into a copy. "
                             "Use analyze for a loudness question and master for an edit.",
                             file=_FILE, action=("string", "Either analyze or master the attachment."), target_lufs=("number", "Target integrated loudness."),
                             fade_in_sec=("number", "Fade-in duration in seconds."),
                             fade_out_sec=("number", "Fade-out duration in seconds."),
        output="Loudness measurements or a downloadable mastered copy.", scope="Uses supplied WAV or MP3 audio and preserves the source.",
        downstream=()),
    "log_doctor": _tool("Diagnose a Python exception traceback or local application log and explain the likely failure.", file=_FILE, text=_TEXT,
        output="Likely exception cause and first check, with the missing file and traceback frame when present.", scope="Reads the supplied log without executing commands.",
        downstream=()),
    "backup_packager": _tool("Package this PC’s Relay state into a backup archive or verify an attached Relay backup ZIP.", file=_FILE,
        output="A local backup ZIP or an archive verification report.", scope="Uses this PC's Relay state or the attached archive. Verification does not restore it.",
        downstream=()),
    "dataset_curator": _tool("Curate and redact accepted examples in an attached JSON array. Export ChatML or ShareGPT JSONL.",
                             file=_FILE, format=_FORMAT,
                             redact_emails=("boolean", "Mask email addresses when the user asks to anonymize examples or remove personal information."),
        output="Curated ChatML or ShareGPT JSONL.", scope="Processes a supplied example array. Email redaction is optional.",
        downstream=('prompt_ab_tester',)),
    "prompt_ab_tester": _tool("Compare two language-model prompt variants on an attached JSON array of evaluation cases and report quality and latency.",
                             file=_FILE, variant_a=("string", "First prompt variant."),
                             variant_b=("string", "Second prompt variant."),
        output="Quality and latency comparison for two prompt variants.", scope="Evaluates supplied cases and variants. Does not change saved model roles.",
        downstream=()),
    "network_scanner": _tool("Check reachability of owner-specified devices on their private LAN.",
                             target=("string", "An explicitly supplied private IPv4 host address."),
        output="Reachability findings for a private IPv4 target.", scope="Requires the owner's explicit target address and uses local reachability checks.",
        downstream=()),
    "bench_mode": _tool("Give a shop-floor fit, finish and visible-defect checklist for an attached photo of a physical part. "
                        "Use image-question for general descriptions or isolated image details.", file=_FILE, text=_TEXT,
        output="Inspection checklist for a physical part.", scope="Uses a supplied photo. Physical fit requires measurement.",
        downstream=()),
    "snippet_vault": _tool("Find and fill reusable saved snippets or templates by their subject.", query=_TEXT,
                           variables=("object", "Values for named template variables."),
        output="Matching saved snippets or a filled template.", scope="Reads saved templates and applies supplied variables in Personal on the PC.",
        downstream=()),
    "webhook_bridge": _tool("Validate a signed Relay ping webhook and return a receipt. Attach the exact signed webhook JSON bytes.",
                            file=_FILE,
                            timestamp=("string", "Unix timestamp supplied by the sender. Omit if already bound."),
                            signature=("string", "Signature supplied by the sender. Omit if already bound."),
        output="A receipt for a valid signed Relay ping.", scope="Attach the original JSON bytes in Personal Auto and supply the labeled timestamp and signature.",
        downstream=()),
    "xlsx": _tool("Create a native downloadable Excel .xlsx workbook, including tables, formulas or summaries, "
                  "from user-provided data or a requested blank template. An expense CSV can yield a checked monthly reconciliation.", file=_FILE,
        output="A new Excel workbook. Checked print and expense reports include native formulas and verified totals.",
        scope="Uses an authorized workspace source or a requested template. Checked workbooks wait for PC approval.",
        downstream=('file',)),
    "docx": _tool("Write or revise an editable Word document from current attachments or an adjacent local "
                  "briefing or Word handoff when the user requests the actual file.",
        output="A separate editable Word document based on authorized local sources.",
        scope="Uses current or verified adjacent attachments in Personal. Existing file review applies.",
        downstream=()),
    "pptx": _tool("Convert the immediately preceding local source or briefing into an editable PowerPoint "
                  "deck when the user asks for the actual presentation. Do not select it for slide advice.",
        output="An editable PowerPoint deck with the requested slides and presenter notes.",
        scope="Reuses verified attachments from the preceding turn in Personal. Existing file review applies.",
        downstream=()),
    "file": _tool("Read, summarize or calculate from an attached document, scanned PDF, CSV table or Excel workbook. "
        "Reopen the current workbook for stored values or formula caches, or the adjacent authorized CSV for a read-only source follow-up. "
        "Use file=previous to read all sources in an available preceding group. "
        "Use an attached expense CSV for a read-only reconciliation of one calendar month and currency. "
        "Configuration syntax checks and formatted JSON or YAML copies use validate_config.",
        file=("string", "Name of an available source, or previous for the verified preceding group."),
        output="An answer, summary or calculation grounded in the attachment.", scope="Reads supplied documents or tables.",
        downstream=('xlsx',)),
    "image-question": _tool("Answer questions about visible details in an attached photo or screenshot.", file=_FILE,
        output="An answer grounded in visible image details.", scope="Reads the supplied photo or screenshot.",
        downstream=()),
    "revise_media": _tool("Generate a revised version of the adjacent completed local picture, short video or "
                          "cinematic clip when the current request clearly refers to changing the visuals. "
                          "Use chat for feedback "
                          "or instructions alone. The current message is the revision; no arguments are needed.",
        output="A revised image or video artifact.", scope="Applies a visual revision to adjacent completed local media.",
        downstream=()),
    "video": _tool("Generate a short video clip from a scene description.",
                   scene=("string", "Scene or action to show."), seconds=("integer", "1, 5 or 10 seconds."),
        output="A generated short video artifact.", scope="Requires a configured local video service and an allowed duration.",
        downstream=('revise_media',)),
    "device_connection_status": _tool("Report current saved device connection status in Relay, including which connections need setup. "
        "Use the last verified checks, without probing devices or giving setup instructions.",
        output="Connection state without addresses, credentials or device activity.", scope="Read-only Personal or paired Chat status.",
        downstream=()),
    "generate_image": _tool("Synthesize a new still image from a visual description.", scene=_TEXT,
        output="A newly generated downloadable image.", scope="Authenticated paired Chat with local ComfyUI and the Media pack.",
        downstream=()),
    "public_photo": _tool("Find and show an existing public photograph of a stated subject. "
                          "Return a literal subject from the current request.", subject=_TEXT,
        output="A verified photograph with attribution and a source link.", scope="Read-only public Wikimedia lookup in paired Chat.",
        downstream=()),
    "weather": _tool("Retrieve actual current conditions, forecasts or weather advisories for a real location. "
                     "Select only when the user asks for weather information or supplies a location for a pending forecast. "
                     "Ordinary remarks and interface feedback stay in chat.",
                     location=("string", "Location as stated by the user. A city with optional state or country, a US state name or abbreviation, or a US ZIP code."),
        output="Live conditions, dated forecasts and available provider advisories with source links.",
        scope="Read-only public lookup in online Personal or authenticated paired Chat. Requires a public location.",
        downstream=()),
    "web": _tool("Search public web sources for a current fact or a requested public topic.", query=_TEXT,
        output="Public research findings with source references.", scope="Requires online access and uses public sources.",
        downstream=()),
    "music": _tool("Generate an original audio track with ACE Music. Choose this for a song, beat, instrumental or "
                   "sung lyrics with no accompanying artwork or video requested.",
                   concept=("string", "Theme, subject, genre or musical direction."),
                   seconds=("integer", "5 to 600 seconds. Defaults to 30."), lyrics=_TEXT,
        output="A generated audio artifact.", scope="Uses the configured ACE Music workflow for original audio.",
        downstream=('audio_mastering',)),
    "library": _tool("Retrieve relevant reference passages from the user's indexed local Library.", query=_TEXT,
        output="Relevant passages from the local index.", scope="Searches the user's indexed Library scope.",
        downstream=()),
}

DOMAIN_SUB_ACTIONS = {
    "bambu_print_studio": {
        "slice_details":"slicer_inspector", "estimate_print":"maker", "generate_cad":"stl_cad_generator",
        "check_filament":"filament_tracker", "pack_bed":"print_bed_packer", "choose_nozzle":"nozzle_advisor",
    },
    "comfy_ace_studio": {"workflow":"comfy_workflow_manager", "master_audio":"audio_mastering"},
    "pc_health": {"network":"network_scanner", "bench":"bench_mode"},
}
for field in ("include", "exclude"):
    TOOLS["print_log_totals"]["parameters"]["properties"][field].update(
        items={"type": "string", "maxLength": 120}, minItems=1, maxItems=32)

TOOLS["workbook_cell_audit"]["parameters"]["properties"]["cells"].update(
    items={"type": "string", "maxLength": 12}, minItems=1, maxItems=24)

DEVELOPER_CHAT_TOOLS = frozenset({"dataset_curator", "prompt_ab_tester"})
COMPATIBILITY_TOOLS = {tool:domain for domain, actions in DOMAIN_SUB_ACTIONS.items() for tool in actions.values()}
PAIRED_CHAT_TOOLS = frozenset({"generate_image", "public_photo"})
DISCOVERABLE_TOOLS = frozenset(TOOLS) - COMPATIBILITY_TOOLS.keys() - DEVELOPER_CHAT_TOOLS - PAIRED_CHAT_TOOLS

PACK_TOOLS = {
    "maker": frozenset({"maker", "bambu_printer_bridge", "bambu_print_studio", "slicer_inspector", "vectorize",
                        "stl_cad_generator", "mesh_repair", "filament_tracker", "print_bed_packer", "nozzle_advisor",
                        "bench_mode"}),
    "voice": frozenset(),
    "media": frozenset({"comfy_ace_studio", "comfy_workflow_manager", "audio_mastering", "revise_media",
                        "video", "music"}),
    "desktop": frozenset({"google_home_bridge", "bluetooth_audio_switcher", "clipboard_history"}),
}
TOOL_PACK = {tool: pack for pack, names in PACK_TOOLS.items() for tool in names}
TOOL_PACK["caption"] = "voice"

def blocked_pack_tools(enabled):
    return frozenset(tool for tool, pack in TOOL_PACK.items() if pack not in enabled)


for domain, actions in DOMAIN_SUB_ACTIONS.items():
    spec = TOOLS[domain]
    spec["parameters"]["properties"]["sub_action"] = {
        "type":"string", "description":"One of: "+", ".join(actions)+". Omit for the regular domain operation.",
    }
    for action, name in actions.items():
        tool = TOOLS[name]
        spec["purpose"] += f" {action}: {tool['purpose']}"
        for key, value in tool["parameters"]["properties"].items():
            spec["parameters"]["properties"].setdefault(key,value)


def domain_step(name, arguments):
    """Translate a grouped operation to its existing execution contract."""
    choices = DOMAIN_SUB_ACTIONS.get(name,{})
    selector = "sub_action" if "sub_action" in arguments else "action"
    action = arguments.get(selector)
    if selector=="action" and (not isinstance(action,str) or action not in choices):
        return name,arguments
    if not isinstance(action,str) or action not in choices:
        raise ValueError("Choose a supported domain action.")
    target = choices[action]
    mapped = {key:value for key,value in arguments.items() if key!=selector}
    if selector=="sub_action" and "action" not in TOOLS[target]["parameters"]["properties"]:
        if mapped.get("action")==action or name=="bambu_print_studio" and mapped.get("action")=="inspect":
            mapped.pop("action")
    if target=="audio_mastering" and selector=="action" and action=="master_audio":
        mapped["action"] = "master"
    return target,mapped


# Each group requires one value. Alternatives let an attachment stand in for
# inline content. Action-specific fields apply only after the action is known.
_INPUTS = {
    "self_test_runner": (("capability",),),
    "maker": (("file",),),
    "slicer_inspector": (("file",),),
    "vectorize": (("file",),),
    "folder_scan": (("folder",),),
    "folder_plan": (("folder",),),
    "diagram": (("source",),),
    "video_transcript": (("url",),),
    "pdf_markdown": (("file",),),
    "validate_config": (("file", "text"),),
    "print_log_totals": (("include", "exclude"),),
    "workbook_cell_audit": (("cells",),),
    "refine_prompt": (("text",),),
    "stl_cad_generator": (("file", "part"),),
    "nozzle_advisor": (("material",),),
    "comfy_workflow_manager": (("file",),),
    "audio_mastering": (("file",),),
    "log_doctor": (("file", "text"),),
    "dataset_curator": (("file",),),
    "prompt_ab_tester": (("file",), ("variant_a",), ("variant_b",)),
    "print_bed_packer": (("file",),),
    "mesh_repair": (("file",),),
    "network_scanner": (("target",),),
    "bench_mode": (("file",),),
    "snippet_vault": (("query",),),
    "webhook_bridge": (("file",), ("timestamp",), ("signature",)),
    "comfy_ace_studio": (("concept",),),
    "file": (("file",),),
    "image-question": (("file",),),
    "video": (("scene",), ("seconds",)),
    "weather": (("location",),),
    "web": (("query",),),
    "library": (("query",),),
    "music": (("concept",),),
}
_ACTION_INPUTS = {
    ("bambu_print_studio", "inspect"): (("file",),),
    ("bambu_print_studio", "edit"): (("file",),),
    ("bambu_print_studio", "preflight"): (("file",),),
    ("bambu_print_studio", "open"): (("file",),),
    ("google_home_bridge", "state"): (("entity_id",),),
    ("google_home_bridge", "service"): (("service",), ("data",)),
    ("google_home_bridge", "assistant"): (("command",),),
    ("bluetooth_audio_switcher", "switch"): (("device",),),
    ("clipboard_history", "capture"): (("file",),),
    ("barcode", "scan"): (("file",),),
    ("barcode", "generate"): (("payload", "ssid"),),
}
_INPUT_LABELS = {
    "file": "an attachment or its filename", "scene": "what should happen in the scene",
    "seconds": "the video length (1, 5 or 10 seconds)", "location": "the city or ZIP code",
    "concept": "the theme or style", "entity_id": "the Home Assistant entity ID",
    "data": "the service target and settings", "device": "the Bluetooth device name",
    "text": "the text to use", "target": "the target device's private IP address",
}


def _mcp_export(purpose, output, *, required=(), downstream=(), **fields):
    return {
        "purpose": purpose, "output": output, "downstream": downstream,
        "scope": "Explicitly shared over loopback by a current Personal PC session.",
        "parameters": {"type": "object", "additionalProperties": False,
                       "properties": fields, "required": list(required)},
    }


HARDWARE_SETTINGS = _tool(
    "Inspect and set the hardware tier for context, media residency and parallel workers.",
    tier=("string", "auto, compact, balanced, enthusiast or workstation."),
    output="Detected resources, selected tier, context budget and worker policy.",
    scope="Explicit signed-in Personal Settings. Active jobs retain their current lease.",
    downstream=("pc_health", "comfy_ace_studio"),
)


MEDIA_PIPELINE = _tool(
    "Stage a reviewed Media Studio movie with an early storyboard and checked shot progress.",
    premise=("string", "The user's original movie premise."),
    narration=("boolean", "Whether to render narration with a configured local voice."),
    score=("boolean", "Whether to render an original score with the configured local worker."),
    output="A short playable storyboard, checked shot count, remaining shot estimate, and verified final film.",
    scope="Personal Media Studio. GPU concurrency depends on measured local headroom and installed workers.",
    downstream=("comfy_ace_studio", "music", "pc_health"),
)


MODEL_CALIBRATION = _tool(
    "Probe and select one loaded local LM Studio model from Personal Settings.",
    model=("string", "Exact loaded model instance identifier."),
    output="Structured output, reasoning, vision and context results plus verified routing status.",
    scope="Explicit signed-in Personal settings selection. Synthetic probes only while the GPU is idle.",
    downstream=("diagram", "validate_config"),
)


FIRST_RUN_SAMPLE = _tool(
    "Attach the bundled synthetic print log to the current Chat draft for review.",
    output="A typed draft with the CSV attached and its comparison question ready to send.",
    scope="Explicit action on the Relay welcome screen, within the current authenticated workspace.",
    downstream=("file", "xlsx"),
)


LOCAL_API_GATEWAY = _tool(
    "Accept one authenticated OpenAI-compatible local text conversation through Relay Personal.",
    model=("string", "The local model identifier returned by GET /v1/models."),
    messages=("array", "Optional leading system or developer text, then alternating user and assistant text messages."),
    stream=("boolean", "Return the completed reply in server-sent event format."),
    n=("integer", "Use one completion."),
    output="An OpenAI-compatible chat completion, or a status requiring review in Relay.",
    scope="Loopback access using a revocable key from the current signed-in Personal PC session.",
    downstream=("library", "pc_health", "refine_prompt"),
)
LOCAL_API_GATEWAY["parameters"]["required"] = ["model", "messages"]


CANVAS_REWRITE = _tool(
    "Rewrite a selected span inside a saved chat response or artifact draft.",
    source=("string", "Completed response identifier in the current project."),
    selection=("string", "Only the selected text, up to 6,000 characters."),
    instruction=("string", "The requested edit, up to 1,000 characters."),
    language=("string", "The draft language or format, if known."),
    output="Replacement text for the selected range. The rest of the draft stays in the browser.",
    scope="Signed-in PC in the current project. Uses the local Chat model without tools.",
    downstream=(),
)
CANVAS_REWRITE["parameters"]["required"] = ["source", "selection", "instruction", "language"]


TRAY_DRAFT = _tool(
    "Carry one Windows command bar draft into Personal Chat for user review.",
    key=("string", "Opaque, one-use draft ID supplied by the Windows command bar."),
    output="Draft text, optional selected text, and the saved filename of an explicitly captured window image.",
    scope="Current, signed-in Personal workspace on the Windows PC. No automatic send.",
    downstream=("file", "library", "refine_prompt"),
)
TRAY_DRAFT["parameters"]["required"] = ["key"]


VAULT_QUESTION = _tool(
    "Answer a question about explicitly indexed sources in the selected project.",
    question=("string", "Question of up to 650 characters submitted from the Knowledge Vault."),
    output="Queued local answer with exact excerpts and verified filename and passage references.",
    scope="Signed-in PC project. Paired browsers can view only separately shared confirmed entries.",
    downstream=("library",),
)
VAULT_QUESTION["parameters"]["required"] = ["question"]
VAULT_QUESTION["parameters"]["properties"]["question"]["maxLength"] = 650


CREATIVE_REVIEW = _tool(
    "Review a stock local image or video render before explicitly queuing it.",
    settings=("object", "Versioned stock preset, original prompt, optional verified photo, duration, aspect, seed, adapter and quality."),
    rights=("boolean", "Explicit permission confirmation for supplied media."),
    output="An actor-bound readiness review, or an actionable missing dependency.",
    scope="Personal PC and authenticated paired browser, within the originating workspace.",
    downstream=("comfy_workflow_manager",),
)
CREATIVE_REVIEW["parameters"]["required"] = ["settings", "rights"]


REVIEWED_SKILL = _tool(
    "Run a validated, enabled revision of a saved procedure using current authorization.",
    skill=("string", "The version-bound identifier of a reviewed skill."),
    inputs=("object", "A project print-log filename, an explicitly selected PC folder, or no inputs for an exact saved layout."),
    output="A verified report task, a read-only folder preview, or a fresh Desktop layout review.",
    scope="Current authorized project. Only explicitly shared print-log skills run in paired workspaces.",
    downstream=("folder_plan",),
)
REVIEWED_SKILL["parameters"]["required"] = ["skill", "inputs"]


INTEGRATION_REVIEW = _tool(
    "Validate a data-only provider manifest and preview its reviewed read-only capabilities.",
    manifest=("object", "Versioned provider, approved transport and zone, typed tool schemas, effects and synthetic fixtures."),
    output="A manifest validation and capability preview before setup or enablement.",
    scope="Signed-in Personal PC only. Paired browsers can view separately shared status.",
    downstream=("device_connection_status",),
)
INTEGRATION_REVIEW["parameters"]["required"] = ["manifest"]


MCP_EXPORTS = {
    "library_search": _mcp_export("Find indexed passages in the Personal Library.", "Matching passages.",
                                  required=("query",), downstream=("office_export",),
                                  query={"type": "string", "maxLength": 500}),
    "desktop_windows": _mcp_export("List the available Desktop window titles.", "Window titles."),
    "print_inspect": _mcp_export("Inspect or preflight an uploaded Bambu Print Studio file.",
                                  "Print inspection or preflight report.", required=("file",),
                                  file={"type": "string", "maxLength": 110},
                                  action={"type": "string", "maxLength": 9, "enum": ["inspect", "preflight"]}),
    "office_export": _mcp_export("Queue a Word or Slides copy using Relay's document workflow.",
                                  "Queued document job identifier.", required=("format", "prompt", "requestId"),
                                  format={"type": "string", "maxLength": 4, "enum": ["docx", "pptx"]},
                                  prompt={"type": "string", "maxLength": 4000},
                                  requestId={"type": "string", "maxLength": 32}),
    "media_preview": _mcp_export("Prepare a Media Studio plan for original music and visuals for PC review.",
                                   "Media Studio plan awaiting review.", required=("concept",),
                                   concept={"type": "string", "maxLength": 2000}),
}


def missing_inputs(name, arguments, *, attached=False, additional=None):
    if additional and name in additional:
        return tuple(
            field for field in additional[name]["parameters"].get("required", ()) if field not in arguments)
    name, arguments = domain_step(name, arguments)
    action = arguments.get("action", "inspect" if name == "bambu_print_studio" else None)
    groups = _INPUTS.get(name, ()) + _ACTION_INPUTS.get((name, action), ())
    return tuple(" or ".join(_INPUT_LABELS.get(field, field.replace("_", " ")) for field in group)
                 for group in groups if not any(
                     (field == "file" and attached) or arguments.get(field) not in (None, "", {}, [])
                     for field in group))


@lru_cache(maxsize=1)
def build_capability_manifest(blocked=frozenset()):
    """Stable across users, configuration changes and requests for KV prefix reuse."""
    rows = ["Relay capability catalog. Parameters are optional unless marked required."]
    for name in sorted(DISCOVERABLE_TOOLS - blocked):
        tool = TOOLS[name]
        parameters = ", ".join(tool["parameters"]["properties"])
        required = ", ".join("/".join(group) for group in _INPUTS.get(name, ()))
        conditional = "; ".join(f"{action}: {', '.join('/'.join(group) for group in groups)}"
                                for (tool_name, action), groups in _ACTION_INPUTS.items()
                                if tool_name == name)
        details = f" Parameters: {parameters}." if parameters else ""
        if required:
            details += f" Required: {required}."
        if conditional:
            details += f" Required by action: {conditional}."
        outputs = f" Output: {tool['output']} Scope: {tool['scope']}"
        sub_actions = DOMAIN_SUB_ACTIONS.get(name,{})
        for action, operation in sub_actions.items():
            if operation in blocked:
                continue
            contract = TOOLS[operation]
            groups = _INPUTS.get(operation,())
            fields = ", ".join(contract["parameters"]["properties"]) or "none"
            mandatory = ", ".join("/".join(group) for group in groups) or "none"
            outputs += (f" {action} inputs: {fields}. Required: {mandatory}. "
                        f"Output: {contract['output']} Scope: {contract['scope']}")
        downstream = tuple(dict.fromkeys(COMPATIBILITY_TOOLS.get(key,key) for key in tool["downstream"] if key not in blocked))
        links = f" Related next steps: {', '.join(downstream)}." if downstream else ""
        rows.append(f"{name}: {tool['purpose']}{details}{outputs}{links}")
    return "\n".join(rows)


@lru_cache(maxsize=16)
def compact_capability_manifest(blocked=frozenset()):
    """Keep descriptions and argument names in a stable first-pass prefix."""
    rows = []
    for name in sorted(DISCOVERABLE_TOOLS - blocked):
        entry = TOOLS[name]
        purpose = entry["purpose"]
        actions = DOMAIN_SUB_ACTIONS.get(name)
        if actions:
            first = next(iter(actions))
            purpose = purpose.split(f" {first}:",1)[0] + " Sub-actions: " + "; ".join(
                f"{action}={TOOLS[operation]['purpose'].split('. ',1)[0]}"
                for action,operation in actions.items() if operation not in blocked)
        rows.append(f"{name}: {purpose} | {','.join(entry['parameters']['properties'])}")
    return "\n".join(rows)


@lru_cache(maxsize=1)
def small_capability_manifest():
    """Retain every semantic purpose in less space on low-context models."""
    return "\n".join(f"{name}: {TOOLS[name]['purpose'].split('. ',1)[0][:86]}"
                     for name in sorted(DISCOVERABLE_TOOLS))


_TEXT_LIMIT = 128 * 1024
_ARCHIVE_LIMIT = 2 * 1024 * 1024
_GCODE = re.compile(rb"(?m)^(?:[GM]\d{1,3}(?:[ \t;]|$))")
_TRACE = re.compile(r'(?m)^[ \t]*File "[^"\r\n]+", line \d+(?:, in [^\r\n]+)?\r?$')
_FENCE = re.compile(r"(?ms)^ *\x60{3}[\w+-]*[ \t]*\r?\n(.+?)^ *\x60{3}[ \t]*$")
_TOKENS = re.compile(r"[^\W_]+", re.UNICODE)


def _json_kind(text):
    if not text.lstrip().startswith(("{", "[")):
        return ""
    try:
        obj = json.loads(text)
    except (ValueError, RecursionError):
        return ""
    if isinstance(obj, dict):
        if obj.get("source") == "relay" and obj.get("event") == "ping":
            return "Relay ping delivery envelope JSON"
        nodes = obj.get("prompt", obj)
        if isinstance(nodes, dict) and any(
            isinstance(node, dict) and isinstance(node.get("class_type"), str)
            and isinstance(node.get("inputs"), dict) for node in nodes.values()
        ):
            return "ComfyUI API workflow JSON with a typed node graph"
        if isinstance(obj.get("nodes"), list) and isinstance(obj.get("links"), list):
            return "Workflow JSON with nodes and links"
    return "Structured JSON data"


def _text_kind(text):
    if _TRACE.search(text):
        return "Python traceback with exception stack frames"
    for sample in (text, *_FENCE.findall(text)[:4]):
        kind = _json_kind(sample)
        if kind:
            return kind
    return ""


def _archive_kind(raw):
    if not raw.startswith(b"PK\x03\x04") or len(raw) > _ARCHIVE_LIMIT:
        return ""
    try:
        with ZipFile(BytesIO(raw)) as package:
            entries = {entry.filename.lower() for entry in package.infolist()}
    except (BadZipFile, OSError, UnicodeError, ValueError):
        return ""
    if "xl/workbook.xml" in entries:
        return "Excel spreadsheet workbook package"
    if any(name.startswith("3d/") and name.endswith(".model") for name in entries):
        return "3MF 3D model package, potentially with slicer plate settings"
    return ""


_FORMAT_HINTS = {
    ".3mf": "3MF 3D model or slicer package",
    ".gcode": "G-code slicer output with printer moves and material estimates",
    ".stl": "STL 3D mesh",
    ".scad": "OpenSCAD parametric CAD source",
    ".wav": "WAV audio recording",
    ".mp3": "MP3 audio recording",
    ".xlsx": "Excel spreadsheet workbook",
    ".csv": "CSV table",
    ".zip": "ZIP archive, possibly a Relay backup",
    ".pdf": "PDF document",
    ".json": "JSON structured data",
    ".yaml": "YAML configuration",
    ".yml": "YAML configuration",
    ".log": "Application log",
    ".png": "PNG image",
    ".jpg": "JPEG image",
    ".jpeg": "JPEG image",
    ".webp": "WebP image",
}


def file_kind(name, raw):
    """Inspect format metadata without expanding archives or running input."""
    header = raw[:_TEXT_LIMIT]
    extension = PureWindowsPath(name).suffix.lower()
    if kind := _archive_kind(raw):
        return kind
    if header.startswith(b"%PDF-"):
        return "PDF document"
    if header.startswith((b"\x89PNG\r\n\x1a\n", b"\xff\xd8\xff", b"GIF87a", b"GIF89a")):
        return "Raster image"
    if header.startswith(b"RIFF") and header[8:12] in (b"WAVE", b"WEBP"):
        return "WAV audio recording" if header[8:12] == b"WAVE" else "WebP image"
    if header.startswith(b"ID3") or (extension == ".mp3" and header[:1] == b"\xff"):
        return "MP3 audio recording"
    if len(header) >= 84 and extension == ".stl":
        triangles = int.from_bytes(header[80:84], "little")
        if triangles and 84 + 50 * triangles == len(raw):
            return f"Binary STL mesh with {triangles} triangles"
    if len(_GCODE.findall(header)) >= 2:
        return "G-code slicer output with printer moves and material estimates"
    if len(raw) <= _TEXT_LIMIT and b"\0" not in header:
        if kind := _text_kind(header.decode("utf-8-sig", "replace")):
            return kind
    hint = _FORMAT_HINTS.get(extension)
    return f"{hint} (filename format hint)" if hint else "File of unrecognized format"


def attachment_context(prompt, files=()):
    """Return only filenames and derived format descriptions for the current turn."""
    lines = []
    for name, raw in files:
        display = json.dumps(PureWindowsPath(name).name[:140], ensure_ascii=True)
        lines.append(f"- {display}: {file_kind(name, raw)}")
    if kind := _text_kind(prompt[:_TEXT_LIMIT]):
        lines.append(f"- Pasted input: {kind}")
    return "[Attachment Context]\n" + "\n".join(lines) if lines else ""


def _cosine(left, right):
    magnitude = math.hypot(*left) * math.hypot(*right)
    return math.fsum(a * b for a, b in zip(left, right)) / magnitude if magnitude else 0.0


def shortlist(prompt, context="", *, embed=None, k=5, names=None):
    """Rank eligible tools by local embedding cosine, with lexical cosine as a fallback."""
    names = tuple(sorted(DISCOVERABLE_TOOLS) if names is None else names)
    if not names or k <= 0:
        return ()
    query = "\n".join(part for part in (prompt, context) if part)
    descriptions = [TOOLS[name]["purpose"] for name in names]
    scores = None
    if embed:
        try:
            vectors = list(embed([query, *descriptions]))
            if (len(vectors) == len(names) + 1 and vectors[0]
                    and all(len(row) == len(vectors[0]) and all(math.isfinite(n) for n in row)
                            and any(row) for row in vectors)):
                scores = [_cosine(vectors[0], row) for row in vectors[1:]]
        except (OSError, TypeError, ValueError, OverflowError):
            pass
    if scores is None:
        query_terms = Counter(_TOKENS.findall(query.casefold()))
        scores = []
        for description in descriptions:
            terms = Counter(_TOKENS.findall(description.casefold()))
            vocabulary = query_terms.keys() | terms.keys()
            scores.append(_cosine([query_terms[t] for t in vocabulary], [terms[t] for t in vocabulary]))
    ranked = sorted(names, key=dict(zip(names, scores)).__getitem__, reverse=True)
    return tuple(ranked[:k])
