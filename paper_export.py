"""Render a Word draft while preserving the paragraphs checked by document_operations."""
import re

from docx import Document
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


def _layout(doc):
    section = doc.sections[0]
    section.page_width, section.page_height = Inches(8.5), Inches(11)
    section.top_margin = section.bottom_margin = Inches(1)
    section.left_margin = section.right_margin = Inches(1)
    for name, size in (("Normal", 12), ("Title", 18), ("Heading 1", 15),
                       ("Heading 2", 13), ("Heading 3", 12), ("Footer", 11)):
        style = doc.styles[name]
        style.font.name = "Times New Roman"
        # The template's theme fonts otherwise override its explicit typeface in Word.
        fonts = style.element.rPr.rFonts
        for attr in ("asciiTheme", "hAnsiTheme", "eastAsiaTheme", "cstheme"):
            fonts.attrib.pop(qn("w:" + attr), None)
        style.font.size = Pt(size)
        style.font.color.rgb = RGBColor(0, 0, 0)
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
                for border in style.element.xpath("w:pPr/w:pBdr/w:bottom"):
                    border.set(qn("w:val"), "nil")
            else:
                fmt.space_before = Pt(10)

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
    in_sources = False
    for line in lines:
        if line.startswith("#"):
            level = len(line) - len(line.lstrip("#"))
            text = line.lstrip("# ")
            heading = doc.add_heading(level=min(3, level - 1))
            _inline(heading, text)
            in_sources = text.casefold() in ("search sources", "references")
            if in_sources and long_document:
                heading.paragraph_format.page_break_before = True
        elif line.startswith(("- ", "* ")):
            _inline(doc.add_paragraph(style="List Bullet"), line[2:])
        elif not line:
            # Keep a real paragraph for verification without doubling the style spacing.
            fmt = doc.add_paragraph().paragraph_format
            fmt.space_after = Pt(0)
            fmt.line_spacing = Pt(1)
            fmt.keep_with_next = True
        else:
            paragraph = doc.add_paragraph()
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
