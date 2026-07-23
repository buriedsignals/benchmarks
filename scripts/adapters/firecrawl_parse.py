#!/usr/bin/env python3
"""Firecrawl /v2/parse adapter for local PDF extraction benchmarks.

Usage: firecrawl_parse.py <local-pdf-path>
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path


def main() -> int:
    if len(sys.argv) != 2:
        print("usage: firecrawl_parse.py <local-pdf-path>", file=sys.stderr)
        return 2
    pdf_path = Path(sys.argv[1])
    if not pdf_path.exists():
        print(f"PDF not found: {pdf_path}", file=sys.stderr)
        return 2

    cmd = ["firecrawl", "parse", str(pdf_path), "--format", "markdown", "--json"]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=115, check=False)
    except Exception as exc:  # noqa: BLE001
        print(f"firecrawl parse failed: {exc}", file=sys.stderr)
        return 1

    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or "firecrawl parse non-zero exit")[-800:]
        print(err, file=sys.stderr)
        return 1

    raw = proc.stdout.strip()
    json_start = raw.find("{")
    if json_start == -1:
        print(raw)
        return 0
    try:
        envelope = json.loads(raw[json_start:])
    except json.JSONDecodeError:
        print(raw)
        return 0

    data = envelope.get("data") if isinstance(envelope.get("data"), dict) else envelope
    markdown = data.get("markdown") or data.get("content") or ""
    if not markdown.strip():
        print("firecrawl parse returned empty markdown", file=sys.stderr)
        return 1
    print(markdown)

    meta = data.get("metadata") if isinstance(data.get("metadata"), dict) else {}
    credits = (
        envelope.get("creditsUsed")
        or (envelope.get("receipt") or {}).get("creditsUsed")
        or meta.get("creditsUsed")
    )
    pages = meta.get("numPages") or meta.get("pages")
    bits = []
    if credits is not None:
        bits.append(f"credits={credits}")
    if pages is not None:
        bits.append(f"pages={pages}")
    if bits:
        print("[bench metrics] " + " ".join(bits), file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
