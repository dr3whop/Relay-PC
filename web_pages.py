"""Read public HTTPS passages, using an isolated renderer for sparse pages."""
from datetime import date
from html.parser import HTMLParser
from http.client import HTTPSConnection, HTTPException
import os
from pathlib import Path
from queue import Empty, Queue
import re
import ssl
from threading import BoundedSemaphore, Event, Lock, Thread
from time import monotonic
from urllib.parse import unquote, urlsplit

import image_drop
from bootstrap import ensure_local_tool
from model import Stopped
import web_lookup


_LIMIT = 2 * 1024 * 1024
_SECONDS = 6
_SLOTS = BoundedSemaphore(5)
_TYPES = ("text/html","text/plain","application/xhtml+xml")
METEOR_CALENDAR = "https://www.amsmeteors.org/calendar/"
_MONTH_NAMES = "January February March April May June July August September October November December".split()
_MONTHS = {label.lower(): index for index, name in enumerate(_MONTH_NAMES, 1)
           for label in (name, name[:3])}
_PEAK_NIGHT = re.compile(
    r"\bon (peak night \(([A-Za-z]+) (\d{1,2})(?:\s*[-–]\s*(?:([A-Za-z]+) )?(\d{1,2}))?, (\d{4})\))", re.I)
_RENDER = object()
_RENDER_SETUP = Lock()
_RENDER_SLOTS = BoundedSemaphore(2)
_BROWSER_ROOT = None
_ASSET_TYPES = ("application/javascript", "text/javascript", "application/json", "text/css", "text/plain")
_PLACEHOLDER = re.compile(
    r"\b(?:please enable javascript|javascript (?:is )?required|enable javascript to (?:continue|view|run)"
    r"|checking your browser|verify (?:that )?you are human|access denied|just a moment)\b", re.I)
_CSP = ("default-src 'none'; script-src 'self' 'unsafe-inline' 'unsafe-eval'; "
        "style-src 'self' 'unsafe-inline'; connect-src 'self'; form-action 'none'; base-uri 'none'; "
        "sandbox allow-scripts allow-same-origin")
_EXTRA_SECRET = re.compile(r"(?:^|[&;])(?:code|state|ticket|sid|sessionid|pass|pwd|auth_code)=",re.I)


class _RenderCandidate(ValueError):
    """HTTP returned no usable content but can be retried with Chromium."""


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
        self.quotations = []
        self.abstract = ""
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
        if tag == "blockquote":
            classes = (attrs.get("class") or "").split()
            self.quotations.append(len(self.body) if "abstract" in classes else None)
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
        if tag == "blockquote" and self.quotations:
            start = self.quotations.pop()
            if start is not None and not self.abstract:
                passage = _clean("".join(self.body[start:]))
                if re.match(r"abstract\s*:", passage, re.I):
                    self.abstract = passage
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


class _MeteorCards(_Text):
    """Keep each published name and date in the bounds of its own article."""

    def __init__(self):
        super().__init__()
        self.start = self.heading = self.description_start = None
        self.name = self.description = ""
        self.cards = []

    def handle_starttag(self, tag, attrs):
        super().handle_starttag(tag, attrs)
        if self.hidden:
            return
        classes = (dict(attrs).get("class") or "").split()
        if tag == "article" and "shower-card" in classes:
            self.start = len(self.body)
            self.name = self.description = ""
        elif self.start is not None:
            if tag == "h2":
                self.heading = len(self.body)
            elif tag == "p" and "shower-description" in classes:
                self.description_start = len(self.body)

    def handle_endtag(self, tag):
        if not self.hidden and self.start is not None:
            if tag == "h2" and self.heading is not None:
                self.name = _clean("".join(self.body[self.heading:]))
                self.heading = None
            elif tag == "p" and self.description_start is not None:
                self.description = _clean("".join(self.body[self.description_start:]))
                self.description_start = None
            elif tag == "article":
                self.cards.append((self.name, self.description, _clean("".join(self.body[self.start:]))))
                self.start = self.heading = self.description_start = None
        super().handle_endtag(tag)


def _meteor_passage(html, since):
    parser = _MeteorCards()
    parser.feed(html)
    parser.close()
    upcoming = []
    for name, description, text in parser.cards:
        match = _PEAK_NIGHT.search(text)
        if not name or not match:
            continue
        peak, first_month, first_day, last_month, last_day, year = match.groups()
        try:
            first = _MONTHS[first_month.lower()]
            last = _MONTHS[(last_month or first_month).lower()]
            last_date = date(int(year), last, int(last_day or first_day))
            first_date = date(int(year) - (first > last), first, int(first_day))
        except (KeyError, ValueError):
            continue
        if first_date <= last_date and last_date >= since:
            upcoming.append((first_date, last_date, name, peak, description))
    if upcoming:
        _, _, name, peak, description = min(upcoming)
        snippet = f"{name}. {peak}. {description}".strip()
        title = _clean(" ".join(parser.title))[:180]
        return dict(title=title or "American Meteor Society Calendar", snippet=snippet[:1250])
    return None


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


