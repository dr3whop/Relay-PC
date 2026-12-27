"""Place credited pictures and grounded exhibits in editable research decks."""
from dataclasses import dataclass
from decimal import Decimal
import re

from desk import check, slide_sections
from presentation_export import omit_invalid_charts, _body_size, _cover, _fits, _picture_text, parse
from web_research import credible_publisher


def allow(prompt, kind):
    """Opt-outs limit enrichment. They never authorize a lookup."""
    media = "photos?|pictures?|images?|photographs?|illustrations?" if kind=="picture" else "charts?|graphs?|plots?|diagrams?"
    if kind=="picture" and re.search(
            r"\b(?:(?:use |from |rely on )?(?:just|only) (?:\w+ ){0,5}(?:sources?|research|material|findings|links?|pages?|files?)"
            r"|(?:sources?|research|material|findings|links?|pages?|files?) only"
            r"|(?:no|avoid|without|don['’]t|never|do not) (?:\w+ ){0,6}(?:lookups?|search\w*|brows\w*|fetch\w*|downloads?|sources?|internet|online|web))\b",
            prompt,re.I):
        return False
    return not re.search(
        r"\b(?:text|words|bullets?)[ -]only\b|\bonly (?:text|words|bullets?)\b|"
        r"\b(?:no|omit|skip|avoid|without|exclude|never|don['’]t|do not|leave out|remove) "
        r"(?:(?!but\b)[\w'’-]+[ ,]+){0,10}(?:visuals?|graphics?|"+media+r")\b",prompt,re.I)


_NUMBER = r"(?:0|[1-9]\d{0,7})(?:\.\d{1,4})?"
_RANGE = re.compile(
    rf"(?<![\w.,/+−–-])({_NUMBER})(?:\s*[-–—]\s*|\s+to\s+)({_NUMBER})(?:\s*|[-‑])"
    r"(seconds?|minutes?|hours?|days?|weeks?|months?|years?|kilometers?|meters?|kilograms?|"
    r"liters?|miles?|tons?|km|kg|mm|cm|kWh|MW|percent|%)(?![\w/])",re.I)


@dataclass(frozen=True)
class Range:
    number: int
    low: str
    high: str
    units: str
    excerpt: str

    def exhibit(self):
        return f"Chart: Reported range ({self.units}) | Lower bound={self.low} | Upper bound={self.high}"

    def matches(self, text):
        return any(m.groups()[:2]==(self.low,self.high) and
                    m[3].lower().rstrip("s")==self.units.lower().rstrip("s")
                    for m in _RANGE.finditer(text))


def _ranges(sources):
    for n,row in enumerate(sources,1):
        if not credible_publisher(row):
            continue
        passage=" ".join(row["snippet"].split())
        for match in _RANGE.finditer(passage):
            a,b,unit=match.groups()
            if Decimal(a)>=Decimal(b) or (unit.lower() in ("percent","%") and Decimal(b)>100):
                continue
            if re.search(r"(?:[-−]|minus)\s*$",passage[:match.start()],re.I):
                continue
            yield Range(n,a,b,unit,match[0])


def guide(prompt, sources, photos):
    instructions=""
    if photos:
        instructions+="\nReserve a text cover with a single short subtitle. Relay adds the credited photograph."
    if allow(prompt,"chart"):
        value=next(_ranges(sources),None)
        if value:
            instructions+=(f"\nOn one separate text slide, explain what [{value.number}] measured. "
                           f"Include the exact range {value.excerpt} and [{value.number}] in one short point. "
                           "Name the population or context in the title. Relay adds the editable range chart. "
                           "Explain in notes how to interpret these bounds. Discuss this range on one "
                           "slide only. Do not extrapolate.")
        else:
            instructions+="\nGroup two to four related ideas as short sibling points on a text slide."
    return instructions+("\nNever create a numerical chart from estimates or use unrelated quantities as a series. "
                         "Keep every table entry grounded in the excerpts. Omit missing stages, outcomes "
                         "and mechanisms rather than filling gaps in a pattern.")


def _insert(part, exhibit):
    before, _, after=part.partition("\n")
    return before+"\n"+exhibit+("\n"+after if after else "")


