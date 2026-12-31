"""Editable PowerPoint output from bounded, line-oriented Relay drafts.

Only values, never paths, expressions, URLs to fetch or arbitrary markup, are
accepted as exhibit instructions. Preserve the original title/points format.
"""
from dataclasses import dataclass, field
from decimal import Decimal
from io import BytesIO
import json
import re
from unicodedata import category, east_asian_width

from pptx import Presentation
from pptx.chart.data import CategoryChartData
from pptx.dml.color import RGBColor
from pptx.enum.chart import XL_CHART_TYPE, XL_LABEL_POSITION
from pptx.enum.shapes import MSO_CONNECTOR, MSO_SHAPE_TYPE
from pptx.enum.text import MSO_ANCHOR, MSO_AUTO_SIZE, PP_ALIGN
from pptx.oxml.xmlchemy import OxmlElement
from pptx.util import Inches, Pt

from desk import check, slide_sections
from web_pages import allowed as public_link


def supplied_series(prompt):
    """Recognize one compact, unambiguous list of plain label/value pairs, independent of intent."""
    pair = re.compile(r"(?<![\w.-])([^\W\d_]\w{0,24})(?:\s*[=:]\s*|\s+)(-?(?:0|[1-9]\d{0,8})(?:\.\d{1,5})?)(?![\w%]|\.\d|,\d)")
    sep = r"(?:\s*[,;]\s*(?:and\s+)?|\s+and\s+)"
    groups, end = [], None
    for match in pair.finditer(prompt):
        if end is None or not re.fullmatch(sep, prompt[end:match.start()],re.I):
            groups.append([])
        groups[-1].append(match.groups())
        end=match.end()
    groups=[g for g in groups if len(g)>=3]
    if len(groups)!=1:
        return ()
    rows = groups[0]
    if not 3 <= len(rows) <= 8 or len({name.casefold() for name,_ in rows}) != len(rows):
        return ()
    return tuple(rows)


def series_guide(rows):
    values = [(name,Decimal(value)) for name,value in rows]
    highest = max(v for _,v in values)
    lowest = min(v for _,v in values)
    return ("\nSupplied values: "+" | ".join(f"{k}={v}" for k,v in values)
            +". Highest: "+", ".join(k for k,v in values if v==highest)
            +". Lowest: "+", ".join(k for k,v in values if v==lowest)
            +f". Sum if additive: {sum(v for _,v in values)}. "
            "Use data_column or data_line for the full series. Put only the measure title in exhibit. "
            +("Use data_table for the same rows with one exhibit string containing the two headings "
              "separated by |. " if len(rows)<=4 else "")
            +"Relay fills in the values. Reserve other layouts for subsets or different material.")


def schema(count, pictures, rows=()):
    """Give the writer a separate place for each audience and presenter decision."""
    choices = ["table","column","line"] + (["picture"] if pictures else []) + ["text", "takeaways"]
    if rows:
        choices = ["data_column","data_line"] + (["data_table"] if len(rows)<=4 else []) + [
            "custom_"+key if key in ("column","line","table") else key for key in choices]
    fields = dict(title=dict(type="string"), layout=dict(type="string",enum=choices),
                  points=dict(type="array",items=dict(type="string"),maxItems=4),
                  exhibit=dict(type="array",items=dict(type="string"),maxItems=5),
                  notes=dict(type="string"))
    slide = dict(type="object", properties=fields, required=list(fields), additionalProperties=False)
    slides = dict(type="array", items=slide, minItems=count or 1, maxItems=count or 30)
    return dict(type="json_schema",json_schema=dict(name="presentation",strict=True,schema=dict(
        type="object",properties={"slides":slides},required=["slides"],additionalProperties=False)))


GUIDE = """Build a JSON presentation for the audience. Each slide has a short title, layout,
points for the audience, exhibit data and speaker notes. Respect the requested slide count.
For a talk, open with a title and a single subtitle. Set up a concrete question, develop the
evidence, then close with an answer. Limit each point to twelve words. Avoid generic slogans.
Choose layout by meaning. Text uses an empty exhibit. When an executive summary or
takeaways slide is requested, use takeaways for one content slide within the requested
count. Give it a short title, one to four evidence-based points and an empty exhibit.
Use a table for at least one useful comparison when possible. Table exhibit strings
are pipe-separated rows, header first,
2-3 columns, up to 4 data rows, headers under 18 characters, cells under 35.
For column comparisons or line trends with known values only, use one exhibit string
formatted as measure (units) | label=number | label=number with no chart prefix.
For a picture use one exhibit string formatted as image_number | descriptive alt text.
Use only relevant supplied pictures. Never invent numbers, links or picture references.
Use at most one short point alongside an exhibit. For each slide, write two conversational
sentences in notes that support the visible slide, unless asked to omit notes.
Preserve each stage's dates, milestones and any condition that must be met before it starts.
When the request calls for supplied resource links, copy each relevant URL exactly in that
slide's notes. Cite verified numbered sources as [1] only when numbered evidence is supplied.
Use plain strings, no format prefixes, Markdown or separator lines. Relay builds the file.
For a requested table and chart, use two separate slides with the same complete set of values.
Example shapes only: "layout":"table","exhibit":["Group | Count","A | 5","B | 3"]
or "layout":"column","exhibit":["Count | A=5 | B=3"]. A text slide uses "exhibit":[].
Copy the user's values exactly in digits. Do not add unsupported totals, dates or causal claims."""


