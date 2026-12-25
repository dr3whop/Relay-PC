"""Render a Word draft while preserving the paragraphs checked by document_operations."""
from copy import deepcopy
from html import escape
from io import BytesIO
import re

from docx import Document
from docx.enum.section import WD_ORIENT
from docx.enum.style import WD_STYLE_TYPE
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.opc.constants import RELATIONSHIP_TYPE as RT
from docx.shared import Inches, Pt, RGBColor


_INLINE = re.compile(
    r"(?<![\w*_\\`])(?:`[^`]+`|(?P<mark>\*\*|__|\*|_)(?!\s)"
    r"[^*_`]+?(?<!\s)(?P=mark))(?![\w*_`])"
)
_SOURCE = re.compile(r"\[[1-9][0-9]*\] .+ — (\S+)$")


_INK = "152D3B"
_TEAL = "006E68"
_TAKEAWAY_HEADINGS = {"executive summary", "executive takeaway", "executive takeaways", "key takeaways"}
_CALLOUT = "Executive Takeaways"


def _layout(doc):
    section = doc.sections[0]
    section.page_width, section.page_height = Inches(8.5), Inches(11)
    section.top_margin = section.bottom_margin = Inches(1)
    section.left_margin = section.right_margin = Inches(1)
    for name, size in (("Normal", 12), ("Title", 23), ("Heading 1", 16),
                       ("Heading 2", 14), ("Heading 3", 12), ("Footer", 10)):
        style = doc.styles[name]
        style.font.name = "Times New Roman"
        # The template's theme fonts otherwise override its explicit typeface in Word.
        fonts = style.element.rPr.rFonts
        for attr in ("asciiTheme", "hAnsiTheme", "eastAsiaTheme", "cstheme"):
            fonts.attrib.pop(qn("w:" + attr), None)
        style.font.size = Pt(size)
        style.font.color.rgb = RGBColor.from_string(_TEAL if name.startswith("Heading") else _INK)
        fmt = style.paragraph_format
        fmt.space_before = Pt(0)
        fmt.space_after = Pt(6)
        fmt.line_spacing = 1.15
        fmt.widow_control = True
        if name == "Title" or name.startswith("Heading"):
            style.font.bold = True
            fmt.keep_together = fmt.keep_with_next = True
            if name == "Title":
                fmt.alignment = WD_ALIGN_PARAGRAPH.CENTER
                fmt.space_after = Pt(15)
                for border in style.element.xpath("w:pPr/w:pBdr/w:bottom"):
                    border.set(qn("w:val"), "nil")
            else:
                fmt.space_before = Pt(14 if name == "Heading 1" else 10)
    callout = doc.styles.add_style(_CALLOUT, WD_STYLE_TYPE.PARAGRAPH)
    callout.base_style = doc.styles["Normal"]
    fmt = callout.paragraph_format
    inset = max(.18, min(.30, (section.page_width - section.left_margin - section.right_margin) / Inches(1) * .04))
    fmt.left_indent = fmt.right_indent = Inches(inset)
    fmt.space_before, fmt.space_after = Pt(3), Pt(6)
    properties = callout.element.get_or_add_pPr()
    border = OxmlElement("w:pBdr")
    accent = OxmlElement("w:left")
    for attr, value in (("val", "single"), ("sz", "16"), ("space", "6"), ("color", _TEAL)):
        accent.set(qn("w:" + attr), value)
    border.append(accent)
    properties.insert_element_before(border, "w:spacing", "w:ind")
    shade = OxmlElement("w:shd")
    shade.set(qn("w:fill"), "E0EFEC")
    properties.insert_element_before(shade, "w:spacing", "w:ind")

    footer = section.footer.paragraphs[0]
    footer.alignment = WD_ALIGN_PARAGRAPH.CENTER
    page = OxmlElement("w:fldSimple")
    page.set(qn("w:instr"), "PAGE")
    footer._p.append(page)


def _inline(paragraph, text):
    """Keep paired delimiters in read-back text. Hide only those markers in print."""
    start = 0
    for match in _INLINE.finditer(text):
        if match.start() > start:
            paragraph.add_run(text[start:match.start()])
        mark = match["mark"] or "`"
        paragraph.add_run(mark).font.hidden = True
        run = paragraph.add_run(match[0][len(mark):-len(mark)])
        if mark == "`":
            run.font.name = "Courier New"
            run.font.size = Pt(11)
        elif len(mark) == 2:
            run.bold = True
        else:
            run.italic = True
        paragraph.add_run(mark).font.hidden = True
        start = match.end()
    if start < len(text):
        paragraph.add_run(text[start:])


def _reference(paragraph, line, match):
    from web_pages import allowed

    # Only link the literal URL, never a title, Markdown target or field supplied by a model.
    url = match[1]
    paragraph.add_run(line[:match.start(1)])
    run = paragraph.add_run(url)
    if line.isprintable() and allowed(url):
        link = OxmlElement("w:hyperlink")
        link.set(qn("r:id"), paragraph.part.relate_to(url, RT.HYPERLINK, is_external=True))
        run.font.color.rgb = RGBColor.from_string("17486D")
        run.underline = True
        link.append(run._r)
        paragraph._p.append(link)


