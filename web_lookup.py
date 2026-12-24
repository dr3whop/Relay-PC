"""Small read-only public search. Never visit, execute or follow a result URL."""
from email.utils import parsedate_to_datetime
from html import unescape
from html.parser import HTMLParser
from http.client import HTTPSConnection, HTTPException
import json
import os
import re
from threading import Event, Thread
from time import monotonic
from urllib.parse import parse_qs, quote, unquote, urlencode, urlsplit
from xml.etree import ElementTree

from model import Stopped


_PROVIDERS = {
    "web": ("www.bing.com", "/search"),
    "news": ("www.bing.com", "/news/search"),
    "wiki": ("en.wikipedia.org", "/w/api.php"),
    "article": ("en.wikipedia.org", "/w/api.php"),
}
_LIMIT = 384 * 1024
_PRIVATE = re.compile(
    r"""\\|\b[a-z]:/|(?:^|[\s"'(=])(?:~?/|\.{1,2}/)\S|%(?:appdata|localappdata|userprofile|temp)%"""
    r"|(?:file|smb|ftp|data|javascript):|[\w.+-]+@[\w.-]+\.\w+|://[^\s/]*@"
    r"|\b(?:localhost|localhost\.localdomain|[\w.-]+\.(?:local|lan|internal|home|corp|intranet|ts\.net))\b"
    r"|\b(?:\d{1,3}\.){3}\d{1,3}\b|\[?[0-9a-f]*::[0-9a-f:]+\]?"
    r"|\b(?:password|passwd|passphrase|authorization|secret|token|api[_ -]?key|access[_ -]?key|"
    r"session[_ -]?id|private[_ -]?key|signature|pin)\s*(?:[:=]|\bis\b)"
    r"|(?:access_token|refresh_token|client_secret|x-amz-signature|auth|key|sig)="
    r"|\b(?:bearer\s+\S+|gh[porsu]_\w{12,}|github_pat_\w+|sk-[\w-]{12,}|AKIA[A-Z0-9]{16}"
    r"|eyJ[\w-]+\.[\w-]+\.[\w-]+)|-----begin .{0,30}private key", re.I)
_LEAD = re.compile(
    r"^(?:hey[, ]+)?(?:relay[, ]+)?(?:(?:could|can|would|will) you |i (?:want|need) you to |please |go ahead and )*"
    r"(?:(?:search (?:the (?:web|internet)|online|google|bing)|browse the web|check online|"
    r"find(?: me)? (?:online|on the web|sources)|research|look up|google)\b[ ,:]*(?:(?:for|about|on) )?)?", re.I)
_NEWS = re.compile(r"\b(?:news|headlines?|this week|today|yesterday|breaking|latest updates?)\b", re.I)
_DOMAIN = re.compile(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}")
_IGNORE = set(("the a an is of on in for to how what why where when who which do does are find me latest "
               "current news today this week as official it i can please right now currently online about").split())


def _guard(cancelled, end):
    if cancelled():
        raise Stopped()
    if monotonic() >= end:
        raise TimeoutError()


def _topic(query):
    if (type(query) is not str or not 1<=len(query)<=512 or not query.isprintable()
            or _PRIVATE.search(unquote(unquote(query))) or not unquote(unquote(query)).isprintable()):
        raise ValueError("Use a short public search topic without private paths, addresses or credentials.")
    topic = _LEAD.sub("", " ".join(query.split()), count=1)
    topic = re.sub(r"\s+(?:on the web|online|and (?:include|give me|cite) (?:the )?sources)[.?!]?$","",topic,flags=re.I)
    topic = re.sub(r"^find (?:me )?(?:the )?(?=latest\b)","",topic,flags=re.I).strip(" ,:?.!")
    topic = re.sub(r"^(?:what(?:'s| is| are)|who (?:is|are)|show me|search for)\s+","",topic,flags=re.I)
    topic = re.sub(r"^(?:the|a|an)\s+","",topic,flags=re.I)
    topic = re.sub(r"^official (\S+) (.+)$",r"\1 official \2",topic,flags=re.I)
    if not topic or not any(c.isalnum() for c in topic):
        raise ValueError("What public topic should I search for?")
    return topic


