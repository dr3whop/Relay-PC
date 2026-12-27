"""Bounded public reading for Personal. Only literal public subjects seed searches."""
from datetime import date, datetime, timedelta, timezone
from itertools import zip_longest
import os
import re
from time import monotonic
from urllib.parse import urlsplit

from model import Stopped
import academic_search
import web_lookup
import web_pages


_URL = re.compile(r"\b[a-z][a-z0-9+.-]*://[^\s<>\"']+", re.I)
_SITE = re.compile(r"(?:^|\s)site:(\S+)", re.I)
_VERSUS = re.compile(r"\s+(?:vs\.?|versus|compared (?:with|to))\s+", re.I)
_DOCS = re.compile(r"\b(?:how to|how do|docs|documentation|tutorial|software|release|version|update|supported)\b", re.I)
_FRESH = re.compile(r"\b(?:latest|newest|today|currently|this (?:week|month|year)|recent|right now|current|news)\b", re.I)
_DATED_RELEASE = re.compile(r"^today['’]s (.+\b(?:release|version)(?: of .+)?)$", re.I)
_AMTRAK_TIMETABLE = "https://www.amtrak.com/train-schedules-timetables"
_AMTRAK_TOPIC = re.compile(
    r"(?:(?:(?:current|public|official|reliable|credible) ){0,3}sources (?:about|on|for) (?:the )?)?"
    r"(?:(?:latest|current|official) )*Amtrak(?: train)? (?:timetables?|schedules?(?: and timetables?)?)", re.I)
_UPCOMING = re.compile(r"\b(?:next|upcoming)\b", re.I)
_UPCOMING_METEOR = re.compile(r"\b(?:next|upcoming) (?:(?:visible|major|observable|annual) )*meteor showers?\b", re.I)
_AFTER_DATE = re.compile(r"\bafter (\d{4}-\d{2}-\d{2}|[A-Za-z]+ \d{1,2}, \d{4})\b", re.I)
_RENDERED_PAGE = re.compile(
    r"\b(?:after (?:its |the )?javascript (?:loads|runs|finishes)|"
    r"rendered (?:page|dom|version)|(?:in|with) (?:a |the )?headless browser)\b", re.I)
_FIRST_AUTHOR = re.compile(r"\bfirst author\b", re.I)
_AUTHOR_AND_LINK = re.compile(
    r"\b(?:only|just) (?:give|return|show)(?: me)? (?:the )?(?:first )?author(?: name)? "
    r"and (?:the |a )?(?:source )?(?:link|url)[.!?]*$", re.I)


def rendered_author_reply(question, results):
    """Return a literal byline only for a request bound to one rendered URL."""
    if (len(results) != 1 or not _RENDERED_PAGE.search(question)
            or not _FIRST_AUTHOR.search(question) or not _AUTHOR_AND_LINK.search(question.strip())):
        return ""
    source = results[0]
    author = source.get("renderedAuthor", "")
    if (source.get("kind") != "page" or not isinstance(author, str)
            or not re.fullmatch(r"[\w .,'’\-]{1,120}", author) or not any(c.isalpha() for c in author)):
        return ""
    try:
        requested = addresses(question)
    except ValueError:
        return ""
    return author + " — " + source["url"] if requested == [source["url"]] else ""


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
    if release := _DATED_RELEASE.fullmatch(topic):
        # Publisher pages list the current version without a day qualifier.
        second = release[1]
    elif _DOCS.search(topic):
        second = short+" official documentation"
    elif _FRESH.search(topic):
        second = short+" latest"
    else:
        second = _question_terms(topic) or short+" overview"
    queries = [topic,second]
    if more:
        queries.append(short+" research findings")
    return list(dict.fromkeys(q for q in queries if q and len(q)<=512))


def publisher(row):
    """Identify the source organization, grouping mirrors and institutional subdomains."""
    url = row.get("url","")
    if not web_pages.allowed(url):
        return ""
    host = urlsplit(url).hostname
    # The archive hosts articles from many publishers. Count one DOI registrant
    # only once, even if it contributed articles in multiple journals.
    if host=="pmc.ncbi.nlm.nih.gov":
        if not row.get("journal") or not row.get("authors"):
            return ""
        doi = re.fullmatch(r"(10\.[0-9]{4,9})/[a-zA-Z0-9_./;()-]{1,130}",str(row.get("doi","")))
        if doi and re.fullmatch(r"PMC[1-9][0-9]{0,9}",str(row.get("pmcid",""))) and url==(
                "https://pmc.ncbi.nlm.nih.gov/articles/"+row["pmcid"]+"/"):
            return "doi:"+doi[1]
        return ""
    return web_lookup._publisher(host)[1]