def from_plan(raw, count, pictures, rows=(), *, recover_charts=False):
    """Translate constrained output into the same inspectable, editable draft as other writers."""
    obj = json.loads(raw)
    check(isinstance(obj,dict) and isinstance(obj.get("slides"),list) and
          1 <= len(obj["slides"]) <= 30 and (not count or len(obj["slides"]) == count),
          "Check the requested number of slides.")
    result = []
    for row in obj["slides"]:
        check(isinstance(row,dict) and set(row)=={"title","layout","points","exhibit","notes"},
              "Check the slide plan.")
        title, layout, points, data, notes = (row[k] for k in ("title","layout","points","exhibit","notes"))
        check(isinstance(points,list) and isinstance(data,list) and len(points)<=4 and len(data)<=5
              and all(isinstance(v,str) for v in [title,layout,notes,*points,*data]), "Check the slide fields.")
        if layout in ("data_column","data_line","data_table"):
            check(rows and data, "Supply the exhibit heading.")
            layout=layout[5:]
            if layout=="table":
                heading=data[0].strip("|").split("|")
                check(len(rows)<=4 and len(heading)>=2, "Use two table headings.")
                data=["|".join(heading[:2]),*(k+" | "+v for k,v in rows)]
            else:
                data=[" | ".join([data[0].split("|")[0].strip(),*(k+"="+v for k,v in rows)])]
        elif rows and layout in ("custom_column","custom_line","custom_table"):
            layout=layout[7:]
        if layout in ("table","text"):
            data=[line for value in data for line in value.splitlines() if line.strip()]
        if layout=="text" and len(data)>1 and all(line.count("|")==data[0].count("|") in (1,2)
                                                   for line in data):
            layout="table"
        if layout=="text" and len(data)==1 and data[0].count("=")>=2 and "|" in data[0]:
            layout="column"
        check(title.strip() and all(v.strip() and v.strip()!="---" and len(v.splitlines())==1
                                        for v in [title,*points,*data]), "Use single-line slide elements.")
        if not result and len(obj["slides"])>1 and layout in ("text","picture") and len(points)>1:
            notes=" ".join([*(p if p.endswith((".","!","?")) else p+"." for p in points[1:]),notes])
            points=points[:1]
        lines = [title, *("- "+p for p in points)]
        if layout=="table" and len(data)>1:
            lines.append("Table: "+data[0])
            lines.extend("Row: "+s for s in data[1:])
        elif layout == "takeaways":
            check(points and not data, "Use one to four points and no exhibit on the takeaway slide.")
            lines.append("Layout: takeaways")
        elif layout in ("column","line") and (recover_charts or len(data)==1 and "|" in data[0]):
            # Keep the proposed data for the cited-draft recovery pass. The
            # strict parser still validates every chart that reaches export.
            lines.append(("Chart: " if layout=="column" else "Trend: ")+" | ".join(data))
        elif layout=="picture" and len(data)==1 and "|" in data[0]:
            check(pictures, "Choose an attached image.")
            lines.append("Picture: "+data[0])
        else:
            check(layout=="text", "Check the exhibit layout and data.")
            # Text-only slides may contain an unused visual suggestion. It
            # cannot bind an attachment or create a new exhibit.
        if notes.strip():
            lines.append("Notes: "+" ".join(notes.split()))
        result.append("\n".join(lines))
    return "\n---\n".join(result)


@dataclass
class Slide:
    title: str
    points: list = field(default_factory=list)
    notes: list = field(default_factory=list)
    references: list = field(default_factory=list)
    reference_links: dict = field(default_factory=dict)
    footer: str = ""
    footer_links: dict = field(default_factory=dict)
    supplied_links: dict = field(default_factory=dict)
    picture: int = 0
    alt: str = ""
    table: list = field(default_factory=list)
    chart: tuple = ()
    diagram: str = ""
    takeaways: bool = False


def _wording(line):
    line = re.sub(r"^#{1,6}\s*|^(?:[-*•]|\d+[.)])\s+", "", line.strip())
    return re.sub(r"\*\*([^*]+)\*\*", r"\1", line).strip()


