import os


def web_auth_required():
    raw = os.environ.get("TASK_STAB_WEB_AUTH_REQUIRED", "true").strip().lower()
    if raw not in {"true", "false", "1", "0"}:
        raise ValueError("TASK_STAB_WEB_AUTH_REQUIRED must be true, false, 1, or 0")
    return raw in {"true", "1"}


def main():
    import uvicorn

    from .app import create_app

    app = create_app(os.environ.get("TASK_STAB_DB", "/data/task-stab.db"), os.environ.get("TASK_STAB_HUB_TOKEN", ""),
                     os.environ.get("TASK_STAB_HOUSEHOLD_PASSWORD_HASH") or None,
                     os.environ.get("TASK_STAB_SECURE_COOKIES") == "1", web_auth_required())
    uvicorn.run(app, host="0.0.0.0", port=8000)
