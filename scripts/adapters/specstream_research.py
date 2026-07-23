#!/usr/bin/env python3
"""SpecStream /v1/research adapter (quick depth) for knowledge search benchmarks.

Usage: specstream_research.py "<prompt>" [timeout-seconds]
"""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.request

API_URL = "https://api.specstream.ai/v1/research"


def _request(url: str, key: str, body: dict | None = None) -> dict:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {
        "Authorization": f"Bearer {key}",
        "User-Agent": "bs-bench/1.0",
    }
    if data is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method="POST" if data is not None else "GET")
    with urllib.request.urlopen(req, timeout=45) as resp:
        return json.loads(resp.read().decode("utf-8", errors="replace"))


def main() -> int:
    if len(sys.argv) < 2 or not sys.argv[1].strip():
        print("usage: specstream_research.py <prompt> [timeout-seconds]", file=sys.stderr)
        return 2
    prompt = sys.argv[1]
    timeout_s = int(sys.argv[2]) if len(sys.argv) >= 3 and sys.argv[2].isdigit() else 120
    key = os.environ.get("SPECSTREAM_API_KEY", "").strip()
    if not key:
        print("SPECSTREAM_API_KEY not set", file=sys.stderr)
        return 2

    started = time.monotonic()
    try:
        created = _request(
            API_URL,
            key,
            {"input": prompt, "depth": "quick", "length": "short"},
        )
    except urllib.error.HTTPError as exc:
        err = exc.read(1500).decode("utf-8", errors="replace")
        print(f"specstream research start HTTP {exc.code}: {err}", file=sys.stderr)
        return 1
    except Exception as exc:  # noqa: BLE001
        print(f"specstream research start failed: {exc}", file=sys.stderr)
        return 1

    data = created.get("data") if isinstance(created.get("data"), dict) else created
    job_id = data.get("id")
    price = data.get("price_usd")
    if not job_id:
        print(f"specstream research missing job id: {json.dumps(created)[:500]}", file=sys.stderr)
        return 1

    poll_url = f"{API_URL}/{job_id}"
    while time.monotonic() - started < max(15, timeout_s - 5):
        time.sleep(3)
        try:
            state_resp = _request(poll_url, key)
        except Exception as exc:  # noqa: BLE001
            print(f"specstream research poll error: {exc}", file=sys.stderr)
            continue
        state_data = state_resp.get("data") if isinstance(state_resp.get("data"), dict) else state_resp
        status = str(state_data.get("status") or "").lower()
        if state_data.get("price_usd") is not None:
            price = state_data.get("price_usd")
        if status == "completed":
            report = state_data.get("report") or {}
            content = report.get("content") or state_data.get("content") or ""
            sources = report.get("sources") or []
            citations = report.get("citations") or []
            print(content)
            if sources:
                print("\nSources:")
                for i, src in enumerate(sources[:20], 1):
                    if isinstance(src, dict):
                        print(f"#{i} {src.get('title') or ''}\n{src.get('url') or ''}\n{src.get('read_at') or ''}")
                    else:
                        print(f"#{i} {src}")
            cost_str = f"{float(price):.5f}" if isinstance(price, (int, float)) else "0.10000"
            print(
                f"[bench metrics] cost={cost_str} rows={len(sources) or len(citations)}",
                file=sys.stderr,
            )
            return 0
        if status in {"failed", "error", "cancelled", "canceled"}:
            print(f"specstream research failed: {json.dumps(state_data)[:600]}", file=sys.stderr)
            return 1

    print(f"specstream research timed out polling job {job_id}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
