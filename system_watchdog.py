"""Collect a read-only, JSON-serializable PC health snapshot on demand."""

import csv
import ctypes
from datetime import datetime, timezone
from functools import lru_cache
import os
import shutil
import subprocess
import time
from ctypes import wintypes

try:
    import psutil
except ImportError:
    psutil = None


SAMPLE_SECONDS = 0.2
GPU_TIMEOUT_SECONDS = 2
TOP_PROCESS_COUNT = 5
PRESSURE_PERCENT = 90
GPU_HOT_C = 85

HARDWARE_TIERS = {
    "compact": {"label":"Compact", "context":4096, "workers":1, "reserve":2048, "offload":0.10, "warm":False},
    "balanced": {"label":"Balanced", "context":8192, "workers":1, "reserve":3072, "offload":0.18, "warm":False},
    "enthusiast": {"label":"Enthusiast", "context":16384, "workers":2, "reserve":5120, "offload":0.30, "warm":True},
    "workstation": {"label":"Workstation", "context":32768, "workers":3, "reserve":8192, "offload":0.55, "warm":True},
}


def choose_hardware(gpus, ram_bytes, cores, override="auto"):
    """Choose settings from physical GPU memory, then apply host limits."""
    from hot_workers import worker_limit

    capacities = [g["vram_total_mib"] for g in gpus if type(g.get("vram_total_mib")) is int]
    vram = max(capacities, default=0)
    automatic = ("workstation" if len(capacities)>1 or vram>=46*1024 else "enthusiast" if vram>=22*1024
                 else "balanced" if vram>12*1024 else "compact")
    tier = override if override in HARDWARE_TIERS else automatic
    settings = HARDWARE_TIERS[tier]
    ram_gib = (ram_bytes or 0) / 1024**3
    context = settings["context"]
    if vram and vram<=12*1024:
        context = min(context, 4096)
    elif vram and vram<22*1024:
        context = min(context, 8192)
    if 0 < ram_gib < 16 or cores < 4:
        context = min(context, 4096)
    elif 0 < ram_gib < 32:
        context = min(context, 8192)
    elif ram_gib < 64:
        context = min(context, 16384)
    return {
        **settings, "tier":tier, "automatic":automatic, "override":override, "context":context,
        "workers":worker_limit(ram_gib, cores, settings["workers"]),
        "vramMiB":vram, "ramGiB":round(ram_gib,1), "logicalCores":cores, "gpuCount":len(capacities),
        "warm":settings["warm"] and vram>=22*1024 and ram_gib>=24 and cores>=8,
        "offload":min(settings["offload"],0.18) if vram<22*1024 else settings["offload"],
    }


@lru_cache(maxsize=4)
def _hardware_report(window):
    try:
        ram = psutil.virtual_memory().total if psutil else _windows_ram().get("total_bytes")
    except (OSError, AttributeError):
        ram = None
    return _collect_gpus(shutil.which("nvidia-smi")), ram, _cpu_count()