def _series(kind, value):
    title, *pairs = (s.strip() for s in value.split("|"))
    check(2 <= len(pairs) <= 8, "Use two to eight labeled values per slide chart.")
    labels, numbers = [], []
    for pair in pairs:
        label, _, number = pair.rpartition("=")
        labels.append(label.strip())
        check(re.fullmatch(r"-?(?:0|[1-9]\d*)(?:\.\d+)?", number.strip())
              and len(number.strip()) <= 15, "Use plain numbers in slide charts, with units in the heading.")
        numbers.append(float(number))
    # Embedded workbooks must never interpret chart labels as URLs or formulas.
    check(len(set(labels)) == len(labels) and all(
        s and len(s) <= limit and not re.search(r"^(?:[=+@\-]|[a-z]+:|\\\\)|://", s, re.I)
        for s, limit in [(title, 55), *((s, 26) for s in labels)]),
        "Use short, distinct chart labels without links or formulas.")
    return kind, title, labels, numbers


def omit_invalid_charts(part, supported):
    """Remove malformed exhibit lines from generated slides, keeping cited references."""
    title, *body = part.splitlines()
    kept, citations = [title], set()
    speaking = removed = False
    for raw in body:
        line = _wording(raw)
        key, sep, value = line.partition(":")
        key = key.strip().lower()
        if sep and key in ("notes", "speaker notes", "presenter notes"):
            speaking = True
        if sep and key in ("chart", "trend") and ("|" in value or not speaking):
            try:
                chart = _series(key, value)
            except ValueError:
                chart = None
            if chart is None or not supported(chart):
                removed = True
                citations.update(re.findall(r"\[\d{1,2}\]", value))
                continue
        kept.append(raw)
    if citations:
        kept.append("Notes: Source references from omitted chart " + " ".join(sorted(citations)))
    return "\n".join(kept), removed


def parse(part, pictures=(), sources=()):
    lines = [_wording(x) for x in part.splitlines() if x.strip()]
    check(lines and lines[0], "Give every slide a title.")
    page = Slide(lines[0])
    speaking = False
    for i,line in enumerate(lines[1:],1):
        if not line:
            continue
        key, sep, value = line.partition(":")
        key, value = key.strip().lower(), value.strip()
        if line.startswith("Sources · "):
            page.footer = line
        elif sep and key in ("notes", "speaker notes", "presenter notes"):
            speaking = True
            if value:
                page.notes.append(value)
        elif not speaking and key == "layout" and value.casefold() == "takeaways":
            page.takeaways = True
        elif not speaking and key == "diagram" and value.casefold() == "concepts":
            check(not page.diagram, "Use one concept diagram per slide.")
            page.diagram = "concepts"
        elif (not speaking and "|" in line and i+1 < len(lines)
              and re.fullmatch(r"\|?\s*:?-{3,}:?\s*(?:\|\s*:?-{3,}:?\s*)+\|?",lines[i+1])):
            # Markdown tables also occur in edited drafts and fallback writers.
            page.table.append([cell.strip() for cell in line.strip("|").split("|")])
        elif page.table and re.fullmatch(r"[ :|\-]+",line) and "|" in line:
            continue
        elif page.table and "|" in line and not speaking and key!="row":
            page.table.append([cell.strip() for cell in line.strip("|").split("|")])
        elif sep and key == "picture" and "|" in value:
            number, _, alt = value.partition("|")
            check(number.strip() in ("1","2","3","4") and int(number) <= len(pictures),
                  "Choose a picture attached to this presentation.")
            check(not page.picture, "Use only one picture on a slide.")
            page.picture = int(number)
            page.alt = alt.strip()[:300] or getattr(pictures[page.picture-1], "alt", "")
        elif sep and key in ("table", "row") and "|" in value:
            check((key == "table") == (not page.table), "Use a single table heading before the rows.")
            page.table.append([c.strip() for c in value.strip("|").split("|")])
        elif sep and key in ("chart", "trend") and "|" in value:
            check(not page.chart, "Use one chart per slide.")
            page.chart = _series(key, value)
        elif speaking:
            page.notes.append(line)
        else:
            page.points.append(line)
    check(sum(map(bool, (page.picture, page.chart, page.table, page.diagram))) <= 1,
          "Use one picture, chart, table or diagram per slide.")
    if page.takeaways:
        check(1 <= len(page.points) <= 4 and not (page.picture or page.chart or page.table or page.diagram),
              "Use one to four points and no exhibit on the takeaway slide.")
    if page.diagram:
        check(2 <= len(page.points) <= 4 and all(len(p) <= 48 for p in page.points),
              "Use two to four concepts of up to 48 characters each.")
    if page.table:
        cols = len(page.table[0])
        check(2 <= len(page.table) <= 5 and 2 <= cols <= 3 and all(
            len(row) == cols and all(len(cell) <= 56 for cell in row) for row in page.table),
            "Use a heading and up to four short rows, each with two or three columns.")
    refs = set(re.findall(r"\[(\d{1,2})\]", part))
    for n, source in enumerate(sources, 1):
        if str(n) in refs:
            url = source["url"]
            line = f"[{n}] {source['title']} — {url}"
            page.references.append(line)
            if public_link(url):
                page.reference_links[line] = url
    # When a writer returned prose, keep the first complete sentence visible.
    # Preserve its supporting detail and citations in Presenter View.
    if len(page.points) == 1 and len(page.points[0]) > 160:
        lead, *detail = re.split(r"(?<=[.!?])\s+(?=[A-Z])", page.points[0], maxsplit=1)
        if detail and len(lead) <= 160:
            page.points = [lead]
            page.notes = detail + page.notes
    # Never silently drop a point to make room for a full-width exhibit.
    if page.table and page.points == page.table[0]:
        page.points = []
    if (page.chart or page.table) and len(page.points) > 1:
        page.notes = page.points[1:] + page.notes
        page.points = page.points[:1]
    return page


