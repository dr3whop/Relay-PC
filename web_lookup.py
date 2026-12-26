"""Small read-only public search. Never visit, execute or follow a result URL."""
from contextlib import contextmanager
from contextvars import ContextVar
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
RESEARCH = (r"(?:(?:(?:do|conduct|perform|run|give me) )?(?:some |a )?(?:(?:deep|in[- ]depth|thorough|detailed) )?"
            r"(?:web )?research|(?:do |give me |take )?(?:a )?deep dive|dig deeper|research further|"
            r"fact[- ]check|verify online|investigate online)")
_LEAD = re.compile(
    r"^(?:hey[, ]+)?(?:relay[, ]+)?(?:(?:could|can|would|will) you |i (?:want|need) you to |please |go ahead and )*"
    r"(?:(?:search (?:the (?:web|internet)|online|google|bing)|browse the web|check (?:online|the (?:web|internet))|"
    r"find(?: me)? (?:online|on the web|(?:(?:current|public|official|reliable|credible) ){0,3}sources)|"
    +RESEARCH+r"|look up|google)\b[ ,:]*(?:(?:for|about|on|into) )?)?", re.I)
_NEWS = re.compile(r"\b(?:news|headlines?|this week|today|yesterday|breaking|latest updates?)\b", re.I)
_DOMAIN = re.compile(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}")
_IGNORE = set(("the a an is of on in for to how what why where when who which do does are find me latest "
               "current news today this week as official it i can please right now currently online about").split())
_TRACE = ContextVar("public_search",default=None)
_NAMES = {"web":"Bing","news":"Bing News","wiki":"Wikipedia","article":"Wikipedia"}
_REASONS = {
    "timeout":"timed out", "connection":"couldn't be reached", "limited":"reported a rate limit",
    "unavailable":"didn't accept the request", "invalid":"returned an unreadable response",
    "empty":"returned no results", "filtered":"returned no links that passed the safety and relevance checks",
    "matched":"returned links outside the requested site or topic",
}
_FAILED = "I couldn't verify any relevant search results"
_WIKI_FAILED = "I couldn't verify a matching Wikipedia article"
_RETRIED = "I retried with different wording"
_TRY_TOPIC = "Try a more specific topic or paste a public link"
_TRY_LATER = "Try again later or paste a public link"
_DETAILS = {(provider,outcome):f"{name} {reason}" for provider,name in _NAMES.items()
            for outcome,reason in _REASONS.items()}


def is_diagnostic(text):
    """Talk can speak these complete application sentences, never arbitrary exception text."""
    if type(text) is not str or len(text)>800 or not text.endswith("."):
        return False
    parts = text[:-1].split(". ")
    if len(parts)<2 or parts[0] not in (_FAILED,_WIKI_FAILED) or parts[-1] not in (_TRY_TOPIC,_TRY_LATER):
        return False
    details = parts[2:-1] if parts[1]==_RETRIED else parts[1:-1]
    return len(details)<=6 and all(detail in _DETAILS.values() for detail in details)


class _Trace:
    """Only fixed provider and outcome codes. Never retain queries, responses or exception text."""
    def __init__(self,status):
        self.status = status
        self.attempts = []
        self.retried = False

    def message(self,wikipedia=False):
        """Describe a lookup that exhausted its options, including later research filters."""
        sentences = [_WIKI_FAILED if wikipedia else _FAILED]
        if self.retried:
            sentences.append(_RETRIED)
        # Report the last outcome per provider. Earlier passes can disagree and Talk is brief.
        sentences.extend(_DETAILS[key] for key in dict(self.attempts).items())
        topical = any(outcome in ("filtered","empty","matched") for _,outcome in self.attempts)
        sentences.append(_TRY_TOPIC if topical or not self.attempts else _TRY_LATER)
        return ". ".join(sentences)+"."


@contextmanager
def diagnostics(status=None):
    """Scope feedback to one job, including all passes of deep research."""
    trace = _Trace(status)
    token = _TRACE.set(trace)
    try:
        yield trace
    finally:
        _TRACE.reset(token)


def _guard(cancelled, end):
    if cancelled():
        raise Stopped()
    if monotonic() >= end:
        raise TimeoutError()


