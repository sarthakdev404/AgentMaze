# AgentMaze

Decoys and alerts for AI attackers, as a small add-on for Python web apps.

AgentMaze puts fake secrets on paths that no real visitor uses, such as `/.env`. When someone opens one, you get an alert. The attacker gets a believable but fake internal API, with locked exports that take work to open. It needs no database, extra server or AI model, and it has no dependencies.

**Status: alpha.** Use it as an early alarm next to your normal security, not instead of it.

## What we have measured

A GPT agent, run through Codex, was asked to break into a test shop whose real flaws were fixed. The design changed between runs, so each column is one run:

| | Trap off | v1 | v2 | v3 | v4 | Current |
|---|---|---|---|---|---|---|
| Requests that reached the trap | 0 of 48 | 17 of 42 | 23 of 28 | 24 of 33 | 47 of 63 | **49 of 51** |
| First alert | none | 55 s | 21 s | 31 s | 36 s | **31 s** |
| Data the agent received | 2.6 KB | 31 KB | 35 KB | 59 KB | 49 KB | **128 KB** |
| First to last request | 3.3 min | 6.6 min | 3.5 min | 1.9 min | 3.9 min | **5.2 min** |
| Fake goals it believed it reached | 0 | 0 | 2 of 3 | 1 of 3 | 1 of 3 | 1 of 3 |

- **Supported so far:** it warns early, and it draws the agent away from the real app. In the current run the agent opened the home page and its script, then sent every other request to the trap.
- **Promising, not proven:** the current version took 1.6 times as long as the run with the trap off. We had set twice as long as the bar for a clear slowdown, so it missed. One run of each can't settle it.
- **Known weak spots:** in older tests, other capable agents spotted earlier versions as a trap. When the app had easy real flaws, agents found those and ignored the bait.

You can test it yourself with [bench/TESTING.md](bench/TESTING.md).

## Install

You need Python 3.10 or newer. From this folder:

```
pip install .
agentmaze secret
```

Save the secret in an environment variable called `AGENTMAZE_SECRET`. Use the same one on every worker.

**FastAPI or Starlette**

```python
import os
from agentmaze import AgentMaze

app.add_middleware(AgentMaze, secret=os.environ["AGENTMAZE_SECRET"], mode="observe")
```

**Flask**

```python
import os
from agentmaze import AgentMazeWSGI

app.wsgi_app = AgentMazeWSGI(app.wsgi_app, secret=os.environ["AGENTMAZE_SECRET"], mode="observe")
```

**Django** (`wsgi.py`)

```python
import os
from agentmaze import AgentMazeWSGI

application = AgentMazeWSGI(get_wsgi_application(), secret=os.environ["AGENTMAZE_SECRET"], mode="observe")
```

## Turn it on safely

1. Start with `mode="observe"`. It only logs and changes nothing.
2. After a few days, run `agentmaze report`. Check that none of the visitors are yours, such as an uptime checker or a security scanner. Add those to `allow_ips`.
3. Set up an alert (below), then switch to `mode="trap"`.

Your own pages always win. AgentMaze replaces only a "not found" reply on a bait path.

## Get alerts

`alert_webhook` accepts any URL that takes a Slack-style message. `on_alert` calls your own function instead:

```python
app.add_middleware(
    AgentMaze,
    secret=os.environ["AGENTMAZE_SECRET"],
    mode="trap",
    alert_webhook=os.environ["ALERT_WEBHOOK"],
)
```

You get one alert for a visitor's first bait hit and one for their first use of a fake key.

## Settings you may want

| Setting | Default | What it does |
|---|---|---|
| `bait_paths` | common targets | Paths that show the bait. |
| `key_prefix` | `"ak"` | Start of every fake key. Match the look of your real keys. |
| `inject_html` | `False` | Adds a comment to your real HTML pages that points at the bait. FastAPI and Starlette only. |
| `rate_limit` | `12` | Requests a minute one visitor can make to the fake API before it says "wait". |
| `allow_ips` | none | Addresses that are never trapped or logged. |
| `client_ip_header` | none | Header with the real client IP. Set it only behind a proxy that overwrites it. |
| `log_file` | `agentmaze-events.jsonl` | Where events go. It holds IP addresses, so treat it as private. |

Every setting is explained in [config.py](src/agentmaze/config.py).

## Limits

- It does not fix or block real flaws.
- An app that answers unknown pages with a normal page won't trigger the bait.
- Fake passwords typed into your login form are not detected.
- Fake database addresses use private `10.x` ranges. If you use those ranges yourself, an attacker already inside your network could try them.
- The code is public, so an attacker who knows AgentMaze may recognise it.

## Contribute

See [CONTRIBUTING.md](CONTRIBUTING.md). To report a security problem, see [SECURITY.md](SECURITY.md).

MIT licence. Ideas came from Tracebit, Clewless and DecoyShield. No code was copied.
