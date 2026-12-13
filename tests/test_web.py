import re

import pytest
from fastapi.testclient import TestClient

from task_stab import jobs
from task_stab.app import create_app
from task_stab import web_auth_required
from task_stab.web import hash_password

PW = "correct horse"
VERIFIER = hash_password(PW)


def make(tmp_path, verifier=VERIFIER):
    app = create_app(tmp_path / "w.db", "hubtoken", verifier)
    return TestClient(app, base_url="http://testserver"), app


@pytest.fixture
def client(tmp_path):
    return make(tmp_path)[0]


def csrf_of(html):
    return re.search(r'name="csrf" value="([^"]+)"', html).group(1)


def login(c, pw=PW):
    page = c.get("/login")
    return c.post("/login", data={"password": pw, "csrf": csrf_of(page.text)}, follow_redirects=False)


@pytest.fixture
def authed(client):
    assert login(client).status_code == 303
    return client


def token(c, path="/new"):
    return csrf_of(c.get(path).text)


def new_ticket(c, title="Take out trash", description=""):
    r = c.post("/new", data={"title": title, "description": description, "key": "k" + title, "csrf": token(c)},
               follow_redirects=False)
    assert r.status_code == 303, r.text
    return int(r.headers["location"].rsplit("/", 1)[1])


# ---- auth

