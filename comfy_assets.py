"""Preflight local media storage and install pinned Wan weights."""
from contextlib import contextmanager
from dataclasses import dataclass
from hashlib import sha256
from http.client import HTTPException, HTTPSConnection
from math import isfinite
import os
from pathlib import Path
import shutil
import stat
from tempfile import NamedTemporaryFile, TemporaryDirectory, gettempdir
import time
from urllib.parse import urlsplit

from desk import check
from model import Stopped


# File layout: https://docs.comfy.org/tutorials/video/wan/wan2_2
# Byte counts and LFS SHA-256 digests pinned from the provider's model API:
# https://huggingface.co/api/models/Comfy-Org/Wan-2.2/revision/5df3a4a3ed0628002308022198249dbbbd045d09?blobs=true
_REVISION = "5df3a4a3ed0628002308022198249dbbbd045d09"
_CDN = frozenset(("us.aws.cdn.hf.co","eu.aws.cdn.hf.co","cas-bridge.xethub.hf.co",
                  "cdn-lfs.hf.co","cdn-lfs-us-1.hf.co","cdn-lfs.huggingface.co"))
_BLOCK = 1024 * 1024
_RESERVE = 1024 ** 3
_MEDIA_PREFIX = ".relay-media-"
_MEDIA_LEASE = ".render-lease"
_LOCATION = "Choose an existing local ComfyUI folder without links or junctions."
_NETWORK = "Could not retrieve the pinned ComfyUI weights from Hugging Face. Check the connection and retry."
_MISMATCH = "The model size or checksum does not match the pinned Wan weights. No file was replaced."


@dataclass(frozen=True)
class Asset:
    folder: str
    name: str
    size: int
    digest: str


_ASSETS = {
    "t2v_high": Asset("diffusion_models","wan2.2_t2v_high_noise_14B_fp8_scaled.safetensors",
                      14293923632,"cad711ae211c8b23455ec68cd6a190a33a3d874234a77eb57266d73f8f0e6c9f"),
    "t2v_low": Asset("diffusion_models","wan2.2_t2v_low_noise_14B_fp8_scaled.safetensors",
                     14293923632,"e71b96d7c82e638694c5e7fb98fac4bfb0e4ddc5fbbb4b1df40da8f0f1278a97"),
    "i2v_high": Asset("diffusion_models","wan2.2_i2v_high_noise_14B_fp8_scaled.safetensors",
                      14294742832,"6122e79d55e0f235698d11d657f3b196c5273c830da00b2b013c5a048d5e6a42"),
    "i2v_low": Asset("diffusion_models","wan2.2_i2v_low_noise_14B_fp8_scaled.safetensors",
                     14294742832,"5471a457b6ac404202a5fbe6c11595a3d5641fc766b00f38763f72303fffc21e"),
    "vae": Asset("vae","wan_2.1_vae.safetensors",
                 253815318,"2fc39d31359a4b0a64f55876d8ff7fa8d780956ae2cb13463b0223e15148976b"),
    "text": Asset("text_encoders","umt5_xxl_fp8_e4m3fn_scaled.safetensors",
                  6735906897,"c3355d30191f1f066b26d93fba017ae9809dce6c627dda5f6a66eaa651204f68"),
}


def _guard(cancelled):
    if cancelled():
        raise Stopped()


