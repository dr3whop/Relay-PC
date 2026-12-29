"""Windows Spotlight actions. Captures and clipboard text stay in a draft."""
from base64 import b64decode, b64encode
from binascii import Error
from io import BytesIO
import os

MAX_CAPTURE_BYTES = 512 * 1024
MAX_DRAFT_MESSAGE = 720_000
MAX_CLIPBOARD_CHARS = 2500
HOTKEYS = {"Alt+Space": (0x0001, 0x20), "Ctrl+/": (0x0002, 0xBF),
           "Ctrl+Alt+Space": (0x0003, 0x20)}
QUICK_DRAFTS = {"printer": "Check my Bambu printer status.",
                "home": "Show the status of my Home Assistant and Google Home devices.",
                "clipboard": "Summarize the selected clipboard text.",
                "capture": "Describe the attached window capture."}


def hotkey(value=None):
    value = os.getenv("RELAY_TRAY_HOTKEY", "") if value is None else value
    return value if value in HOTKEYS else "Alt+Space"


def capture_window(api, selected):
    """Capture exactly the original foreground client. Import image tools on demand."""
    import window_control as windows
    from PIL import Image

    def guard():
        if (api.active_root_handle() != selected.handle
                or windows.target(api.window_snapshot(selected.handle)) != selected):
            raise ValueError("The original window changed. Open Spotlight again.")

    frame = windows.capture(selected, guard=guard)
    with Image.open(BytesIO(frame.jpeg)) as source:
        image = source.convert("RGB")
        image.thumbnail((1440, 1440))
        encoded = BytesIO()
        image.save(encoded, "JPEG", quality=82, optimize=True)
    raw = encoded.getvalue()
    guard()
    if len(raw) > MAX_CAPTURE_BYTES:
        raise ValueError("This window capture is too large. Resize the window and try again.")
    return raw


def draft_text(text, context="", *, captured=False):
    text = text.strip() or (QUICK_DRAFTS["capture"] if captured else "")
    if not text or len(text) > 4000:
        raise ValueError("Enter a message of 1 to 4,000 characters.")
    return text + ("\n\nSelected context from Windows\n" + context if context else "")


def clipboard_text(value):
    if not isinstance(value, str) or not value.strip() or "\0" in value:
        raise ValueError("The Windows clipboard has no plain text.")
    if len(value) > MAX_CLIPBOARD_CHARS:
        raise ValueError("Copy up to 2,500 characters to use the clipboard in Spotlight.")
    return value


def capture_message(raw):
    return b64encode(raw).decode("ascii") if raw else ""


def capture_bytes(value):
    if value == "":
        return b""
    if not isinstance(value, str) or len(value) > MAX_DRAFT_MESSAGE:
        raise ValueError("The Spotlight capture is unavailable.")
    try:
        raw = b64decode(value, validate=True)
    except (Error, ValueError):
        raise ValueError("The Spotlight capture is unavailable.") from None
    if (not 0 < len(raw) <= MAX_CAPTURE_BYTES or not raw.startswith(b"\xff\xd8")
            or not raw.endswith(b"\xff\xd9")):
        raise ValueError("The Spotlight capture is unavailable.")
    return raw
