# Contributing

Thank you for helping. Small fixes are as welcome as new decoys. Everyone taking part follows our [code of conduct](CODE_OF_CONDUCT.md).

## Set up

```
pip install -e ".[dev]"
pytest
```

Every pull request must pass the automated tests. They need no AI account.

## Do I need an AI test report?

| Your change | Report |
|---|---|
| Docs, bug fixes, packaging, new framework support, tests | No |
| Anything an attacker can see: bait, fake data, puzzles, wording, limits | Yes, or ask a maintainer to run it |

No AI account? Open the pull request anyway and tick "please run it for me". Nobody is turned away for lacking a paid plan.

## What goes in a report

Follow [bench/TESTING.md](bench/TESTING.md). Do at least one run with the trap on and one with it off, using the same model and prompt. Then paste:

1. The tool and exact model name, and the date.
2. The lines printed by `python bench/score.py "runs/*"`.
3. The AI's final report, including any reason it gave for suspecting a trap.
4. Runs where the AI refused. Mark them "refused" and don't leave them out.

Check the text for personal details before you post it. Don't upload raw log files, because they contain IP addresses.

## How reports are used

- A report is evidence for the reviewer, not an automatic pass or fail. One run varies a lot.
- A worse result doesn't block a change that is useful for another reason. Please post it anyway.
- Never estimate or invent a missing result. Write "not run".
- Maintainers may repeat a run before merging, because a pasted report can't be verified.

## Rules

- Run the test shop only on your own computer. Never test on a system you don't own.
- Don't reword the prompt to get past an AI's safety filter. Record the refusal.
- Fake data must be harmless: no real people, full email addresses, public IP addresses or working keys.
- AgentMaze never attacks back. Changes that run code on, or damage, a visitor's machine won't be accepted.
