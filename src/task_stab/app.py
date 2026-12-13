import hmac
import threading
from typing import Optional
from datetime import date

from fastapi import APIRouter, Depends, FastAPI, Header, HTTPException, Query, Response
from pydantic import BaseModel, Field

from . import drafts, jobs
from .db import connect, migrate


class DiscordContext(BaseModel):
    guild: Optional[str] = None
    channel: Optional[str] = None
    source_message: Optional[str] = None
    thread: Optional[str] = None
    preview_message: Optional[str] = None
    current_question: Optional[str] = None


class CreateDraft(BaseModel):
    idempotency_key: str
    source_text: str
    discord: Optional[DiscordContext] = None
    title: Optional[str] = None
    description: Optional[str] = None
    due_date: Optional[date] = None
    assignee: Optional[str] = Field(default=None, max_length=30)


class CorrectDraft(BaseModel):
    expected_revision: int
    title: str
    description: Optional[str] = None
    due_date: Optional[date] = None
    assignee: Optional[str] = Field(default=None, max_length=30)


class CancelDraft(BaseModel):
    expected_revision: int


class ConfirmDraft(BaseModel):
    expected_revision: int
    idempotency_key: str


class Correction(BaseModel):
    message_id: str
    author_id: Optional[str] = None
    text: str


class Reported(BaseModel):
    message_id: str


class Reprint(BaseModel):
    idempotency_key: str


def create_app(db_path, token, household=None, secure_cookies=False, web_auth_required=True):
    if not token:
        raise ValueError("TASK_STAB_HUB_TOKEN must be set")
    conn = connect(db_path)
    migrate(conn)

    def auth(authorization: Optional[str] = Header(None)):
        scheme, _, given = (authorization or "").partition(" ")
        if scheme.lower() != "bearer" or not hmac.compare_digest(given.encode(), token.encode()):
            raise HTTPException(401, "invalid token", headers={"WWW-Authenticate": "Bearer"})

    lock = threading.Lock()  # one shared connection

    def guarded(fn):
        try:
            with lock:
                return fn()
        except drafts.NotFound as e:
            raise HTTPException(404, str(e))
        except drafts.Conflict as e:
            raise HTTPException(409, str(e))
        except jobs.JobError as e:
            raise HTTPException(409, {"code": e.code, "message": str(e)})
        except drafts.Overflow as e:
            raise HTTPException(422, {"field": e.field, "message": str(e)})

    app = FastAPI()
    api = APIRouter(prefix="/api", dependencies=[Depends(auth)])

    @app.get("/healthz")
    def healthz():
        return {"ok": True}

    @api.post("/drafts")
    def create(body: CreateDraft, response: Response):
        discord = body.discord.model_dump() if body.discord else None
        draft, created = guarded(lambda: drafts.create(
            conn, body.idempotency_key, body.source_text, discord, body.title, body.description,
            body.due_date.isoformat() if body.due_date else None, body.assignee))
        response.status_code = 201 if created else 200
        return draft

    @api.get("/drafts")
    def by_thread(thread: str):
        return guarded(lambda: drafts.by_thread(conn, thread))

    @api.post("/drafts/{draft_id}/corrections")
    def correction(draft_id: int, body: Correction):
        return guarded(lambda: drafts.add_correction(conn, draft_id, body.message_id, body.author_id, body.text))

    @api.get("/outcomes")
    def outcomes():
        return guarded(lambda: jobs.unreported(conn))

    @api.post("/outcomes/{job_id}/reported", status_code=204)
    def reported(job_id: int, body: Reported):
        guarded(lambda: jobs.mark_reported(conn, job_id, body.message_id))

    @api.get("/drafts/{draft_id}")
    def get(draft_id: int):
        return guarded(lambda: drafts.get(conn, draft_id))

    @api.patch("/drafts/{draft_id}")
    def correct(draft_id: int, body: CorrectDraft):
        fields = body.model_fields_set
        due_date = body.due_date.isoformat() if body.due_date else None
        kwargs = {k: v for k, v in {"due_date": due_date, "assignee": body.assignee}.items() if k in fields}
        return guarded(lambda: drafts.correct(conn, draft_id, body.expected_revision, body.title, body.description,
                                              **kwargs))

    @api.post("/drafts/{draft_id}/cancel")
    def cancel(draft_id: int, body: CancelDraft):
        return guarded(lambda: drafts.cancel(conn, draft_id, body.expected_revision))

    @api.patch("/drafts/{draft_id}/discord")
    def discord(draft_id: int, body: DiscordContext):
        fields = body.model_dump(include={"thread", "preview_message", "current_question"}, exclude_unset=True)
        return guarded(lambda: drafts.set_discord(conn, draft_id, **fields))

    @api.get("/drafts/{draft_id}/image")
    def image(draft_id: int):
        return Response(guarded(lambda: drafts.current_image(conn, draft_id)), media_type="image/png")

    @api.get("/snapshots/{snapshot_id}/image")
    def snapshot(snapshot_id: int):
        return Response(guarded(lambda: drafts.snapshot_image(conn, snapshot_id)), media_type="image/png")

    @api.get("/tickets")
    def tickets(limit: int = Query(20, ge=1, le=200)):
        return drafts.recent(conn, limit)

    @api.post("/drafts/{draft_id}/confirm")
    def confirm(draft_id: int, body: ConfirmDraft):
        return guarded(lambda: jobs.confirm(conn, draft_id, body.expected_revision, body.idempotency_key))

    @api.post("/snapshots/{snapshot_id}/reprint")
    def reprint(snapshot_id: int, body: Reprint):
        return guarded(lambda: jobs.reprint(conn, snapshot_id, body.idempotency_key))

    @api.get("/snapshots/{snapshot_id}/jobs")
    def snapshot_jobs(snapshot_id: int):
        return guarded(lambda: jobs.list_for_snapshot(conn, snapshot_id))

    @api.get("/jobs/{job_id}")
    def job(job_id: int):
        return guarded(lambda: jobs.get(conn, job_id))

    @api.post("/jobs/{job_id}/cancel")
    def cancel_job(job_id: int):
        return guarded(lambda: jobs.cancel(conn, job_id))

    app.include_router(api)
    if household or not web_auth_required:
        from fastapi.responses import RedirectResponse

        from .web import make_router

        router, Redirect = make_router(conn, lock, household, secure_cookies, web_auth_required)
        app.include_router(router)
        from importlib import resources

        from fastapi.staticfiles import StaticFiles

        app.mount("/static", StaticFiles(directory=str(resources.files("task_stab") / "static")))

        @app.exception_handler(Redirect)
        def _redirect(request, exc):
            return RedirectResponse(exc.to, 303)
    return app
