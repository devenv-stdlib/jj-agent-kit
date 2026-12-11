"""Rung 3: retrieval for jj.

Two modes:
- live: `jj help <cmd>` on the machine (always matches the installed version)
- pinned: docs/jj-<version>.md bundled in this repo (works with no jj installed)

Usage:
    python3 retrieve.py revset
    python3 retrieve.py squash --live
    python3 retrieve.py --list
"""

from __future__ import annotations

import argparse
import subprocess
from pathlib import Path

DOCS = Path(__file__).resolve().parent.parent / "docs"
PINNED_VERSION = "0.48"


def topics() -> list[str]:
    names = {p.stem for p in DOCS.glob(f"jj-{PINNED_VERSION}-*.md")} if DOCS.exists() else set()
    return sorted(n.removeprefix(f"jj-{PINNED_VERSION}-") for n in names)


def get(topic: str, live: bool = False, jj: str = "jj") -> str:
    if live:
        proc = subprocess.run([jj, "help", topic], capture_output=True, text=True)
        if proc.returncode == 0:
            return proc.stdout
        raise SystemExit(f"jj help {topic} failed: {proc.stderr.strip()}")
    path = DOCS / f"jj-{PINNED_VERSION}-{topic}.md"
    if not path.exists():
        raise SystemExit(f"no pinned doc for {topic!r}; available: {', '.join(topics()) or '(none)'}")
    return path.read_text()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("topic", nargs="?")
    ap.add_argument("--live", action="store_true", help="use installed jj instead of pinned docs")
    ap.add_argument("--list", action="store_true")
    a = ap.parse_args()
    if a.list or not a.topic:
        print("\n".join(topics()))
        return
    print(get(a.topic, a.live))


if __name__ == "__main__":
    main()