INK, TEAL, DARK, LIGHT, PAPER = "152D3B", "006E68", "102C37", "97E4D4", "F6F9F8"
FONT = "Arial"
rgb = RGBColor.from_string


def _font(p, size, color, bold=False):
    p.font.name = FONT
    p.font.size = Pt(size)
    p.font.color.rgb = rgb(color)
    p.font.bold = bold


def _bullet(p, indent=24):
    pr = p._p.get_or_add_pPr()
    pr.set("marL", str(Pt(indent)))
    pr.set("indent", str(Pt(-indent)))
    mark = OxmlElement("a:buChar")
    mark.set("char", "•")
    pr.insert_element_before(mark, "a:defRPr", "a:extLst")


def _glyph_width(char):
    if category(char) in ("Mn", "Me", "Cf"):
        return 0
    if east_asian_width(char) in ("W", "F"):
        return 1.08
    if char in "MW@%&":
        return 1.0
    if char in " ilI.,:;!'|":
        return .42
    return .76 if char.isupper() else .65


def _wrapped_lines(text, capacity):
    lines, used, spacing = 1, 0, 0
    for token in re.findall(r"\s+|\S+", text):
        if token.isspace():
            spacing = sum(4 * .42 if char == "\t" else .42 for char in token)
            continue
        widths = [_glyph_width(char) for char in token]
        width = sum(widths)
        if used and used + spacing + width > capacity:
            lines, used = lines + 1, 0
        if width <= capacity:
            used += width + (spacing if used else 0)
            continue
        for glyph in widths:
            if used and used + glyph > capacity:
                lines, used = lines + 1, 0
            used += glyph
    return lines


def _fits(strings, w, h, maximum, minimum=18, gap=0):
    # Use glyph estimates and reserve space for font substitutions and line spacing.
    spacing = max(0, len(strings)-1) * gap
    for size in range(maximum, minimum-1, -1):
        lines = sum(_wrapped_lines(s, w*72/size) for s in strings)
        if lines*size*1.23 + spacing <= h*72:
            return size
    raise ValueError("This slide is too crowded. Move detail to Notes or split it into more slides.")


def _cover(page, n, total):
    return n == 1 and total > 1 and not (page.table or page.chart or page.takeaways) and len(page.points) <= 1


def _picture_text(cover):
    if cover:
        return (.72,.55,5.4,3.8), (.72,4.59,5.4,1.46)
    return (.72,.25,11.9,1.33), (7.7,1.76,4.9,4.95)


def _body_size(points, w, h, maximum, bullets, gap):
    return _fits(points, w-(.35 if bullets else 0), h, maximum, gap=gap)


def _box(slide, role, rect, strings, size, color, *, bold=False, bullets=False, gap=0,
         align=PP_ALIGN.LEFT, anchor=MSO_ANCHOR.MIDDLE):
    shape = slide.shapes.add_textbox(*(Inches(x) for x in rect))
    shape.name = role
    if role == "Title":
        ph = OxmlElement("p:ph")
        ph.set("type", "title")
        shape._element.nvSpPr.nvPr.append(ph)
    frame = shape.text_frame
    frame.word_wrap = True
    frame.auto_size = MSO_AUTO_SIZE.NONE
    frame.vertical_anchor = anchor
    frame.margin_left = frame.margin_right = frame.margin_top = frame.margin_bottom = 0
    for i, line in enumerate(strings):
        p = frame.add_paragraph() if i else frame.paragraphs[0]
        p.text = line
        p.alignment = align
        p.line_spacing = 1.06
        p.space_before = Pt(gap if i else 0)
        p.space_after = Pt(0)
        if bullets:
            _bullet(p)
        _font(p, size, color, bold)
    return shape


