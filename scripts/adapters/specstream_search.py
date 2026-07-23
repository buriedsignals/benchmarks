#!/usr/bin/env python3
"""SpecStream /v1/web-search adapter for search and knowledge benchmarks.

Usage: specstream_search.py "<query>" [standard|fast]
"""
from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request

API_URL = "https://api.specstream.ai/v1/web-search"
NUM_RESULTS = 10
MAX_EXCERPT_CHARS = 1200


def main() -> int:
    if len(sys.argv) < 2 or not sys.argv[1].strip():
        print("usage: specstream_search.py <query> [standard|fast]", file=sys.stderr)
        return 2
    query = sys.argv[1]
    speed = sys.argv[2].strip().lower() if len(sys.argv) >= 3 and sys.argv[2].strip() else "standard"
    key = os.environ.get("SPECSTREAM_API_KEY", "").strip()
    if not key:
        print("SPECSTREAM_API_KEY not set", file=sys.stderr)
        return 2

    params: dict[str, str | int] = {"q": query, "limit": NUM_RESULTS}
    if speed == "fast":
        params["speed"] = "fast"

    url = API_URL + "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(
        url,
        headers={
            "Authorization": f"Bearer {key}",
            "User-Agent": "bs-bench/1.0",
        },
        method="GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        body = exc.read(1024).decode("utf-8", errors="replace")
        print(f"specstream search HTTP {exc.code}: {body}", file=sys.stderr)
        return 1
    except Exception as exc:  # noqa: BLE001
        print(f"specstream search failed: {exc}", file=sys.stderr)
        return 1

    payload = json.loads(raw)
    data = payload.get("data") if isinstance(payload, dict) else {}
    if not isinstance(data, dict):
        data = {}
    sources = data.get("sources") or []
    dated = 0
    newest_ts = None
    for i, item in enumerate(sources[:NUM_RESULTS], 1):
        item_url = item.get("url") or ""
        title = item.get("title") or ""
        date = item.get("published_at") or item.get("date") or item.get("read_at") or ""
        if date:
            dated += 1
            if newest_ts is None or str(date) > newest_ts:
                newest_ts = str(date)
        snippet = (item.get("snippet") or item.get("text") or "").replace("\n", " ").strip()[:MAX_EXCERPT_CHARS]
        print(f"#{i} {title}\n{item_url}\n{date}\n{snippet}\n")

    if data.get("answer"):
        print(f"Answer: {data['answer']}\n")

    price = data.get("price_usd")
    cost_str = f"{float(price):.5f}" if isinstance(price, (int, float)) else "0"
    metrics = f"[bench metrics] cost={cost_str} dated={dated}/{len(sources[:NUM_RESULTS])} rows={len(sources[:NUM_RESULTS])}"
    if newest_ts:
        metrics += f" newest_ts={newest_ts}"
    print(metrics, file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
