"""Week 2: tiny local preview of a file (text snippet or 512px JPEG), so only that goes to the AI."""
import base64
import io
import zipfile
from pathlib import Path

import pymupdf as fitz
from PIL import Image

MAX_CHARS = 1500
MAX_PX = 512
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".tiff"}


def _jpeg_b64(img: Image.Image) -> str:
    img = img.convert("RGB")
    img.thumbnail((MAX_PX, MAX_PX))
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=80)
    return base64.b64encode(buf.getvalue()).decode()


def _pdf(path: Path) -> dict:
    with fitz.open(path) as doc:
        if doc.page_count == 0:
            return {}
        text = doc[0].get_text().strip()
        if text:
            return {"text": text[:MAX_CHARS]}
        # scanned PDF: no text layer, send page 1 as a picture instead
        pix = doc[0].get_pixmap(dpi=72)
        return {"image": _jpeg_b64(Image.frombytes("RGB", (pix.width, pix.height), pix.samples))}


def _text(path: Path) -> dict:
    with open(path, "rb") as f:
        raw = f.read(MAX_CHARS * 4)
    if b"\0" in raw:
        return {}  # binary
    try:
        return {"text": raw.decode("utf-8")[:MAX_CHARS]}
    except UnicodeDecodeError:
        return {}


def extract(path: Path) -> dict:
    """Returns {"text": ...} or {"image": base64_jpeg} or {} (filename only)."""
    ext = path.suffix.lower()
    try:
        if ext == ".pdf":
            return _pdf(path)
        if ext in IMAGE_EXTS:
            with Image.open(path) as img:
                return {"image": _jpeg_b64(img)}
        if ext == ".zip":
            with zipfile.ZipFile(path) as z:
                return {"text": "ZIP contents:\n" + "\n".join(z.namelist()[:50])}
        return _text(path)
    except Exception:
        return {}  # corrupt/unsupported: the AI still gets the filename