_LINKED_SOURCES_VERSION = "Relay-linked-sources-1"
_CITATION_MARKER = re.compile(r"\[\d{1,2}\]")
_FOOTER_MARKER = re.compile(r"\[(?:L)?\d{1,2}\]")


def _citation_footers(pages, sources):
    # Index unused verified sources on the final slide without assigning
    # a source to a claim the writer did not cite.
    cited = {line.partition(" ")[0] for page in pages for line in page.reference_links}
    last = pages[-1]
    for number, source in enumerate(sources, 1):
        marker = f"[{number}]"
        if marker not in cited and public_link(source["url"]):
            line = f"{marker} {source['title']} — {source['url']}"
            last.references.append(line)
            last.reference_links[line] = source["url"]
    for page in pages:
        page.footer_links = {line.partition(" ")[0]: url for line, url in page.reference_links.items()}
        if page.footer_links:
            displayed = set(_CITATION_MARKER.findall(page.footer))
            missing = [marker for marker in page.footer_links if marker not in displayed]
            if missing:
                page.footer = " · ".join([page.footer or "Sources", *missing])


def _supplied_link_footer(pages, literal_links):
    markers = [[] for page in pages]
    for i, url in enumerate(dict.fromkeys(literal_links), 1):
        check(public_link(url), "A supplied presentation link is unsafe.")
        # Keep a supplied link with the slide that uses it when possible.
        literal = re.compile(r"(?<![^\s(<\[])" + re.escape(url) + r"(?=$|[\s.,)\]])")
        index = next((n for n, page in enumerate(pages) if any(
            literal.search(line) for line in (*page.points, *page.notes))), len(pages)-1)
        marker = f"[L{i}]"
        markers[index].append(marker)
        pages[index].footer_links[marker] = url
        pages[index].supplied_links[f"{marker} {url}"] = url
    for page, entries in zip(pages, markers):
        if entries:
            heading = "Supplied links " + " ".join(entries)
            page.footer = f"{page.footer}  |  {heading}" if page.footer else heading


def _link_footer(shape, text, links):
    if not links:
        return
    paragraph = shape.text_frame.paragraphs[0]
    # Replace only the runs. Keep the layout and the paragraph font.
    for run in paragraph.runs:
        paragraph._p.remove(run._r)
    start = 0
    for match in _FOOTER_MARKER.finditer(text):
        url = links.get(match.group())
        if not url:
            continue
        if start < match.start():
            paragraph.add_run().text = text[start:match.start()]
        run = paragraph.add_run()
        run.text = match.group()
        run.hyperlink.address = url
        run.font.color.rgb = paragraph.font.color.rgb
        start = match.end()
    if start < len(text):
        paragraph.add_run().text = text[start:]


def _notes(page):
    rows = []
    if page.notes:
        rows.append(("Notes", False, None))
        rows.extend((s, True, None) for s in page.notes)
    for title, entries, links in (
            ("Sources", page.references, page.reference_links),
            ("Supplied links (not opened)", page.supplied_links, page.supplied_links)):
        if entries:
            if rows:
                rows.extend([("", False, None)]*2)
            rows.append((title, False, None))
            rows.extend((s, True, links.get(s)) for s in entries)
    return rows


def _write_notes(slide, page):
    for i, (line, item, url) in enumerate(_notes(page)):
        frame = slide.notes_slide.notes_text_frame
        p = frame.add_paragraph() if i else frame.paragraphs[0]
        p.text = line
        if url:
            p.runs[0].hyperlink.address = url
        _font(p, 12, INK, not item)
        if item:
            _bullet(p, 15)


def _table(slide, rows, y, height):
    count, cols = len(rows), len(rows[0])
    frame = slide.shapes.add_table(count, cols, Inches(.72), Inches(y),
                                   Inches(11.9), Inches(height))
    table = frame.table
    table.first_row = True
    row_height = (height-.78)/(count-1)
    size = min(_fits([cell], 11.9/cols-.35, (.78 if i == 0 else row_height)-.1, 22)
               for i, row in enumerate(rows) for cell in row)
    for i, row in enumerate(rows):
        table.rows[i].height = Inches(.78 if i == 0 else row_height)
        for j, text in enumerate(row):
            cell = table.cell(i,j)
            cell.fill.solid()
            cell.fill.fore_color.rgb = rgb(DARK if not i else ("E0EFEC" if i%2 else "EDF4F3"))
            cell.margin_left = cell.margin_right = Inches(.15)
            cell.margin_top = cell.margin_bottom = Inches(.05)
            cell.vertical_anchor = MSO_ANCHOR.MIDDLE
            cell.text = text
            p = cell.text_frame.paragraphs[0]
            numeric = re.fullmatch(r"[-+$£€\d,.\s%]+", text)
            p.alignment = PP_ALIGN.RIGHT if numeric else PP_ALIGN.LEFT
            _font(p, size, "FFFFFF" if not i else INK, not i or not j)