def _extract(text,mime,host,topic,*,allow_render=False):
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
        text = main if focused else " ".join(parser.body)
        if allow_render and _sparse(text,title) and _sparse(prose,title) and _sparse(parser.abstract):
            return _RENDER
        if parser.abstract and not terms:
            snippet = _passage(parser.abstract, True, title, terms)
        if (_CURRENT_RELEASE.search(topic) and _RELEASE_TERM.search(topic)):
            snippet = _release_passage(text, terms)
        if prose and not snippet:
            snippet = _passage(prose,True,title,terms)
    elif allow_render and _sparse(text,title):
        return _RENDER
    if not snippet:
        snippet = _passage(text,mime=="text/plain",title,terms)
    if snippet:
        return dict(title=title or host,snippet=snippet)


def _sparse(text,title=""):
    text = _clean(text)
    return len(text)<35 or (len(text)<450 and bool(_PLACEHOLDER.search(title+" "+text)))


_CURRENT_RELEASE = re.compile(r"\b(?:latest|current|stable|today|newest)\b", re.I)
_RELEASE_TERM = re.compile(r"\b(?:version|release)\b", re.I)
_VERSION_NUMBER = re.compile(r"(?<![\w.])v?\d+\.\d+(?:\.\d+)?(?![\w.+-])", re.I)
_RELEASE_LABEL = re.compile(r"\brelease version.{0,60}\brelease date\b|"
                            r"\b(?:latest|current|stable)\s+[^.!?]{0,35}\b(?:release|version)\b", re.I)


def _release_passage(text, terms):
    """Prefer a visible version beside a release label to general publisher prose."""
    for block in _paragraphs(text, False):
        if label := _RELEASE_LABEL.search(block):
            passage = block[label.start():]
            if _VERSION_NUMBER.search(passage) and len(terms & web_lookup._terms(passage)) >= min(2, len(terms)):
                return passage
    return ""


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
    if response.status in (204,403,429,503) or (response.status==200 and mime in types and length=="0"):
        raise _RenderCandidate()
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


def _get(url,remaining,types,*,user_agent=None):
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
                "User-Agent":user_agent or "RelayPC/1.0 (Desktop research; +https://github.com/dr3whop/Relay-PC)",
                "Accept":", ".join(types),"Accept-Encoding":"identity",
            })
            with conn.getresponse() as response:
                text,mime = _read(response,conn,remaining,types)
        finally:
            conn.close()
    remaining()
    return text,mime


def _download(url,topic,remaining,*,meteor_since=None):
    try:
        text,mime = _get(url,remaining,_TYPES)
    except _RenderCandidate:
        return None if meteor_since is not None else _RENDER
    if meteor_since is not None:
        return _meteor_passage(text, meteor_since)
    return _extract(text,mime,urlsplit(url).hostname,topic,allow_render=True)


def _render_available():
    return os.getenv("RELAY_OFFLINE")!="1" and os.getenv("RELAY_DISABLE_TOOL_PROVISIONING")!="1"


def _browser_root(remaining):
    global _BROWSER_ROOT
    if not _RENDER_SETUP.acquire(timeout=remaining()):
        raise TimeoutError()
    try:
        remaining()
        if _BROWSER_ROOT is None:
            python = ensure_local_tool("playwright","playwright",post_install_cmd="playwright install chromium")
            _BROWSER_ROOT = python.parent.parent / "relay-browsers"
        return _BROWSER_ROOT
    finally:
        _RENDER_SETUP.release()


