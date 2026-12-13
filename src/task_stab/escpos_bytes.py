import hashlib
import io

from escpos.printer import Dummy
from PIL import Image

INIT = b"\x1b@"
CUT = b"\x1dV\x01"  # Epson partial cut, per the MUNBYN ITPP047 command article.


def build(png, expected_hash, feed_lines):
    """Full byte stream for one ticket: init, raster image, feed, cut."""
    if hashlib.sha256(png).hexdigest() != expected_hash:
        raise ValueError("image hash mismatch")
    p = Dummy()
    p._raw(INIT)
    p.image(Image.open(io.BytesIO(png)).convert("1"), impl="bitImageRaster")
    p._raw(b"\x1bd" + bytes([feed_lines]))
    p._raw(CUT)
    return p.output
