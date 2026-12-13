# Operations

## Settings

| Variable | Default | Meaning |
|---|---|---|
| `TASK_STAB_HUB_TOKEN` | none | Required. Bearer token for every `/api` route. The service does not start without it. |
| `TASK_STAB_DB` | `/data/task-stab.db` | Database path. |
| `TASK_STAB_WEB_AUTH_REQUIRED` | `true` | `true` or `1` requires a login. `false` or `0` opens the pages without a password. Other values stop startup. |
| `TASK_STAB_HOUSEHOLD_PASSWORD_HASH` | none | PBKDF2 hash for the login. |
| `TASK_STAB_SECURE_COOKIES` | `0` | Set `1` when HTTPS serves the pages. |
| `TASK_STAB_CONNECT_TIMEOUT` | `3` | Printer connect timeout in seconds. |
| `TASK_STAB_SEND_TIMEOUT` | `15` | Printer send timeout in seconds. |
| `TASK_STAB_POLL_SECONDS` | `1` | Worker poll interval in seconds. |
| `TASK_STAB_RETRY_DELAYS` | `5,10` | Waits between connect attempts in seconds. Two waits give three attempts. |

Make a password hash:

```sh
docker compose run --rm --no-deps -it task-stab python -m task_stab.web hash
```

## Network

The web port binds to loopback only. Publish it through a private HTTPS proxy such as Tailscale Serve.
Use `TASK_STAB_WEB_AUTH_REQUIRED=0` only behind a network that you trust.
Every form carries a CSRF token, and every change checks the request origin. `/api` always needs the token.
Do not use the API token in a browser.

## Printer and print jobs

Set the printer address on the Printer page. It must be a literal LAN address. Saving never prints.
A feed change makes a new calibration version, so unprinted tickets get a new preview.

- `sent`: the worker wrote all bytes to the socket. It does not prove that paper came out.
- `failed`: the worker could not connect after the retries.
- `uncertain`: some bytes may have reached the printer. The worker never sends this job again.

Use Reprint after you check the paper. The other terms are in the [glossary](../GLOSSARY.md).
Run one worker only. It holds a lock on `worker.lock` beside the database.

## Backups

`scripts/backup.py` uses the SQLite online backup API, checks integrity, and keeps the newest copies:

```sh
python scripts/backup.py --database /data/task-stab.db --directory /backups --keep 14
```

`deploy/` has an example systemd service and timer for a daily backup. Change the paths first.

## Restore

1. Stop the API and the worker.
2. Run `python scripts/restore.py /backups/<file>.db /data/task-stab.db` on a new volume.
3. Set `TASK_STAB_VOLUME_NAME` to that volume and start the API.
4. Review each queued or uncertain job. Then start the worker.

The restore cancels queued jobs and marks jobs in progress as uncertain.

## API for a bot

| Route | Use |
|---|---|
| `POST /api/drafts` | Create a draft. An idempotency key stops duplicates. |
| `GET /api/drafts?thread=` | Find the draft for a chat thread. |
| `POST /api/drafts/{id}/corrections` | Record a correction. |
| `GET /api/outcomes` | List print outcomes that the bot did not report yet. |
| `POST /api/outcomes/{job_id}/reported` | Mark an outcome as reported. |
