#!/usr/bin/env python3
"""treg.to adapter for bounded public social-media collection benchmarks.

Usage: treg_social.py <endpoint> <fields_json> [max_cost_usd]

Reads TREG_API_KEY (+ optional TREG_ORG) from environment, falling back to
~/.treg/config.json (`token` and `active_org`) when the user is signed in via
the treg CLI. Never follows redirects or prints credentials.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _social_norm import format_record_summary  # noqa: E402

API = "https://treg.to/call/"
DEFAULT_MAX_COST = 0.05
HARD_MAX_COST = 0.25

# Pinned endpoints mirroring Spotlight's integrations/treg/endpoints.json
ENDPOINTS: dict[str, dict[str, object]] = {
    "anyapi.x.user.posts": {"method": "POST", "query": [], "body": ["handle", "limit", "cursor"]},
    "anyapi.x.search.posts": {"method": "POST", "query": [], "body": ["query", "queryType", "limit", "cursor"]},
    "anyapi.x.post.comments": {"method": "POST", "query": [], "body": ["url", "limit", "cursor"]},
    "scrapecreators.x.v1-twitter-tweet": {"method": "GET", "query": ["url"], "body": []},
    "tikhub.x.twitter-web-fetch-user-followers": {"method": "GET", "query": ["screen_name", "cursor"], "body": []},
    "scrapecreators.instagram.user.posts": {"method": "GET", "query": ["handle", "next_max_id"], "body": []},
    "scrapecreators.x.v3-tiktok-profile-videos": {"method": "GET", "query": ["handle", "max_cursor", "region"], "body": []},
    "scrapecreators.x.v1-facebook-profile-posts": {"method": "GET", "query": ["url", "cursor"], "body": []},
    "fetchinio.linkedin.user.posts": {"method": "GET", "query": ["profileUrlOrUrn", "count", "paginationToken"], "body": []},
    "anyapi.linkedin.search.posts": {"method": "POST", "query": [], "body": ["query", "datePosted", "cursor"]},
}


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D401
        raise HTTPError(req.full_url, code, f"refused redirect to {newurl}", headers, fp)


def _credentials() -> tuple[str, str]:
    tok = os.environ.get("TREG_API_KEY", "").strip()
    org = os.environ.get("TREG_ORG", "").strip()
    if tok:
        return tok, org
    cfg_path = Path.home() / ".treg" / "config.json"
    if cfg_path.is_file():
        try:
            cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
            tok = str(cfg.get("token") or "").strip()
            org = org or str(cfg.get("active_org") or "").strip()
        except (OSError, json.JSONDecodeError):
            pass
    return tok, org


def main() -> int:
    if len(sys.argv) < 3:
        print("usage: treg_social.py <endpoint> <fields_json> [max_cost_usd]", file=sys.stderr)
        return 2
    endpoint = sys.argv[1].strip()
    spec = ENDPOINTS.get(endpoint)
    if spec is None:
        print(f"treg: unsupported endpoint {endpoint!r}", file=sys.stderr)
        return 2
    fields = json.loads(sys.argv[2])
    if not isinstance(fields, dict):
        print("treg: fields must be a JSON object", file=sys.stderr)
        return 2
    max_cost = float(sys.argv[3]) if len(sys.argv) >= 4 else DEFAULT_MAX_COST
    if not 0 < max_cost <= HARD_MAX_COST:
        print(f"treg: max_cost must be in (0, {HARD_MAX_COST}]", file=sys.stderr)
        return 2

    token, org = _credentials()
    if not token:
        print("treg: missing TREG_API_KEY and ~/.treg/config.json token", file=sys.stderr)
        return 2

    query_names = list(spec["query"])  # type: ignore[arg-type]
    body_names = list(spec["body"])  # type: ignore[arg-type]
    query_pairs = [(k, str(fields[k])) for k in query_names if k in fields]
    url = API + quote(endpoint, safe=".-_") + ("?" + urlencode(query_pairs) if query_pairs else "")
    body = None
    if spec["method"] == "POST":
        body = json.dumps({k: fields[k] for k in body_names if k in fields}).encode("utf-8")

    req = Request(url, data=body, method=str(spec["method"]))
    req.add_header("X-Treg-Token", token)
    req.add_header("X-Treg-Route-Max-Cost", f"{max_cost:g}")
    req.add_header("User-Agent", "bs-bench-treg/1.0")
    if org:
        req.add_header("X-Treg-Org", org)
    if body is not None:
        req.add_header("Content-Type", "application/json")

    opener = build_opener(_NoRedirect)
    try:
        with opener.open(req, timeout=85) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            cost_micro = resp.headers.get("X-Treg-Cost-Micro") or "0"
    except HTTPError as exc:
        detail = exc.read(1024).decode("utf-8", "replace").replace(token, "[redacted]")
        print(f"treg HTTP {exc.code}: {detail}", file=sys.stderr)
        return 1
    except (URLError, TimeoutError) as exc:
        print(f"treg request failed: {str(exc).replace(token, '[redacted]')}", file=sys.stderr)
        return 1

    try:
        payload = json.loads(raw)
    except json.JSONDecodeError:
        print(raw[:30_000])
        print(f"[bench metrics] cost_micro_usd={cost_micro} rows=0", file=sys.stderr)
        return 0

    rendered, row_count, newest_ts = format_record_summary(payload)
    print(rendered)
    metrics = f"[bench metrics] cost_micro_usd={cost_micro} rows={row_count}"
    if newest_ts:
        metrics += f" newest_ts={newest_ts}"
    print(metrics, file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
