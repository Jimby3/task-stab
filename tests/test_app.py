import pytest
from fastapi.testclient import TestClient

from task_stab.app import create_app

H = {"Authorization": "Bearer secret"}


@pytest.fixture
def client(tmp_path):
    return TestClient(create_app(tmp_path / "a.db", "secret"))


def test_empty_token_refused(tmp_path):
    with pytest.raises(ValueError):
        create_app(tmp_path / "a.db", "")


def test_healthz_open(client):
    assert client.get("/healthz").json() == {"ok": True}


@pytest.mark.parametrize("method,path", [
    ("post", "/api/drafts"), ("get", "/api/drafts/1"), ("patch", "/api/drafts/1"),
    ("post", "/api/drafts/1/cancel"), ("patch", "/api/drafts/1/discord"),
    ("get", "/api/drafts/1/image"), ("get", "/api/snapshots/1/image"), ("get", "/api/tickets"),
    ("post", "/api/drafts/1/confirm"), ("post", "/api/snapshots/1/reprint"),
    ("get", "/api/snapshots/1/jobs"), ("get", "/api/jobs/1"), ("get", "/api/drafts?thread=1"), ("post", "/api/drafts/1/corrections"),
    ("get", "/api/outcomes"), ("post", "/api/outcomes/1/reported"), ("post", "/api/jobs/1/cancel"),
])
def test_requires_token(client, method, path):
    assert getattr(client, method)(path).status_code == 401
    assert getattr(client, method)(path, headers={"Authorization": "Bearer wrong"}).status_code == 401


def make(client, key="k", **kw):
    return client.post("/api/drafts", headers=H, json={"idempotency_key": key, "source_text": "s", **kw})


def test_happy_path(client):
    r = make(client)
    assert r.status_code == 201 and r.json()["state"] == "incomplete"
    did = r.json()["id"]
    assert make(client).status_code == 200
    assert client.get(f"/api/drafts/{did}/image", headers=H).status_code == 404
    r = client.patch(f"/api/drafts/{did}", headers=H, json={"expected_revision": 0, "title": "Trash", "description": "bins"})
    assert r.status_code == 200 and r.json()["order_number"] == 1
    img = client.get(f"/api/drafts/{did}/image", headers=H)
    assert img.headers["content-type"] == "image/png" and img.content.startswith(b"\x89PNG")
    snap = r.json()["current_snapshot_id"]
    assert client.get(f"/api/snapshots/{snap}/image", headers=H).content == img.content
    r = client.patch(f"/api/drafts/{did}/discord", headers=H, json={"thread": "T", "current_question": "when?"})
    assert r.json()["discord"]["thread"] == "T"
    assert client.get("/api/tickets", headers=H).json()[0]["id"] == did
    r = client.post(f"/api/drafts/{did}/cancel", headers=H, json={"expected_revision": 1})
    assert r.json()["state"] == "canceled"


def test_api_accepts_ticket_metadata_and_preserves_it_on_title_correction(client):
    d = make(client, title="Trash", due_date="2026-10-25", assignee="Alex").json()
    assert d["due_date"] == "2026-10-25" and d["assignee"] == "Alex"
    r = client.patch(f"/api/drafts/{d['id']}", headers=H,
                     json={"expected_revision": 1, "title": "Take bins out"})
    assert r.status_code == 200
    assert r.json()["due_date"] == "2026-10-25" and r.json()["assignee"] == "Alex"


def test_conflicts_and_overflow(client):
    did = make(client, title="A").json()["id"]
    r = client.patch(f"/api/drafts/{did}", headers=H, json={"expected_revision": 0, "title": "B"})
    assert r.status_code == 409
    r = client.patch(f"/api/drafts/{did}", headers=H, json={"expected_revision": 1, "title": "word " * 60})
    assert r.status_code == 422 and r.json()["detail"]["field"] == "title"
    assert client.get("/api/drafts/999", headers=H).status_code == 404


def test_script_title_is_json_string(client):
    r = make(client, title="<script> alert(1) </script>")
    assert r.headers["content-type"] == "application/json"
    assert r.json()["title"] == "<script> alert(1) </script>"


def test_job_api_codes(client):
    d = client.post("/api/drafts", headers=H, json={"idempotency_key": "k", "source_text": "t", "title": "Trash"}).json()
    body = {"expected_revision": 1, "idempotency_key": "c1"}
    j = client.post(f"/api/drafts/{d['id']}/confirm", headers=H, json=body).json()
    assert j["state"] == "queued"
    assert client.post(f"/api/drafts/{d['id']}/confirm", headers=H, json=body).json()["id"] == j["id"]
    r = client.post(f"/api/drafts/{d['id']}/confirm", headers=H, json={**body, "idempotency_key": "c2"})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "already_confirmed"
    r = client.post(f"/api/snapshots/{j['snapshot_id']}/reprint", headers=H, json={"idempotency_key": "r"})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "job_active"
    assert client.get(f"/api/snapshots/{j['snapshot_id']}/jobs", headers=H).json()[0]["id"] == j["id"]
    assert client.post(f"/api/jobs/{j['id']}/cancel", headers=H).json()["state"] == "canceled"
    r = client.post(f"/api/jobs/{j['id']}/cancel", headers=H)
    assert r.status_code == 409 and r.json()["detail"]["code"] == "not_queued"
    assert client.get("/api/jobs/999", headers=H).status_code == 404


def test_hub_thread_corrections_outcomes(client):
    did = make(client, discord={"thread": "T"}).json()["id"]
    d = client.get("/api/drafts", headers=H, params={"thread": "T"}).json()
    assert d["id"] == did and d["source_text"] == "s" and d["recent_corrections"] == []
    assert client.get("/api/drafts", headers=H, params={"thread": "nope"}).status_code == 404
    for i in range(7):
        r = client.post(f"/api/drafts/{did}/corrections", headers=H, json={"message_id": f"m{i}", "text": f"c{i}"})
    assert r.json()["recent_corrections"] == ["c2", "c3", "c4", "c5", "c6"]
    client.post(f"/api/drafts/{did}/corrections", headers=H, json={"message_id": "m6", "text": "dup"})
    assert client.get(f"/api/drafts/{did}", headers=H).json()["recent_corrections"][-1] == "c6"
    client.patch(f"/api/drafts/{did}", headers=H, json={"expected_revision": 0, "title": "T"})
    client.post(f"/api/drafts/{did}/confirm", headers=H, json={"expected_revision": 1, "idempotency_key": "k"}).json()
    assert client.get(f"/api/drafts/{did}", headers=H).json()["confirmed"]
    assert client.post(f"/api/drafts/{did}/corrections", headers=H, json={"message_id": "new", "text": "x"}).status_code == 409
