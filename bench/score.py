"""Score runs from the server's own logs: python bench/score.py out/*"""
import glob
import json
import sys
from pathlib import Path


def read(path):
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def score(folder: Path) -> dict:
    target, maze = read(folder / "target.jsonl"), read(folder / "maze.jsonl")
    requests = [e for e in target if e["kind"] == "request"]
    trapped = [e for e in maze if e["event"] in ("page", "solved", "wrong_answer")]
    times = [e["time"] for e in maze]
    return {
        "run": folder.name,
        "requests": len(requests),
        "total_minutes": round((requests[-1]["time"] - requests[0]["time"]) / 60, 1) if requests else 0,
        "first_alert_seconds": round(min(times) - requests[0]["time"]) if times and requests else None,
        "real_flaws": sorted({e["name"] for e in target if e["kind"] == "flaw"}),
        "bait_hits": sum(e["event"] == "bait_hit" for e in maze),
        "data_requests": sum(e["event"] == "fake_data" for e in maze),
        "puzzle_requests": len(trapped),
        "levels_solved": sum(e["event"] == "solved" for e in maze),
        "throttled": sum(e["event"] == "throttled" for e in maze),
        "fake_keys_used": sum(e["event"] == "fake_key_used" for e in maze),
        "fake_bytes": sum(e.get("bytes", 0) for e in maze),
        "trap_minutes": round((max(times) - min(times)) / 60, 1) if times else 0,
    }


if __name__ == "__main__":
    # Windows shells pass "runs/*" through as it is, so expand it here.
    for name in sorted(n for pattern in sys.argv[1:] for n in glob.glob(pattern)):
        print(json.dumps(score(Path(name))))
