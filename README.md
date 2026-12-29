<p align="center"><img src="docs/banner.svg" alt="AgentMaze" width="100%"></p>

<p align="center">
<a href="https://github.com/sarthakdev404/AgentMaze/actions/workflows/tests.yml"><img src="https://github.com/sarthakdev404/AgentMaze/actions/workflows/tests.yml/badge.svg" alt="Test status"></a>
<img src="https://img.shields.io/badge/python-3.10%2B-3776ab" alt="Python 3.10 or newer">
<a href="LICENSE"><img src="https://img.shields.io/badge/licence-MIT-2ea043" alt="MIT licence"></a>
<img src="https://img.shields.io/badge/dependencies-none-2ea043" alt="No dependencies">
</p>

<h3 align="center">The best way to stop an AI attack? Let the AI think it won.</h3>

> **AgentMaze: an early alarm for AI attackers that leads them into a fake system instead of your real one.**

[How it works](#how-it-works) · [Results](#results) · [Install](#install) · [Docs](docs/HOW_IT_WORKS.md) · [Benchmarks](docs/BENCHMARKS.md) · [Contribute](CONTRIBUTING.md)

## Abstract

AI agents can now probe a web app on their own. AgentMaze is a small add-on for Python web apps that puts fake secrets on paths no real visitor uses, such as `/.env`. Opening one sends you an alert. The visitor then gets a fake internal API with invented accounts, orders and locked exports that take work to open.

We tested it with Claude and GPT agents on a local shop. In the three v1.3 runs, GPT-6 Luna set off the alarm within 36 seconds and sent 24 of 33, 47 of 63 and 49 of 51 requests to the trap. Claude agents often recognised the trap on v1.1. In one v1.3 run, Claude Opus 4.8 set off the alarm in 12 seconds, sent 81 of 97 requests to the trap and reported invented data as real.

**AgentMaze did not slow Claude down or burn more of its tokens.** With the trap on, Claude stopped after 7.3 minutes, believing it had won. With the trap off, it kept attacking the real shop for 23.9 minutes and used about three times as many output tokens. Use AgentMaze for early warning and distraction, not as a way to hold an attacker for longer.

## How it works

```mermaid
flowchart TD
    A([Request]) --> B{Fake key or<br/>fake API link?}
    B -- No --> C[Your app answers]
    C --> D{Not found, and<br/>on a bait path?}
    D -- No --> E([Visitor gets your<br/>normal reply])
    D -- Yes --> F[Fake secret is served]
    F --> G[[You get an alert]]
    F --> H[Fake internal API]
    B -- Yes --> H
    H --> I[Invented accounts,<br/>orders and staff]
    H --> J[Locked exports:<br/>four puzzles each]
    J --> K[More invented data]

    classDef real fill:#d9f2e4,stroke:#2b7a55,color:#10201c
    classDef fake fill:#ffe8c7,stroke:#b36b00,color:#10201c
    classDef alert fill:#ffd6d6,stroke:#b3261e,color:#10201c
    class C,E real
    class F,H,I,J,K fake
    class G alert
```

Green is your real app, orange is fake, and red is your alarm. This is `trap` mode. In `observe` mode AgentMaze only logs and alerts.

| It does | It doesn't |
|---|---|
| Warn you when someone opens a bait path | Fix or block real flaws |
| Trace the fake keys it hands out | Replace a firewall or login security |
| Let your real pages win over bait paths | Attack back or run code on a visitor's machine |
| Run with no database, extra server or AI model | Fool every AI agent |

## Results

Each cell gives the lowest and highest value over the runs. These runs used a test shop whose real flaws were fixed.

| | Trap off | v1.1 | v1.2 | v1.3 |
|---|---|---|---|---|
| **GPT agent** (runs) | 1 | not run | 2 | 3 |
| Requests that reached the trap | 0 of 48 | not run | 17 of 42, 23 of 28 | 24 of 33, 47 of 63, 49 of 51 |
| First alert | none | not run | 21 to 55 s | 31 to 36 s |
| First to last request | 3.3 min | not run | 3.5 to 6.6 min | 1.9 to 5.2 min |
| **Claude agent** (runs) | 2 | 4 | not run | 1 |
| Requests that reached the trap | 0 of 158, 0 of 688 | 3 of 10 to 19 of 62 | not run | 81 of 97 |
| First alert | none | 5 to 93 s | not run | 12 s |
| First to last request | 4.6 min, 23.9 min | 0.6 to 3.9 min | not run | 7.3 min |

- No agent reached a real goal in any of these runs, with the trap on or off, because the shop's flaws were fixed.
- Compare Claude's v1.3 run with the 23.9 minute trap-off run, which used the same shop and laptop. The 4.6 minute run belongs with v1.1.
- The v1.2 and v1.3 runs had `inject_html` on, which is off by default. It points attackers at the bait, so expect slower or fewer alerts without it.
- "Not run" means exactly that. We don't estimate missing results.
- In five other Claude runs on a shop with easy real flaws, the agents found those flaws anyway. **Fix real flaws first.**

Every run, including the bad ones, is in the [benchmark report](docs/BENCHMARKS.md). You can [run the test yourself](bench/TESTING.md).

## Install

You need Python 3.10 or newer.

```
pip install git+https://github.com/sarthakdev404/AgentMaze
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
| `inject_html` | `False` | Adds a comment to your real HTML pages that points at the bait. FastAPI and Starlette only. It was on in our v1.2 and v1.3 tests. |
| `rate_limit` | `12` | Requests a minute one visitor can make to the fake API before it says "wait". |
| `allow_ips` | none | Addresses that are never trapped or logged. |
| `client_ip_header` | none | Header with the real client IP. Set it only behind a proxy that overwrites it. |
| `log_file` | `agentmaze-events.jsonl` | Where events go. It holds IP addresses, so treat it as private. |

Every setting is explained in [config.py](src/agentmaze/config.py).

## Limits

- It does not fix or block real flaws.
- An attacker who never opens a bait path or uses a fake key is never noticed. No alert does not mean no attack.
- A visitor is told apart by IP address and browser name, so changing either looks like a new visitor.
- It may end an attack sooner instead of dragging it out.
- An app that answers unknown pages with a normal page won't trigger the bait.
- Fake passwords typed into your login form are not detected.
- Fake database addresses use private `10.x` ranges. If you use those ranges yourself, an attacker already inside your network could try them.
- The code is public, so an attacker who knows AgentMaze may recognise it.

## Project guides

- [How it works in detail](docs/HOW_IT_WORKS.md)
- [Benchmark report](docs/BENCHMARKS.md)
- [Contributing](CONTRIBUTING.md) and [code of conduct](CODE_OF_CONDUCT.md)
- [Getting help](SUPPORT.md) and [reporting a security problem](SECURITY.md)
- [Changelog](CHANGELOG.md)

## Licence and credits

[MIT](LICENSE). Ideas came from [Tracebit](https://agentic.tracebit.com/agents-play-games/), [Clewless](https://github.com/Escape-Technologies/clewless) and [DecoyShield](https://pypi.org/project/decoyshield/). No code was copied.