def _available(page):
    return not (page.chart or page.table or page.picture or page.diagram or page.takeaways)


def _supported_chart(chart, part, rows, figures):
    if rows:
        return (dict(zip(chart[2], map(Decimal, map(str, chart[3]))))
                == {label: Decimal(value) for label,value in rows})
    return any(chart == parse("Range\n"+figure.exhibit()).chart and figure.matches(part)
               and f"[{figure.number}]" in part for figure in figures)


def _add_chart(parts, pages, figures, rows, log, omitted):
    if any(p.chart for p in pages):
        return
    free=[i for i,p in enumerate(pages) if i and (rows or i not in omitted) and _available(p)]
    if rows and free:
        i=free[0]
        parts[i]=_insert(parts[i],"Chart: Supplied values | "+" | ".join(k+"="+v for k,v in rows))
        return
    for figure in figures:
        for i in free:
            page=pages[i]
            if f"[{figure.number}]" not in parts[i] or not figure.matches(parts[i]):
                continue
            # Keep the claim visible. Preserve additional points as presenter cues.
            points=list(page.points)
            lead=next((p for p in points if figure.matches(p)),points[0] if points else "")
            if lead:
                points.remove(lead)
                if figure.matches(lead) and f"[{figure.number}]" not in lead:
                    lead+=f" [{figure.number}]"
            notes=[*points,*page.notes,f"Chart data [{figure.number}] · {figure.excerpt} (range endpoints)."]
            parts[i]="\n".join([page.title,*(["- "+lead] if lead else []),figure.exhibit(),
                                *("Notes: "+note for note in notes)])
            log("Added a native chart from a cited measurement.")
            return
    for i in free:
        points=pages[i].points
        if 2<=len(points)<=4 and all(len(s)<=48 for s in points):
            parts[i]=_insert(parts[i],"Diagram: concepts")
            log("No comparable values on a cited slide. Added an editable concept diagram.")
            return
    log("No suitable comparisons for an automatic chart.")


def _fits_picture(page, cover):
    title, body = _picture_text(cover)
    try:
        _fits([page.title], title[2], title[3], 52 if cover else 35, 24)
        _body_size(page.points, body[2], body[3], 23, len(page.points) > 1,
                   16 if len(page.points) <= 4 else 8)
    except ValueError:
        return False
    return True


def arrange(text,prompt,sources,photos,rows,log):
    """Use the existing slide count. Public pictures never enter the model's attachment namespace."""
    parts=slide_sections(text)
    charts_allowed=allow(prompt,"chart")
    omitted=set()
    if charts_allowed:
        figures=tuple(_ranges(sources))
        for i,part in enumerate(parts):
            parts[i],removed=omit_invalid_charts(part, lambda chart: _supported_chart(chart,part,rows,figures))
            if removed:
                omitted.add(i)
                log(f"Skipped invalid or unsupported chart data on slide {i+1}.")
    pages=[parse(part) for part in parts]
    if charts_allowed:
        _add_chart(parts,pages,figures,rows,log,omitted)
    else:
        check(not any(p.chart or p.diagram for p in pages), "Omit charts and diagrams as requested.")
    if not photos or not allow(prompt,"picture"):
        return "\n---\n".join(parts),()
    used=[]
    arranged = [parse(part) for part in parts]
    free=[i for i,page in enumerate(arranged) if _available(page) and
          _fits_picture(page,_cover(page,i+1,len(parts)))]
    for photo in sorted(photos,key=lambda p:abs(p.width/p.height-.91)):
        if not free:
            break
        words=set(re.findall(r"\w{4,}",photo.alt.lower()))
        i=0 if 0 in free else max(free,key=lambda j:len(words.intersection(re.findall(r"\w{4,}",parts[j].lower()))))
        free.remove(i)
        used.append(photo)
        credit=(f"Photo · {photo.alt} · {photo.credit} · {photo.url} · "
                f"{photo.license} · {photo.license_url} · Resized for this slide.")
        parts[i]=_insert(parts[i],f"Picture: {len(used)} | {photo.alt}")+"\nNotes: "+credit
    if used:
        log(f"Placed {len(used)} credited public picture(s) in the presentation.")
    return "\n---\n".join(parts),tuple(used)
