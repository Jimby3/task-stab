import base64
import hashlib
import hmac
import ipaddress
import secrets
import sys
import time
from datetime import date
from importlib import resources
from typing import Optional
from urllib.parse import urlparse

from fastapi import APIRouter, Form, HTTPException, Query, Request, Response
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

from . import drafts, jobs
from .drafts import _tx, _now
from .settings import PrinterSettings

COOKIE = "ts_session"
LOGIN_COOKIE = "ts_login"
YEAR = 400 * 86400  # longest cookie lifetime Chrome honors
PAGE = 20
THROTTLE_MAX, THROTTLE_WINDOW = 5, 300
ITERATIONS = 600_000

MESSAGES = {
    "stale_revision": "This ticket changed since you opened it. Review the new preview.",
    "preview_outdated": "Printer settings changed. Review the new preview before printing.",
    "already_confirmed": "This ticket was already confirmed. Use Reprint on its page.",
    "job_active": "A print job for this ticket is still queued or sending.",
    "does_not_fit": "This ticket no longer fits the printer width.",
    "key_reuse": "That request was already used for something else. Try again.",
    "not_queued": "That job is no longer queued.",
    "draft_canceled": "This draft was canceled.",
}


def hash_password(password, salt=None):
    salt = salt or secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, ITERATIONS)
    b = lambda x: base64.b64encode(x).decode()
    return f"pbkdf2${ITERATIONS}${b(salt)}${b(dk)}"


def check_password(password, stored):
    try:
        _, iters, salt, dk = stored.split("$")
        got = hashlib.pbkdf2_hmac("sha256", password.encode(), base64.b64decode(salt), int(iters))
        return hmac.compare_digest(got, base64.b64decode(dk))
    except ValueError:
        return False


def _sha(s):
    return hashlib.sha256(s.encode()).hexdigest()


class Redirect(Exception):
    def __init__(self, to):
        self.to = to