def _chart(slide, series, y, height):
    kind, unit, labels, values = series
    data = CategoryChartData()
    data.categories = labels
    data.add_series(unit, values)
    chart_type = XL_CHART_TYPE.LINE_MARKERS if kind == "trend" else XL_CHART_TYPE.COLUMN_CLUSTERED
    shape = slide.shapes.add_chart(chart_type, Inches(.76), Inches(y), Inches(11.8), Inches(height), data)
    chart = shape.chart
    chart.has_legend = False
    chart.has_title = True
    chart.chart_title.text_frame.text = unit
    _font(chart.chart_title.text_frame.paragraphs[0], 18, INK, True)
    chart.font.name = FONT
    chart.font.size = Pt(16)
    chart.value_axis.major_gridlines.format.line.color.rgb = rgb("C4D6D6")
    chart.value_axis.major_gridlines.format.line.width = Pt(.75)
    if kind == "chart":
        fill = chart.series[0].format.fill
        fill.solid()
        fill.fore_color.rgb = rgb(TEAL)
        if min(values) >= 0:
            chart.value_axis.minimum_scale = 0
    else:
        chart.series[0].format.line.color.rgb = rgb(TEAL)
    plot = chart.plots[0]
    plot.has_data_labels = True
    labels_fmt = plot.data_labels
    labels_fmt.position = XL_LABEL_POSITION.ABOVE if kind == "trend" else XL_LABEL_POSITION.OUTSIDE_END
    labels_fmt.font.size = Pt(17)
    labels_fmt.font.bold = True
    labels_fmt.font.color.rgb = rgb(INK)
    shape._element.nvGraphicFramePr.cNvPr.set("descr", unit+": "+", ".join(
        f"{label} {value:g}" for label, value in zip(labels, values)))


