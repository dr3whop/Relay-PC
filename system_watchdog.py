"""Collect a read-only, JSON-serializable PC health snapshot on demand."""

import csv
import ctypes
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
        executable, "uuid,index,name,temperature.gpu,utilization.gpu,memory.used,memory.total"
    )
    gpus = []
    for row in rows or ():
        if len(row) != 7:
            continue
        uuid, index, name, temp, utilization, used, total = row
        index, temp, utilization, used, total = map(
            _nonnegative_int, (index, temp, utilization, used, total)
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
    Missing metrics are None. Warnings use fixed diagnostic thresholds and describe
    a point-in-time sample.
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