def make_router(conn, lock, verifier, secure_cookies=False, auth_required=True):
    gen = _sha(verifier) if auth_required else _sha("anonymous-session-mode")
    templates = Jinja2Templates(directory=str(resources.files("task_stab") / "templates"))
    router = APIRouter()

    def render(request, name, status=200, session=None, **ctx):
        r = templates.TemplateResponse(request, name, {"csrf": session["csrf"] if session else None,
                                                      "logged_in": session is not None,
                                                      "auth_required": auth_required, **ctx}, status_code=status)
        r.headers["Cache-Control"] = "no-store"
        raw = getattr(request.state, "new_session", None)
        if raw:
            r.set_cookie(COOKIE, raw, max_age=YEAR, httponly=True, samesite="lax", secure=secure_cookies)
        return r

    def same_origin(request):
        origin = request.headers.get("origin")
        if origin and urlparse(origin).netloc != request.headers.get("host"):
            raise HTTPException(403, "cross-origin request")
        if request.headers.get("sec-fetch-site", "same-origin") not in ("same-origin", "none"):
            raise HTTPException(403, "cross-site request")

    def session_of(request):
        raw = request.cookies.get(COOKIE)
        if not raw:
            return None
        with lock:
            row = conn.execute("SELECT * FROM web_sessions WHERE id_hash=?", (_sha(raw),)).fetchone()
        if row is None or row["verifier_gen"] != gen:
            return None
        return row

    def need(request):
        s = session_of(request)
        if s is None and not auth_required:
            raw = secrets.token_urlsafe(32)
            row = {"id_hash": _sha(raw), "csrf": secrets.token_urlsafe(24), "verifier_gen": gen}
            with lock:
                conn.execute("INSERT INTO web_sessions (id_hash, csrf, verifier_gen, created_at) VALUES (?,?,?,?)",
                             (row["id_hash"], row["csrf"], gen, _now()))
                s = conn.execute("SELECT * FROM web_sessions WHERE id_hash=?", (row["id_hash"],)).fetchone()
            request.state.new_session = raw
        if s is None:
            raise Redirect("/login")
        return s

    def need_post(request, csrf):
        same_origin(request)
        s = session_of(request)
        if s is None:
            if auth_required:
                raise Redirect("/login")
            raise HTTPException(403, "session required")
        if not hmac.compare_digest(csrf.encode(), s["csrf"].encode()):
            raise HTTPException(403, "bad CSRF token")
        return s

    def locked(fn):
        with lock:
            return fn()

    # ---- login

    @router.get("/login")
    def login_form(request: Request):
        if not auth_required:
            return RedirectResponse("/", 303)
        token = secrets.token_urlsafe(24)
        r = render(request, "login.html", error=None, login_csrf=token)
        r.set_cookie(LOGIN_COOKIE, token, httponly=True, samesite="strict", secure=secure_cookies)
        return r

    @router.post("/login")
    def login(request: Request, password: str = Form(""), csrf: str = Form("")):
        if not auth_required:
            return RedirectResponse("/", 303)
        same_origin(request)
        cookie = request.cookies.get(LOGIN_COOKIE, "")
        if not cookie or not hmac.compare_digest(cookie.encode(), csrf.encode()):
            raise HTTPException(403, "bad CSRF token")
        client = request.client.host if request.client else "?"
        now = time.time()

        def attempt():
            conn.execute("DELETE FROM login_failures WHERE at < ?", (now - THROTTLE_WINDOW,))
            n = conn.execute("SELECT count(*) FROM login_failures WHERE client=?", (client,)).fetchone()[0]
            if n >= THROTTLE_MAX:
                return "throttled"
            if not check_password(password, verifier):
                conn.execute("INSERT INTO login_failures (client, at) VALUES (?,?)", (client, now))
                return "bad"
            raw = secrets.token_urlsafe(32)
            conn.execute("INSERT INTO web_sessions (id_hash, csrf, verifier_gen, created_at) VALUES (?,?,?,?)",
                         (_sha(raw), secrets.token_urlsafe(24), gen, _now()))
            return raw

        res = locked(attempt)
        if res == "throttled":
            return render(request, "login.html", 429, error="Too many attempts. Wait a few minutes.", login_csrf=csrf)
        if res == "bad":
            return render(request, "login.html", 401, error="Wrong password.", login_csrf=csrf)
        r = RedirectResponse("/", 303)
        r.set_cookie(COOKIE, res, max_age=YEAR, httponly=True, samesite="lax", secure=secure_cookies)
        r.delete_cookie(LOGIN_COOKIE)
        return r

    @router.post("/logout")
    def logout(request: Request, csrf: str = Form("")):
        s = need_post(request, csrf)
        if auth_required:
            locked(lambda: conn.execute("DELETE FROM web_sessions WHERE id_hash=?", (s["id_hash"],)))
        else:
            return RedirectResponse("/", 303)
        r = RedirectResponse("/login", 303)
        r.delete_cookie(COOKIE)
        return r

    # ---- history

    def history_rows(before):
        q = "SELECT * FROM drafts"
        args = []
        if before:
            q += " WHERE id < ?"
            args.append(before)
        rows = conn.execute(q + " ORDER BY id DESC LIMIT ?", (*args, PAGE + 1)).fetchall()
        out = []
        for d in rows[:PAGE]:
            v = drafts._view(conn, d)
            states = conn.execute(
                "SELECT j.state FROM print_jobs j JOIN snapshots s ON s.id=j.snapshot_id WHERE s.draft_id=?"
                " ORDER BY j.id DESC LIMIT 1", (d["id"],)).fetchone()
            v["job_state"] = states["state"] if states else None
            v["source"] = conn.execute("SELECT text FROM sources WHERE id=?", (d["source_id"],)).fetchone()["text"]
            out.append(v)
        return out, (rows[PAGE - 1]["id"] if len(rows) > PAGE else None)

    @router.get("/")
    def home(request: Request, before: Optional[int] = Query(None)):
        s = need(request)
        rows, older = locked(lambda: history_rows(before))
        return render(request, "home.html", session=s, rows=rows, older=older)

    # ---- entry, preview, correction

    @router.get("/new")
    def new_form(request: Request):
        s = need(request)
        return render(request, "new.html", session=s, error=None, title="", description="", due_date="",
                      assignee="", key=secrets.token_urlsafe(12))

    @router.post("/new")
    def new(request: Request, title: str = Form(""), description: str = Form(""), key: str = Form(""),
            due_date: str = Form(""), assignee: str = Form(""), csrf: str = Form("")):
        s = need_post(request, csrf)
        title, description, assignee = title.strip(), description.strip(), assignee.strip()
        try:
            due_date = date.fromisoformat(due_date).isoformat() if due_date else None
            if len(assignee) > 30:
                raise ValueError("Assignee must be 30 characters or fewer.")
        except ValueError as e:
            return render(request, "new.html", 422, session=s, error=str(e), title=title,
                          description=description, due_date=due_date or "", assignee=assignee, key=key)
        if not title or not key:
            return render(request, "new.html", 422, session=s, error="Title is required.", title=title,
                          description=description, due_date=due_date or "", assignee=assignee,
                          key=key or secrets.token_urlsafe(12))
        try:
            d, _ = locked(lambda: drafts.create(conn, f"web:{key}", title + ("\n" + description if description else ""),
                                                None, title, description or None, due_date, assignee or None))
        except drafts.Overflow as e:
            return render(request, "new.html", 422, session=s, error=str(e), title=title,
                          description=description, due_date=due_date or "", assignee=assignee, key=key)
        return RedirectResponse(f"/drafts/{d['id']}", 303)

    def draft_page(request, s, draft_id, error=None, status=200):
        def load():
            d = drafts.get(conn, draft_id)
            if d["state"] == "ready":
                drafts.current_image(conn, draft_id)  # makes a fresh snapshot after a calibration change
                d = drafts.get(conn, draft_id)
            return d
        d = locked(load)
        snap = locked(lambda: conn.execute("SELECT * FROM snapshots WHERE id=?", (d["current_snapshot_id"],)).fetchone()) \
            if d["current_snapshot_id"] else None
        job_list = locked(lambda: jobs.list_for_snapshot(conn, snap["id"])) if snap else []
        return render(request, "draft.html", status, session=s, d=d, snap=snap, jobs=job_list, error=error,
                      key=secrets.token_urlsafe(12), STATE=STATE_TEXT)

    @router.get("/drafts/{draft_id}")
    def draft_view(request: Request, draft_id: int):
        s = need(request)
        try:
            return draft_page(request, s, draft_id)
        except drafts.NotFound:
            raise HTTPException(404)

    @router.post("/drafts/{draft_id}/edit")
    def draft_edit(request: Request, draft_id: int, title: str = Form(""), description: str = Form(""),
                   due_date: str = Form(""), assignee: str = Form(""), revision: int = Form(...), csrf: str = Form("")):
        s = need_post(request, csrf)
        title, description, assignee = title.strip(), description.strip(), assignee.strip()
        try:
            if not title:
                raise ValueError("Title is required.")
            due_date = date.fromisoformat(due_date).isoformat() if due_date else None
            if len(assignee) > 30:
                raise ValueError("Assignee must be 30 characters or fewer.")
            locked(lambda: drafts.correct(conn, draft_id, revision, title, description or None,
                                          due_date, assignee or None))
        except ValueError as e:
            return draft_page(request, s, draft_id, str(e), 422)
        except drafts.Conflict:
            return draft_page(request, s, draft_id, MESSAGES["stale_revision"], 409)
        except drafts.Overflow as e:
            return draft_page(request, s, draft_id, str(e), 422)
        except drafts.NotFound:
            raise HTTPException(404)
        return RedirectResponse(f"/drafts/{draft_id}", 303)

    @router.post("/drafts/{draft_id}/cancel")
    def draft_cancel(request: Request, draft_id: int, revision: int = Form(...), csrf: str = Form("")):
        s = need_post(request, csrf)
        try:
            locked(lambda: drafts.cancel(conn, draft_id, revision))
        except drafts.Conflict:
            return draft_page(request, s, draft_id, MESSAGES["stale_revision"], 409)
        except drafts.NotFound:
            raise HTTPException(404)
        return RedirectResponse(f"/drafts/{draft_id}", 303)

    @router.post("/drafts/{draft_id}/print")
    def draft_print(request: Request, draft_id: int, revision: int = Form(...), snapshot: int = Form(...),
                    key: str = Form(...), csrf: str = Form("")):
        s = need_post(request, csrf)
        try:
            def go():
                d = drafts.get(conn, draft_id)
                if d["current_snapshot_id"] != snapshot:
                    raise jobs.JobError("preview_outdated")
                return jobs.confirm(conn, draft_id, revision, f"web:{key}")
            locked(go)
        except jobs.JobError as e:
            return draft_page(request, s, draft_id, MESSAGES.get(e.code, e.code), 409)
        except drafts.NotFound:
            raise HTTPException(404)
        return RedirectResponse(f"/drafts/{draft_id}", 303)

    # ---- images, detail, reprint

    @router.get("/snapshots/{snapshot_id}.png")
    def snapshot_png(request: Request, snapshot_id: int):
        if session_of(request) is None:
            raise HTTPException(401)
        try:
            png = locked(lambda: drafts.snapshot_image(conn, snapshot_id))
        except drafts.NotFound:
            raise HTTPException(404)
        return Response(png, media_type="image/png", headers={"Cache-Control": "no-store"})

    def snapshot_page(request, s, snapshot_id, error=None, status=200):
        snap = locked(lambda: conn.execute(
            "SELECT id, draft_id, revision, order_number, calibration_version, image_sha256, width, height"
            " FROM snapshots WHERE id=?", (snapshot_id,)).fetchone())
        if snap is None:
            raise HTTPException(404)
        js = locked(lambda: jobs.list_for_snapshot(conn, snapshot_id))
        uncertain = any(j["state"] == "uncertain" for j in js)
        return render(request, "snapshot.html", status, session=s, snap=snap, jobs=js, uncertain=uncertain,
                      error=error, key=secrets.token_urlsafe(12), STATE=STATE_TEXT)

    @router.get("/snapshots/{snapshot_id}")
    def snapshot_view(request: Request, snapshot_id: int):
        return snapshot_page(request, need(request), snapshot_id)

    @router.post("/snapshots/{snapshot_id}/reprint")
    def reprint(request: Request, snapshot_id: int, key: str = Form(...), csrf: str = Form("")):
        s = need_post(request, csrf)
        try:
            locked(lambda: jobs.reprint(conn, snapshot_id, f"web:{key}"))
        except jobs.JobError as e:
            return snapshot_page(request, s, snapshot_id, MESSAGES.get(e.code, e.code), 409)
        except drafts.NotFound:
            raise HTTPException(404)
        return RedirectResponse(f"/snapshots/{snapshot_id}", 303)

    @router.post("/jobs/{job_id}/cancel")
    def job_cancel(request: Request, job_id: int, csrf: str = Form("")):
        s = need_post(request, csrf)
        try:
            j = locked(lambda: jobs.cancel(conn, job_id))
        except jobs.JobError as e:
            raise HTTPException(409, MESSAGES.get(e.code, e.code))
        except drafts.NotFound:
            raise HTTPException(404)
        return RedirectResponse(f"/snapshots/{j['snapshot_id']}", 303)

    # ---- settings

    def settings_ctx():
        st = conn.execute("SELECT * FROM settings WHERE id=1").fetchone()
        cal = conn.execute("SELECT * FROM calibrations WHERE version=?", (st["active_calibration"],)).fetchone()
        return {"host": st["printer_host"], "port": st["printer_port"], "cal": dict(cal)}

    @router.get("/settings")
    def settings_form(request: Request):
        s = need(request)
        return render(request, "settings.html", session=s, error=None, saved=False, **locked(settings_ctx))

    @router.post("/settings")
    def settings_save(request: Request, host: str = Form(""), port: int = Form(...), feed_lines: int = Form(...),
                      csrf: str = Form("")):
        s = need_post(request, csrf)
        host = host.strip()
        try:
            ip = ipaddress.ip_address(host)
            if ip.is_unspecified or ip.is_loopback or ip.is_multicast:
                raise ValueError("Use the printer's LAN address, not a loopback, unspecified or multicast address.")
            PrinterSettings(host=host, port=port, active_calibration="x")
        except ValueError as e:
            msg = str(e) if "LAN address" in str(e) else "Enter a literal IPv4 or IPv6 address and a port from 1 to 65535."
            ctx = locked(settings_ctx)
            ctx.update(host=host, port=port)
            return render(request, "settings.html", 422, session=s, error=msg, saved=False, **ctx)
        if not 0 <= feed_lines <= 255:
            ctx = locked(settings_ctx)
            return render(request, "settings.html", 422, session=s, error="Feed must be from 0 to 255 lines.",
                          saved=False, **ctx)

        def save():
            with _tx(conn):
                st = conn.execute("SELECT * FROM settings WHERE id=1").fetchone()
                cal = conn.execute("SELECT * FROM calibrations WHERE version=?", (st["active_calibration"],)).fetchone()
                version = cal["version"]
                if cal["feed_lines"] != feed_lines:
                    n = conn.execute("SELECT count(*) FROM calibrations").fetchone()[0] + 1
                    version = f"web-{n}"
                    row = dict(cal)
                    row.update(version=version, feed_lines=feed_lines)
                    conn.execute(f"INSERT INTO calibrations ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})",
                                 tuple(row.values()))
                conn.execute("UPDATE settings SET printer_host=?, printer_port=?, active_calibration=? WHERE id=1",
                             (host, port, version))
        locked(save)
        return render(request, "settings.html", session=s, error=None, saved=True, **locked(settings_ctx))

    return router, Redirect


STATE_TEXT = {
    "queued": "Queued. Waiting for the printer worker.",
    "sending": "Sending to the printer.",
    "sent": "Transmission completed. This does not prove paper came out.",
    "failed": "Failed. Nothing reached the printer.",
    "uncertain": "Uncertain. Some bytes may have reached the printer, so paper may already exist.",
    "canceled": "Canceled before sending.",
}


def main():
    import getpass
    if len(sys.argv) > 1 and sys.argv[1] == "hash":
        print(hash_password(getpass.getpass("Household password: ")))


if __name__ == "__main__":
    main()
