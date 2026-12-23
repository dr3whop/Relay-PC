"""Read a small machine snapshot without collecting account names or process listings."""
import ctypes
import os
import shutil
import subprocess
import sys
from pathlib import Path

def snapshot(folder):
    machine = {"Logical CPUs":str(os.cpu_count() or "Unknown"),
               "Free storage":f"{shutil.disk_usage(folder).free/(1024**3):.1f} GiB on the Relay drive"}
    if sys.platform != "win32":
        machine["Platform"]="Windows metrics unavailable on this system"
        return machine
    class MemoryStatus(ctypes.Structure):
        _fields_=[("length",ctypes.c_uint32),("load",ctypes.c_uint32)] + [(name,ctypes.c_uint64) for name in (
            "total","free","total_page","free_page","total_virtual","free_virtual","free_extra")]
    m=MemoryStatus()
    m.length=ctypes.sizeof(m)
    if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m)):
        machine["RAM"]=f"{m.free/2**30:.1f} GiB free of {m.total/2**30:.1f} GiB usable"
    machine["NVIDIA graphics"]="No NVIDIA status utility detected."
    binary=Path(os.environ["SystemRoot"])/"System32"/"nvidia-smi.exe"
    if binary.is_file():
        try:
            result=subprocess.run([str(binary),"--query-gpu=name,memory.free,memory.total,utilization.gpu","--format=csv,noheader"],
                cwd=str(binary.parent),timeout=5,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
                creationflags=subprocess.CREATE_NO_WINDOW,check=True)
            machine["NVIDIA graphics"]="Name, free VRAM, total VRAM, GPU load\n"+result.stdout.decode("utf-8","replace").strip()[:800]
        except (OSError,subprocess.SubprocessError):
            machine["NVIDIA graphics"]="GPU status unavailable."
    return machine