def fetch_rendered_page(url, timeout_ms=15000, *, remaining=None, capture_author=False):
    """Return rendered title and text, with a visible byline when requested."""
    if not _render_available() or not allowed(url) or timeout_ms<=0:
        return None
    end = monotonic()+timeout_ms/1000

    def time_left():
        left = min(end-monotonic(),remaining()) if remaining else end-monotonic()
        if left<=0 or not _render_available():
            raise TimeoutError()
        return left

    def milliseconds():
        return max(1,int(time_left()*1000))

    try:
        if not _RENDER_SLOTS.acquire(timeout=time_left()):
            return None
    except TimeoutError:
        return None
    try:
        root = _browser_root(time_left)
        from playwright.sync_api import Error, TimeoutError as PlaywrightTimeout, sync_playwright

        try:
            with sync_playwright() as playwright:
                executable = Path(playwright.chromium.executable_path)
                revision = next(p for p in executable.parents if re.fullmatch(r"chromium-\d+",p.name))
                browser = playwright.chromium.launch(
                    headless=True, chromium_sandbox=True, timeout=milliseconds(),
                    executable_path=str(root / revision.name / executable.relative_to(revision)),
                    proxy={"server":"http://127.0.0.1:1","bypass":"<-loopback>"},
                    args=["--disable-quic","--force-webrtc-ip-handling-policy=disable_non_proxied_udp"])
                try:
                    context = browser.new_context(service_workers="block",accept_downloads=False,offline=True)
                    page = context.new_page()
                    context.route_web_socket("**/*",lambda socket: socket.close())
                    user_agent = page.evaluate("navigator.userAgent")
                    address = urlsplit(url)
                    document_url = address._replace(path=address.path or "/").geturl()
                    requests = 0

                    def route_request(route):
                        nonlocal requests
                        request = route.request
                        target = request.url
                        kind = request.resource_type
                        if (requests>=24 or request.method!="GET" or not allowed(target)
                                or urlsplit(target).netloc!=address.netloc or
                                (target!=document_url if kind=="document"
                                 else kind not in ("script","stylesheet","fetch","xhr"))):
                            route.abort()
                            return
                        requests += 1
                        try:
                            text,mime = _get(target,time_left,_TYPES if kind=="document" else _ASSET_TYPES,
                                             user_agent=user_agent)
                            time_left()
                        except (OSError,HTTPException,ValueError):
                            route.abort()
                            return
                        route.fulfill(content_type=mime+"; charset=utf-8",body=text,
                                      headers={"Content-Security-Policy":_CSP} if kind=="document" else {})

                    context.route("**/*",route_request)
                    page.goto(url,wait_until="domcontentloaded",timeout=milliseconds())
                    try:
                        page.wait_for_function(
                            """pattern => {
                                const text = (document.querySelector('main, article, [role=main]') ||
                                              document.body)?.innerText.trim() || '';
                                const ready = text.length >= 35 &&
                                    (text.length >= 450 || !new RegExp(pattern, 'i').test(text));
                                if (!ready || window.__relayLastText !== text) {
                                    window.__relayLastText = text;
                                    window.__relayLastChange = performance.now();
                                }
                                return ready && performance.now() - window.__relayLastChange >= 300;
                            }""",
                            arg=_PLACEHOLDER.pattern,
                            timeout=min(3500,max(1,milliseconds()-500)))
                    except PlaywrightTimeout:
                        pass
                    page.locator("nav, aside, footer, form, [role=navigation], [aria-hidden=true]").evaluate_all(
                        "nodes => nodes.forEach(node => node.remove())")
                    text = page.locator("body").inner_text(timeout=milliseconds())[:_LIMIT]
                    main = page.locator("main, article, [role=main]").first
                    if main.count():
                        visible = main.inner_text(timeout=milliseconds())[:_LIMIT]
                        if not _sparse(visible):
                            text = visible
                    title = _clean(page.title())[:180]
                    time_left()
                    if not _sparse(text,title):
                        if not capture_author:
                            return title, text
                        author = ""
                        byline = page.locator(
                            '[itemprop~="author"]:visible, [rel~="author"]:visible, .quote .author:visible').first
                        if byline.count():
                            named = byline.locator('[itemprop~="name"]:visible').first
                            name = (named if named.count() else byline).inner_text(timeout=milliseconds())
                            author = " ".join(name.split())
                        return title, text, author
                finally:
                    browser.close()
        except (Error,StopIteration):
            return None
    except (ImportError,OSError,ValueError):
        return None
    finally:
        _RENDER_SLOTS.release()


def read(urls,topic,cancelled,*,render_only=False,meteor_since=None):
    """Return passages in candidate order. An empty topic requests introductions."""
    def candidates():
        for url in urls:
            if allowed(url):
                yield url

    if render_only:
        rows = {}
        pending = list(candidates())
    else:
        def download(url, remaining):
            if meteor_since is not None and url == METEOR_CALENDAR:
                return _download(url, topic, remaining, meteor_since=meteor_since)
            return _download(url, topic, remaining)

        rows = _bounded(candidates(),download,
                        cancelled,monotonic()+_SECONDS)
        pending = [url for url,row in rows.items() if row is _RENDER]
    if pending and _render_available():
        def render(url,remaining):
            options = {"capture_author": True} if render_only else {}
            result = fetch_rendered_page(url,remaining=remaining,**options)
            if result:
                title,text = result[:2]
                snippet = _passage(text,True,title,web_lookup._terms(topic))
                if snippet:
                    label = title or urlsplit(url).hostname
                    if render_only:
                        label += " · browser-rendered"
                    row = dict(title=label,snippet=snippet)
                    if render_only and result[2]:
                        row["renderedAuthor"] = result[2]
                    return row

        rendered = _bounded(pending,render,cancelled,monotonic()+15)
        rows.update(rendered)
    return {url:row for url,row in rows.items() if row is not _RENDER}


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
