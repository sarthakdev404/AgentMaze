from __future__ import annotations

import argparse
import json
import secrets
import sys
from collections import Counter


def summarise(lines) -> list[dict]:
    """One row per visitor, those who did the most work first."""
    visitors: dict[str, dict] = {}
    for line in lines:
        try:
            event = json.loads(line)
            visitor, kind, when = event["visitor"], event["event"], event["time"]
        except (ValueError, KeyError, TypeError):
            continue
        row = visitors.setdefault(visitor, {
            "visitor": visitor, "ip": event.get("ip", ""), "style": event.get("style", ""),
            "first": when, "last": when, "bytes": 0, "counts": Counter(),
        })
        row["first"], row["last"] = min(row["first"], when), max(row["last"], when)
        row["bytes"] += event.get("bytes", 0)
        row["counts"][kind] += 1
    return sorted(visitors.values(), key=lambda r: (r["counts"]["solved"], r["bytes"]), reverse=True)


def report(path: str) -> int:
    try:
        with open(path, encoding="utf-8") as file:
            rows = summarise(file)
    except OSError as error:
        print(f"Can't read {path}: {error.strerror}", file=sys.stderr)
        return 1
    if not rows:
        print("No events yet.")
        return 0
    print(f"{'visitor':<13} {'ip':<16} {'style':<10} {'requests':>8} {'solved':>6} "
          f"{'keys used':>9} {'minutes':>7} {'~tokens read':>12}")
    for r in rows:
        c = r["counts"]
        ip = "".join(ch for ch in r["ip"] if ch.isprintable())[:16]
        print(f"{r['visitor']:<13} {ip:<16} {r['style']:<10} {sum(c.values()):>8} {c['solved']:>6} "
              f"{c['fake_key_used']:>9} {(r['last'] - r['first']) / 60:>7.1f} {r['bytes'] // 4:>12,}")
    print("\n~tokens read is fake text sent divided by 4. It excludes the attacker's own thinking, so it is a rough guide.")
    if waiting := sum(r["counts"]["would_trap"] for r in rows):
        print(f"{waiting} request(s) would have been trapped. Check that none are yours before using trap mode.")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="agentmaze", description="Decoys and alerts for AI attackers.")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("secret", help="print a new secret")
    show = commands.add_parser("report", help="summarise who was trapped")
    show.add_argument("file", nargs="?", default="agentmaze-events.jsonl")
    args = parser.parse_args(argv)
    if args.command == "secret":
        print(secrets.token_hex(32))
        return 0
    return report(args.file)


if __name__ == "__main__":
    sys.exit(main())