def _fetch(provider, topic, cancelled, end):
    """Only these fixed HTTPS paths receive a query. No cookies, redirects or proxies."""
    host,path = _PROVIDERS[provider]
    if provider=="article":
        params = dict(action="query",generator="search",gsrsearch=topic,gsrnamespace=0,gsrlimit=4,
                      prop="extracts|info|pageprops",ppprop="disambiguation",inprop="url",
                      exintro=1,explaintext=1,exlimit=4,exchars=900,formatversion=2,format="json")
    elif provider=="wiki":
        params = dict(action="query",list="search",srsearch=topic,srlimit=6,format="json")
    else:
        params = dict(q=topic,format="rss",setlang="en-US",mkt="en-US")
    allowed = (("application/json",) if provider in ("wiki","article")
               else ("application/rss+xml","application/xml","text/xml"))
    deadline = min(end,monotonic()+3)
    _guard(cancelled,deadline)
    conn = HTTPSConnection(host,timeout=max(.01,deadline-monotonic()))
    try:
        # DNS may outlast a socket timeout. Check again before transmitting any text.
        conn.connect()
        _guard(cancelled,deadline)
        conn.request("GET",path+"?"+urlencode(params,quote_via=quote),headers={
            "User-Agent":"RelayPC/1.0 (Desktop public search; +https://github.com/dr3whop/Relay-PC)",
            "Accept":", ".join(allowed),
            "Accept-Encoding":"identity",
        })
        _guard(cancelled,deadline)
        response = conn.getresponse()
        mime = response.getheader("Content-Type","").split(";")[0].strip().lower()
        if (response.status!=200 or mime not in allowed or response.getheader("Content-Encoding","identity")!="identity"
                or int(response.getheader("Content-Length","0")) > _LIMIT):
            return ""
        data = bytearray()
        while len(data)<=_LIMIT:
            _guard(cancelled,deadline)
            if conn.sock is not None:
                conn.sock.settimeout(max(.01,deadline-monotonic()))
            piece = response.read1(min(16384,_LIMIT+1-len(data)))
            if not piece:
                break
            data.extend(piece)
        return data.decode("utf-8-sig") if len(data)<=_LIMIT else ""
    finally:
        conn.close()


def _bounded_fetch(provider,topic,cancelled,end):
    """Bound DNS and header waits too. Never consult Relay from a detached thread."""
    done,abort = Event(),Event()
    deadline = min(end,monotonic()+3)
    data = ""
    def fetch():
        nonlocal data
        try:
            data = _fetch(provider,topic,abort.is_set,deadline)
        except (Stopped,OSError,HTTPException,ValueError):
            pass
        finally:
            done.set()
    worker = Thread(target=fetch,name="Relay public search",daemon=True)
    worker.start()
    try:
        while not done.wait(.05):
            _guard(cancelled,deadline)
        return data
    finally:
        abort.set()


class _Excerpt(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []
        self.hidden = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script","style","iframe","template"):
            self.hidden += 1

    def handle_endtag(self, tag):
        if self.hidden and tag in ("script","style","iframe","template"):
            self.hidden -= 1

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)


def _plain(value, size):
    if type(value) is not str:
        return ""
    parser = _Excerpt()
    try:
        parser.feed(unescape(value[:4096]))
        parser.close()
    except (AssertionError,ValueError):
        return ""
    text = " ".join(parser.parts)
    return " ".join("".join(c if c.isprintable() and c not in "<>" else " " for c in text).split())[:size]


def _link(raw):
    if type(raw) is not str or not 0<len(raw)<=4096:
        return ""
    try:
        url = urlsplit(raw)
        # Bing News sometimes wraps the public URL in an HTTP tracking link.
        # Extract one explicit target locally. Never contact the tracker.
        if (url.scheme in ("http","https") and url.netloc=="www.bing.com"
                and url.path=="/news/apiclick.aspx"):
            targets = parse_qs(url.query,max_num_fields=20).get("url",[])
            if len(targets)!=1:
                return ""
            raw = targets[0]
            url = urlsplit(raw)
        host = url.hostname or ""
        decoded = unquote(unquote(raw))
        if (url.scheme!="https" or url.netloc.lower()!=host or not _DOMAIN.fullmatch(host) or len(host)>253
                or host.endswith((".test",".invalid",".localhost",".example",".onion",".arpa",".private",
                                  ".localdomain",".nip.io",".sslip.io",".localtest.me"))
                or (host in ("bing.com","www.bing.com") and url.path in ("/ck/a","/news/apiclick.aspx"))
                or len(raw)>1200 or any(c.isspace() for c in raw) or not decoded.isprintable()
                or any(c in decoded for c in '<>"\\') or _PRIVATE.search(decoded)
                or re.search(r"[?&](?:url|target|next|redirect(?:_uri)?|return_to|dest)=|[?&]\w+=https?:",decoded,re.I)):
            return ""
        return url._replace(fragment="").geturl()
    except ValueError:
        return ""


