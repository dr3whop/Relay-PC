"""Find a published research article and read the open full text, never a search preview."""
from datetime import date, datetime, timezone
import json
import os
import re
from time import monotonic
from urllib.parse import urlencode
from xml.etree import ElementTree

from model import Stopped
import web_lookup
import web_pages


_INDEX = "https://www.ebi.ac.uk/europepmc/webservices/rest/search?"
_ARCHIVE = "https://pmc-oa-opendata.s3.amazonaws.com/"
_BINARY = ("binary/octet-stream","application/octet-stream")
_FILTERS = (' AND OPEN_ACCESS:Y AND SRC:MED AND PUB_TYPE:"journal article"'
            ' AND NOT (PUB_TYPE:"review" OR PUB_TYPE:"preprint" OR PUB_TYPE:"retracted publication")')
_NO_MATCH = ("I couldn't verify a matching open research paper in Europe PMC. "
             "Try a shorter subject or provide a link to the paper.")
_NO_BODY = ("I found a possible paper but couldn't verify and read its full text. "
            "Try again or provide a public link to the paper.")
_UNAVAILABLE = "I couldn't search Europe PMC for a paper. Try again later or provide a public link."
_CATCH = (KeyError,TypeError,ValueError,RecursionError,ElementTree.ParseError)


def _get(url,types,cancelled,end):
    """Only generated index queries and archive IDs reach the shared pinned HTTPS reader."""
    def fetch(target,remaining):
        return web_pages._get(target,remaining,types)[0]
    rows = web_pages._bounded([url],fetch,cancelled,min(end,monotonic()+5))
    if not rows:
        raise ValueError()
    return rows[url]


def _search(expression,terms,cancelled,end):
    params = dict(query=expression+_FILTERS,format="json",pageSize=15)
    text = _get(_INDEX+urlencode(params),("application/json",),cancelled,end)
    rows = json.loads(text)["resultList"]["result"]
    if not isinstance(rows,list):
        raise ValueError()
    for row in rows[:15]:
        if not isinstance(row,dict):
            continue
        try:
            labels = {label.strip().lower() for label in row["pubType"].split(";")}
            if (row["source"]!="MED" or row["isOpenAccess"]!="Y"
                    or not {"journal article","research-article"}<=labels
                    or labels & {"preprint","review","retracted publication","published erratum"}
                    or not re.fullmatch(r"PMC[1-9][0-9]{0,9}",row["pmcid"])
                    or not re.fullmatch(r"10\.[0-9]{4,9}/[a-zA-Z0-9_./;()-]{1,130}",row["doi"])
                    or date.fromisoformat(row["firstPublicationDate"])>date.today()
                    or not terms<=web_lookup._terms(web_lookup._plain(row["title"],300))):
                continue
        except (KeyError,TypeError,ValueError,AttributeError):
            continue
        yield row


def _text(node):
    if node is None:
        return ""
    text = "".join(node.itertext()).replace("<"," less than ").replace(">"," greater than ")
    return web_pages._clean(text)


def _excerpt(paragraphs,limit):
    text = " ".join(paragraphs)
    if len(text)<=limit:
        return text
    cut = max((m.start() for m in re.finditer(r"[.?!] (?=[A-Z])",text[:limit])),default=0)
    return text[:cut+1] if cut>limit//2 else text[:limit-2].rsplit(" ",1)[0]+" …"


def _evidence(body,abstract,terms):
    """Read the article body, excluding figures, tables, references and supplementary files."""
    groups = {"Methods":[],"Results":[],"Discussion":[],"Other":[]}
    for section in body.findall("sec"):
        heading = section.get("sec-type","")+" "+_text(section.find("title"))
        if re.search(r"results?|findings?",heading,re.I):
            group = "Results"
        elif re.search(r"discuss|conclu|interpret",heading,re.I):
            group = "Discussion"
        elif re.search(r"method|experimental|materials",heading,re.I):
            group = "Methods"
        elif re.search(r"introduc|background|references|acknowledg|availability|funding",heading,re.I):
            continue
        else:
            group = "Other"
        for part in section.iter("sec"):
            for p in part.findall("p"):
                text = _text(p)
                if len(text)>=60:
                    groups[group].append(text)
    passages = [p for paragraphs in groups.values() for p in paragraphs]
    if (len(passages)<2 or sum(map(len,passages))<650
            or not terms<=web_lookup._terms(" ".join(passages))):
        return ""
    # Some journals use descriptive section titles instead of "Results".
    findings = groups["Results"] or groups["Other"]
    closing = groups["Discussion"]
    if sum(map(len,findings+closing))<350:
        return ""
    # Reserve room for later findings even if the first paragraph is long.
    results = _excerpt(findings,1550)
    if len(findings)>1 and sum(map(len,findings))>1550:
        results = _excerpt(findings[:1],550)+" … "+_excerpt(findings[-1:],990)
    sections = [
        ("Abstract",_excerpt([_text(p) for p in abstract.iter("p")],1150)),
        ("Methods",_excerpt(groups["Methods"],650)),
        ("Results" if groups["Results"] else "Body",results),
        ("Discussion",_excerpt(closing[-1:],1050)),
    ]
    return "\n".join(f"{name} — {text}" for name,text in sections if text)


