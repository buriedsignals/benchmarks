#!/usr/bin/env python3
"""SpecStream social-collection falsification adapter.

SpecStream has no dedicated social-media collector endpoints in agents.md.
This adapter tests whether SpecStream's general /v1/extract (for profile/post URLs)
or /v1/web-search (for keyword queries) can substitute for treg/Apify.

Usage: specstream_social.py <mode:url|search> <url_or_query>
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent


def main() -> int:
    if len(sys.argv) < 3:
        print("usage: specstream_social.py <url|search> <target>", file=sys.stderr)
        return 2
    mode = sys.argv[1].strip().lower()
    target = sys.argv[2].strip()
    if mode == "url":
        cmd = [sys.executable, str(HERE / "specstream_extract.py"), target]
    elif mode == "search":
        cmd = [sys.executable, str(HERE / "specstream_search.py"), target, "standard"]
    else:
        print(f"unsupported mode: {mode}", file=sys.stderr)
        return 2
    proc = subprocess.run(cmd, check=False)
    return proc.returncode


if __name__ == "__main__":
    raise SystemExit(main())
