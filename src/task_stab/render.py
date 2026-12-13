import io
from datetime import date
from importlib import resources

from PIL import Image, ImageDraw, ImageFont

BANNER_PX = 130
TITLE_START_PX = 78
MAX_TITLE_LINES = 3


class Overflow(Exception):
    def __init__(self, field):
        super().__init__(f"{field} does not fit on the ticket")
        self.field = field


def _font(size, weight=700):
    with resources.as_file(resources.files("task_stab") / "fonts" / "RobotoCondensed-VF.ttf") as p:
        f = ImageFont.truetype(str(p), size)
    f.set_variation_by_axes([weight])
    return f


def _wrap(text, font, width):
    """Word wrap. Returns None when a single word is wider than the line."""
    lines = []
    for para in text.split("\n"):
        cur = ""
        for word in para.split():
            if font.getlength(word) > width:
                return None
            trial = f"{cur} {word}" if cur else word
            if font.getlength(trial) <= width:
                cur = trial
            else:
                lines.append(cur)
                cur = word
        lines.append(cur)
    return lines


def _line_h(font):
    return round(font.size * 1.15)


def _divider(draw, y, width, margin):
    center = width // 2
    draw.line((margin + 6, y, center - 10, y), fill=0, width=3)
    draw.line((center + 10, y, width - margin - 7, y), fill=0, width=3)
    draw.ellipse((margin, y - 3, margin + 6, y + 3), fill=0)
    draw.ellipse((width - margin - 6, y - 3, width - margin, y + 3), fill=0)
    draw.polygon(((center, y - 7), (center + 7, y), (center, y + 7), (center - 7, y)), fill=0)


def render(title, description, order_number, cal, due_date=None, assignee=None):
    w, h, m = cal["width_px"], cal["height_px"], cal["margin_px"]
    text_w = w - 2 * m
    img = Image.new("1", (w, h), 1)
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((8, 8, w - 9, h - 9), radius=16, outline=0, width=2)
    banner_h = min(BANNER_PX, h // 3)
    d.rounded_rectangle((9, 9, w - 10, banner_h + 5), radius=13, fill=0)
    for x in (27, w - 28):
        d.polygon(((x, 62), (x + 6, 68), (x, 74), (x - 6, 68)), fill=1)

    number = f"#{order_number:04d}"
    number_size = 110
    while True:
        nf = _font(number_size)
        if nf.getlength(number) <= text_w:
            break
        number_size -= 4
        if number_size < 56:
            raise Overflow("order_number")
    d.text(((w - nf.getlength(number)) / 2, 8), number, font=nf, fill=1)

    y = banner_h + 20
    title_max_h = (h - m - y) * 2 // 3
    size = min(TITLE_START_PX, cal["title_start_px"])
    while True:
        tf = _font(size)
        lines = _wrap(title, tf, text_w)
        if lines and len(lines) <= MAX_TITLE_LINES and len(lines) * _line_h(tf) <= title_max_h:
            break
        size -= 4
        if size < cal["title_min_px"]:
            raise Overflow("title")
    for line in lines:
        d.text((m, y), line, font=tf, fill=0)
        y += _line_h(tf)
    y += 8
    metadata = []
    if due_date:
        metadata.append(f"DUE: {date.fromisoformat(due_date).strftime('%b %d, %Y')}")
    if assignee:
        metadata.append(f"FOR: {assignee}")
    mf = _font(22)
    for line in metadata:
        wrapped = _wrap(line, mf, text_w)
        if wrapped is None or y + len(wrapped) * _line_h(mf) + 8 >= h - m:
            raise Overflow("metadata")
        for part in wrapped:
            d.text((m, y), part, font=mf, fill=0)
            y += _line_h(mf)
    divider_y = y + 8
    if divider_y >= h - m:
        raise Overflow("title")
    _divider(d, divider_y, w, m)
    y = divider_y + 10

    if description:
        df = _font(cal["description_px"], weight=400)
        dlines = _wrap(description, df, text_w)
        if dlines is None or y + len(dlines) * _line_h(df) + 8 >= h - m:
            raise Overflow("description")
        for line in dlines:
            d.text((m, y), line, font=df, fill=0)
            y += _line_h(df)
    _divider(d, y + 8, w, m)

    buf = io.BytesIO()
    img.save(buf, "PNG", optimize=False)
    return buf.getvalue()
