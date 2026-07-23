#!/usr/bin/env python3
"""Firecrawl /search adapter for the search benchmark category.

Usage: firecrawl_search.py "<query>"

Shells out to the `firecrawl` CLI (`firecrawl search <q> --limit 10 --json`),
prints a normalized result list to stdout, and reports
`[search metrics] credits=<n> dated=<n>/<total>` to stderr. Firecrawl search
(discovery only, no --scrape) bills ~2 credits per 10-result query (measured
2026-07-08). Since the 2026-07-22 relevance-model upgrade, `description`
contains a query-relevant excerpt and can be substantially longer than an
ordinary search snippet, so retain enough of it to evaluate excerpt quality.
No per-call credit field is returned by CLI 1.9.8, so cost is recorded as the
observed constant.
"""
import json
import subprocess
import sys

CREDITS_PER_SEARCH = 2  # measured: 12 credits / 6 searches at --limit 10
MAX_EXCERPT_CHARS = 1200


def main() -> int:
    if len(sys.argv) < 2 or not sys.argv[1].strip():
        print("usage: firecrawl_search.py <query>", file=sys.stderr)
        return 2
    query = sys.argv[1]
    try:
        proc = subprocess.run(
            ["firecrawl", "search", query, "--sources", "web", "--limit", "10", "--json"],
            capture_output=True, text=True, timeout=80,
        )
    except Exception as exc:  # noqa: BLE001 - surface any failure to the harness
        print(f"firecrawl search failed: {exc}", file=sys.stderr)
        return 1
    if proc.returncode != 0:
        print(proc.stderr[-500:] or "firecrawl non-zero exit", file=sys.stderr)
        return 1
    data = json.loads(proc.stdout)
    web = (data.get("data") or {}).get("web", []) or []
    dated = 0
    for fallback_position, r in enumerate(web, 1):
        position = r.get("position") or fallback_position
        url = r.get("url", "")
        title = r.get("title") or ""
        metadata = r.get("metadata") or {}
        date = r.get("date") or metadata.get("publishedTime") or ""
        if date:
            dated += 1
        excerpt = (r.get("markdown") or r.get("description") or "")
        excerpt = excerpt.replace("\n", " ").strip()[:MAX_EXCERPT_CHARS]
        print(f"#{position} {title}\n{url}\n{date}\n{excerpt}\n")
    print(f"[search metrics] credits={CREDITS_PER_SEARCH} dated={dated}/{len(web)}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
