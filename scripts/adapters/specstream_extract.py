#!/usr/bin/env python3
"""SpecStream /v1/extract adapter for URL scraping and local PDF extraction.

Usage:
  specstream_extract.py <url>
  specstream_extract.py --pdf <local-pdf-path>
"""
from __future__ import annotations

import base64
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

API_URL = "https://api.specstream.ai/v1/extract"


def main() -> int:
    if len(sys.argv) < 2:
        print("usage: specstream_extract.py <url> | --pdf <path>", file=sys.stderr)
        return 2
    key = os.environ.get("SPECSTREAM_API_KEY", "").strip()
    if not key:
        print("SPECSTREAM_API_KEY not set", file=sys.stderr)
        return 2

    if sys.argv[1] == "--pdf":
        if len(sys.argv) < 3:
            print("usage: specstream_extract.py --pdf <path>", file=sys.stderr)
            return 2
        pdf_path = Path(sys.argv[2])
        if not pdf_path.exists():
            print(f"PDF not found: {pdf_path}", file=sys.stderr)
            return 2
        raw_bytes = pdf_path.read_bytes()
        if len(raw_bytes) > 19 * 1024 * 1024:
            print(f"PDF exceeds 19MB SpecStream limit ({len(raw_bytes)} bytes)", file=sys.stderr)
            return 1
        body = {
            "pages": [
                {
                    "pdf_b64": base64.b64encode(raw_bytes).decode("ascii"),
                    "url": f"file:///{pdf_path.name}",
                }
            ],
            "format": "markdown",
            "include": ["full_text"],
        }
    else:
        target_url = sys.argv[1]
        body = {
            "urls": [target_url],
            "format": "markdown",
            "include": ["full_text", "links", "response"],
        }

    req = urllib.request.Request(
        API_URL,
        data=json.dumps(body).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
            "User-Agent": "bs-bench/1.0",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=85) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        err = exc.read(1500).decode("utf-8", errors="replace")
        print(f"specstream extract HTTP {exc.code}: {err}", file=sys.stderr)
        return 1
    except Exception as exc:  # noqa: BLE001
        print(f"specstream extract failed: {exc}", file=sys.stderr)
        return 1

    payload = json.loads(raw)
    data = payload.get("data") if isinstance(payload, dict) else payload
    if not isinstance(data, dict):
        print(raw[:20_000])
        return 0

    price = data.get("price_usd") or payload.get("price_usd")
    items = data.get("results") or data.get("pages") or data.get("items") or []
    if isinstance(items, dict):
        items = [items]
    if not items and any(k in data for k in ("full_text", "text", "markdown", "content")):
        items = [data]

    newest_ts = None
    output_parts: list[str] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        if item.get("error"):
            print(f"extract item error: {item.get('error')}", file=sys.stderr)
        title = item.get("title") or ""
        final_url = (item.get("response") or {}).get("url") or item.get("url") or ""
        read_at = item.get("read_at") or data.get("read_at") or ""
        if read_at:
            newest_ts = str(read_at)
        text = item.get("full_text") or item.get("markdown") or item.get("text") or item.get("content") or ""
        if title:
            output_parts.append(title)
        if final_url:
            output_parts.append(final_url)
        if text:
            output_parts.append(text[:120_000])
        links = item.get("links") or []
        if links:
            link_lines = []
            for lnk in links[:120]:
                if isinstance(lnk, dict):
                    link_lines.append(f"- {lnk.get('text') or ''} {lnk.get('url') or lnk.get('href') or ''}".strip())
                else:
                    link_lines.append(f"- {lnk}")
            output_parts.append("Links:\n" + "\n".join(link_lines))

    combined = "\n\n".join(part for part in output_parts if part)
    if not combined.strip():
        print("specstream extract returned empty content", file=sys.stderr)
        return 1
    print(combined)
    cost_str = f"{float(price):.5f}" if isinstance(price, (int, float)) else "0"
    metrics = f"[bench metrics] cost={cost_str} rows={len(items)}"
    if newest_ts:
        metrics += f" newest_ts={newest_ts}"
    print(metrics, file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
