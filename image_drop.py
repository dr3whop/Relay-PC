"""Import one direct public image URL without redirects, proxies or credentials."""
from http.client import HTTPSConnection, HTTPException
from ipaddress import ip_address, ip_network
import os
import re
import secrets
import socket
import ssl
from threading import BoundedSemaphore, Event, Thread
from time import monotonic
from urllib.parse import unquote, urlsplit

from vision_images import validate_image
from web_lookup import _link


_TYPES = {"image/png":".png","image/jpeg":".jpg","image/webp":".webp",
          "image/gif":".gif","image/bmp":".bmp","image/x-ms-bmp":".bmp"}
_LIMIT = 8 * 1024 * 1024
_SECONDS = 8
_SLOTS = BoundedSemaphore(2)
_V6_UNICAST = ip_network("2000::/3")
_SECRET = re.compile(r"(?:^|[&;])(?:[\w.-]*(?:token|secret|password|credential|signature)"
                     r"|x-amz-[\w-]+|x-goog-[\w-]+|session|jwt|auth|key|sig)=",re.I)
_PUBLIC = "Drop a direct, public HTTPS image link without sign-in details, or paste the image itself."
_FORMAT = "This link must return a PNG, JPEG, WebP, GIF or BMP image. Try pasting the picture itself."
_SIZE = "Choose a nonempty image up to 8 MB."
_SLOW = "The image download timed out. Try pasting the picture instead."
_OFFLINE = "Downloading images is unavailable in offline mode."


def _connect(host,remaining):
    # Validate *all* answers before connecting, including mixed public/private DNS.
    remaining()
    addresses = []
    for family,_,_,_,address in socket.getaddrinfo(host,443,type=socket.SOCK_STREAM,proto=socket.IPPROTO_TCP):
        try:
            ip = ip_address(address[0])
        except ValueError:
            raise ValueError(_PUBLIC) from None
        if (not ip.is_global or ip.is_multicast or ip.is_reserved
                or family!=(socket.AF_INET if ip.version==4 else socket.AF_INET6)
                or (ip.version==6 and (ip not in _V6_UNICAST or ip.scope_id or ip.sixtofour or ip.teredo))):
            raise ValueError(_PUBLIC)
        addresses.append((family,str(ip)))
    if not addresses:
        raise ValueError(_PUBLIC)
    for family,numeric in addresses[:4]:
        timeout = min(2.5,remaining())
        sock = socket.socket(family,socket.SOCK_STREAM)
        try:
            sock.settimeout(timeout)
            sock.connect((numeric,443))
            return sock
        except OSError:
            sock.close()
    raise OSError()


def _read(response,conn,remaining):
    if response.status!=200:
        raise ValueError("The site did not return the image directly. Copy and paste the picture instead.")
    kind = response.getheader("Content-Type","").partition(";")[0].strip().lower()
    if kind not in _TYPES or response.getheader("Content-Encoding","identity").lower()!="identity":
        raise ValueError(_FORMAT)
    length = response.getheader("Content-Length")
    transfer = response.getheader("Transfer-Encoding","").lower()
    if transfer and (transfer!="chunked" or length is not None):
        raise ValueError(_FORMAT)
    if length is not None and (not re.fullmatch("[0-9]{1,8}",length) or not 0<int(length)<=_LIMIT):
        raise ValueError(_SIZE)
    data = bytearray()
    while len(data)<=_LIMIT:
        timeout = remaining()
        if conn.sock is not None:
            conn.sock.settimeout(timeout)
        chunk = response.read1(min(65536,_LIMIT+1-len(data)))
        if not chunk:
            break
        data.extend(chunk)
    if not 0<len(data)<=_LIMIT:
        raise ValueError(_SIZE)
    if length is not None and len(data)!=int(length):
        raise ValueError("The image download was incomplete. Try pasting the picture instead.")
    return _TYPES[kind],bytes(data)


def _download(url,remaining):
    host = url.hostname
    path = (url.path or "/")+("?"+url.query if url.query else "")
    with _connect(host,remaining) as sock:
        context = ssl.create_default_context()
        conn = HTTPSConnection(host,context=context,timeout=remaining())
        try:
            # Pin the TCP peer but authenticate the original domain. Disabling
            # reconnect prevents HTTPConnection from ever re-resolving the host.
            conn.auto_open = 0
            sock.settimeout(remaining())
            conn.sock = context.wrap_socket(sock,server_hostname=host)
            conn.sock.settimeout(remaining())
            conn.request("GET",path,headers={"User-Agent":"RelayPC/1.0","Accept":", ".join(_TYPES),
                                             "Accept-Encoding":"identity"})
            with conn.getresponse() as response:
                ext,raw = _read(response,conn,remaining)
        finally:
            conn.close()
    remaining()
    validate_image(raw,ext)
    return "dropped-"+secrets.token_hex(8)+ext,raw


def fetch(url):
    """Return a fresh local filename and verified original bytes, or raise ValueError."""
    end = monotonic()+_SECONDS
    if os.getenv("RELAY_OFFLINE")=="1":
        raise ValueError(_OFFLINE)
    if (type(url) is not str or not url or not url.isascii() or _link(url)!=url
            or not url.startswith("https://")):
        raise ValueError(_PUBLIC)
    parts = urlsplit(url)
    if parts.path.startswith("//") or _SECRET.search(unquote(unquote(parts.query))):
        raise ValueError(_PUBLIC)
    # DNS and header reads can outlast a socket timeout. Bound detached workers
    # too, and recheck the deadline before connecting or transmitting a path.
    if not _SLOTS.acquire(blocking=False):
        raise ValueError("Two images are still downloading. Try again in a moment.")
    done,abort = Event(),Event()
    result = None
    error = "Could not download the image securely. Try pasting the picture instead."

    def remaining():
        if os.getenv("RELAY_OFFLINE")=="1":
            raise ValueError(_OFFLINE)
        left = end-monotonic()
        if abort.is_set() or left<=0:
            raise TimeoutError()
        return left

    def run():
        nonlocal result,error
        try:
            result = _download(parts,remaining)
        except TimeoutError:
            error = _SLOW
        except (OSError,HTTPException):
            pass
        except ValueError as exc:
            error = str(exc)
        finally:
            _SLOTS.release()
            done.set()
    try:
        Thread(target=run,name="Relay public image",daemon=True).start()
    except RuntimeError:
        _SLOTS.release()
        raise ValueError(error) from None
    if not done.wait(max(0,end-monotonic())):
        abort.set()
        raise ValueError(_SLOW)
    if result is None:
        raise ValueError(error)
    return result