@pytest.mark.parametrize("path", ["/", "/new", "/settings", "/drafts/1", "/snapshots/1"])
def test_pages_redirect_to_login(client, path):
    r = client.get(path, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/login"


def test_lan_mode_opens_web_without_household_password(tmp_path):
    app = create_app(tmp_path / "lan.db", "hubtoken", web_auth_required=False)
    c = TestClient(app, base_url="http://testserver")
    home = c.get("/")
    assert home.status_code == 200
    assert "/new" in home.text and "/settings" in home.text
    assert c.get("/login", follow_redirects=False).headers["location"] == "/"
    assert c.get("/api/tickets").status_code == 401
    page = c.get("/new")
    r = c.post("/new", data={"title": "LAN ticket", "description": "", "key": "lan-1",
                              "csrf": csrf_of(page.text)}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith("/drafts/")


def test_png_requires_session(client):
    assert client.get("/snapshots/1.png").status_code == 401


def test_hub_token_is_not_a_session(client):
    r = client.get("/", headers={"Authorization": "Bearer hubtoken"}, follow_redirects=False)
    assert r.status_code == 303


def test_session_does_not_open_api(authed):
    assert authed.get("/api/tickets").status_code == 401


def test_wrong_password(client):
    r = login(client, "nope")
    assert r.status_code == 401 and "Wrong password" in r.text and "ts_session" not in r.headers.get("set-cookie", "")


def test_login_needs_csrf(client):
    client.get("/login")
    assert client.post("/login", data={"password": PW, "csrf": "bad"}).status_code == 403


def test_throttle(client):
    for _ in range(5):
        assert login(client, "bad").status_code == 401
    assert login(client, "bad").status_code == 429
    assert login(client, PW).status_code == 429


def test_cookie_flags(client):
    r = login(client)
    c = r.headers["set-cookie"].lower()
    assert "httponly" in c and "samesite=lax" in c and "max-age=" in c


def test_logout_invalidates(authed):
    t = token(authed)
    assert authed.post("/logout", data={"csrf": t}, follow_redirects=False).status_code == 303
    assert authed.get("/", follow_redirects=False).status_code == 303


def test_password_rotation_invalidates(tmp_path):
    c, _ = make(tmp_path)
    login(c)
    assert c.get("/", follow_redirects=False).status_code == 200
    c2, _ = make(tmp_path, hash_password("new password"))
    c2.cookies.update(c.cookies)
    assert c2.get("/", follow_redirects=False).status_code == 303


def test_csrf_rejected_on_mutation(authed):
    r = authed.post("/new", data={"title": "x", "key": "k", "csrf": "wrong"})
    assert r.status_code == 403
    r = authed.post("/new", data={"title": "x", "key": "k", "csrf": token(authed)},
                    headers={"Origin": "http://evil.example"})
    assert r.status_code == 403


def test_no_store_and_no_secrets(authed):
    r = authed.get("/")
    assert r.headers["cache-control"] == "no-store"
    assert "hubtoken" not in r.text and VERIFIER not in r.text


def test_no_login_creates_session_and_keeps_mutation_protections(tmp_path):
    c = TestClient(create_app(tmp_path / "anonymous.db", "hubtoken", None, False, False),
                   base_url="http://testserver")
    page = c.get("/")
    assert page.status_code == 200 and 'href="/new"' in page.text
    assert "Log out" not in page.text and "login" not in page.text.lower()
    assert "ts_session=" in page.headers["set-cookie"]
    c.cookies.clear()
    assert c.get("/snapshots/1.png").status_code == 401
    c.get("/")
    csrf = token(c)
    assert c.post("/new", data={"title": "No", "key": "no", "csrf": csrf},
                  headers={"Origin": "http://evil.example"}).status_code == 403
    assert c.post("/new", data={"title": "No", "key": "no", "csrf": "bad"}).status_code == 403
    created = c.post("/new", data={"title": "Yes", "key": "yes", "csrf": csrf},
                     follow_redirects=False)
    assert created.status_code == 303
    image = re.search(r'src="(/snapshots/\d+\.png)"', c.get(created.headers["location"]).text)
    assert image and c.get(image.group(1)).status_code == 200
    assert c.get("/api/tickets").status_code == 401
    assert c.get("/api/tickets", headers={"Authorization": "Bearer hubtoken"}).status_code == 200


def test_auth_mode_change_invalidates_anonymous_session(tmp_path):
    path = tmp_path / "mode.db"
    anon = TestClient(create_app(path, "hubtoken", None, False, False), base_url="http://testserver")
    assert anon.get("/").status_code == 200
    password = TestClient(create_app(path, "hubtoken", VERIFIER), base_url="http://testserver")
    password.cookies.update(anon.cookies)
    assert password.get("/", follow_redirects=False).headers["location"] == "/login"
    assert anon.get("/login", follow_redirects=False).headers["location"] == "/"


def test_web_auth_setting_defaults_and_rejects_invalid(monkeypatch):
    monkeypatch.delenv("TASK_STAB_WEB_AUTH_REQUIRED", raising=False)
    assert web_auth_required() is True
    monkeypatch.setenv("TASK_STAB_WEB_AUTH_REQUIRED", "false")
    assert web_auth_required() is False
    monkeypatch.setenv("TASK_STAB_WEB_AUTH_REQUIRED", "0")
    assert web_auth_required() is False
    monkeypatch.setenv("TASK_STAB_WEB_AUTH_REQUIRED", "off")
    with pytest.raises(ValueError, match="must be true, false, 1, or 0"):
        web_auth_required()


# ---- entry, preview, correction, cancel

def test_entry_preview_and_escaping(authed):
    did = new_ticket(authed, "<i>Hi</i>", "<b>x</b>")
    page = authed.get(f"/drafts/{did}")
    assert "<i>Hi</i>" not in page.text and "&lt;i&gt;Hi&lt;/i&gt;" in page.text
    assert re.search(r'src="/snapshots/\d+\.png"', page.text)


def test_due_date_and_assignee_can_be_set_and_corrected(authed):
    page = authed.get("/new")
    r = authed.post("/new", data={"title": "Take out bins", "description": "", "due_date": "2026-10-25",
                                   "assignee": "Alex", "key": "metadata-1", "csrf": csrf_of(page.text)},
                    follow_redirects=False)
    did = int(r.headers["location"].rsplit("/", 1)[1])
    ticket = authed.get(f"/drafts/{did}")
    assert 'value="2026-10-25"' in ticket.text and 'value="Alex"' in ticket.text
    png = re.search(r'src="(/snapshots/\d+\.png)"', ticket.text).group(1)
    old_image = authed.get(png).content
    t = csrf_of(ticket.text)
    r = authed.post(f"/drafts/{did}/edit", data={"title": "Take out bins", "description": "",
                                                "due_date": "2026-10-26", "assignee": "Sam",
                                                "revision": 1, "csrf": t}, follow_redirects=False)
    assert r.status_code == 303
    updated = authed.get(f"/drafts/{did}")
    new_image = re.search(r'src="(/snapshots/\d+\.png)"', updated.text).group(1)
    assert authed.get(new_image).content != old_image


def test_due_date_validation(authed):
    r = authed.post("/new", data={"title": "Take out bins", "due_date": "tomorrow",
                                  "key": "bad-date", "csrf": token(authed)})
    assert r.status_code == 422


def test_assignee_length_validation(authed):
    r = authed.post("/new", data={"title": "Take out bins", "assignee": "J" * 31,
                                  "key": "long-assignee", "csrf": token(authed)})
    assert r.status_code == 422


def test_validation_preserves_text(authed):
    r = authed.post("/new", data={"title": "", "description": "keep me", "key": "k", "csrf": token(authed)})
    assert r.status_code == 422 and "keep me" in r.text and "Title is required" in r.text


def test_overflow_preserves_form(authed):
    r = authed.post("/new", data={"title": "ok", "description": "word " * 600, "key": "k9", "csrf": token(authed)})
    assert r.status_code == 422 and "word word" in r.text


def test_correction_makes_new_revision_and_stale_tab(authed):
    did = new_ticket(authed)
    t = token(authed, f"/drafts/{did}")
    ok = authed.post(f"/drafts/{did}/edit", data={"title": "New", "revision": 1, "csrf": t}, follow_redirects=False)
    assert ok.status_code == 303
    stale = authed.post(f"/drafts/{did}/edit", data={"title": "Old tab", "revision": 1, "csrf": t})
    assert stale.status_code == 409 and "changed" in stale.text


def test_double_submit_new_makes_one_draft(authed):
    t = token(authed)
    for _ in range(2):
        authed.post("/new", data={"title": "Dup", "key": "same", "csrf": t})
    assert authed.get("/").text.count("Dup") == 1


def test_cancel_stays_in_history(authed):
    did = new_ticket(authed, "Gone")
    t = token(authed, f"/drafts/{did}")
    assert authed.post(f"/drafts/{did}/cancel", data={"revision": 1, "csrf": t}, follow_redirects=False).status_code == 303
    assert "canceled" in authed.get("/").text
    assert authed.post(f"/drafts/{did}/cancel", data={"revision": 1, "csrf": t}).status_code == 409


# ---- print and reprint

def printform(c, did):
    html = c.get(f"/drafts/{did}").text
    return {k: re.search(rf'name="{k}" value="([^"]+)"', html).group(1) for k in ("csrf", "revision", "snapshot", "key")}


def test_print_queues_and_replay_is_idempotent(authed, tmp_path):
    did = new_ticket(authed)
    f = printform(authed, did)
    for _ in range(2):
        assert authed.post(f"/drafts/{did}/print", data=f, follow_redirects=False).status_code == 303
    page = authed.get(f"/drafts/{did}").text
    assert page.count("confirm #") == 1 and "Queued" in page


def test_png_equals_job_hash(authed, tmp_path):
    import hashlib
    from task_stab.db import connect
    did = new_ticket(authed)
    f = printform(authed, did)
    authed.post(f"/drafts/{did}/print", data=f)
    png = authed.get(f"/snapshots/{f['snapshot']}.png")
    assert png.headers["content-type"] == "image/png" and png.headers["cache-control"] == "no-store"
    job_hash = connect(tmp_path / "w.db").execute("SELECT image_sha256 FROM print_jobs").fetchone()[0]
    assert hashlib.sha256(png.content).hexdigest() == job_hash


def test_print_stale_snapshot_rejected(authed):
    did = new_ticket(authed)
    f = printform(authed, did)
    authed.post(f"/drafts/{did}/edit", data={"title": "Changed", "revision": 1, "csrf": f["csrf"]})
    r = authed.post(f"/drafts/{did}/print", data=f)
    assert r.status_code == 409


def test_reprint_flow_and_uncertain_warning(authed, tmp_path):
    from task_stab.db import connect
    did = new_ticket(authed)
    f = printform(authed, did)
    authed.post(f"/drafts/{did}/print", data=f)
    page = authed.get(f"/snapshots/{f['snapshot']}")
    form = {"csrf": csrf_of(page.text), "key": re.search(r'name="key" value="([^"]+)"', page.text).group(1)}
    assert authed.post(f"/snapshots/{f['snapshot']}/reprint", data=form).status_code == 409  # job still queued
    conn = connect(tmp_path / "w.db")
    conn.execute("UPDATE print_jobs SET state='uncertain'")
    page = authed.get(f"/snapshots/{f['snapshot']}")
    assert "may already have printed" in page.text
    r = authed.post(f"/snapshots/{f['snapshot']}/reprint", data=form, follow_redirects=False)
    assert r.status_code == 303
    again = authed.post(f"/snapshots/{f['snapshot']}/reprint", data=form, follow_redirects=False)
    assert again.status_code == 303
    assert conn.execute("SELECT count(*) FROM print_jobs").fetchone()[0] == 2
    h = conn.execute("SELECT DISTINCT image_sha256 FROM print_jobs").fetchall()
    assert len(h) == 1


def test_sent_text_does_not_claim_paper(authed, tmp_path):
    from task_stab.db import connect
    did = new_ticket(authed)
    f = printform(authed, did)
    authed.post(f"/drafts/{did}/print", data=f)
    connect(tmp_path / "w.db").execute("UPDATE print_jobs SET state='sent'")
    assert "does not prove paper came out" in authed.get(f"/drafts/{did}").text


def test_cancel_queued_job(authed):
    did = new_ticket(authed)
    f = printform(authed, did)
    authed.post(f"/drafts/{did}/print", data=f)
    page = authed.get(f"/drafts/{did}").text
    jid = re.search(r"/jobs/(\d+)/cancel", page).group(1)
    assert authed.post(f"/jobs/{jid}/cancel", data={"csrf": csrf_of(page)}, follow_redirects=False).status_code == 303
    assert "Canceled before sending" in authed.get(f"/drafts/{did}").text


# ---- history

def test_history_pagination_and_incomplete_discord_draft(authed, tmp_path):
    from task_stab import drafts
    from task_stab.db import connect
    conn = connect(tmp_path / "w.db")
    drafts.create(conn, "discord-1", "Please buy milk")  # incomplete: no title
    for i in range(22):
        new_ticket(authed, f"Ticket {i:02d}")
    first = authed.get("/").text
    assert "Ticket 21" in first and "Ticket 02" in first and "Ticket 01" not in first
    assert 'href="/?before=' in first
    older = authed.get(re.search(r'href="(/\?before=\d+)"', first).group(1)).text
    assert "Ticket 01" in older and "Please buy milk" in older and "Older" not in older


# ---- settings

def test_settings_save_and_validation(authed, tmp_path):
    from task_stab.db import connect
    t = token(authed, "/settings")
    base = {"port": 9100, "feed_lines": 4, "csrf": t}
    for bad in ("printer.local", "http://1.2.3.4", "127.0.0.1", "0.0.0.0", "224.0.0.1", "300.1.1.1", ""):
        assert authed.post("/settings", data={**base, "host": bad}).status_code == 422, bad
    assert authed.post("/settings", data={**base, "host": "192.168.1.50", "port": 70000}).status_code == 422
    assert authed.post("/settings", data={**base, "host": "192.168.1.50", "feed_lines": 999}).status_code == 422
    ok = authed.post("/settings", data={**base, "host": "192.168.1.50", "feed_lines": 6})
    assert ok.status_code == 200 and "Nothing was printed" in ok.text
    conn = connect(tmp_path / "w.db")
    st = conn.execute("SELECT * FROM settings").fetchone()
    assert st["printer_host"] == "192.168.1.50" and st["active_calibration"].startswith("web-")
    assert conn.execute("SELECT count(*) FROM print_jobs").fetchone()[0] == 0


def test_calibration_change_forces_fresh_preview(authed, tmp_path):
    did = new_ticket(authed)
    f = printform(authed, did)
    t = token(authed, "/settings")
    authed.post("/settings", data={"host": "192.168.1.50", "port": 9100, "feed_lines": 9, "csrf": t})
    r = authed.post(f"/drafts/{did}/print", data=f)  # old snapshot id
    assert r.status_code == 409 and "Printer settings changed" in r.text
    f2 = printform(authed, did)
    assert f2["snapshot"] != f["snapshot"]
    assert authed.post(f"/drafts/{did}/print", data=f2, follow_redirects=False).status_code == 303