def credible_publisher(row):
    """Only count substantial passages read from institutional or journal sources."""
    passage = row.get("snippet","")
    if row.get("kind")!="page" or not isinstance(passage,str) or len(passage.strip())<120 or len(passage.split())<16:
        return ""
    identity = publisher(row)
    if not identity or not web_lookup._institution(urlsplit(row["url"]).hostname):
        return ""
    page = urlsplit(row["url"])
    if re.search(r"(?:^|\.)(?:blogs?|forums?|students?|stage|staging)\.",page.hostname) or re.search(
            r"/(?:blogs?|forums?|comments?|users?|~[^/]+)(?:/|$)",page.path,re.I):
        return ""
    return identity


def publisher_groups(rows):
    """Preserve citation indexes but don't double-count repeated passages on other sites."""
    passages={}
    groups={}
    for n,row in enumerate(rows,1):
        identity=credible_publisher(row)
        if identity:
            key=" ".join(row["snippet"].lower().split())
            groups[str(n)]=passages.setdefault(key,identity)
    return groups


def _natural_question(topic):
    """Try a spoken indirect question in direct order. Keep the original search too."""
    question = re.fullmatch(r"how (.+?) (can|could|do|does|would|will) (.+)",topic,re.I)
    mechanism = re.fullmatch(r"how (?!(?:do|does|can|could|would|will) )(.+?) works?",topic,re.I)
    if mechanism and not question:
        verb = "do" if mechanism[1].lower().endswith("s") else "does"
        return f"how {verb} {mechanism[1]} work"
    if question:
        topic = " ".join((question[2],question[1],question[3]))
    else:
        topic = re.sub(r"^(?:whether|if) ","",topic,flags=re.I)
        topic = re.sub(r"^(.+?) (can|could|would|will) (.+)$",r"\2 \1 \3",topic,flags=re.I)
    return re.sub(r"\bpeople\b","humans",topic,flags=re.I)


def _papers(topic,cancelled,status,end,excluded):
    """Supplement sparse web coverage with at most two verified full-text studies."""
    # Only terms from the screened public question may enter index syntax.
    terms = web_lookup._terms(topic)-{"and","by","for","with","from","at","would","should","could","will",
                                    "whether","possible","possibility","feasibility","affect","work","effect"}
    if not 2<=len(terms)<=8 or len(topic)>240 or monotonic()>=end:
        return []
    words = list(dict.fromkeys(word for word in re.findall(r"\w+",topic) if web_lookup._terms(word)&terms))
    if not words:
        return []
    # Prefer the subject of a trailing preposition as a title anchor. Require the
    # other concepts in the title or abstract so common words can't win alone.
    anchor = words[-1] if re.search(r"\b(?:on|in|at|from) (?:the )?\w+$",topic,re.I) else words[0]
    required = web_lookup._terms(anchor)
    query = [f'TITLE:"{anchor}"']
    for word in words:
        if word==anchor:
            continue
        variants = sorted({word.lower()}|web_lookup._terms(word))
        # Include the common participle of a verb ending in a silent e.
        if re.fullmatch(r"[a-z]{3,}e",word,re.I):
            variants.append(word.lower()[:-1]+"ing")
        clause = " OR ".join(f'TITLE_ABS:"{term}"' for term in variants)
        query.append("("+clause+")" if len(variants)>1 else clause)
    status("Checking Europe PMC for independent research")
    try:
        rows = list(academic_search._search(" AND ".join(query),required,cancelled,end))
    except academic_search._CATCH:
        return []
    rows.sort(key=lambda row: -len(terms & web_lookup._terms(row["title"])))
    papers = []
    publishers = set()
    seen = set()
    for row in rows[:3]:
        if cancelled():
            raise Stopped()
        if monotonic()>=end or os.getenv("RELAY_OFFLINE")=="1":
            break
        if row["pmcid"] in seen:
            continue
        seen.add(row["pmcid"])
        try:
            paper = academic_search._paper(row,required,cancelled,end)
        except academic_search._CATCH:
            continue
        identity = credible_publisher(paper) if paper else ""
        if not identity or identity in publishers or paper["url"] in excluded:
            continue
        # Keep the shared research excerpt budget. Only the dedicated paper
        # reader includes longer evidence from each section of a single paper.
        paper["snippet"] = academic_search._excerpt([paper["snippet"]],1250)
        if len(terms & web_lookup._terms(paper["title"]+" "+paper["snippet"]))<2:
            continue
        publishers.add(identity)
        papers.append(paper)
        if len(papers)==2:
            break
    return papers


