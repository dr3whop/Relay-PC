"""Plan and render original ACE Music V1 Flash tracks and matching ComfyUI covers.

Run python comfy_ace_studio.py "Rain over a neon harbor" --preset nocturnal
to preview the payloads. Add --run --visualizer to render on this PC.
ComfyUI must be running on IPv4 loopback with an image workflow supported by
comfy_auto. ACE must be installed or running locally. FFmpeg is optional.
Each render writes to its own directory. A stub preserves the plan, and a
partial result includes paths to any artifacts completed before a failure.
"""

import argparse
import csv
from dataclasses import dataclass
from http.client import HTTPConnection, HTTPException
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
from urllib.parse import urlencode

import ace_music
import comfy_auto


GIB = 2**30
DEFAULT_DISK_BYTES = GIB
DEFAULT_VRAM_MIB = 8192
PRESETS = {
    "nocturnal": (88, "reflective, spacious", "downtempo electronic", "indigo and muted cyan"),
    "uplifting": (118, "bright, hopeful", "indie electronic", "warm gold and sky blue"),
    "cinematic": (72, "tense, expansive", "cinematic ambient", "charcoal and amber"),
    "energetic": (132, "driving, euphoric", "dance electronic", "electric violet and coral"),
}
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


@dataclass(frozen=True)
class Preflight:
    disk_free_bytes: int | None
    vram_free_mib: int | None
    problems: tuple[str, ...]

    @property
    def ready(self):
        return not self.problems


def build_plan(concept, *, preset="nocturnal", bpm=None, seconds=30, lyrics="", seed=0):
    """Return keyword payloads for ace_music.generate and comfy_auto.build."""
    if not isinstance(concept, str) or not concept.strip() or "\0" in concept:
        raise ValueError("Enter a song concept.")
    if preset not in PRESETS:
        raise ValueError("Choose a supported mood preset.")
    default_bpm, mood, genre, palette = PRESETS[preset]
    bpm = default_bpm if bpm is None else bpm
    if type(bpm) is not int or not 30 <= bpm <= 300:
        raise ValueError("Choose a BPM from 30 to 300.")
    if type(seconds) is not int or not 5 <= seconds <= 600:
        raise ValueError("Choose a duration from 5 to 600 seconds.")
    if type(seed) is not int or not 0 <= seed < 2**31:
        raise ValueError("Choose a seed from 0 to 2147483647.")
    if not isinstance(lyrics, str) or len(lyrics) > 6000 or "\0" in lyrics:
        raise ValueError("Use lyrics of up to 6,000 characters.")
    concept = concept.strip()
    caption = f"{concept}. {genre}, {mood}, {bpm} BPM."
    if not lyrics.strip():
        caption += " Instrumental."
    if len(caption) > 2000:
        raise ValueError("Shorten the concept so the ACE caption fits in 2,000 characters.")
    return {
        "concept": concept,
        "preset": preset,
        "mood": mood,
        "bpm": bpm,
        "music": {"caption": caption, "seconds": seconds, "lyrics": lyrics, "seed": seed},
        "cover": {
            "kind": "image",
            "prompt": (f"Square album cover for {concept}. Convey a {mood} mood using "
                       f"this palette: {palette}. Strong central composition, no text or logos."),
            "seed": seed,
        },
    }


def _disk_free(output_dir):
    path = Path(output_dir).resolve()
    while not path.exists():
        path = path.parent
    if not path.is_dir():
        raise OSError("The output path is blocked by a file.")
    return shutil.disk_usage(path).free


