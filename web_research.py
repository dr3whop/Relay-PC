"""Bounded public reading for Personal. Only literal public subjects seed searches."""
from datetime import datetime, timezone
from itertools import zip_longest
import os
import re
from time import monotonic
from urllib.parse import urlsplit

from model import Stopped
import web_lookup
import web_pages


_URL = re.compile(r"\b[a-z][a-z0-9+.-]*://[^\s<>\"']+", re.I)
_SITE = re.compile(r"(?:^|\s)site:(\S+)", re.I)
_VERSUS = re.compile(r"\s+(?:vs\.?|versus|compared (?:with|to))\s+", re.I)
_DOCS = re.compile(r"\b(?:how to|how do|docs|documentation|tutorial|software|release|version|update|supported)\b", re.I)
_FRESH = re.compile(r"\b(?:latest|newest|today|currently|this (?:week|month|year)|recent|right now|current|news)\b", re.I)


def addresses(text):
    """A direct page request never falls back to submitting its URL to search."""
    urls = []
    for match in _URL.finditer(text):
        url = match[0].split("#",1)[0].rstrip(".,!?;")
        if url.endswith(")") and url.count(")")>url.count("("):
            url = url[:-1]
        if not web_pages.allowed(url):
            raise ValueError("Use a direct public HTTPS page without sign-in details.")
        if url not in urls:
            urls.append(url)
    if not 1<=len(urls)<=5:
        raise ValueError("Provide one to five direct public HTTPS pages.")
    return urls


def _question_terms(topic):
    """Give a spoken question a second search angle using only its own words."""
    question = re.match(
        r"^(?:whether|if|can|could|would|should|will|why|how|"
        r"(?:the )?(?:possibility|possibilities|feasibility|likelihood|probability|prospects?|potential) of|"
        r"(?:is it )?possible (?:for|to))\s+(.+)$",topic,re.I)
    if not question or re.search(r'["():]|\bOR\b|(?:^|\s)[+-]',topic):
        return ""
    # Some providers rank the first word alone. Move a short final subject
    # (e.g. "in New Zealand") to the front even if dictation lost its capitals.
    body = question[1]
    place = re.fullmatch(r"(.+) (?:on|in|at|from) (?:the )?([a-z][\w-]*(?: [a-z][\w-]*){0,2})",body,re.I)
    if place:
        body = place[2]+" "+place[1]
    words = [word for word in body.split() if word.lower() not in
             {"can","could","would","should","will","do","does","is","are","the","an","a"}]
    return " ".join(words) if len(words)>=2 else ""


def _plan(topic, more):
    """Check both sides of comparisons and put an app's name before its feature."""
    app = re.fullmatch(r"how to (?:use )?(.+) (?:in|on|using|with) (.+)",topic,re.I)
    if app:
        feature = app[2]+" "+app[1]
        return [feature,feature+" manual",topic]
    subjects = _VERSUS.split(topic, maxsplit=1)
    if len(subjects)==1 and topic.lower().startswith("compare "):
        subjects = re.split(r"\s+(?:and|with|to)\s+",topic[8:],maxsplit=1,flags=re.I)
    if len(subjects)==2:
        return [topic,re.sub(r"^compare ","",subjects[0],flags=re.I),subjects[1]]
    # Drop question scaffolding for the second pass, retaining the user's nouns.
    short = re.sub(r"^(?:how (?:do|can|to)|what(?:'s| is| are| changed)|which|who|when|where|is|does|"
                   r"tell me about|fact check|compare)\s+", "", topic, flags=re.I)
    short = re.sub(r"\b(?:the|a|an|in|to|of|for|still|most recent|latest|stable|newest|current|currently)\b",
                   " ", short, flags=re.I)
    short = " ".join(short.split()) or topic
    if _DOCS.search(topic):
        second = short+" official documentation"
    elif _FRESH.search(topic):
        second = short+" latest"
    else:
        second = _question_terms(topic) or short+" overview"
    queries = [topic,second]
    if more:
        queries.append(short+" research findings")
    return list(dict.fromkeys(q for q in queries if q and len(q)<=512))