def _rows(provider, data):
    if provider=="article":
        pages = json.loads(data)["query"]["pages"]
        # The generator's search rank is in index, not the order of pages.
        ranked = [p for p in pages[:4] if isinstance(p,dict) and p.get("ns")==0
                  and type(p.get("index")) is int and "missing" not in p
                  and "disambiguation" not in p.get("pageprops",{})]
        for page in sorted(ranked,key=lambda p:p["index"]):
            yield page.get("title"),page.get("canonicalurl"),page.get("extract"),""
        return
    if provider=="wiki":
        items = json.loads(data)["query"]["search"]
        for row in items[:12]:
            if isinstance(row,dict) and type(row.get("title")) is str:
                path = quote(row["title"].replace(" ","_"),safe="()")
                yield row["title"],"https://en.wikipedia.org/wiki/"+path,row.get("snippet"),""
        return
    if "\0" in data or re.search(r"<!\s*(?:DOCTYPE|ENTITY)",data,re.I):
        return
    for item in ElementTree.fromstring(data).findall("channel/item")[:24]:
        date = ""
        if provider=="news" and item.findtext("pubDate"):
            try:
                date = parsedate_to_datetime(item.findtext("pubDate")).date().isoformat()+" · "
            except (TypeError,ValueError,OverflowError):
                pass
        yield item.findtext("title"),item.findtext("link"),item.findtext("description"),date


def _terms(value):
    words = set(re.findall(r"\w+",value.casefold())) - _IGNORE
    return {w.removesuffix("s") if len(w)>4 and not w.endswith("ss") else w for w in words}


def _article_results(provider, data, topic):
    """Only accept an article URL and matching title returned together by a provider."""
    terms = _terms(topic)
    matches = []
    for title,link,body,_ in _rows(provider,data):
        url = _link(link)
        parts = urlsplit(url)
        if parts.netloc!="en.wikipedia.org" or not parts.path.startswith("/wiki/") or parts.query:
            continue
        title = _plain(title,255)
        if provider=="web":
            title = title.removesuffix(" - Wikipedia")
        slug = unquote(parts.path[6:]).replace("_"," ")
        if (not title or slug!=title or ":" in slug or "/" in slug
                or slug.endswith(" (disambiguation)")):
            continue
        snippet = _plain(body,900)
        name,lead = _terms(title),_terms(snippet)
        if not terms & name or len(terms & lead)<min(2,len(terms)) or not terms <= (name | lead):
            continue
        score = (title.casefold()==topic.casefold(),len(name & terms))
        matches.append((score,dict(title=title,url=url,snippet=snippet)))
    matches.sort(key=lambda pair:pair[0],reverse=True)
    return [item for _,item in matches[:1]]


def _results(provider, data, topic):
    terms = _terms(topic)
    matches = []
    seen = set()
    for title,link,body,date in _rows(provider,data):
        url = _link(link)
        if not url or url in seen:
            continue
        title,snippet = _plain(title,140),_plain(body,275)
        if not title or not snippet:
            continue
        words = _terms(title+" "+snippet)
        score = len(terms & words)
        if terms and (score<min(2,len(terms)) or score*2<len(terms)):
            continue
        seen.add(url)
        host = urlsplit(url).hostname
        primary = host.endswith((".gov",".edu")) or host.startswith(("docs.","developer."))
        matches.append((score,primary,dict(title=title,url=url,snippet=date+snippet)))
    matches.sort(key=lambda row:row[:2],reverse=True)
    return [item for _,_,item in matches[:5]]


def _lookup(query, cancelled, *, article):
    if os.getenv("RELAY_OFFLINE")=="1":
        raise ValueError("Web search is unavailable in offline mode.")
    topic = _topic(query)
    end = monotonic()+8
    if article:
        providers = ("article","web")
        parse = _article_results
    else:
        providers = ("news","web") if _NEWS.search(topic) else ("web","wiki")
        parse = _results
    for provider in providers:
        try:
            _guard(cancelled,end)
            request = topic+" site:en.wikipedia.org" if article and provider=="web" else topic
            data = _bounded_fetch(provider,request,cancelled,end)
            _guard(cancelled,end)
            results = parse(provider,data,topic) if data else []
            if results:
                return results
        except (OSError,HTTPException,ValueError,KeyError,TypeError,ElementTree.ParseError,RecursionError):
            continue
    if cancelled():
        raise Stopped()
    return []


def search(query, cancelled):
    """Return short, untrusted evidence. Empty means no provider gave a usable result."""
    return _lookup(query,cancelled,article=False)


def wikipedia(query, cancelled):
    """Return one matching English Wikipedia article and its untrusted lead or search excerpt."""
    return _lookup(query,cancelled,article=True)