def write_docx(stream, lines):
    """Write sanitized lines from desk.make_file without adding or reordering content."""
    doc = Document()
    _layout(doc)
    long_document = len(" ".join(lines).split()) > 500
    in_sources = in_takeaways = False
    for line in lines:
        if line.startswith("#"):
            level = len(line) - len(line.lstrip("#"))
            text = line.lstrip("# ")
            heading = doc.add_heading(level=min(3, level - 1))
            _inline(heading, text)
            label = text.casefold().rstrip(":")
            in_sources = label in ("search sources", "references")
            in_takeaways = level > 1 and label in _TAKEAWAY_HEADINGS
            if in_sources and long_document:
                heading.paragraph_format.page_break_before = True
        elif line.startswith(("- ", "* ")):
            paragraph = doc.add_paragraph(style="List Bullet")
            if in_takeaways:
                # Preserve Word's list numbering and apply the callout formatting.
                callout = doc.styles[_CALLOUT].element.pPr
                fmt = paragraph.paragraph_format
                fmt.right_indent = doc.styles[_CALLOUT].paragraph_format.right_indent
                for element in callout.xpath("w:pBdr | w:shd"):
                    paragraph._p.get_or_add_pPr().insert_element_before(deepcopy(element), "w:ind")
            _inline(paragraph, line[2:])
        elif not line:
            # Keep a real paragraph for verification without doubling the style spacing.
            fmt = doc.add_paragraph().paragraph_format
            fmt.space_after = Pt(0)
            fmt.line_spacing = Pt(1)
            fmt.keep_with_next = True
        else:
            paragraph = doc.add_paragraph(style=_CALLOUT if in_takeaways else None)
            source = in_sources and _SOURCE.fullmatch(line)
            if source or re.match(r"[0-9]+[.)] ", line):
                fmt = paragraph.paragraph_format
                fmt.left_indent = Inches(0.25)
                fmt.first_line_indent = Inches(-0.25)
            if source:
                paragraph.paragraph_format.keep_together = True
                _reference(paragraph, line, source)
            else:
                _inline(paragraph, line)
    doc.save(stream)


_COMPARISON_SECTIONS = (
    ("Shared themes", "shared_themes", "No shared topics found."),
    ("Potential contradictions", "contradictions", "No directly comparable conflicts found."),
    ("Unique facts", "unique_facts", "No single-source topics found."),
)


def _comparison_rows(groups, sources):
    for group in groups:
        evidence = {source: [] for source in sources}
        for item in group["evidence"]:
            evidence[item["source"]].append((item["source"], item["text"]))
        yield group["topic"], tuple(evidence.values())


def _table_text(value):
    return re.sub(r"([\\|`*_\[\]~])", r"\\\1", escape(value, quote=False))


def format_comparison_brief(synthesis, mode="md"):
    """Render synthesize_documents output as UTF-8 Markdown or Word file bytes."""
    if mode not in ("md", "docx"):
        raise ValueError("Choose md or docx for the comparison brief.")

    sources = synthesis["sources"]
    headings = ("Topic", *(source[1:-1] for source in sources))
    focus = synthesis["focus_question"]
    if mode == "md":
        lines = ["# Document Comparison Brief"]
        if focus:
            lines.extend(("", "**Focus question:** " + _table_text(focus)))
        lines.extend(("", "An em dash marks a source with no aligned excerpt."))
        for title, key, empty in _COMPARISON_SECTIONS:
            lines.extend(("", "## " + title, ""))
            if not synthesis[key]:
                lines.append(empty)
                continue
            lines.append("| " + " | ".join(map(_table_text, headings)) + " |")
            lines.append("| " + " | ".join(["---"] * len(headings)) + " |")
            for topic, columns in _comparison_rows(synthesis[key], sources):
                cells = ["<br>".join(f"[{_table_text(source[1:-1])}] {_table_text(text)}"
                                     for source, text in items) or "—" for items in columns]
                lines.append("| " + " | ".join([_table_text(topic), *cells]) + " |")
        return ("\n".join(lines) + "\n").encode("utf-8")

    doc = Document()
    _layout(doc)
    if len(sources) > 3:
        section = doc.sections[0]
        section.orientation = WD_ORIENT.LANDSCAPE
        section.page_width, section.page_height = section.page_height, section.page_width
    doc.add_heading("Document Comparison Brief", 0)
    if focus:
        doc.add_paragraph("Focus question: " + focus)
    doc.add_paragraph("An em dash marks a source with no aligned excerpt.")
    for title, key, empty in _COMPARISON_SECTIONS:
        doc.add_heading(title, 1)
        if not synthesis[key]:
            doc.add_paragraph(empty)
            continue
        table = doc.add_table(rows=1, cols=len(headings), style="Light Shading Accent 1")
        header = table.rows[0]
        header._tr.get_or_add_trPr().append(OxmlElement("w:tblHeader"))
        for cell, heading in zip(header.cells, headings):
            cell.text = heading
        for topic, columns in _comparison_rows(synthesis[key], sources):
            label, *cells = table.add_row().cells
            label.text = topic
            for cell, items in zip(cells, columns):
                cell.text = "\n".join(f"{source} {text}" for source, text in items) or "—"
    stream = BytesIO()
    doc.save(stream)
    return stream.getvalue()
