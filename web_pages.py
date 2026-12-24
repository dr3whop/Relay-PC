"""Read public HTTPS passages without a browser, redirects, cookies or subrequests."""
from html.parser import HTMLParser
from http.client import HTTPSConnection, HTTPException
import os
from queue import Empty, Queue
import re
import ssl
from threading import BoundedSemaphore, Event, Thread
from time import monotonic
from urllib.parse import unquote, urlsplit

import image_drop
from model import Stopped
import web_lookup


_LIMIT = 2 * 1024 * 1024
_SECONDS = 6
_SLOTS = BoundedSemaphore(5)
_TYPES = ("text/html","text/plain","application/xhtml+xml")
_EXTRA_SECRET = re.compile(r"(?:^|[&;])(?:code|state|ticket|sid|sessionid|pass|pwd|auth_code)=",re.I)


def allowed(url):
    """Check syntax here. The connection must also pass the pinned public DNS check."""
    if (type(url) is not str or not url.isascii() or not url.startswith("https://")
            or web_lookup._link(url)!=url):
        return False
    parts = urlsplit(url)
    path = unquote(unquote(parts.path))
    query = unquote(unquote(parts.query))
    return not (path.startswith("//") or image_drop._SECRET.search(query)
                or _EXTRA_SECRET.search(query) or re.search(r"%[a-f0-9]{2}",path+query,re.I))


class _Text(HTMLParser):
    """Separate the page title from readable blocks. Never interpret markup as actions."""
    _skip = {"script","style","template","noscript","iframe","svg","nav","aside","footer","form","canvas"}
    _skip_roles = {"menu","menubar","navigation","search","toolbar","dialog","contentinfo"}
    _void = {"area","base","br","col","embed","hr","img","input","link","meta","param","source","track","wbr"}
    _blocks = {"article","section","p","div","br","tr","li","h1","h2","h3","h4","h5","h6","pre","blockquote"}

    def __init__(self):
        super().__init__()
        self.hidden = []
        self.title = []
        self.body = []
        self.main = []
        self.region = []
        self.prose = []
        self.paragraph = None
        self.in_title = False

    def append(self,text):
        self.body.append(text)
        if self.region:
            self.main.append(text)

    def handle_starttag(self,tag,attrs):
        if self.hidden:
            if self.hidden[-1]==tag:
                self.hidden.append(tag)
            return
        attrs = dict(attrs)
        role = attrs.get("role")
        if tag not in self._void and (tag in self._skip or role in self._skip_roles or "hidden" in attrs
                or attrs.get("aria-hidden")=="true" or (tag=="sup" and "reference" in (attrs.get("class") or ""))):
            self.hidden.append(tag)
            return
        if tag not in self._void and (tag in ("article","main") or role=="main"
                                     or (self.region and tag==self.region[-1])):
            self.region.append(tag)
        if tag=="title":
            self.in_title = True
        elif tag in self._blocks:
            self.append("\n")
        if tag=="p":
            self.paragraph = len(self.body)

    def handle_endtag(self,tag):
        if self.hidden:
            if self.hidden[-1]==tag:
                self.hidden.pop()
            return
        if tag=="p" and self.paragraph is not None:
            paragraph = _clean("".join(self.body[self.paragraph:]))
            if len(paragraph)>=35 and re.search(r"[.!?。！？](?:\s|$)",paragraph):
                self.prose.append((bool(self.region),paragraph))
            self.paragraph = None
        if tag=="title":
            self.in_title = False
        elif tag in self._blocks:
            self.append("\n")
        if self.region and tag==self.region[-1]:
            self.region.pop()

    def handle_data(self,data):
        if self.hidden:
            return
        if self.in_title:
            self.title.append(data)
        else:
            self.append(data.replace("\n"," "))


def _clean(text):
    return " ".join("".join(c if c.isprintable() and c not in "<>" else " " for c in text).split())


def _paragraphs(text,plain):
    # Group short headings and table rows with neighboring prose, and split
    # long paragraphs so later matches are not lost to the context limit.
    pending = ""
    for line in text.splitlines():
        line = _clean(line)
        if not line:
            if plain and pending:
                yield pending
                pending = ""
            continue
        pending = (pending+" "+line).strip()
        start = 0
        while len(pending)-start>540:
            cut = pending.rfind(". ",start+200,start+540)+1
            if not cut:
                cut = pending.rfind(" ",start+380,start+540)
            if cut<0:
                cut = start+540
            yield pending[start:cut].strip()
            start = cut
        pending = pending[start:].lstrip()
        if len(pending)>=150:
            yield pending
            pending = ""
    if pending:
        yield pending


def _extract(text,mime,host,topic):
    if "\0" in text:
        return None
    title = ""
    terms = web_lookup._terms(topic)
    snippet = ""
    if mime!="text/plain":
        parser = _Text()
        parser.feed(text)
        parser.close()
        title = _clean(" ".join(parser.title))[:180]
        # Prefer sentences inside the main article over language selectors,
        # related headlines and site menus. Keep a fallback for tables and lists.
        main = " ".join(parser.main)
        focused = len(main.strip())>=35
        prose = "\n\n".join(p for inside,p in parser.prose if inside or not focused)
        if prose:
            snippet = _passage(prose,True,title,terms)
        text = main if focused else " ".join(parser.body)
    if not snippet:
        snippet = _passage(text,mime=="text/plain",title,terms)
    if snippet:
        return dict(title=title or host,snippet=snippet)