def _gpu_free():
    executable = shutil.which("nvidia-smi")
    if not executable:
        return None
    result = subprocess.run(
        [executable, "--query-gpu=name,memory.free", "--format=csv,noheader,nounits"],
        check=True, capture_output=True, text=True, timeout=5,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    for row in csv.reader(result.stdout.splitlines(), skipinitialspace=True):
        if len(row) == 2 and row[0].strip().casefold() == "nvidia geforce rtx 5070 ti":
            available = int(row[1])
            if available >= 0:
                return available
    return None


def check_preflight(output_dir, *, min_disk_bytes=DEFAULT_DISK_BYTES, min_vram_mib=DEFAULT_VRAM_MIB):
    """Check the destination volume and first detected RTX 5070 Ti without queuing work."""
    if any(type(value) is not int or value <= 0 for value in (min_disk_bytes, min_vram_mib)):
        raise ValueError("Disk and VRAM thresholds must be positive integers.")
    disk_free = vram_free = None
    problems = []
    try:
        disk_free = _disk_free(output_dir)
    except OSError as exc:
        problems.append(f"Cannot check output disk space: {exc}")
    else:
        if disk_free < min_disk_bytes:
            problems.append(f"Output disk needs {min_disk_bytes} free bytes. Found {disk_free}.")
    try:
        vram_free = _gpu_free()
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    if vram_free is None:
        problems.append("Could not measure free RTX 5070 Ti VRAM with nvidia-smi.")
    elif vram_free < min_vram_mib:
        problems.append(f"RTX 5070 Ti needs {min_vram_mib} MiB free VRAM. Found {vram_free} MiB.")
    return Preflight(disk_free, vram_free, tuple(problems))


def _comfy_request(port, path, body=None, *, limit=32 * 2**20, timeout=10):
    connection = HTTPConnection("127.0.0.1", port, timeout=timeout)
    try:
        data = None if body is None else json.dumps(body).encode("utf-8")
        connection.request("GET" if data is None else "POST", path, data,
                           {"Content-Type": "application/json"})
        with connection.getresponse() as response:
            if response.status not in (200, 201, 202):
                raise ValueError(f"ComfyUI {path.split('?')[0]} returned HTTP {response.status}.")
            raw = response.read(limit + 1)
            if len(raw) > limit or response.length:
                raise ValueError("ComfyUI returned an incomplete or oversized response.")
        if path.startswith("/view?"):
            return raw
        result = json.loads(raw)
        if not isinstance(result, dict):
            raise ValueError("ComfyUI returned an invalid JSON response.")
        return result
    finally:
        connection.close()


def _render_cover(port, graph, timeout):
    submitted = _comfy_request(port, "/prompt", {"prompt": graph}, limit=2**20)
    prompt_id = submitted.get("prompt_id")
    if not isinstance(prompt_id, str) or not prompt_id or not all(
        c.isascii() and (c.isalnum() or c in "-_") for c in prompt_id
    ):
        raise ValueError("ComfyUI did not return a valid prompt ID.")
    deadline = time.monotonic() + timeout
    while (remaining := deadline - time.monotonic()) > 0:
        history = _comfy_request(port, f"/history/{prompt_id}", limit=2**20,
                                 timeout=min(remaining, 10)).get(prompt_id)
        if history is None:
            time.sleep(min(0.5, max(0, deadline - time.monotonic())))
            continue
        try:
            if history["status"]["status_str"] != "success":
                raise ValueError(f"ComfyUI cover job {prompt_id} failed.")
            images = history["outputs"]["90"]["images"]
            if len(images) != 1:
                raise ValueError("Expected one ComfyUI cover image.")
            image = images[0]
            filename, subfolder, kind = image["filename"], image.get("subfolder", ""), image["type"]
        except (KeyError, AttributeError, TypeError, IndexError):
            raise ValueError("ComfyUI returned invalid cover metadata.") from None
        if (kind != "output" or not isinstance(filename, str) or not filename.lower().endswith(".png")
                or "/" in filename or "\\" in filename or not isinstance(subfolder, str) or subfolder):
            raise ValueError("ComfyUI did not return a flat PNG output.")
        raw = _comfy_request(port, "/view?" + urlencode({"filename": filename, "type": kind}))
        if not raw.startswith(PNG_SIGNATURE):
            raise ValueError("ComfyUI did not return PNG data.")
        return raw
    raise TimeoutError(f"ComfyUI cover job {prompt_id} timed out. Check its status before retrying.")


def ffmpeg_command(executable, cover, audio, output):
    """Build the FFmpeg argv for a static 1080-square H.264/AAC visualizer."""
    scale = "scale=1080:1080:force_original_aspect_ratio=decrease,pad=1080:1080:(ow-iw)/2:(oh-ih)/2"
    return [
        os.fspath(executable), "-hide_banner", "-loglevel", "error", "-nostdin", "-n",
        "-loop", "1", "-framerate", "24", "-i", str(Path(cover).resolve()),
        "-i", str(Path(audio).resolve()), "-map", "0:v:0", "-map", "1:a:0",
        "-vf", scale, "-c:v", "libx264", "-tune", "stillimage", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "192k", "-shortest", "-movflags", "+faststart",
        str(Path(output).resolve()),
    ]


def mux_visualizer(cover, audio, output):
    """Render to a new MP4, or return a stub when FFmpeg is unavailable."""
    output = Path(output).resolve()
    if output.suffix.lower() != ".mp4" or output.exists():
        raise ValueError("Choose a new .mp4 output path.")
    executable = shutil.which("ffmpeg")
    if not executable:
        return {"status": "stub", "reason": "FFmpeg is unavailable."}
    if not Path(cover).is_file() or not Path(audio).is_file():
        raise ValueError("An existing cover image and audio file are required.")
    with tempfile.TemporaryDirectory(prefix="ace-mux-", dir=output.parent) as work:
        staged = Path(work) / "visualizer.mp4"
        try:
            subprocess.run(ffmpeg_command(executable, cover, audio, staged),
                           check=True, capture_output=True, text=True, timeout=900,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except FileNotFoundError:
            return {"status": "stub", "reason": "FFmpeg is unavailable."}
        except subprocess.CalledProcessError as exc:
            raise ValueError(f"FFmpeg failed: {(exc.stderr or '').strip()[:500]}") from None
        if not staged.is_file() or not staged.stat().st_size:
            raise ValueError("FFmpeg produced no MP4.")
        # Publishing by hard link preserves any file created at the destination in the meantime.
        os.link(staged, output)
    return {"status": "complete", "path": str(output)}


def run_studio(plan, output_dir, *, dry_run=True, visualizer=False, comfy_port=8188,
               cover_timeout=600, min_disk_bytes=DEFAULT_DISK_BYTES,
               min_vram_mib=DEFAULT_VRAM_MIB):
    """Coordinate a local render. Return the plan, artifact paths and recoverable failures."""
    result = {"status": "dry-run", "plan": plan, "artifacts": {}, "visualizer_requested": visualizer}
    if dry_run:
        return result
    if os.environ.get("RELAY_OFFLINE") == "1":
        return dict(result, status="stub", reason="RELAY_OFFLINE is enabled.")
    if type(comfy_port) is not int or not 1 <= comfy_port <= 65535:
        raise ValueError("Choose a valid local ComfyUI port.")
    if not 0 < cover_timeout <= 3600:
        raise ValueError("Choose a cover timeout from 1 to 3,600 seconds.")

    def require_resources():
        report = check_preflight(output_dir, min_disk_bytes=min_disk_bytes, min_vram_mib=min_vram_mib)
        if not report.ready:
            raise ValueError(" ".join(report.problems))

    artifacts = result["artifacts"]
    try:
        require_resources()
        ace_music.preflight()
        graph = comfy_auto.build(_comfy_request(comfy_port, "/object_info"), **plan["cover"])
        root = Path(output_dir).resolve()
        root.mkdir(parents=True, exist_ok=True)
        folder = Path(tempfile.mkdtemp(prefix="studio-", dir=root))
        try:
            track = ace_music.generate(**plan["music"], stopped=lambda: False, stage=lambda _: None)
            audio = folder / "track.wav"
            audio.write_bytes(track)
            artifacts["audio"] = str(audio)
            # A previously running ACE service may still hold VRAM after completion.
            require_resources()
            cover = folder / "cover.png"
            cover.write_bytes(_render_cover(comfy_port, graph, cover_timeout))
            artifacts["cover"] = str(cover)
            if visualizer:
                mux = mux_visualizer(cover, audio, folder / "visualizer.mp4")
                if mux["status"] == "stub":
                    return dict(result, status="partial", reason=mux["reason"])
                artifacts["visualizer"] = mux["path"]
        finally:
            if not any(folder.iterdir()):
                folder.rmdir()
    except (OSError, HTTPException, ValueError, subprocess.SubprocessError) as exc:
        return dict(result, status="partial" if artifacts else "stub", reason=str(exc))
    return dict(result, status="complete")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n", 1)[0])
    parser.add_argument("concept")
    parser.add_argument("--preset", choices=PRESETS, default="nocturnal")
    parser.add_argument("--bpm", type=int)
    parser.add_argument("--seconds", type=int, default=30)
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--lyrics", default="")
    parser.add_argument("--run", action="store_true", help="Submit jobs. The default previews the plan.")
    parser.add_argument("--visualizer", action="store_true", help="Bundle the WAV and cover as an MP4.")
    parser.add_argument("--output-dir", type=Path, default=Path("ace-studio"))
    parser.add_argument("--comfy-port", type=int, default=8188)
    parser.add_argument("--min-disk-gib", type=int, default=DEFAULT_DISK_BYTES // GIB)
    parser.add_argument("--min-vram-mib", type=int, default=DEFAULT_VRAM_MIB)
    args = parser.parse_args(argv)
    try:
        plan = build_plan(args.concept, preset=args.preset, bpm=args.bpm, seconds=args.seconds,
                          lyrics=args.lyrics, seed=args.seed)
        result = run_studio(plan, args.output_dir, dry_run=not args.run, visualizer=args.visualizer,
                            comfy_port=args.comfy_port, min_disk_bytes=args.min_disk_gib * GIB,
                            min_vram_mib=args.min_vram_mib)
    except ValueError as exc:
        parser.error(str(exc))
    print(json.dumps(result, indent=2))
    return 0 if result["status"] in ("dry-run", "complete") else 1


if __name__ == "__main__":
    raise SystemExit(main())