def _branches(parent, children):
    """A common stem and one level of equal branches, with no arrows or ordering."""
    x = parent.left + parent.width//2
    bottom = parent.top + parent.height
    mid = (bottom + children[0].top)//2
    centers = [s.left+s.width//2 for s in children]
    yield (x, bottom, x, mid), parent, None
    yield (centers[0], mid, centers[-1], mid), None, None
    for center, child in zip(centers, children):
        yield (center, mid, center, child.top), None, child


def _concepts(slide, page):
    def node(name, rect, text, size, background, color):
        box = _box(slide, name, rect, [text], size, color, bold=True, align=PP_ALIGN.CENTER)
        box.text_frame.margin_left = box.text_frame.margin_right = Inches(.16)
        box.fill.solid()
        box.fill.fore_color.rgb = rgb(background)
        return box

    parent = node("Title", (.72,.62,11.9,1.62), page.title,
                  _fits([page.title],11.58,1.45,35,24), DARK, "FFFFFF")
    count, gap = len(page.points), .24
    width = (11.9 - (count-1)*gap)/count
    # Reserve a full em per character in these narrower columns. Use a single
    # size for all siblings, including long labels with few natural breaks.
    size = min(_fits([point],(width-.32)*.56,2.8,25) for point in page.points)
    children = [node(f"Concept {i+1}", (.72+i*(width+gap),3.42,width,2.95), point,
                     size, "E0EFEC", INK) for i,point in enumerate(page.points)]
    for coords, start, end in _branches(parent, children):
        line = slide.shapes.add_connector(MSO_CONNECTOR.STRAIGHT, *coords)
        line.line.color.rgb = rgb(TEAL)
        line.line.width = Pt(2.5)
        if start is not None:
            line.begin_connect(start, 2)
        if end is not None:
            line.end_connect(end, 0)


def _add(slide, page, n, total, pictures):
    cover = _cover(page, n, total)
    closing = n == total and total > 2 and not (page.picture or page.chart or page.table or page.takeaways) and len(page.points) == 1
    hero = cover or closing
    background = slide.background.fill
    background.solid()
    background.fore_color.rgb = rgb("000000" if cover and page.picture else DARK if hero else PAPER)
    # Keep the title at index 1 for previous readers. An empty cover folio
    # avoids announcing a slide number before the title.
    _box(slide, "Folio", (11.1,6.99,1.5,.32), ["" if cover else f"{n:02d} / {total:02d}"],
         13, LIGHT if hero else TEAL, bold=True, align=PP_ALIGN.RIGHT)
    split = bool(page.picture)
    if split:
        title_rect, picture_body = _picture_text(cover)
    else:
        title_rect = (.72,1.1,11.9,3.0) if hero else (.72,.25,11.9,1.33)
    _, title_y, title_w, title_h = title_rect
    if page.diagram:
        _concepts(slide, page)
    else:
        size = _fits([page.title], title_w, title_h, 52 if hero else 35, 24)
        _box(slide, "Title", title_rect, [page.title], size,
             "FFFFFF" if hero else INK, bold=True, anchor=MSO_ANCHOR.BOTTOM)
    if split and pictures[page.picture-1] is not None:
        picture = pictures[page.picture-1]
        if cover:
            x,y,w,h = 6.5,0,6.833,7.5
        else:
            x,y,w,h = .72,1.76,6.55 if page.points else 11.9,4.98
        scale = min(w/picture.width, h/picture.height)
        pw,ph = scale*picture.width,scale*picture.height
        shape = slide.shapes.add_picture(BytesIO(picture.data), Inches(x+(w-pw)/2),
                                         Inches(y+(h-ph)/2), Inches(pw), Inches(ph))
        shape._element.nvPicPr.cNvPr.set("descr", page.alt)
    if page.chart or page.table:
        top = 2.73 if page.points else 1.9
        if page.chart:
            _chart(slide, page.chart, top, 6.69-top)
        else:
            _table(slide, page.table, top, min(6.65-top, len(page.table)*1.43))
    if page.points and not page.diagram:
        sources = page.title.casefold() in ("search sources","sources","references")
        bullets = len(page.points) > 1 and not sources
        gap = 16 if len(page.points) <= 4 else 8
        if split:
            rect, maximum = picture_body, 23
        elif hero:
            rect, maximum = (.72,title_y+title_h+.24,title_w,1.46), 23
        elif page.chart or page.table:
            rect, maximum = (.72,1.71,11.9,.93), 21
            gap = 4
        elif page.takeaways:
            rect, maximum = (.72,1.8,11.9,4.8), 29
        else:
            rect = (.72,1.86,11.9,4.72)
            maximum = 20 if sources else 27 if bullets else 33
        inset = .36 if page.takeaways else 0
        size = _body_size(page.points, rect[2]-2*inset, rect[3]-2*inset, maximum, bullets, gap)
        body = _box(slide, "Executive takeaways" if page.takeaways else "Subtitle" if hero else "Body",
                    rect, page.points, size, LIGHT if hero else INK, bullets=bullets,
                    gap=gap, anchor=MSO_ANCHOR.TOP)
        if page.takeaways:
            body.fill.solid()
            body.fill.fore_color.rgb = rgb("E0EFEC")
            body.text_frame.margin_left = body.text_frame.margin_right = Inches(inset)
            body.text_frame.margin_top = body.text_frame.margin_bottom = Inches(inset)
    if page.footer:
        footer = _box(slide, "Sources", (.72,6.8,10.1,.56), [page.footer],
                      _fits([page.footer],10.1,.56,13,10), LIGHT if hero else TEAL)
        _link_footer(footer, page.footer, page.footer_links)
    _write_notes(slide, page)


def _check_values(page,rows):
    values = {name.casefold(): Decimal(value) for name,value in rows}
    pairs = []
    if page.chart:
        pairs = list(zip(*page.chart[2:]))
    elif page.table:
        pairs = [row[:2] for row in page.table[1:]]
    if pairs and all(label.casefold() in values and re.fullmatch(r"-?\d+(?:\.\d+)?",str(v)) for label,v in pairs):
        check(all(values[k.casefold()]==Decimal(str(v)) for k,v in pairs),
              "Match each exhibit value to the supplied label.")
    words = "\n".join([page.title,*page.points,*page.notes]).casefold()
    for number in re.findall(r"\b(?:grand )?total(?: of| is|s|:)?\s+(-?\d+(?:\.\d+)?)(?![\w%]|\.\d|,\d)",words):
        check(Decimal(number)==sum(values.values()), "Correct the total or omit it.")
    for name,value in values.items():
        prefix = r"\b"+re.escape(name)+r"\s+"
        if re.search(prefix+r"(?:leads\b|(?:has|is) the (?:highest|largest|most)\b)",words):
            check(value==max(values.values()), "Check the highest value against the supplied data.")
        if re.search(prefix+r"(?:has|is) the (?:lowest|smallest|fewest)\b",words):
            check(value==min(values.values()), "Check the lowest value against the supplied data.")


def check_draft(body, picture_count, rows=()):
    """Run the exact layout before reserving a file, without touching attachments."""
    parts = slide_sections(body)
    check(1 <= len(parts) <= 30, "Decks need 1–30 slides.")
    deck = Presentation()
    pictures = (None,)*picture_count
    for i, part in enumerate(parts, 1):
        page = parse(part, pictures)
        if rows:
            _check_values(page,rows)
        _add(deck.slides.add_slide(deck.slide_layouts[6]), page, i, len(parts), pictures)


def write_pptx(stream, body, pictures=(), sources=(), *, literal_links=()):
    parts = slide_sections(body)
    check(1 <= len(parts) <= 30, "Decks need 1–30 slides.")
    deck = Presentation()
    deck.slide_width, deck.slide_height = Inches(13.333), Inches(7.5)
    pages = [parse(part, pictures, sources) for part in parts]
    _citation_footers(pages, sources)
    _supplied_link_footer(pages, literal_links)
    deck.core_properties.version = _LINKED_SOURCES_VERSION
    for i, page in enumerate(pages, 1):
        if i == 1:
            deck.core_properties.title = page.title[:240]
        _add(deck.slides.add_slide(deck.slide_layouts[6]), page, i, len(parts), pictures)
    deck.save(stream)


def _read_chart(chart):
    series = chart.series[0]
    kind = "trend" if chart.chart_type == XL_CHART_TYPE.LINE_MARKERS else "chart"
    return (kind, series.name, [c.label for c in chart.plots[0].categories], list(series.values))


def verify(deck, body, pictures=(), sources=(), *, literal_links=()):
    parts = slide_sections(body)
    check(len(deck.slides) == len(parts) > 0, "The slide count changed.")
    pages = [parse(part, pictures, sources) for part in parts]
    if deck.core_properties.version == _LINKED_SOURCES_VERSION:
        _citation_footers(pages, sources)
    _supplied_link_footer(pages, literal_links)
    for n, (slide, page) in enumerate(zip(deck.slides, pages), 1):
        error = f"Slide {n} failed verification."
        cover = _cover(page, n, len(parts))
        expected = ["" if cover else f"{n:02d} / {len(parts):02d}", page.title]
        if page.diagram:
            expected.extend(page.points)
        elif page.points:
            expected.append("\n".join(page.points))
        if page.footer:
            expected.append(page.footer)
        text, tables, charts, images, lines = [], [], [], [], []
        for shape in slide.shapes:
            if shape.has_text_frame:
                text.append(shape.text)
            elif shape.has_table:
                tables.append([[cell.text for cell in row.cells] for row in shape.table.rows])
            elif shape.has_chart:
                check(len(shape.chart.series) == 1, error)
                charts.append(_read_chart(shape.chart))
            elif shape.shape_type == MSO_SHAPE_TYPE.PICTURE:
                images.append((shape.image.blob, shape._element.nvPicPr.cNvPr.get("descr")))
            elif page.diagram and shape.shape_type == MSO_SHAPE_TYPE.LINE:
                lines.append(shape)
            else:
                raise ValueError(error)
        frame = slide.notes_slide.notes_text_frame if slide.has_notes_slide else None
        notes = frame.text if frame else ""
        links = [r.hyperlink.address for p in frame.paragraphs for r in p.runs if r.hyperlink.address] if frame else []
        footer_links = [r.hyperlink.address for shape in slide.shapes if shape.name == "Sources"
                        for p in shape.text_frame.paragraphs for r in p.runs if r.hyperlink.address]
        expected_links = [page.footer_links[marker] for marker in _FOOTER_MARKER.findall(page.footer)
                          if marker in page.footer_links]
        check(footer_links == expected_links, error)
        check(text == expected and tables == ([page.table] if page.table else [])
              and charts == ([page.chart] if page.chart else [])
              and images == ([(pictures[page.picture-1].data, page.alt)] if page.picture else [])
              and notes == "\n".join(line for line, _, _ in _notes(page))
              and links == [*page.reference_links.values(), *page.supplied_links.values()], error)
        if page.takeaways:
            check(any(shape.name == "Executive takeaways" for shape in slide.shapes), error)
        if page.diagram:
            children = [shape for shape in slide.shapes if shape.name.startswith("Concept ")]
            check(slide.shapes.title is not None and len(children)==len(page.points)
                  and len(lines)==len(children)+2, error)
            for line, (coords, start, end) in zip(lines, _branches(slide.shapes.title, children)):
                check((line.begin_x,line.begin_y,line.end_x,line.end_y) == coords
                      and not line.element.xpath(".//a:headEnd | .//a:tailEnd")
                      and line.element.xpath(".//a:stCxn/@id") == ([str(start.shape_id)] if start else [])
                      and line.element.xpath(".//a:endCxn/@id") == ([str(end.shape_id)] if end else []), error)
