"""Synthetic Windows OCR proof. Run python -B -m tools.ocr_probe on the PC.

No document paths or CLI inputs. The only OCR path uses an isolated one-page worker.
"""
from io import BytesIO

from ocr_worker import recognize_page


def _sample():
    """Two raster-only pages containing distinct, generated labels."""
    from PIL import Image, ImageDraw, ImageFont

    pages = []
    for label in ("FIRST PAGE 154", "RELAY SAMPLE 732"):
        canvas = Image.new("RGB", (1200, 360), "white")
        ImageDraw.Draw(canvas).text((90, 120), label, fill="black", font=ImageFont.load_default(size=80))
        pages.append(canvas)
    stream = BytesIO()
    pages[0].save(stream, "PDF", save_all=True, append_images=pages[1:], resolution=144, quality=95)
    return stream.getvalue()


def main():
    from source_passages import extract

    raw = _sample()
    report = extract("generated.pdf", raw)
    if report["passages"] or report["coverage"]["noText"] != ["Page 1", "Page 2"]:
        raise AssertionError("The synthetic PDF must have no text layer.")
    for page, expected in ((2, "RELAY SAMPLE 732"), (1, "FIRST PAGE 154")):
        result = recognize_page(raw, page)
        if " ".join(result.split()).upper() != expected:
            raise AssertionError(f"OCR did not match the expected page {page} label.")
    try:
        recognize_page(raw, 3)
    except ValueError as error:
        if "could not read this PDF page" not in str(error):
            raise
    else:
        raise AssertionError("A nonexistent page yielded text.")
    print("PASS: no text layer. Isolated Windows OCR matched both pages (en-US) and rejected page 3.")


if __name__ == "__main__":
    main()