def _passage(text,plain,title,terms):
    matches = terms & web_lookup._terms(title)
    blocks = []
    seen = set()
    for index,block in enumerate(_paragraphs(text,plain)):
        overlap = terms & web_lookup._terms(block) if terms else set()
        if (terms and not overlap) or block in seen:
            continue
        seen.add(block)
        matches.update(overlap)
        blocks.append((index,block,len(overlap)))
        if not terms and len(blocks)==3:
            break
    if len(matches)<min(2,len(terms)):
        return None
    best = sorted(blocks,key=lambda b:b[2],reverse=True)[:3]
    selected = []
    space = 1250
    for index,block,_ in best:
        selected.append((index,block[:space]))
        space -= len(block)+3
        if space<60:
            break
    snippet = " … ".join(block for _,block in sorted(selected))
    return snippet if len(snippet)>=35 else None


def _read(response,conn,remaining,types):
    mime = response.getheader("Content-Type","").partition(";")[0].strip().lower()
    length = response.getheader("Content-Length")
    transfer = response.getheader("Transfer-Encoding","").lower()
    if (response.status!=200 or mime not in types
            or response.getheader("Content-Encoding","identity").lower()!="identity"
            or (transfer and (transfer!="chunked" or length is not None))
            or (length is not None and (not re.fullmatch("[0-9]{1,8}",length) or not 0<int(length)<=_LIMIT))):
        raise ValueError()
    data = bytearray()
    while len(data)<=_LIMIT:
        timeout = remaining()
        if conn.sock is not None:
            conn.sock.settimeout(timeout)
        chunk = response.read1(min(65536,_LIMIT+1-len(data)))
        if not chunk:
            break
        data.extend(chunk)
    if len(data)>_LIMIT or (length is not None and len(data)!=int(length)):
        raise ValueError()
    return data.decode("utf-8-sig",errors="replace"),mime


def _get(url,remaining,types):
    """GET a prevalidated HTTPS address with a caller-specific MIME allowlist."""
    parts = urlsplit(url)
    host = parts.hostname
    path = (parts.path or "/")+("?"+parts.query if parts.query else "")
    # Use the verified numeric peer for TCP, the original name for TLS and
    # Host, and forbid http.client from reconnecting via a fresh DNS lookup.
    with image_drop._connect(host,remaining) as sock:
        context = ssl.create_default_context()
        conn = HTTPSConnection(host,context=context,timeout=remaining())
        try:
            conn.auto_open = 0
            sock.settimeout(remaining())
            conn.sock = context.wrap_socket(sock,server_hostname=host)
            conn.sock.settimeout(remaining())
            conn.request("GET",path,headers={
                "User-Agent":"RelayPC/1.0 (Desktop research; +https://github.com/dr3whop/Relay-PC)",
                "Accept":", ".join(types),"Accept-Encoding":"identity",
            })
            with conn.getresponse() as response:
                text,mime = _read(response,conn,remaining,types)
        finally:
            conn.close()
    remaining()
    return text,mime


def _download(url,topic,remaining):
    text,mime = _get(url,remaining,_TYPES)
    return _extract(text,mime,urlsplit(url).hostname,topic)


def read(urls,topic,cancelled):
    """Return passages in candidate order. An empty topic requests introductions."""
    def candidates():
        for url in urls:
            if allowed(url):
                yield url

    return _bounded(candidates(),lambda url,remaining: _download(url,topic,remaining),
                    cancelled,monotonic()+_SECONDS)


def _bounded(urls,fetch,cancelled,end):
    """Run up to five prevalidated requests within one deadline."""
    abort = Event()
    results = Queue()

    def remaining():
        left = end-monotonic()
        if abort.is_set() or left<=0 or os.getenv("RELAY_OFFLINE")=="1":
            raise TimeoutError()
        return left

    def check():
        if cancelled():
            raise Stopped()
        if os.getenv("RELAY_OFFLINE")=="1":
            raise ValueError("Reading public pages is unavailable in offline mode.")

    # DNS and some header waits can outlast socket timeouts. Bound outstanding
    # workers globally and keep all access to Relay state on the caller thread.
    def worker(url):
        row = None
        try:
            row = fetch(url,remaining)
        except (OSError,HTTPException,ValueError,AssertionError):
            pass
        finally:
            _SLOTS.release()
            results.put((url,row))

    check()
    candidates = []
    for url in urls:
        if url not in candidates:
            candidates.append(url)
        if len(candidates)==5:
            break
    count = 0
    rows = {}
    try:
        for url in candidates:
            check()
            if monotonic()>=end or not _SLOTS.acquire(blocking=False):
                break
            try:
                Thread(target=worker,args=(url,),name="Relay public page",daemon=True).start()
                count += 1
            except RuntimeError:
                _SLOTS.release()
                break
        while count and monotonic()<end:
            check()
            try:
                url,row = results.get(timeout=.05)
            except Empty:
                continue
            count -= 1
            if row:
                rows[url] = row
        check()
    finally:
        abort.set()
    return {url:rows[url] for url in candidates if url in rows}
