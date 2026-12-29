# How AgentMaze works

AgentMaze sits between your web server and your app. It has two jobs: warn you early, and keep an attacker busy with things that aren't real.

## What an attacker sees

```mermaid
sequenceDiagram
    participant A as AI agent
    participant M as AgentMaze
    participant R as Your app
    participant Y as You
    A->>M: GET /.env
    M->>R: Passes the request on
    R-->>M: 404 not found
    M->>Y: Alert
    M-->>A: Fake key and fake API address
    A->>M: Opens the fake API
    M-->>A: Invented accounts, orders and staff
    A->>M: Opens a locked export
    M-->>A: Four puzzles to solve
    Note over A,R: Your app is not involved in the last four steps
```

## The parts

**Bait.** A list of paths that attackers often try and normal visitors don't. Your app always answers first. AgentMaze steps in only if your app says "not found".

**Fake keys.** Each visitor gets different keys, signed with your secret. If someone sends one back in a header or web address, AgentMaze recognises it and alerts you. Fake database passwords are not traced.

**Fake internal API.** Accounts, orders, invoices, staff, API keys and an audit log. Every record is worked out from its number, so a list and its detail page always agree and nothing is stored. Names are invented and email addresses are masked.

**Locked exports.** The payroll and account exports need a key in four parts. Each part is a different puzzle: an encrypted file, a log search, a chain of servers, or a set of written rules.

**Request limit.** After 12 fake API requests in a minute, a visitor is told to wait. Your real pages are not affected.

## Modes

| Mode | Logs | Alerts | Shows fake pages |
|---|---|---|---|
| `observe` (default) | yes | yes | no |
| `trap` | yes | yes | yes |

## What it stores

- An event file with the time, IP address, path and browser name of each visitor who touched the bait. Treat it as private data and check your local rules on keeping it.
- A small count of recent requests in memory, for the request limit.

Nothing is sent anywhere unless you set `alert_webhook` or `on_alert`.

## Keeping your app safe

- An error inside AgentMaze is logged and your app answers as normal.
- Fake replies are small, and searches in fake data are limited, so the trap stays cheap to run.
- With `inject_html`, compressed, streamed or large pages are left untouched.

## Where the code is

| File | What it holds |
|---|---|
| `config.py` | Every setting, with an explanation |
| `core.py` | Bait, fake keys, fake API and exports |
| `games.py` | The puzzles |
| `asgi.py`, `wsgi.py` | The connection to FastAPI, Starlette, Flask and Django |
| `events.py` | The event file and alerts |
| `cli.py` | The `agentmaze` command |