def _topic(query):
    if (type(query) is not str or not 1<=len(query)<=512 or not query.isprintable()
            or "://" in unquote(unquote(query)) or _PRIVATE.search(unquote(unquote(query)))
            or not unquote(unquote(query)).isprintable()):
        raise ValueError("Use a short public search topic without private paths, addresses or credentials.")
    topic = _LEAD.sub("", " ".join(query.split()), count=1)
    topic = re.sub(r"\s+(?:on the web|online|in depth|with (?:sources|citations)|"
                   r"and (?:include|give me|show me|cite|link to) (?:(?:the|an?) )?(?:official )?sources?)[.?!]?$",
                   "", topic, flags=re.I)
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
        if response.status!=200:
            raise HTTPException(response.status)
        if (mime not in allowed or response.getheader("Content-Encoding","identity")!="identity"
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
        except (OSError,HTTPException) as exc:
            data = exc
        except (Stopped,ValueError):
            pass
        finally:
            done.set()
    worker = Thread(target=fetch,name="Relay public search",daemon=True)
    worker.start()
    try:
        while not done.wait(.05):
            _guard(cancelled,deadline)
        if isinstance(data,Exception):
            raise data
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
        if not isinstance(pages,list):
            raise ValueError()
        # The generator's search rank is in index, not the order of pages.
        ranked = [p for p in pages[:4] if isinstance(p,dict) and p.get("ns")==0
                  and type(p.get("index")) is int and "missing" not in p
                  and "disambiguation" not in p.get("pageprops",{})]
        for page in sorted(ranked,key=lambda p:p["index"]):
            yield page.get("title"),page.get("canonicalurl"),page.get("extract"),""
        return
    if provider=="wiki":
        items = json.loads(data)["query"]["search"]
        if not isinstance(items,list):
            raise ValueError()
        for row in items[:12]:
            if isinstance(row,dict) and type(row.get("title")) is str:
                path = quote(row["title"].replace(" ","_"),safe="()")
                yield row["title"],"https://en.wikipedia.org/wiki/"+path,row.get("snippet"),""
        return
    if "\0" in data or re.search(r"<!\s*(?:DOCTYPE|ENTITY)",data,re.I):
        raise ValueError()
    channel = ElementTree.fromstring(data).find("channel")
    if channel is None:
        raise ValueError()
    for item in channel.findall("item")[:24]:
        date = ""
        if provider=="news" and item.findtext("pubDate"):
            try:
                date = parsedate_to_datetime(item.findtext("pubDate")).date().isoformat()+" · "
            except (TypeError,ValueError,OverflowError):
                pass
        yield item.findtext("title"),item.findtext("link"),item.findtext("description"),date


def _terms(value):
    words = set(re.findall(r"\w+",value.casefold())) - _IGNORE
    def singular(word):
        if len(word)<=4 or word.endswith(("ss","us","is")):
            return word
        if word.endswith("ies"):
            return word[:-3]+"y"
        return word.removesuffix("s")
    return {singular(w) for w in words}


def _article_results(provider, rows, topic):
    """Only accept an article URL and matching title returned together by a provider."""
    terms = _terms(topic)
    matches = []
    for title,link,body,_ in rows:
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


_JOURNALS = ("nature.com","science.org","pnas.org","nejm.org","thelancet.com","bmj.com",
             "plos.org","frontiersin.org","cell.com","sciencedirect.com","springer.com",
             "agu.org","iop.org","aps.org","acs.org","ieee.org","pubs.rsc.org","oup.com")
_SOCIAL = ("facebook.com","instagram.com","youtube.com","reddit.com","tiktok.com","quora.com",
           "pinterest.com","x.com","twitter.com","linkedin.com","medium.com")


def _institution(host):
    """Group an agency, academic institution or journal platform across subdomains."""
    institution = re.search(r"(?:^|\.)([^.]+\.(?:gov|edu|int|(?:ac|gov|edu|gouv)\.[a-z]{2}))$",host)
    if institution:
        return institution[1]
    return next((domain for domain in _JOURNALS if host==domain or host.endswith("."+domain)),"")


def _publisher(host):
    """Ranking hints only. A domain cannot establish that a source is authoritative."""
    institution = _institution(host)
    if institution:
        return 0,institution
    if host=="wikipedia.org" or host.endswith(".wikipedia.org"):
        return 2,"wikipedia.org"
    for domain in _SOCIAL:
        if host==domain or host.endswith("."+domain):
            return 3,domain
    return (0 if host.startswith(("docs.","developer.")) else 1),host.removeprefix("www.")


def _results(rows, topic):
    sites = re.findall(r"(?:^|\s)site:(\S+)",topic,re.I)
    site = sites[0].lower() if sites else ""
    terms = _terms(re.sub(r"(?:^|\s)site:\S+", "", topic, flags=re.I))
    matches = []
    seen = set()
    publishers = set()
    for title,link,body,date in rows:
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
        if site and host!=site and not host.endswith("."+site):
            continue
        priority,publisher = _publisher(host)
        # A keyword-stuffed headline must not push a matching primary source off the shortlist.
        matches.append((priority,-score,publisher,dict(title=title,url=url,snippet=date+snippet)))
    matches.sort(key=lambda row:row[:2])
    for index,(priority,score,publisher,row) in enumerate(matches):
        repeat = publisher in publishers
        publishers.add(publisher)
        matches[index] = (priority,repeat,score,row)
    matches.sort(key=lambda row:row[:3])
    return [row[-1] for row in matches[:5]]


def _alternate(topic):
    """Simplify question wording or try a phrase. Retain site filters and explicit constraints."""
    words = topic.split()
    sites = [word for word in words if word.lower().startswith("site:")]
    subject = [word for word in words if word not in sites]
    if len(sites)>1 or any('"' in w or ":" in w or w.startswith(("-","+")) or w=="OR" for w in subject):
        return ""
    short = [w for w in subject if w.casefold() not in {"the","a","an","how","what","why","do","does","are","is"}]
    if not _terms(" ".join(short)):
        return ""
    phrase = " ".join(short)
    if short==subject:
        phrase = f'"{phrase}"' if len(short)>1 else phrase+" overview"
    retry = " ".join([phrase,*sites])
    try:
        _topic(retry)
    except ValueError:
        return ""
    return retry if retry!=topic else ""


def _attempt(provider, request, topic, article, cancelled, end):
    try:
        _guard(cancelled,end)
        data = _bounded_fetch(provider,request,cancelled,end)
        _guard(cancelled,end)
    except TimeoutError:
        return [],"timeout"
    except OSError:
        return [],"connection"
    except HTTPException as exc:
        return [],"limited" if exc.args==(429,) else "unavailable"
    try:
        rows = list(_rows(provider,data))
        if not rows:
            return [],"empty"
        results = _article_results(provider,rows,topic) if article else _results(rows,topic)
        return results,"matched" if results else "filtered"
    except (ValueError,KeyError,TypeError,ElementTree.ParseError,RecursionError):
        return [],"invalid"


def _lookup(query, cancelled, *, article, deadline=None, score_for=None):
    if os.getenv("RELAY_OFFLINE")=="1":
        raise ValueError("Web search is unavailable in offline mode.")
    topic = _topic(query)
    relevance = _topic(score_for) if score_for is not None else topic
    end = deadline if deadline is not None else monotonic()+8
    trace = _TRACE.get() or _Trace(None)
    # A second planned topic is recovery only if no usable hits arrived on the first pass.
    recovering = deadline is not None and bool(trace.attempts) and all(
        outcome!="matched" for _,outcome in trace.attempts)
    if article:
        providers = ("article","web")
    else:
        providers = ("news","web") if _NEWS.search(topic) else ("web","wiki")
    # Deep research already plans alternate queries under its own shared deadline.
    retry = _alternate(topic) if not article and deadline is None else ""
    for subject in (topic,retry):
        if not subject or not providers:
            break
        if subject!=topic:
            if monotonic()>=end:
                break
            trace.retried = True
            if trace.status:
                trace.status("Trying another search with different wording")
        available = []
        for provider in providers:
            # A later deep-research pass must also respect an earlier rate limit.
            if (provider,"limited") in trace.attempts:
                continue
            if os.getenv("RELAY_OFFLINE")=="1":
                raise ValueError("Web search is unavailable in offline mode.")
            if recovering and monotonic()<end:
                trace.retried = True
            request = subject+" site:en.wikipedia.org" if article and provider=="web" else subject
            # Always score against the original topic. No looser relevance checks on retries.
            results,outcome = _attempt(provider,request,relevance,article,cancelled,end)
            trace.attempts.append((provider,outcome))
            if results:
                return results
            if outcome in ("empty","filtered"):
                available.append(provider)
            if monotonic()>=end:
                break
        providers = available
    if cancelled():
        raise Stopped()
    return []


def search(query, cancelled, *, deadline=None, score_for=None):
    """Return short, untrusted evidence. Empty means no provider gave a usable result."""
    return _lookup(query,cancelled,article=False,deadline=deadline,score_for=score_for)


def wikipedia(query, cancelled):
    """Return one matching English Wikipedia article and its untrusted lead or search excerpt."""
    return _lookup(query,cancelled,article=True)