def _diverse(results):
    groups = set()
    ranked = []
    for row in results:
        row["independent"] = True
        identity = publisher(row)
        rank = 0 if credible_publisher(row) else 1 if row["kind"]=="page" else 2
        ranked.append((rank,(rank,identity) in groups,row))
        groups.add((rank,identity))
    ranked.sort(key=lambda r:r[:2])
    if sum(rank==0 and not repeat for rank,repeat,_ in ranked)>=2:
        return [row for rank,_,row in ranked if rank==0][:5]
    return [row for _,_,row in ranked[:5]]


def complete_deck_sources(query, results, cancelled, status):
    """Try once to complete a prior public topic before the deck's citation check."""
    if ("://" in query or not any(row.get("independent") for row in results)
            or len(set(publisher_groups(results).values())) >= 2):
        return results
    status("Checking for another independent source")
    sources = {row["url"]: row for row in results}
    for row in gather(query, cancelled, status, previous=set(sources), independent=True):
        if credible_publisher(row) or row["url"] not in sources:
            sources[row["url"]] = row
    return _diverse([dict(row) for row in sources.values()])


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


def _publisher_source(url, row, kind):
    return [dict(row, url=url, kind=kind, accessed=datetime.now(timezone.utc).date().isoformat())]


def _timetable_preview(cancelled, status):
    status("Finding the official Amtrak timetable preview")
    rows = web_lookup.search("Amtrak train schedules and timetables", cancelled, deadline=monotonic()+5)
    row = next((row for row in rows if row["url"] == _AMTRAK_TIMETABLE and row.get("snippet")), None)
    return _publisher_source(_AMTRAK_TIMETABLE, row, "preview") if row else []


def _meteor_since(question):
    match = _AFTER_DATE.search(question)
    if not match:
        return date.today()
    value = match[1]
    try:
        start = date.fromisoformat(value) if value[0].isdigit() else datetime.strptime(value, "%B %d, %Y").date()
        return start + timedelta(days=1)
    except (ValueError, OverflowError) as exc:
        raise ValueError("Use a valid calendar date for the next meteor shower search.") from exc


def gather(query, cancelled, status, *, previous=(), question="", related="", independent=False):
    """Return dated page passages or clearly marked previews. Never execute source text."""
    def check():
        if cancelled():
            raise Stopped()
        if os.getenv("RELAY_OFFLINE")=="1":
            raise ValueError("Web research is unavailable in offline mode.")
    check()
    direct = "://" in query
    independent = independent and not (direct or related)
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
        if not site and not related and _AMTRAK_TOPIC.fullmatch(topic):
            status("Reading the official Amtrak timetable page")
            pages = web_pages.read([_AMTRAK_TIMETABLE], "", cancelled)
            check()
            page = pages.get(_AMTRAK_TIMETABLE)
            return _publisher_source(_AMTRAK_TIMETABLE, page, "page") if page else _timetable_preview(cancelled, status)
        if not site and not related and _UPCOMING_METEOR.search(topic):
            status("Checking dated entries on the American Meteor Society calendar")
            url = web_pages.METEOR_CALENDAR
            pages = web_pages.read([url], "", cancelled, meteor_since=_meteor_since(question or topic))
            check()
            page = pages.get(url)
            return _publisher_source(url, page, "page") if page else []
        queries = _plan(topic,bool(previous))
        independent = independent and not (site or re.search(r'["():]|\bOR\b|(?:^|\s)[+-]',topic))
        if independent:
            natural = _natural_question(topic)
            if natural!=topic and len(natural)<=512 and len(queries)==2:
                queries[1] = natural
                topic = natural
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
        if not candidates and not independent:
            return []
        urls = [row["url"] for row in candidates]
    if urls:
        status("Reading public pages · "+str(len(urls)))
    render_only = direct and bool(_RENDERED_PAGE.search(question))
    options = {"render_only": True} if render_only else {}
    if direct and not render_only and urls == [web_pages.METEOR_CALENDAR] and _UPCOMING.search(question):
        options["meteor_since"] = _meteor_since(question)
    pages = web_pages.read(urls,topic+" "+related if related else topic,cancelled,**options) if urls else {}
    check()
    if direct and len(pages)!=len(urls):
        if render_only:
            raise ValueError("I couldn't verify the browser-rendered public page. Paste the rendered text or attach a screenshot.")
        if urls == [_AMTRAK_TIMETABLE] and (preview := _timetable_preview(cancelled, status)):
            return preview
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
    if independent:
        if len(set(publisher_groups(results).values()))<2 and not (_FRESH.search(topic) or _DOCS.search(topic)):
            results.extend(_papers(topic,cancelled,status,min(deadline+6,monotonic()+5),set(urls)|set(previous)))
            check()
        return _diverse(results)
    return sorted(results,key=lambda item:item["kind"]!="page")
