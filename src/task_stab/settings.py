import ipaddress
import re

from pydantic import BaseModel, Field, field_validator

_HOSTNAME = re.compile(r"^(?=.{1,253}$)[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?(\.[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?)*$")


class PrinterSettings(BaseModel):
    host: str
    port: int = Field(ge=1, le=65535)
    active_calibration: str

    @field_validator("host")
    @classmethod
    def _host(cls, v):
        try:
            ipaddress.ip_address(v)
        except ValueError:
            if not _HOSTNAME.match(v):
                raise ValueError("host must be an IP address or hostname")
        return v


def load(conn):
    r = conn.execute("SELECT * FROM settings WHERE id=1").fetchone()
    return {"host": r["printer_host"], "port": r["printer_port"], "active_calibration": r["active_calibration"]}


def save(conn, settings):
    known = conn.execute("SELECT 1 FROM calibrations WHERE version=?", (settings.active_calibration,)).fetchone()
    if known is None:
        raise ValueError(f"unknown calibration {settings.active_calibration!r}")
    conn.execute(
        "UPDATE settings SET printer_host=?, printer_port=?, active_calibration=? WHERE id=1",
        (settings.host, settings.port, settings.active_calibration),
    )
