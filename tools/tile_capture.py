"""One bounded, read-on-demand client capture helper per Live game."""
from concurrent.futures import ThreadPoolExecutor, TimeoutError
from contextlib import contextmanager
from io import BytesIO
import json
from pathlib import Path
import struct
import subprocess
import sys

from PIL import Image
import window_control as windows


def _worker():
    target = windows.Target(**json.loads(sys.stdin.buffer.readline(32768)))
    if target.app.casefold() != "firefox.exe":
        return
    api = windows.native()
    while sys.stdin.buffer.read(1) == b"F":
        windows.verify(api,target)
        rect = windows.client_rect(api,target.handle)
        width,height = rect[2:]
        with windows._print_window(api,target,width,height) as image:
            windows.verify(api,target)
            if windows.client_rect(api,target.handle)!=rect:
                return
            scale = min(1,1600/width,1200/height)
            # Large flat tile surfaces don't need text-quality downsampling.
            small = image.resize((round(width*scale),round(height*scale)),Image.Resampling.NEAREST)
            out = BytesIO()
            small.save(out, "JPEG", quality=90, subsampling=0)
            data = out.getvalue()
            sys.stdout.buffer.write(struct.pack("<III",width,height,len(data))+data)
            sys.stdout.buffer.flush()


def _next(child):
    child.stdin.write(b"F")
    child.stdin.flush()
    header = child.stdout.read(12)
    if len(header)!=12:
        raise OSError("Missing capture")
    width,height,n = struct.unpack("<III",header)
    if not (4<=n<=12_000_000):
        raise OSError("Invalid frame size")
    data = child.stdout.read(n)
    if len(data)!=n or not data.startswith(b"\xff\xd8") or not data.endswith(b"\xff\xd9"):
        raise OSError("Truncated capture")
    return (width,height),data


@contextmanager
def stream(selected):
    """Never overlap frames or leave a blocked PrintWindow call in the server."""
    with subprocess.Popen([sys.executable,"-E","-s","-B","-m","tools.tile_capture"],
                          cwd=Path(__file__).resolve().parents[1],
                          stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
                          creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0)) as child:
        try:
            child.stdin.write((json.dumps(vars(selected))+"\n").encode("utf-8"))
            child.stdin.flush()
            with ThreadPoolExecutor(max_workers=1) as pool:
                def read(target,method):
                    if selected!=target:
                        raise ValueError("The selected game window changed.")
                    if method!="print" or child.poll() is not None:
                        return windows._read_client(target,method)
                    try:
                        return pool.submit(_next, child).result(timeout=4)
                    except (OSError,TimeoutError):
                        if child.poll() is None:
                            child.kill()
                        raise windows.CaptureError("Game capture unavailable") from None
                yield read
        finally:
            if child.poll() is None:
                child.kill()


if __name__=="__main__":
    _worker()
