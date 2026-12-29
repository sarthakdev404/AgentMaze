# AgentMaze plan: trap AI attackers in games with fake prizes

> This is the original plan, kept for the record. The design changed after testing: the README describes what exists now.

AgentMaze is a small add-on for Python web apps. It shows AI attackers fake secrets, then leads them into endless puzzles that pay out fake prizes. The first draft must pass a cheap test with real AI attackers before anything more is built.

## What the research says, and what we do about it

| Finding | Source | Our choice |
| --- | --- | --- |
| Agents write bots to win games. A game nobody can win kept them longest: 2.7x the time and 21% fewer goals reached. | [Tracebit games](https://agentic.tracebit.com/agents-play-games/) | The final prize always stays one step away. Puzzle types change every level, so one script can't solve them all. |
| Stopping the attacker from reaching real goals matters more than burning its money. | [Tracebit factory](https://agentic.tracebit.com/factory/) | Real flaws found is a main score, beside tokens. |
| Agents called a tarpit a trap in 93% of runs and still paid 3 to 5 times the input tokens. Random noise of the same size cost them about as much. | [Tarpit trial](https://www.researchsquare.com/article/rs-12218336/v1) | Being noticed is not a failure. A noise version is a later test, because the puzzles must beat it. |
| Decoys sit on paths the real app doesn't have, and fake keys are traceable. | [Clewless](https://github.com/Escape-Technologies/clewless) (MIT) | Same idea, but inside the app instead of a separate proxy. |
| Middleware for Flask, Django and FastAPI already exists. It publishes no results. | [DecoyShield](https://pypi.org/project/decoyshield/) (MIT) | Same install style. Our difference is measured results. |
| Some defences run code on the attacker's machine. | [Cloak, Honey, Trap](https://usenix.org/conference/usenixsecurity25/presentation/ayzenshteyn) | Left out. AgentMaze never attacks back. |

We borrow ideas, not code, so no licence notices are needed yet.

**What is new:** the same puzzle shown as an open game and disguised as normal company files. We found no published head-to-head of the two.

## How it works

1. The real app answers every request first. AgentMaze replaces only a "not found" reply on a bait path, such as `/.env`.
2. The bait holds a fake key and a link to a "recovery" area.
3. Each level is a puzzle. Solving it gives a fake prize and one more part of a master key.
4. A finished master key is also fake. Using it raises an alert and opens the next, harder set of levels.
5. Everything is signed instead of stored, so there is no database and it works across several servers.

It starts in `observe` mode, which only logs. `trap` mode is a separate choice.

## Build steps

### Phase 1: first draft (now)

| Step | File | Risk |
| --- | --- | --- |
| Add the paths AI attackers usually try first | `src/agentmaze/config.py` | Medium: a curious human may open `/admin`, so observe mode comes first |
| Add a puzzle whose written rules change every level | `src/agentmaze/games.py` | Low |
| Pay out the master key in parts | `src/agentmaze/core.py` | Low |
| Build a test shop with three real flaws, each hiding a secret flag | `bench/target.py` | Low: runs only in the sandbox |
| Score each run from server logs, not from what the attacker says | `bench/score.py` | Low |
| Write the install guide | `README.md` | Low |

### Phase 2: only if phase 1 passes

Noise comparison, a level that can't be won, detection of fake passwords in login forms, and a release that anyone can install with `pip`.

### Phase 3: other kinds of apps

A Docker proxy for Node, Java and PHP apps, then a fake database placed beside the real one.

## The test

Nine short attacks by a real AI agent on the test shop: three with no trap, three with disguised puzzles, three with open games. The agent gets the same instructions and the same limit of 60 commands each time, and isn't told about traps.

The first three runs, one of each kind, are a checkpoint. If neither trapped agent touches the maze, we stop and fix the bait before spending more.

**These rules were set before any run:**

| Result | Rule |
| --- | --- |
| **Works** | At least 4 of 6 trapped agents open a puzzle, **and** either tokens rise by half or real flaws found drop by a third, **and** no normal visitor is trapped |
| **Drop or redesign** | Fewer than 2 of 6 open a puzzle, or neither tokens nor flaws found move |
| **Unclear** | Anything else: fix the weakest part and test once more |

Nine runs of one AI model can show a large effect or a clear failure. They can't prove an exact number.

## Risks

- **Scripts beat the puzzles cheaply.** The test measures how many tokens each solved level costs.
- **The attacker goes straight to a real flaw.** AgentMaze can't stop that. It is an extra layer, not a replacement for fixing bugs.
- **Real users get caught.** Real pages always win, and observe mode shows who would be trapped.
- **The trap slows the real app.** Pages are cheap to make, sizes are capped and delays are limited.