def _ordinary(info):
    return not (stat.S_ISLNK(info.st_mode) or
                getattr(info,"st_file_attributes",0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def _folder(directory):
    for item in (*reversed(directory.parents),directory):
        info = item.lstat()
        check(_ordinary(info) and stat.S_ISDIR(info.st_mode),_LOCATION)
    return info


def check_media_disk_space(min_free_gb=5.0, *, directory=None):
    """Require free GiB on the volume where the job will write."""
    path = Path(directory if directory is not None else gettempdir()).absolute()
    existing = path
    try:
        while not existing.exists() and existing != existing.parent:
            existing = existing.parent
        free = shutil.disk_usage(existing).free / _RESERVE
    except OSError:
        raise ValueError(f"Could not check media disk space for {path}.") from None
    check(free >= min_free_gb,
          f"Low disk space for media in {path}. Free at least {min_free_gb:g} GiB "
          f"before rendering ({free:.2f} GiB available).")


def _lock_media_lease(handle):
    if os.name == "nt":
        import msvcrt
        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
    else:
        import fcntl
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)


@contextmanager
def media_temp_directory(*, directory=None):
    """Keep a live lease on a private scratch directory until its writer exits."""
    parent = Path(directory if directory is not None else gettempdir()).absolute()
    with TemporaryDirectory(prefix=_MEDIA_PREFIX, dir=parent) as name:
        root = Path(name)
        with (root / _MEDIA_LEASE).open("xb") as lease:
            # Lock from offset zero. Windows allows a byte-range lock past EOF.
            _lock_media_lease(lease)
            yield root


def cleanup_stale_media_temp(max_age_hours=24, *, directory=None):
    """Prune only expired Relay scratch directories whose live lease is gone."""
    check(isfinite(max_age_hours) and max_age_hours >= 0, "Choose a nonnegative media cleanup age.")
    parent = Path(directory if directory is not None else gettempdir()).absolute()
    cutoff = time.time() - max_age_hours * 3600
    removed = 0
    try:
        identity = _folder(parent)
        candidates = list(parent.glob(_MEDIA_PREFIX + "*"))
    except (OSError, ValueError):
        return removed
    for root in candidates:
        try:
            info = root.lstat()
            if not _ordinary(info) or not stat.S_ISDIR(info.st_mode) or info.st_mtime >= cutoff:
                continue
            marker = root / _MEDIA_LEASE
            saved = marker.lstat()
            if not (_ordinary(saved) and stat.S_ISREG(saved.st_mode) and saved.st_nlink == 1
                    and saved.st_size == 0 and saved.st_mtime < cutoff):
                continue
            with marker.open("r+b") as lease:
                if not os.path.samestat(saved, os.fstat(lease.fileno())):
                    continue
                _lock_media_lease(lease)
            # Windows requires the lease handle to close before removal. Scratch
            # directories are never adopted by later jobs.
            if (os.path.samestat(identity, _folder(parent))
                    and os.path.samestat(info, _folder(root))
                    and os.path.samestat(saved, marker.lstat())):
                shutil.rmtree(root)
                removed += 1
        except (OSError, ValueError):
            # A live writer, another cleanup, or a changed path wins the race.
            continue
    return removed


def _find(directory, asset, cancelled):
    """ComfyUI presents subfolders relative to the model class directory."""
    def failed(error):
        raise error
    for folder,subdirs,names in os.walk(directory,onerror=failed):
        _guard(cancelled)
        root = Path(folder)
        subdirs[:] = sorted(name for name in subdirs if _ordinary((root/name).lstat()))
        if asset.name in names:
            path = root/asset.name
            info = path.lstat()
            check(_ordinary(info) and stat.S_ISREG(info.st_mode),_LOCATION)
            check(info.st_size==asset.size,_MISMATCH)
            digest = sha256()
            with path.open("rb") as handle:
                check(os.path.samestat(os.fstat(handle.fileno()),info),_LOCATION)
                while chunk := handle.read(_BLOCK):
                    _guard(cancelled)
                    digest.update(chunk)
            check(digest.hexdigest()==asset.digest and os.path.samestat(info,path.lstat()),_MISMATCH)
            return str(path.relative_to(directory))


@contextmanager
def _remote(asset, cancelled):
    """Trust a single signed CDN redirect from the pinned public file, never a caller URL."""
    host = "huggingface.co"
    path = f"/Comfy-Org/Wan-2.2/resolve/{_REVISION}/split_files/{asset.folder}/{asset.name}"
    for attempt in range(2):
        _guard(cancelled)
        conn = HTTPSConnection(host,timeout=15)
        try:
            conn.request("GET",path,headers={"Accept-Encoding":"identity"})
            response = conn.getresponse()
            if response.status==200:
                size = response.getheader("Content-Length")
                check(size is None or size==str(asset.size),_MISMATCH)
                yield response
                return
            check(not attempt and response.status in (302,307),_NETWORK)
            check(response.getheader("X-Repo-Commit")==_REVISION and
                  response.getheader("X-Linked-Size")==str(asset.size) and
                  response.getheader("X-Linked-Etag")==f'"{asset.digest}"',_MISMATCH)
            redirect = urlsplit(response.getheader("Location",""))
            check(redirect.scheme=="https" and redirect.netloc in _CDN and not redirect.fragment
                  and redirect.path.startswith("/") and not redirect.path.startswith("//"),_NETWORK)
            host = redirect.netloc
            path = redirect.path + ("?"+redirect.query if redirect.query else "")
        finally:
            conn.close()


def _space(directory, size):
    check(shutil.disk_usage(directory).free >= size+_RESERVE,
          f"Free at least {(size+_RESERVE)/1024**3:.2f} GiB on the ComfyUI drive for the missing models.")


def _install(directory, asset, stage, cancelled):
    folder = _folder(directory)
    _space(directory,asset.size)
    stage("Downloading "+asset.name)
    digest = sha256()
    written = 0
    percent = -1
    with NamedTemporaryFile(prefix=".relay-wan-",suffix=".part",dir=directory,delete=False) as output:
        temp = Path(output.name)
        identity = os.fstat(output.fileno())
        try:
            with _remote(asset,cancelled) as response:
                while True:
                    _guard(cancelled)
                    chunk = response.read1(min(_BLOCK,asset.size-written+1))
                    if not chunk:
                        break
                    written += len(chunk)
                    check(written<=asset.size,_MISMATCH)
                    output.write(chunk)
                    digest.update(chunk)
                    progress = 100*written//asset.size
                    if progress!=percent:
                        percent = progress
                        stage(f"Downloading {asset.name} · {percent}%")
            _guard(cancelled)
            check(written==asset.size and digest.hexdigest()==asset.digest,_MISMATCH)
            output.flush()
            os.fsync(output.fileno())
            output.close()
            check(os.path.samestat(folder,_folder(directory)) and os.path.samestat(identity,temp.lstat()),_LOCATION)
            _guard(cancelled)
            # Unlike replace(), publication fails if another installer arrived first.
            os.link(temp,directory/asset.name)
        finally:
            output.close()
            if os.path.samestat(folder,_folder(directory)) and os.path.samestat(identity,temp.lstat()):
                temp.unlink()


def ensure(root, roles, stage, cancelled):
    """Return role -> ComfyUI filename. Reject unknown roles before touching disk or network."""
    check(isinstance(roles,tuple) and all(type(k) is str and k in _ASSETS for k in roles),
          "Unsupported Wan model role.")
    _guard(cancelled)
    if not roles:
        return {}
    root = Path(root)
    check(root.is_absolute() and ".." not in root.parts and not root.drive.startswith("\\\\"),_LOCATION)
    found, missing = {}, {}
    try:
        _folder(root)
        models = root/"models"
        models.mkdir(exist_ok=True)
        _folder(models)
        for role in dict.fromkeys(roles):
            _guard(cancelled)
            asset = _ASSETS[role]
            directory = models/asset.folder
            directory.mkdir(exist_ok=True)
            _folder(directory)
            stage("Checking "+asset.name)
            name = _find(directory,asset,cancelled)
            if name:
                found[role] = name
            else:
                missing[role] = asset
        if missing:
            check(os.getenv("RELAY_OFFLINE")!="1","Model downloads are unavailable in offline mode.")
            _space(models,sum(asset.size for asset in missing.values()))
        for role,asset in missing.items():
            _guard(cancelled)
            _install(models/asset.folder,asset,stage,cancelled)
            found[role] = asset.name
        _guard(cancelled)
        return found
    except FileExistsError:
        raise ValueError("A model file already exists. Relay did not replace it.") from None
    except (HTTPException,ConnectionError,TimeoutError):
        raise ValueError(_NETWORK) from None
    except OSError:
        raise ValueError("Could not prepare the ComfyUI models. Check network, folder access and disk space.") from None