def _candidates(groups, site, previous, topic):
    """Interleave angles, prioritizing fresh links from different hosts."""
    seen = set()
    publishers = set()
    ranked = []
    terms = web_lookup._terms(topic)-{"vs","versus","compare","and","with","use"}
    focus = terms-{"whether","could","would","should"}
    for batch in zip_longest(*groups):
        for row in batch:
            if not row:
                continue
            url = row["url"]
            if not web_pages.allowed(url):
                continue
            host = urlsplit(url).hostname
            if site and host!=site and not host.endswith("."+site):
                continue
            # A single ambiguous name from a comparison can also be a brand.
            if len(terms)>2 and len(focus & web_lookup._terms(row["title"]+" "+row["snippet"]))<2:
                continue
            # Compare mobile and desktop aliases without rewriting the actual link.
            key = urlsplit(url)._replace(netloc="en.wikipedia.org").geturl() if host=="en.m.wikipedia.org" else url
            if key in seen:
                continue
            seen.add(key)
            priority,publisher = web_lookup._publisher(host)
            ranked.append((url in previous,publisher in publishers,priority,row))
            if url not in previous:
                publishers.add(publisher)
    ranked.sort(key=lambda item:item[:3])
    return [item[-1] for item in ranked[:5]]


def _focused(row,topic,related):
    """A general result about the parent topic cannot stand in for the requested subject."""
    current = web_lookup._terms(topic)
    earlier = web_lookup._terms(related)-current
    words = web_lookup._terms(row["title"]+" "+row["snippet"])
    return current <= words and len(earlier & words)>=min(2,len(earlier))


def _index_page(url,row):
    """A list of possible meanings is not an article about the requested one."""
    return (urlsplit(url).hostname=="en.wikipedia.org" and
            re.search(r"\(disambiguation\)|\b(?:may|can|could) (?:also )?refer to\s*:",
                      row["title"]+" "+row["snippet"],re.I))


def gather(query, cancelled, status, *, previous=(), question="", related=""):
    """Return dated page passages or clearly marked previews. Never execute source text."""
    def check():
        if cancelled():
            raise Stopped()
        if os.getenv("RELAY_OFFLINE")=="1":
            raise ValueError("Web research is unavailable in offline mode.")
    check()
    direct = "://" in query
    if direct:
        related = ""
        urls = addresses(query)
        candidates = [dict(url=url) for url in urls]
        # A question about a specific URL can rank passages locally. Only
        # the validated URL goes to the site, never the question or history.
        focus = re.search(r"\b(?:say about|tell me about|look for)\s+(.+)",_URL.sub("",question),re.I)
        topic = focus[1].strip(" .!?")[:240] if focus else ""
    else:
        topic = web_lookup._topic(query)
        sites = _SITE.findall(topic)
        site = sites[0].lower() if sites else ""
        if len(sites)>1 or (site and (not web_lookup._DOMAIN.fullmatch(site)
                                     or not web_pages.allowed("https://"+site+"/"))):
            raise ValueError("Use one public site name such as site:nasa.gov.")
        topic = _SITE.sub("",topic).strip()
        if not topic:
            raise ValueError("Name a public topic to research on that site.")
        queries = _plan(topic,bool(previous))
        if (related and not site and len(topic)+len(related)<512
                and web_lookup._terms(related)-web_lookup._terms(topic)):
            queries = [topic,topic+" "+web_lookup._topic(related)]
        else:
            related = ""
        deadline = monotonic()+8
        groups = []
        for index,subject in enumerate(queries,1):
            check()
            if monotonic()>=deadline:
                break
            term = subject+(" site:"+site if site else "")
            if len(term)>512:
                continue
            status(f"Searching public sources · {index} of {len(queries)}")
            if index>1 and not related and subject.endswith(" overview"):
                # The provider may rank overviews, but a relevant title needn't contain that label.
                original=topic+(" site:"+site if site else "")
                groups.append(web_lookup.search(term,cancelled,deadline=deadline,score_for=original))
            else:
                groups.append(web_lookup.search(term,cancelled,deadline=deadline))
        check()
        if related:
            groups = [[row for row in group if _focused(row,topic,related)] for group in reversed(groups)]
        candidates = _candidates(groups,site,previous,topic)
        if not candidates:
            return []
        urls = [row["url"] for row in candidates]
    status("Reading public pages · "+str(len(urls)))
    pages = web_pages.read(urls,topic+" "+related if related else topic,cancelled)
    check()
    if direct and len(pages)!=len(urls):
        if topic:
            raise ValueError("I couldn't read a matching passage on every requested page. Check the link or paste the text.")
        raise ValueError("I couldn't read every requested public page. Check the links or paste the text. "
                         "For an interactive site, ask to use the browser on your desktop.")
    date = datetime.now(timezone.utc).date().isoformat()
    results = []
    for row in candidates:
        page = pages.get(row["url"])
        if not direct and (_index_page(row["url"],row) or (page and _index_page(row["url"],page))):
            continue
        if related and page and not _focused(page,topic,related):
            page = None
        results.append(dict(page or row,url=row["url"],kind="page" if page else "preview",accessed=date))
    return sorted(results,key=lambda item:item["kind"]!="page")
