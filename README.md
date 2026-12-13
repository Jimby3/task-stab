![task-stab](docs/banner.svg)

A household ticket queue with a phone web app and a Discord bot front end.

<img src="docs/media/phone.png" width="320" alt="A sample ticket on a phone: the exact print preview above the title, description, due date, and assignee fields.">

## What it does

- Turns a chore into a ticket with a title, notes, a due date, and an assignee.
- Shows the exact ticket image before it prints on a thermal receipt printer.
- Prints a ticket once for each confirmation. After an unclear send, it waits for you to decide on a reprint.
- Gives a Discord bot a JSON API to draft, correct, confirm, and report tickets. The bot is a separate service.

## Quick start

You need Docker with Compose and `openssl`. You do not need a printer to try it.

```sh
git clone https://github.com/Jimby3/task-stab.git && cd task-stab
printf 'TASK_STAB_HUB_TOKEN=%s\nTASK_STAB_WEB_AUTH_REQUIRED=0\n' "$(openssl rand -hex 32)" > .env
docker compose up -d --build --wait
```

Open `http://127.0.0.1:8095` and select **New ticket**. The port is open on this computer only, and this setup has no password.

Stop it and delete its data with `docker compose down -v`.

## Test

```sh
uv run pytest
```

## Architecture

```mermaid
flowchart LR
  P[Phone browser] --> W[FastAPI web app and JSON API]
  D[Discord bot] -->|bearer token| W
  W --> S[(SQLite)]
  K[Print worker] --> S
  K -->|ESC/POS over TCP| T[Thermal printer]
```

The web app draws each ticket as a PNG and stores it in SQLite, so a reprint is always the same image. A confirmation adds a job to the queue. One worker takes jobs from the queue and sends them to the printer. If the connection breaks after the first byte, the job becomes `uncertain` and the worker does not send it again. Settings, backups, and the API are in [docs/OPERATIONS.md](docs/OPERATIONS.md).

## Status

In use in one household. This is a public copy of a private repository, so it starts with one commit.
