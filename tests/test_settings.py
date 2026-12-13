import pytest
from pydantic import ValidationError

from task_stab.db import connect, migrate
from task_stab.settings import PrinterSettings, load, save


def test_bad_port():
    for p in (0, 70000):
        with pytest.raises(ValidationError):
            PrinterSettings(host="10.0.0.5", port=p, active_calibration="provisional-1")


def test_bad_host():
    with pytest.raises(ValidationError):
        PrinterSettings(host="not a host", port=9100, active_calibration="provisional-1")


def test_unknown_calibration(tmp_path):
    c = connect(tmp_path / "s.db"); migrate(c)
    with pytest.raises(ValueError):
        save(c, PrinterSettings(host="printer.lan", port=9100, active_calibration="nope"))
    save(c, PrinterSettings(host="10.0.0.5", port=9100, active_calibration="provisional-1"))
    assert load(c)["host"] == "10.0.0.5"
