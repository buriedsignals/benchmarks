#!/usr/bin/env python3
"""Firecrawl Alexandria + dedicated gov/research index adapter.

Usage: firecrawl_alexandria.py <tool_id> <options_json>

Supports:
  - <provider>/<capability> executed via `firecrawl scrape --alexandria ...`
  - `firecrawl/gov` executed via `firecrawl gov <query> --limit 10 --json`
  - `firecrawl/research` executed via `firecrawl research search-papers <query> --limit 10 --json`
  - empty tool_id ("none" or "") -> fails explicitly to record an Alexandria coverage gap
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _social_norm import format_record_summary  # noqa: E402


def main() -> int:
    if len(sys.argv) < 3:
        print("usage: firecrawl_alexandria.py <tool_id> <options_json>", file=sys.stderr)
        return 2
    tool_id = sys.argv[1].strip()
    raw_opts = sys.argv[2].strip()
    if not tool_id or tool_id.lower() in {"none", "unsupported", "missing"}:
        print("alexandria coverage gap: no provider covers this source", file=sys.stderr)
        return 1

    try:
        opts = json.loads(raw_opts) if raw_opts else {}
    except json.JSONDecodeError as exc:
        print(f"invalid options JSON: {exc}", file=sys.stderr)
        return 2

    if tool_id == "firecrawl/gov":
        query = str(opts.get("query") or "")
        if not query:
            print("firecrawl/gov requires query option", file=sys.stderr)
            return 2
        cmd = ["firecrawl", "gov", query, "--limit", str(opts.get("limit", 10)), "--json"]
    elif tool_id == "firecrawl/research":
        query = str(opts.get("query") or "")
        if not query:
            print("firecrawl/research requires query option", file=sys.stderr)
            return 2
        cmd = [
            "firecrawl",
            "research",
            "search-papers",
            query,
            "--limit",
            str(opts.get("limit", 10)),
            "--json",
        ]
    else:
        cmd = [
            "firecrawl",
            "scrape",
            "--alexandria",
            tool_id,
            "--options",
            json.dumps(opts, ensure_ascii=False),
            "--json",
        ]

    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=85, check=False)
    except Exception as exc:  # noqa: BLE001
        print(f"firecrawl alexandria exec failed: {exc}", file=sys.stderr)
        return 1

    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or "firecrawl non-zero exit")[-800:]
        print(err, file=sys.stderr)
        return 1

    raw = proc.stdout.strip()
    # Some CLI commands prefix a Request ID / Scrape ID line before JSON
    json_start = raw.find("{")
    if json_start == -1:
        print(raw[:30_000])
        return 0
    try:
        envelope = json.loads(raw[json_start:])
    except json.JSONDecodeError:
        print(raw[:30_000])
        return 0

    if envelope.get("success") is False:
        print(f"alexandria error: {envelope.get('error') or raw[:500]}", file=sys.stderr)
        return 1

    credits = (
        (envelope.get("receipt") or {}).get("creditsUsed")
        or (envelope.get("data") or {}).get("creditsCost")
        or envelope.get("creditsUsed")
    )
    data = envelope.get("data")
    cached = None
    payload = data if data is not None else envelope
    if isinstance(data, dict) and isinstance(data.get("alexandria"), list) and data["alexandria"]:
        first = data["alexandria"][0]
        if credits is None:
            credits = first.get("creditsCost")
        inner = first.get("data")
        if isinstance(inner, dict) and "cached" in inner:
            cached = bool(inner["cached"])
        payload = inner if inner is not None else first

    rendered, row_count, newest_ts = format_record_summary(payload)
    print(rendered)

    bits = [f"rows={row_count}"]
    if credits is not None:
        bits.append(f"credits={credits}")
    if newest_ts:
        bits.append(f"newest_ts={newest_ts}")
    if cached is not None:
        bits.append(f"cached={'true' if cached else 'false'}")
    print("[bench metrics] " + " ".join(bits), file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
