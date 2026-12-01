"""One page of an original document drawn as an image, for an Ask Claude session's `view_page`
tool (D416). Run as its own process (`python -m watchdog.page_image FILE PAGE LONG_EDGE`), as a
document's conversion is: the file is untrusted, and a page that crashes the PDF library or
decodes to a huge image must not take down the backend that serves every open conversation.

Writes the image to stdout (PNG, or JPEG when the PNG would be large) and exits 0; on failure
writes one plain sentence to stderr and exits 2.
"""

from __future__ import annotations

import io
import sys
from pathlib import Path

PDF_SUFFIXES = {".pdf"}
IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".tif", ".tiff"}
# Past this many bytes a PNG is re-encoded as JPEG: a scanned page in colour can run to several
# megabytes as PNG, and Claude takes an image of at most 5 MB.
PNG_MAX_BYTES = 2_500_000
# Pixels an image may decode to before Pillow refuses it (its decompression-bomb guard).
MAX_PIXELS = 120_000_000


class PageError(Exception):
    """A page that can't be drawn, said in plain words."""


def _encode(img) -> bytes:
    if img.mode not in ("RGB", "L"):
        img = img.convert("RGB")
    out = io.BytesIO()
    img.save(out, format="PNG", optimize=True)
    if out.tell() <= PNG_MAX_BYTES:
        return out.getvalue()
    out = io.BytesIO()
    img.save(out, format="JPEG", quality=85)
    return out.getvalue()


def _fit(img, long_edge: int):
    w, h = img.size
    scale = long_edge / max(w, h)
    if scale < 1:
        from PIL import Image
        img = img.resize((max(1, round(w * scale)), max(1, round(h * scale))), Image.LANCZOS)
    return img


def render(path: Path, page: int, long_edge: int) -> bytes:
    """Page `page` (from 1) of `path`, its longer side `long_edge` pixels at most."""
    suffix = path.suffix.lower()
    if suffix in PDF_SUFFIXES:
        import pypdfium2 as pdfium
        pdf = pdfium.PdfDocument(str(path))
        try:
            if not 1 <= page <= len(pdf):
                raise PageError(f"The document has {len(pdf)} page(s); there is no page {page}.")
            pg = pdf[page - 1]
            w, h = pg.get_size()
            scale = min(long_edge / max(w, h, 1), 4.0)
            img = pg.render(scale=scale).to_pil()
            pg.close()
        finally:
            pdf.close()
        return _encode(img)
    if suffix in IMAGE_SUFFIXES:
        from PIL import Image
        Image.MAX_IMAGE_PIXELS = MAX_PIXELS
        with Image.open(path) as im:
            frames = getattr(im, "n_frames", 1)
            if not 1 <= page <= frames:
                raise PageError(f"The image has {frames} page(s); there is no page {page}.")
            im.seek(page - 1)
            return _encode(_fit(im.copy(), long_edge))
    raise PageError("This kind of file has no pages to draw.")


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    try:
        path, page, long_edge = Path(args[0]), int(args[1]), int(args[2])
        data = render(path, page, long_edge)
    except PageError as e:
        print(str(e), file=sys.stderr)
        return 2
    except Exception as e:  # noqa: BLE001 — any failure is one sentence for the session
        print(f"The page couldn't be drawn ({type(e).__name__}).", file=sys.stderr)
        return 2
    sys.stdout.buffer.write(data)
    sys.stdout.buffer.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main())