def _paper(row,terms,cancelled,end):
    pmcid = row["pmcid"]
    # Never follow links or arbitrary object keys returned in public metadata.
    key = pmcid+".1"
    base = _ARCHIVE+key+"/"+key
    info = json.loads(_get(base+".json",("application/json",)+_BINARY,cancelled,end))
    if (info["pmcid"]!=pmcid or info["doi"]!=row["doi"] or info["is_retracted"] is not False
            or info["is_pmc_openaccess"] is not True or info["is_manuscript"] is not False):
        return None
    raw = _get(base+".xml",("application/xml","text/xml")+_BINARY,cancelled,end)
    # JATS can include a public DTD reference. Never expand embedded declarations.
    if "<!ENTITY" in raw or "\x00" in raw or "\ufffd" in raw:
        return None
    article = ElementTree.fromstring(raw)
    meta = article.find("front/article-meta")
    body = article.find("body")
    if (article.tag!="article" or article.get("article-type")!="research-article"
            or meta is None or body is None or meta.find("abstract") is None
            or meta.find("history/date[@date-type='accepted']") is None
            or meta.findtext("article-id[@pub-id-type='pmcid']")!=pmcid
            or meta.findtext("article-id[@pub-id-type='doi']")!=row["doi"]):
        return None
    title = _text(meta.find("title-group/article-title"))[:300]
    journal = _text(article.find("front/journal-meta/journal-title-group/journal-title"))[:150]
    authors = web_lookup._plain(row["authorString"],250)
    if len(authors)>240:
        authors = authors.split(",")[0][:220]+" et al."
    year = row["firstPublicationDate"][:4]
    if not authors or not journal or not terms<=web_lookup._terms(title):
        return None
    evidence = _evidence(body,meta.find("abstract"),terms)
    if not evidence:
        return None
    citation = f"{authors} {journal} ({year}). DOI {row['doi']}."
    if info.get("license_code"):
        citation += " License "+web_lookup._plain(info["license_code"],28)+"."
    return dict(title=title,url=f"https://pmc.ncbi.nlm.nih.gov/articles/{pmcid}/",
                snippet=citation+"\n"+evidence,kind="page",authors=authors,journal=journal,
                doi=row["doi"],year=year,pmcid=pmcid,accessed=datetime.now(timezone.utc).date().isoformat())


def gather(query,cancelled,status):
    """Return one checked full-text source or explain why no paper could be read."""
    def check():
        if cancelled():
            raise Stopped()
        if os.getenv("RELAY_OFFLINE")=="1":
            raise ValueError("Research papers are unavailable in offline mode.")
    check()
    topic = web_lookup._topic(query)
    words = re.findall(r"\w+",topic)
    terms = web_lookup._terms(topic)-{"and","or","from","with","between","their","our","its","by"}
    if not terms or len(terms)>12 or len(topic)>240 or ":" in topic:
        raise ValueError("Name a short public subject to search for a paper.")
    # Quoted alphanumeric words keep user syntax out of the search operators.
    expressions = ['TITLE:"'+" ".join(words)+'"']
    if len(terms)>1:
        expressions.append(" AND ".join(f'TITLE:"{w}"' for w in dict.fromkeys(words)
                                        if web_lookup._terms(w)&terms))
    status("Searching Europe PMC for an open research paper")
    end = monotonic()+16
    seen = set()
    for expression in expressions:
        check()
        try:
            rows = list(_search(expression,terms,cancelled,end))
        except _CATCH:
            check()
            raise ValueError(_NO_BODY if seen else _UNAVAILABLE) from None
        for row in rows:
            check()
            if row["pmcid"] in seen:
                continue
            seen.add(row["pmcid"])
            status("Reading the paper from PubMed Central")
            try:
                paper = _paper(row,terms,cancelled,end)
            except _CATCH:
                paper = None
            check()
            if paper:
                return [paper]
            if len(seen)>=3 or monotonic()>=end:
                raise ValueError(_NO_BODY)
    check()
    raise ValueError(_NO_BODY if seen else _NO_MATCH)