def hardware_profile(override="auto"):
    return choose_hardware(*_hardware_report(int(time.monotonic()//15)), override=override)


def _cpu_count():
    return os.cpu_count() or 1


def _windows_cpu_times():
    idle, kernel, user = (wintypes.FILETIME() for _ in range(3))
    if not ctypes.windll.kernel32.GetSystemTimes(
        ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user)
    ):
        return None
    idle_ticks = (idle.dwHighDateTime << 32) | idle.dwLowDateTime
    kernel_ticks = (kernel.dwHighDateTime << 32) | kernel.dwLowDateTime
    user_ticks = (user.dwHighDateTime << 32) | user.dwLowDateTime
    return idle_ticks, kernel_ticks + user_ticks


def _windows_ram():
    class MemoryStatus(ctypes.Structure):
        _fields_ = [
            ("length", wintypes.DWORD),
            ("load", wintypes.DWORD),
            ("total", ctypes.c_uint64),
            ("available", ctypes.c_uint64),
            ("total_page_file", ctypes.c_uint64),
            ("available_page_file", ctypes.c_uint64),
            ("total_virtual", ctypes.c_uint64),
            ("available_virtual", ctypes.c_uint64),
            ("available_extended_virtual", ctypes.c_uint64),
        ]

    status = MemoryStatus(length=ctypes.sizeof(MemoryStatus))
    if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
        return {
            "used_percent": status.load,
            "total_bytes": status.total,
            "available_bytes": status.available,
        }
    return {}


def _fallback_host():
    cpu = {"logical_cores": _cpu_count(), "usage_percent": None}
    ram = {"used_percent": None, "total_bytes": None, "available_bytes": None}
    if os.name == "nt":
        before = _windows_cpu_times()
        if before is not None:
            time.sleep(SAMPLE_SECONDS)
            after = _windows_cpu_times()
            if after is not None:
                elapsed = after[1] - before[1]
                idle = after[0] - before[0]
                if elapsed > 0 and 0 <= idle <= elapsed:
                    cpu["usage_percent"] = round(100 * (elapsed - idle) / elapsed, 1)
        ram.update(_windows_ram())
    else:
        try:
            cpu["load_average_1m"] = os.getloadavg()[0]
        except (AttributeError, OSError):
            pass
        try:
            page_size = os.sysconf("SC_PAGE_SIZE")
            total_pages = os.sysconf("SC_PHYS_PAGES")
            if page_size > 0 and total_pages > 0:
                ram["total_bytes"] = page_size * total_pages
            available_pages = os.sysconf("SC_AVPHYS_PAGES")
            if page_size > 0 and 0 <= available_pages <= total_pages:
                ram["available_bytes"] = page_size * available_pages
        except (AttributeError, OSError, ValueError):
            pass
    return cpu, ram, [], []


def _process_cpu_sample(process):
    times = process.cpu_times()
    return times.user + times.system, time.monotonic()


def _collect_host():
    logical_cores = psutil.cpu_count() or _cpu_count()
    samples = []
    top_cpu = []
    top_ram = []
    psutil.cpu_percent(interval=None)
    for process in psutil.process_iter():
        # Read each metric independently so an inaccessible counter loses only that metric.
        try:
            identity = {"pid": process.pid, "name": process.name()}
        except psutil.Error:
            continue
        try:
            top_ram.append({**identity, "rss_bytes": process.memory_info().rss})
        except psutil.Error:
            pass
        try:
            samples.append((process, identity, *_process_cpu_sample(process)))
        except psutil.Error:
            pass

    time.sleep(SAMPLE_SECONDS)
    usage_percent = psutil.cpu_percent(interval=None)
    for process, identity, start_cpu, start_time in samples:
        try:
            end_cpu, end_time = _process_cpu_sample(process)
            if not process.is_running():
                continue
        except psutil.Error:
            continue
        if end_time > start_time and end_cpu > start_cpu:
            share = 100 * (end_cpu - start_cpu) / ((end_time - start_time) * logical_cores)
            top_cpu.append({**identity, "cpu_percent": round(min(100, share), 1)})

    memory = psutil.virtual_memory()
    cpu = {"logical_cores": logical_cores, "usage_percent": usage_percent}
    ram = {
        "used_percent": memory.percent,
        "total_bytes": memory.total,
        "available_bytes": memory.available,
    }
    return cpu, ram, top_cpu, top_ram


def _query_nvidia(executable, fields, query="gpu"):
    try:
        result = subprocess.run(
            [executable, f"--query-{query}={fields}", "--format=csv,noheader,nounits"],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=GPU_TIMEOUT_SECONDS,
            check=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return csv.reader(result.stdout.splitlines(), skipinitialspace=True)


def _nonnegative_int(value):
    try:
        number = int(value)
    except ValueError:
        return None
    return number if number >= 0 else None


def _collect_gpus(executable):
    if executable is None:
        return []
    rows = _query_nvidia(
        executable, "uuid,index,name,temperature.gpu,utilization.gpu,memory.used,memory.total,memory.free"
    )
    gpus = []
    for row in rows or ():
        if len(row) not in (7, 8):
            continue
        uuid, index, name, temp, utilization, used, total, *available = row
        index, temp, utilization, used, total, free = map(
            _nonnegative_int, (index, temp, utilization, used, total, available[0] if available else "")
        )
        if index is None or not uuid.strip():
            continue
        gpus.append({
            "uuid": uuid.strip(),
            "index": index,
            "name": name.strip(),
            "temperature_c": temp,
            "utilization_percent": utilization,
            "vram_used_mib": used,
            "vram_total_mib": total,
            "vram_free_mib": free,
            "vram_used_percent": round(100 * used / total, 1)
            if used is not None and total else None,
        })
    return gpus


def _collect_vram_processes(executable, gpus):
    if not gpus:
        return [], False
    rows = _query_nvidia(executable, "gpu_uuid,pid,process_name,used_gpu_memory", "compute-apps")
    if rows is None:
        return [], False

    gpu_indices = {gpu["uuid"]: gpu["index"] for gpu in gpus}
    entries = []
    complete = True
    for row in rows:
        if not row:
            continue
        if len(row) != 4:
            complete = False
            continue
        uuid, pid, name, used = row
        index = gpu_indices.get(uuid.strip())
        pid, used = map(_nonnegative_int, (pid, used))
        if index is None or pid is None or used is None:
            complete = False
            continue
        entries.append({"gpu_index": index, "pid": pid, "name": name.strip(),
                        "vram_used_mib": used})
    return entries, complete


def _top_processes(processes, metric):
    return sorted(processes, key=lambda row: (-row[metric], row["pid"]))[:TOP_PROCESS_COUNT]


def _warnings(cpu, ram, gpus):
    warnings = []
    if (cpu["usage_percent"] or 0) >= PRESSURE_PERCENT:
        warnings.append(f"CPU usage is high ({cpu['usage_percent']:g}%). Check the top CPU processes.")
    if (ram["used_percent"] or 0) >= PRESSURE_PERCENT:
        warnings.append(f"RAM is nearly full ({ram['used_percent']:g}% used). Check the top RAM processes.")
    for gpu in gpus:
        label = f"GPU {gpu['index']} ({gpu['name']})"
        if (gpu["temperature_c"] or 0) >= GPU_HOT_C:
            warnings.append(f"{label} is hot ({gpu['temperature_c']} °C). Check cooling if this persists.")
        if (gpu["utilization_percent"] or 0) >= PRESSURE_PERCENT:
            warnings.append(f"{label} is busy ({gpu['utilization_percent']}% utilization).")
        if (gpu["vram_used_percent"] or 0) >= PRESSURE_PERCENT:
            warnings.append(f"{label} VRAM is nearly full ({gpu['vram_used_percent']:g}% used).")
    return warnings


def collect_system_health_snapshot():
    """Return CPU, RAM, NVIDIA GPU, process rankings, warnings, and collection notes.

    CPU rankings show percentages of total logical CPU capacity over a short sample.
    RAM rankings use resident bytes. GPU process rankings use NVIDIA compute-process
    VRAM in MiB, which drivers may withhold and which excludes graphics-only processes.
    The UTC timestamp marks completion of this snapshot. Free VRAM uses the
    driver's reading, which can differ from total minus used because of reservations.
    Missing metrics are None. Warnings use fixed diagnostic thresholds.
    """
    notes = []
    if psutil is None:
        cpu, ram, cpu_processes, ram_processes = _fallback_host()
        notes.append("psutil is unavailable. Process CPU and RAM rankings require psutil.")
    else:
        try:
            cpu, ram, cpu_processes, ram_processes = _collect_host()
        except (psutil.Error, OSError):
            cpu, ram, cpu_processes, ram_processes = _fallback_host()
            notes.append("psutil could not read system counters. Process CPU and RAM rankings are unavailable.")

    executable = shutil.which("nvidia-smi")
    gpus = _collect_gpus(executable)
    vram_processes, vram_complete = _collect_vram_processes(executable, gpus)
    if not gpus:
        notes.append("NVIDIA GPU metrics are unavailable. No usable nvidia-smi GPU data was returned.")
    elif not vram_complete:
        notes.append("NVIDIA compute-process VRAM reporting is incomplete or unavailable on this driver.")

    return {
        "captured_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "cpu": cpu,
        "ram": ram,
        "gpus": gpus,
        "top_processes": {
            "cpu": _top_processes(cpu_processes, "cpu_percent"),
            "ram": _top_processes(ram_processes, "rss_bytes"),
            "vram": _top_processes(vram_processes, "vram_used_mib"),
        },
        "warnings": _warnings(cpu, ram, gpus),
        "notes": notes,
    }

REFLEX_SERVICES = {
    "lm_studio": ("LM Studio", "http://127.0.0.1:1234/v1/models"),
    "ollama": ("Ollama", "http://127.0.0.1:11434/api/tags"),
    "comfyui": ("ComfyUI", "http://127.0.0.1:8188/system_stats"),
}


def local_service_status(service):
    """Observe one allowlisted loopback service without following redirects."""
    from api_workbench import probe_local_endpoint

    return probe_local_endpoint(REFLEX_SERVICES[service][1], allow_remote=False)


def _network_utility(core, job, arguments):
    from desk import check
    import re
    from tools.network_scanner import format_status_table, scan_hosts, validate_target

    check(not core.offline and os.getenv("RELAY_OFFLINE", "0") == "0", "LAN checks need online mode.")
    target = str(validate_target(arguments.get("target")))
    check(re.search(r"(?<![\w.])" + re.escape(target) + r"(?!\w|\.\d)", job["prompt"]),
          "Include the exact private IPv4 address of the device to check.")
    return format_status_table(scan_hosts(target)), None


def _bench_utility(core, job, arguments, cancelled, stage):
    from desk import check
    from orchestrator import _utility_input, _utility_model_reply
    from pathlib import Path
    from vision_images import IMAGE_TYPES
    from tools.bench_mode import build_part_inspection_prompt
    from vision_images import image_url
    from vision_models import select_vision

    name, raw = _utility_input(core, job, IMAGE_TYPES, "Choose one attached workbench photo.", arguments)
    from model import Studio
    model = (core.studio.primary_model if isinstance(core.studio,Studio) and not core.offline
             else select_vision(core.studio,job["model"],job["context"].get("vision_model",""),stage))
    prompt = build_part_inspection_prompt(goal=arguments.get("text") or job["prompt"], spoken=False)
    messages = [{"role": "user", "content": [
        {"type": "text", "text": prompt},
        {"type": "image_url", "image_url": {"url": image_url(raw, Path(name).suffix.lower())}},
    ]}]
    reply = _utility_model_reply(core, model, messages, cancelled, stage)
    return reply, None
