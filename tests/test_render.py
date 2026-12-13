import hashlib
import io
from pathlib import Path

import pytest
from PIL import Image

from task_stab.render import Overflow, render

GOLDEN = "bfd58fe6ab517e15530a291981058243b4f3840419126ae2bae8810eb9389233"
CAL = dict(width_px=576, height_px=640, margin_px=16, title_start_px=112, title_min_px=56, description_px=28)
PRINTER_CAL = dict(width_px=576, height_px=480, margin_px=16, title_start_px=112,
                   title_min_px=56, description_px=28)
OUT = Path(__file__).parent / "out"


def img(b):
    return Image.open(io.BytesIO(b))


def test_size_and_mode():
    i = img(render("Take out trash", None, 42, CAL))
    assert i.size == (576, 640) and i.mode == "1"


def test_large_number_banner_layout_at_printer_size():
    i = img(render("Take out the trash", "Kitchen bin before 7 AM", 1, PRINTER_CAL))
    banner = i.crop((0, 0, i.width, 130))
    assert i.size == (576, 480)
    assert i.getpixel((0, 0)) == 255
    assert banner.getpixel((20, 20)) == 0
    assert banner.getextrema() == (0, 255)  # White order number on the black banner.
    assert i.getpixel((20, 136)) == 255  # Banner ends before the ticket body.


def test_due_date_and_assignee_print_below_title():
    plain = img(render("Take out the trash", None, 1, PRINTER_CAL))
    assigned = img(render("Take out the trash", None, 1, PRINTER_CAL,
                          due_date="2026-10-25", assignee="Alex"))
    assert assigned.size == (576, 480)
    assert assigned.tobytes() != plain.tobytes()


def test_deterministic():
    a = render("Take out trash", "Bins to the curb", 42, CAL)
    assert a == render("Take out trash", "Bins to the curb", 42, CAL)
    assert img(a).tobytes() == img(render("Take out trash", "Bins to the curb", 42, CAL)).tobytes()


def test_golden_hash():
    b = render("Take out trash", "Bins to the curb", 42, CAL)
    assert hashlib.sha256(img(b).tobytes()).hexdigest() == GOLDEN


def test_long_title_steps_down():
    OUT.mkdir(exist_ok=True)
    short = render("Trash", None, 1, CAL)
    longer = render("Clean out the garage before the weekend", "Boxes by the door", 2, CAL)
    (OUT / "short.png").write_bytes(short)
    (OUT / "long.png").write_bytes(longer)
    assert img(longer).size == (576, 640)
    assert short != longer


def test_title_overflow():
    with pytest.raises(Overflow) as e:
        render("word " * 60, None, 1, CAL)
    assert e.value.field == "title"
    with pytest.raises(Overflow):
        render("Supercalifragilisticexpialidocious" * 2, None, 1, CAL)


def test_description_overflow():
    with pytest.raises(Overflow) as e:
        render("Trash", "lorem ipsum " * 200, 1, CAL)
    assert e.value.field == "description"


def test_script_literal():
    render("<script> alert(1) </script>", "<b>x</b>", 1, CAL)
