"""Shared helpers for normalizing social and structured provider JSON."""
from __future__ import annotations

import datetime as dt
import json
import re
from typing import Any


ISO_DATE_RE = re.compile(
    r"\b(20\d{2}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?)?)\b"
)
RFC_DATE_RE = re.compile(
    r"\b(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun)\s+(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\s+\d{1,2}\s+\d{2}:\d{2}:\d{2}\s+[+-]\d{4}\s+20\d{2}\b"
)
TIMESTAMP_KEYS = {
    "created_at",
    "createdAt",
    "createTime",
    "create_time",
    "create_time_utc",
    "timestamp",
    "taken_at",
    "taken_at_timestamp",
    "published_at",
    "publishedAt",
    "publishedTime",
    "date",
    "posted_at",
    "postedAt",
    "time",
    "publish_time",
    "creation_time",
    "read_at",
}


def _to_iso(value: Any) -> str | None:
    if isinstance(value, (int, float)):
        # Unix seconds or milliseconds (2015..2035)
        ts = float(value)
        if ts > 1e12:
            ts /= 1000.0
        if 1_420_070_400 <= ts <= 2_051_222_400:
            return dt.datetime.fromtimestamp(ts, tz=dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        return None
    if isinstance(value, str):
        s = value.strip()
        if not s:
            return None
        if RFC_DATE_RE.match(s):
            try:
                parsed = dt.datetime.strptime(s, "%a %b %d %H:%M:%S %z %Y")
                return parsed.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            except ValueError:
                return None
        m = ISO_DATE_RE.match(s)
        if m:
            raw = m.group(1).replace(" ", "T")
            if len(raw) == 10:
                return raw
            if not raw.endswith("Z") and "+" not in raw[10:] and "-" not in raw[10:]:
                raw += "Z"
            return raw
    return None


def extract_timestamps(obj: Any) -> list[str]:
    found: list[str] = []

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            for k, v in node.items():
                if k in TIMESTAMP_KEYS:
                    iso = _to_iso(v)
                    if iso:
                        found.append(iso)
                    elif isinstance(v, dict):
                        walk(v)
                else:
                    walk(v)
        elif isinstance(node, list):
            for item in node:
                walk(item)

    walk(obj)
    return found


def newest_timestamp(obj: Any) -> str | None:
    stamps = extract_timestamps(obj)
    if not stamps:
        return None
    return max(stamps)


def extract_rows(obj: Any) -> list[Any]:
    """Find the primary list of records in a provider response."""
    if isinstance(obj, list):
        return obj
    if not isinstance(obj, dict):
        return []
    # Check common nested envelopes first
    for path in (
        ("output", "data", "posts"),
        ("output", "data", "tweets"),
        ("output", "data", "items"),
        ("output", "data", "results"),
        ("output", "data"),
        ("data", "tweets"),
        ("data", "posts"),
        ("data", "items"),
        ("data", "results"),
        ("data", "aweme_list"),
        ("data", "observations"),
        ("data", "entities"),
        ("data", "companies"),
        ("data", "videos"),
        ("data",),
        ("tweets",),
        ("posts",),
        ("items",),
        ("results",),
        ("aweme_list",),
        ("videos",),
        ("elements",),
        ("observations",),
    ):
        cur: Any = obj
        ok = True
        for key in path:
            if isinstance(cur, dict) and key in cur:
                cur = cur[key]
            else:
                ok = False
                break
        if ok and isinstance(cur, list) and cur:
            return cur
    # Fallback: single object response (e.g., single post / article lookup)
    return [obj] if obj else []


def format_record_summary(payload: Any, max_chars: int = 35_000) -> tuple[str, int, str | None]:
    rows = extract_rows(payload)
    newest = newest_timestamp(rows if rows else payload)
    rendered = json.dumps(payload, indent=2, ensure_ascii=False)
    if len(rendered) > max_chars:
        rendered = rendered[:max_chars] + "\n... [truncated]"
    return rendered, len(rows), newest
