from __future__ import annotations

import argparse
import datetime as dt
import html
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from string import Formatter
from typing import Any, Optional


ROOT = Path(__file__).resolve().parents[1]
TOOLS_PATH = ROOT / "configs" / "tools.json"
CASES_DIR = ROOT / "cases"
RESULTS_DIR = ROOT / "results"
PUBLIC_DIR = ROOT / "public"
DEFAULT_ENV_PATH = ROOT / ".env"


def load_json(path: Path) -> Any:
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


def write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2, ensure_ascii=False)
        f.write("\n")


def load_env_file(path_value: Optional[str]) -> None:
    if path_value:
        path = Path(path_value).expanduser()
    else:
        path = DEFAULT_ENV_PATH
        if not path.exists():
            return
    if not path.is_absolute():
        path = ROOT / path
    if not path.exists():
        raise FileNotFoundError(f"env file not found: {path}")
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip("'\"")
        if key and key not in os.environ:
            os.environ[key] = value


def rel(path: Path) -> str:
    try:
        return str(path.resolve().relative_to(ROOT.resolve()))
    except ValueError:
        return str(path)


def load_tools() -> list[dict[str, Any]]:
    return load_json(TOOLS_PATH)["tools"]


def load_cases() -> list[dict[str, Any]]:
    cases: list[dict[str, Any]] = []
    for path in sorted(CASES_DIR.glob("*.json")):
        payload = load_json(path)
        for case in payload["cases"]:
            case.setdefault("category", payload["category"])
            case.setdefault("source_file", rel(path))
            cases.append(case)
    return cases


def stamp() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def format_value(value: str, variables: dict[str, str]) -> str:
    return value.format(**variables)


def referenced_fields(template: str) -> set[str]:
    fields: set[str] = set()
    for _, field_name, _, _ in Formatter().parse(template):
        if field_name:
            fields.add(field_name)
    return fields


def build_variables(
    case: dict[str, Any],
    tool: dict[str, Any],
    run_dir: Path,
    timeout_seconds: int,
) -> dict[str, str]:
    input_data = case.get("input", {})
    artifact_extension = str(tool.get("artifact_extension", "artifact")).lstrip(".")
    artifact_path = run_dir / f"{case['id']}--{tool['id']}.{artifact_extension}"
    script_path = run_dir / f"{case['id']}--{tool['id']}.script"
    variables = {
        "case_id": case["id"],
        "tool_id": tool["id"],
        "category": case["category"],
        "prompt": case.get("prompt", ""),
        "timeout_seconds": str(timeout_seconds),
        "output_dir": str(run_dir),
        "artifact_path": str(artifact_path),
        "script_path": str(script_path),
    }
    for key, value in input_data.items():
        if key == "path":
            variables[key] = str((ROOT / value).resolve())
        elif isinstance(value, (dict, list)):
            variables[key] = json.dumps(value, ensure_ascii=False)
        else:
            variables[key] = str(value)
    return variables


def tool_status(
    tool: dict[str, Any],
    allow_network: bool,
    allow_paid: bool,
    include_unconfigured: bool,
) -> tuple[bool, str]:
    if tool.get("unconfigured") and not include_unconfigured:
        return False, "unconfigured adapter"
    if tool.get("network") and not allow_network:
        return False, "requires --allow-network"
    if tool.get("paid") and not allow_paid:
        return False, "requires --allow-paid"
    for exe in tool.get("requires_executables", []):
        if shutil.which(exe) is None:
            return False, f"missing executable: {exe}"
    for file_value in tool.get("requires_files", []):
        path = Path(file_value)
        if not path.is_absolute():
            path = ROOT / path
        if not path.exists():
            return False, f"missing file: {file_value}"
    for env_name in tool.get("requires_env", []):
        if not os.environ.get(env_name):
            return False, f"missing env: {env_name}"
    return True, "ready"


def command_for(
    case: dict[str, Any],
    tool: dict[str, Any],
    run_dir: Path,
    timeout_seconds: int,
) -> tuple[list[str], dict[str, str], Optional[str]]:
    variables = build_variables(case, tool, run_dir, timeout_seconds)
    script_template = tool.get("script_template")
    if script_template:
        script_path = Path(variables["script_path"])
        script_path.write_text(script_template.format(**variables), encoding="utf-8")
    command = [format_value(part, variables) for part in tool["command"]]
    stdin_template = tool.get("stdin_template")
    stdin = stdin_template.format(**variables) if stdin_template else None
    return command, variables, stdin


def missing_template_fields(tool: dict[str, Any], variables: dict[str, str]) -> list[str]:
    fields: set[str] = set()
    for part in tool.get("command", []):
        fields.update(referenced_fields(part))
    script_template = tool.get("script_template")
    if script_template:
        fields.update(referenced_fields(script_template))
    stdin_template = tool.get("stdin_template")
    if stdin_template:
        fields.update(referenced_fields(stdin_template))
    return sorted(field for field in fields if field not in variables)


def score_output(
    case: dict[str, Any],
    stdout: str,
    stderr: str,
    variables: dict[str, str],
    elapsed_ms: int,
) -> dict[str, Any]:
    metrics = text_metrics(stdout)
    probes = case.get("probes", [])
    matched = 0.0
    possible = 0.0
    details = []
    ranked_blocks = re.split(r"(?=^#\d+\s)", stdout, flags=re.M)
    ranked_blocks = [block for block in ranked_blocks if re.match(r"^#\d+\s", block)]
    for probe in probes:
        weight = float(probe.get("weight", 1.0))
        possible += weight
        kind = probe["kind"]
        ok = False
        if kind == "contains":
            ok = probe["value"].lower() in stdout.lower()
        elif kind == "contains_in_top":
            top = max(1, int(probe.get("top", 3)))
            ranked_output = "".join(ranked_blocks[:top])
            ok = probe["value"].lower() in ranked_output.lower()
        elif kind == "regex":
            ok = re.search(probe["value"], stdout, flags=re.I | re.M) is not None
        elif kind == "min_chars":
            ok = len(stdout.strip()) >= int(probe["value"])
        elif kind == "max_seconds":
            ok = elapsed_ms <= int(float(probe["value"]) * 1000)
        elif kind == "artifact_nonempty":
            path = Path(format_value(probe["value"], variables))
            ok = path.exists() and path.stat().st_size > 0
        elif kind == "max_control_char_ratio":
            ok = metrics["control_char_ratio"] <= float(probe["value"])
        elif kind == "max_replacement_char_ratio":
            ok = metrics["replacement_char_ratio"] <= float(probe["value"])
        else:
            details.append({"probe": probe, "ok": False, "error": f"unknown probe kind {kind}"})
            continue
        if ok:
            matched += weight
        details.append({"probe": probe, "ok": ok})
    score = matched / possible if possible else None
    return {
        "score": score,
        "matched_weight": matched,
        "possible_weight": possible,
        "metrics": metrics,
        "details": details,
    }


def text_metrics(text: str) -> dict[str, Any]:
    total = len(text)
    control_chars = sum(
        1
        for char in text
        if ord(char) < 32 and char not in "\n\r\t\f"
    )
    replacement_chars = text.count("\ufffd") + text.count("\x02")
    return {
        "chars": total,
        "control_chars": control_chars,
        "control_char_ratio": control_chars / total if total else 0,
        "replacement_chars": replacement_chars,
        "replacement_char_ratio": replacement_chars / total if total else 0,
    }


INVALID_SOURCE_PATTERNS = [
    r"\b(?:error|erreur|fehler)\s*404\b",
    r"\b404\s*(?:not\s*found|error)\b",
    r"dokument nicht auffindbar",
    r"seite nicht gefunden",
    r"page not found",
    r"page recherch\S+e est introuvable",
    r"pagina non trovata",
]


def detect_invalid_source(stdout: str) -> Optional[str]:
    """Flag output that is an error page rather than the requested source.

    Guards against the June 2026 failure mode where two rotted case URLs
    served 404 pages for a month and substring probes kept scoring them.
    Conservative by design: only small outputs are considered (a real page
    that merely mentions a 404 stays scoreable) and only the head is
    searched. Empty output is a tool failure, not a liveness verdict.
    """
    text = stdout.strip()
    if not text or len(text) > 20_000:
        return None
    head = text[:4_000].lower()
    for pattern in INVALID_SOURCE_PATTERNS:
        if re.search(pattern, head):
            return f"source looks like an error page (matched {pattern!r})"
    return None


def adapter_metrics(stderr: str) -> dict[str, Any]:
    metrics: dict[str, Any] = {}
    extend_match = re.search(
        r"\[extend metrics\]\s+pages=(\d+|None)\s+processing_ms=(\d+|None)\s+credits=(\d+|None)",
        stderr,
    )
    if extend_match:
        pages, processing_ms, credits = extend_match.groups()
        if pages != "None":
            metrics["pages"] = int(pages)
        if processing_ms != "None":
            metrics["processing_ms"] = int(processing_ms)
        if credits != "None":
            metrics["credits"] = int(credits)
    exa_match = re.search(r"\[exa metrics\]\s+cost=([0-9.]+)", stderr)
    if exa_match:
        metrics["cost_dollars"] = float(exa_match.group(1))
    search_match = re.search(r"\[(?:search|bench) metrics\]([^\n]*)", stderr)
    if search_match:
        segment = search_match.group(1)
        cost = re.search(r"\bcost=([0-9.]+)", segment)
        if cost:
            metrics["cost_dollars"] = float(cost.group(1))
        micro = re.search(r"\bcost_micro_usd=(\d+)", segment)
        if micro:
            metrics["cost_micro_usd"] = int(micro.group(1))
            if "cost_dollars" not in metrics:
                metrics["cost_dollars"] = metrics["cost_micro_usd"] / 1_000_000.0
        credits = re.search(r"\bcredits=([0-9.]+)", segment)
        if credits:
            raw_credits = credits.group(1)
            metrics["credits"] = float(raw_credits) if "." in raw_credits else int(raw_credits)
        rows = re.search(r"\brows=(\d+)", segment)
        if rows:
            metrics["rows"] = int(rows.group(1))
        pages = re.search(r"\bpages=(\d+)", segment)
        if pages:
            metrics["pages"] = int(pages.group(1))
        dated = re.search(r"\bdated=(\d+)/(\d+)", segment)
        if dated:
            metrics["dated"] = int(dated.group(1))
            metrics["dated_total"] = int(dated.group(2))
        newest_ts = re.search(r"\bnewest_ts=([^\s]+)", segment)
        if newest_ts and newest_ts.group(1).lower() != "none":
            metrics["newest_ts"] = newest_ts.group(1)
        cached = re.search(r"\bcached=(true|false)", segment, flags=re.I)
        if cached:
            metrics["cached"] = cached.group(1).lower() == "true"
    return metrics


def run_one(
    case: dict[str, Any],
    tool: dict[str, Any],
    run_dir: Path,
    timeout_seconds: int,
) -> dict[str, Any]:
    command, variables, stdin = command_for(case, tool, run_dir, timeout_seconds)
    started = time.perf_counter()
    try:
        proc = subprocess.run(
            command,
            cwd=ROOT,
            text=True,
            capture_output=True,
            input=stdin,
            timeout=timeout_seconds,
            check=False,
        )
        elapsed_ms = round((time.perf_counter() - started) * 1000)
        stdout = proc.stdout or ""
        stderr = proc.stderr or ""
        score = (
            score_output(case, stdout, stderr, variables, elapsed_ms)
            if tool.get("content_output", True)
            else {
                "score": None,
                "matched_weight": 0,
                "possible_weight": 0,
                "metrics": text_metrics(stdout),
                "details": [],
            }
        )
        status = "pass" if proc.returncode == 0 else "fail"
        invalid_reason = detect_invalid_source(stdout)
        if invalid_reason:
            status = "invalid_source"
            score["score"] = None
            score["invalid_source"] = invalid_reason
        return {
            "status": status,
            "exit_code": proc.returncode,
            "elapsed_ms": elapsed_ms,
            "stdout_bytes": len(stdout.encode("utf-8")),
            "stderr_bytes": len(stderr.encode("utf-8")),
            "stdout_preview": stdout[:4000],
            "stderr_preview": stderr[:2000],
            "score": score,
            "adapter_metrics": adapter_metrics(stderr),
            "command": command,
        }
    except subprocess.TimeoutExpired as exc:
        elapsed_ms = round((time.perf_counter() - started) * 1000)
        stdout = exc.stdout if isinstance(exc.stdout, str) else ""
        stderr = exc.stderr if isinstance(exc.stderr, str) else ""
        score = (
            score_output(case, stdout, stderr, variables, elapsed_ms)
            if tool.get("content_output", True)
            else {
                "score": None,
                "matched_weight": 0,
                "possible_weight": 0,
                "metrics": text_metrics(stdout),
                "details": [],
            }
        )
        return {
            "status": "timeout",
            "exit_code": None,
            "elapsed_ms": elapsed_ms,
            "stdout_bytes": len(stdout.encode("utf-8")),
            "stderr_bytes": len(stderr.encode("utf-8")),
            "stdout_preview": stdout[:4000],
            "stderr_preview": stderr[:2000],
            "score": score,
            "adapter_metrics": adapter_metrics(stderr),
            "command": command,
        }


def select_items(
    categories: list[str] | None,
    case_ids: list[str] | None,
    tool_ids: list[str] | None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    cases = load_cases()
    tools = load_tools()
    if categories:
        wanted = set(categories)
        cases = [case for case in cases if case["category"] in wanted]
        tools = [tool for tool in tools if wanted.intersection(tool.get("categories", []))]
    if case_ids:
        wanted_cases = set(case_ids)
        cases = [case for case in cases if case["id"] in wanted_cases]
    if tool_ids:
        wanted_tools = set(tool_ids)
        tools = [tool for tool in tools if tool["id"] in wanted_tools]
    return cases, tools


def cmd_list(args: argparse.Namespace) -> int:
    cases, tools = select_items(args.category, None, None)
    print("Categories:")
    for category in sorted({case["category"] for case in cases}):
        print(f"  {category}")
    print("\nCases:")
    for case in cases:
        print(f"  {case['category']}/{case['id']}: {case['title']}")
    print("\nTools:")
    for tool in tools:
        cats = ", ".join(tool.get("categories", []))
        print(f"  {tool['id']}: {tool['label']} [{cats}]")
    return 0


def cmd_doctor(args: argparse.Namespace) -> int:
    load_env_file(args.env_file)
    _, tools = select_items(args.category, None, args.tool)
    for tool in tools:
        ready, reason = tool_status(
            tool,
            allow_network=args.allow_network,
            allow_paid=args.allow_paid,
            include_unconfigured=args.include_unconfigured,
        )
        state = "ready" if ready else "skip"
        print(f"{state:5} {tool['id']}: {reason}")
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    load_env_file(args.env_file)
    cases, tools = select_items(args.category, args.case, args.tool)
    run_dir = RESULTS_DIR / stamp()
    run_dir.mkdir(parents=True, exist_ok=True)
    results = []
    for case in cases:
        for tool in tools:
            if case["category"] not in tool.get("categories", []):
                continue
            ready, reason = tool_status(
                tool,
                allow_network=args.allow_network,
                allow_paid=args.allow_paid,
                include_unconfigured=args.include_unconfigured,
            )
            if not ready:
                results.append({
                    "case": case,
                    "tool": tool_summary(tool),
                    "status": "skip",
                    "skip_reason": reason,
                })
                print(f"skip {case['id']} / {tool['id']}: {reason}")
                continue
            variables = build_variables(case, tool, run_dir, args.timeout)
            missing_fields = missing_template_fields(tool, variables)
            if missing_fields:
                reason = f"case missing template fields: {', '.join(missing_fields)}"
                results.append({
                    "case": case,
                    "tool": tool_summary(tool),
                    "status": "skip",
                    "skip_reason": reason,
                })
                print(f"skip {case['id']} / {tool['id']}: {reason}")
                continue
            print(f"run  {case['id']} / {tool['id']}")
            outcome = run_one(case, tool, run_dir, args.timeout)
            outcome.update({"case": case, "tool": tool_summary(tool)})
            results.append(outcome)
    report = {
        "generated_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        "run_dir": rel(run_dir),
        "args": serializable_args(args),
        "results": results,
    }
    out_path = run_dir / "results.json"
    write_json(out_path, report)
    latest = RESULTS_DIR / "latest.json"
    write_json(latest, report)
    print(f"\nWrote {rel(out_path)}")
    print(f"Wrote {rel(latest)}")
    return 0


def serializable_args(args: argparse.Namespace) -> dict[str, Any]:
    return {
        key: value
        for key, value in vars(args).items()
        if key != "func" and isinstance(value, (str, int, float, bool, list, type(None)))
    }


def tool_summary(tool: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": tool["id"],
        "label": tool["label"],
        "categories": tool.get("categories", []),
        "paid": bool(tool.get("paid")),
        "network": bool(tool.get("network")),
    }


def cmd_report(args: argparse.Namespace) -> int:
    input_path = Path(args.input)
    if not input_path.is_absolute():
        input_path = ROOT / input_path
    payload = load_json(input_path)
    output_path = Path(args.output)
    if not output_path.is_absolute():
        output_path = ROOT / output_path
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(render_html(payload), encoding="utf-8")
    print(f"Wrote {rel(output_path)}")
    return 0


def dedupe_results(
    results: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Collapse duplicate (category, case, tool) rows from combined runs.

    Later inputs win, except a skip row never replaces an executed result;
    a skip survives only when no executed row exists for the same pair.
    Without this, combining a fresh gated run with an older paid run would
    average stale and fresh rows together in the report.
    """
    winners: dict[tuple[Any, Any, Any], dict[str, Any]] = {}
    order: list[tuple[Any, Any, Any]] = []
    dropped: list[dict[str, Any]] = []
    for item in results:
        case = item.get("case", {})
        key = (case.get("category"), case.get("id"), item.get("tool", {}).get("id"))
        if key not in winners:
            winners[key] = item
            order.append(key)
            continue
        current = winners[key]
        item_wins = item.get("status") != "skip" or current.get("status") == "skip"
        if item_wins:
            dropped.append(current)
            winners[key] = item
        else:
            dropped.append(item)
    return [winners[key] for key in order], dropped


def cmd_combine(args: argparse.Namespace) -> int:
    inputs = []
    results = []
    for input_value in args.inputs:
        path = Path(input_value)
        if not path.is_absolute():
            path = ROOT / path
        payload = load_json(path)
        inputs.append(rel(path))
        source_ts = payload.get("generated_at")
        for row in payload.get("results", []):
            if source_ts and not row.get("run_at"):
                row = dict(row)
                row["run_at"] = source_ts
            results.append(row)
    results, dropped = dedupe_results(results)
    if dropped:
        print(f"Dropped {len(dropped)} duplicate row(s); newest executed results win.")
    combined = {
        "generated_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        "combined_from": inputs,
        "results": results,
    }
    output_path = Path(args.output)
    if not output_path.is_absolute():
        output_path = ROOT / output_path
    write_json(output_path, combined)
    if args.update_latest:
        write_json(RESULTS_DIR / "latest.json", combined)
    print(f"Wrote {rel(output_path)}")
    if args.update_latest:
        print(f"Wrote {rel(RESULTS_DIR / 'latest.json')}")
    return 0


def cmd_export_site(args: argparse.Namespace) -> int:
    input_path = Path(args.input)
    if not input_path.is_absolute():
        input_path = ROOT / input_path
    html_path = Path(args.html)
    if not html_path.is_absolute():
        html_path = ROOT / html_path
    target_dir = Path(args.target).expanduser()
    if not target_dir.is_absolute():
        target_dir = ROOT / target_dir
    payload = load_json(input_path)
    target_dir.mkdir(parents=True, exist_ok=True)
    (target_dir / "latest.json").write_text(
        json.dumps(payload, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    if not html_path.exists():
        html_path.parent.mkdir(parents=True, exist_ok=True)
        html_path.write_text(render_html(payload), encoding="utf-8")
    (target_dir / "index.html").write_text(
        html_path.read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    print(f"Wrote {target_dir / 'latest.json'}")
    print(f"Wrote {target_dir / 'index.html'}")
    return 0


def pct(value: Any) -> str:
    if value is None:
        return "n/a"
    return f"{float(value) * 100:.0f}%"


def render_html(payload: dict[str, Any]) -> str:
    summary: dict[str, dict[str, dict[str, Any]]] = {}
    category_cases: dict[str, set[str]] = {}
    case_runs: dict[str, dict[str, dict[str, Any]]] = {}
    canonical_cases = {
        (case["category"], case["id"]): case
        for case in load_cases()
    }

    def failure_note(item: dict[str, Any]) -> str:
        if item.get("skip_reason"):
            return str(item["skip_reason"])
        if item.get("status") == "pass":
            return "no target evidence returned"
        stderr = item.get("stderr_preview") or ""
        lines = [line.strip() for line in stderr.splitlines() if line.strip()]
        for line in reversed(lines):
            if "keepalive ping timeout" in line:
                return "CDP keepalive ping timeout"
            if "Timeout" in line or "Error" in line or "failed" in line.lower():
                return line[:180]
        return lines[-1][:180] if lines else str(item.get("status", "failed"))

    for item in payload.get("results", []):
        raw_case = item["case"]
        case = canonical_cases.get(
            (raw_case.get("category"), raw_case.get("id")),
            raw_case,
        )
        tool = item["tool"]
        category = case["category"]
        tool_label = tool["label"]
        score = item.get("score", {}).get("score") if isinstance(item.get("score"), dict) else None
        extra_metrics = dict(item.get("adapter_metrics") or {})
        if not extra_metrics:
            extra_metrics = adapter_metrics(item.get("stderr_preview", ""))
        category_cases.setdefault(category, set()).add(case["id"])
        case_group = case_runs.setdefault(category, {}).setdefault(
            case["id"],
            {"case": case, "runs": []},
        )
        case_group["runs"].append(item)
        group = summary.setdefault(category, {}).setdefault(
            tool_label,
            {
                "runs": 0,
                "statuses": {},
                "scores": [],
                "elapsed": [],
                "credits": [],
                "costs": [],
                "notes": [],
                "run_dates": [],
            },
        )
        group["runs"] += 1
        if item.get("run_at"):
            group["run_dates"].append(str(item["run_at"]))
        status = item["status"]
        group["statuses"][status] = group["statuses"].get(status, 0) + 1
        if score is not None:
            group["scores"].append(float(score))
        if item.get("elapsed_ms") is not None:
            group["elapsed"].append(float(item["elapsed_ms"]))
        if extra_metrics.get("credits") is not None:
            group["credits"].append(float(extra_metrics["credits"]))
        if extra_metrics.get("cost_dollars") is not None:
            group["costs"].append(float(extra_metrics["cost_dollars"]))
        if score == 0:
            group["notes"].append(failure_note(item))

    def avg(values: list[float]) -> float | None:
        return sum(values) / len(values) if values else None

    def whole(value: float | None) -> str:
        if value is None:
            return "n/a"
        return f"{round(value):,}"

    def evidence_label(score: float | None) -> str:
        if score is None:
            return "not scored"
        if score >= 0.75:
            return "complete"
        if score > 0:
            return "partial"
        return "missed"

    def evidence_class(score: float | None) -> str:
        if score is None:
            return "evidence-unknown"
        if score >= 0.75:
            return "evidence-complete"
        if score > 0:
            return "evidence-partial"
        return "evidence-missed"

    def category_title(category: str) -> str:
        titles = {
            "pdf_extraction": "PDF Extraction / OCR",
            "browser_automation": "Browser Automation",
            "scraping": "Scraping",
            "search": "Search",
            "knowledge_search": "Knowledge & Structured Search",
            "social_collection": "Social Media Collection",
        }
        return titles.get(category, category.replace("_", " ").title())

    def case_workflow(case: dict[str, Any]) -> str:
        category = case["category"]
        input_data = case.get("input", {})
        if category == "pdf_extraction":
            if input_data.get("url"):
                return "Parse a known investigative PDF from local cache, with a source URL available for remote parsers."
            return "Parse a local investigative PDF from the fine-tuning corpus and preserve structure, names, and domain terms."
        if category == "browser_automation":
            return case.get(
                "task",
                "Use a browser to search a public OSINT source and return target evidence.",
            )
        if category == "scraping":
            return case.get(
                "task",
                "Retrieve a public source and preserve source-linked evidence.",
            )
        if category == "search":
            return case.get(
                "task",
                "Run a web search and score whether the authoritative sources a reporter needs appear in the results.",
            )
        if category in {"knowledge_search", "social_collection"}:
            return case.get(
                "task",
                "Run the configured investigative lookup and verify returned records, freshness, and source fields.",
            )
        return "Run the configured source task and score against relevance probes."

    def input_html(case: dict[str, Any]) -> str:
        input_data = case.get("input", {})
        bits = []
        if input_data.get("url"):
            url = str(input_data["url"])
            bits.append(
                f"<dt>URL</dt><dd><a href='{html.escape(url)}'>{html.escape(url)}</a></dd>"
            )
        if input_data.get("path") and not input_data.get("url"):
            raw_path = str(input_data["path"])
            path = (ROOT / raw_path).resolve()
            bits.append(
                "<dt>PDF</dt>"
                f"<dd><a href='file://{html.escape(str(path))}'>{html.escape(raw_path)}</a></dd>"
            )
        if input_data.get("query"):
            bits.append(f"<dt>Query</dt><dd>{html.escape(str(input_data['query']))}</dd>")
        if input_data.get("page_range"):
            bits.append(f"<dt>Page range</dt><dd>{html.escape(str(input_data['page_range']))}</dd>")
        if input_data.get("search_value"):
            bits.append(f"<dt>Search</dt><dd>{html.escape(str(input_data['search_value']))}</dd>")
        return "<dl class='case-meta'>" + "".join(bits) + "</dl>" if bits else ""

    def probes_html(case: dict[str, Any]) -> str:
        probes = case.get("probes", [])
        labels = []
        for probe in probes[:6]:
            kind = probe.get("kind", "")
            value = str(probe.get("value", ""))
            if kind == "contains":
                labels.append(f"must contain: {value}")
            elif kind == "contains_in_top":
                labels.append(f"top {probe.get('top', 3)} must contain: {value}")
            elif kind == "regex":
                labels.append(f"pattern: {value}")
            elif kind == "min_chars":
                labels.append(f"min chars: {value}")
            elif kind == "max_seconds":
                labels.append(f"max seconds: {value}")
            elif kind == "max_replacement_char_ratio":
                labels.append("low mojibake")
            else:
                labels.append(f"{kind}: {value}")
        if len(probes) > 6:
            labels.append(f"+{len(probes) - 6} more")
        return "".join(f"<span>{html.escape(label)}</span>" for label in labels)

    def task_brief_html(category: str) -> str:
        items = []
        for case_id, case_group in sorted(case_runs.get(category, {}).items()):
            case = case_group["case"]
            source = input_html(case)
            items.append(
                "<article class='task-item'>"
                f"<h3>{html.escape(case.get('title', case_id))}</h3>"
                f"<p>{html.escape(case_workflow(case))}</p>"
                f"{source}"
                "<div class='probe-list'>"
                f"{probes_html(case)}"
                "</div>"
                "</article>"
            )
        return (
            "<details class='task-brief'>"
            "<summary>"
            "<span>Task brief</span>"
            f"<strong>{len(items)} investigative cases</strong>"
            "</summary>"
            "<div class='task-grid'>"
            + "".join(items)
            + "</div>"
            "</details>"
        )

    def score_sort(group: dict[str, Any]) -> tuple[float, float, int]:
        avg_score = avg(group["scores"])
        pass_rate = group["statuses"].get("pass", 0) / group["runs"] if group["runs"] else 0
        return (avg_score if avg_score is not None else -1.0, pass_rate, -group["runs"])

    total_cases = sum(len(cases) for cases in category_cases.values())
    total_probes = sum(
        len(case_group["case"].get("probes", []))
        for groups in case_runs.values()
        for case_group in groups.values()
    )
    overview_rows = []
    category_sections = []

    # Scraping leads the report; the same order applies to the overview rows.
    category_order = [
        "scraping",
        "search",
        "knowledge_search",
        "social_collection",
        "browser_automation",
        "pdf_extraction",
    ]

    def category_rank(category: str) -> tuple[int, str]:
        try:
            return (category_order.index(category), category)
        except ValueError:
            return (len(category_order), category)

    def vintage_badge(run_dates: list[str]) -> str:
        if not run_dates:
            return ""
        latest_iso = max(run_dates)
        try:
            parsed = dt.datetime.fromisoformat(latest_iso.replace("Z", "+00:00"))
        except ValueError:
            return ""
        label = parsed.strftime("%b %Y")
        is_fresh = parsed.year >= 2026 and parsed.month >= 12
        cls = "vintage vintage--fresh" if is_fresh else "vintage"
        return f"<span class='{cls}'>{html.escape(label)}</span>"

    for category in sorted(summary, key=category_rank):
        groups = summary[category]
        ordered = sorted(groups.items(), key=lambda item: score_sort(item[1]), reverse=True)
        # The overview reports task solvability (best tool) and field spread
        # (tools clearing the complete band), not the cross-tool mean: the
        # mean drops every time a deliberately weak baseline joins the
        # benchmark, which reads as failure when it is breadth.
        tool_avgs = {
            label: avg(group["scores"])
            for label, group in groups.items()
            if group["scores"]
        }
        best_label, best_avg = (None, None)
        if tool_avgs:
            best_label = max(tool_avgs, key=lambda label: tool_avgs[label])
            best_avg = tool_avgs[best_label]
            best_ties = sorted(
                label for label, value in tool_avgs.items() if value == best_avg
            )
            best_label = " / ".join(best_ties[:2]) + (
                f" +{len(best_ties) - 2}" if len(best_ties) > 2 else ""
            )
        complete_count = sum(1 for value in tool_avgs.values() if value >= 0.75)
        overview_rows.append(
            "<tr>"
            f"<td>{html.escape(category_title(category))}</td>"
            f"<td>{len(category_cases.get(category, set()))}</td>"
            f"<td class='mono'>{pct(best_avg)}</td>"
            f"<td>{html.escape(best_label or 'n/a')}</td>"
            f"<td class='mono'>{complete_count}/{len(tool_avgs)}</td>"
            "</tr>"
        )

        lb_rows = [
            "<div class='lb-head'><span>Tool</span><span></span>"
            "<span class='h-r'>Coverage</span><span>Evidence</span>"
            "<span class='h-r'>Speed</span></div>"
        ]
        for tool_label, group in ordered:
            avg_score = avg(group["scores"])
            score_width = max(0, min(100, round((avg_score or 0) * 100)))
            avg_elapsed = avg(group["elapsed"])
            credits = round(sum(group["credits"])) if group["credits"] else None
            costs = sum(group["costs"]) if group["costs"] else None
            status_notes = [
                f"{count} {status}"
                for status, count in sorted(group["statuses"].items())
                if status != "pass"
            ]
            notes = []
            for note_value in group["notes"]:
                if note_value not in notes:
                    notes.append(note_value)
            if notes:
                note = "; ".join(notes[:2])
            elif status_notes:
                note = ", ".join(status_notes)
            else:
                note = "executed"
            spend_bits = []
            if credits is not None:
                spend_bits.append(f"{credits:,} credits")
            if costs is not None:
                spend_bits.append(f"${costs:.4f}")
            spend = ", ".join(spend_bits) if spend_bits else "n/a"
            badge = vintage_badge(group.get("run_dates", []))
            lb_rows.append(
                "<div class='lb-row'>"
                f"<span class='lb-name'><span class='lb-label'>{html.escape(tool_label)}</span>{badge}</span>"
                "<div class='bar-track'>"
                f"<div class='bar-fill' style='width:{score_width}%'></div>"
                "</div>"
                f"<strong class='lb-facet-n'>{pct(avg_score)}</strong>"
                f"<span class='{evidence_class(avg_score)} lb-ev'>{evidence_label(avg_score)}</span>"
                f"<span class='lb-hall'>{whole(avg_elapsed)} ms</span>"
                "</div>"
            )

        fairness_notes = {
            "scraping": (
                "Scores measure preserved page evidence. Extraction-style tools "
                "(PixelRAG, Scraper Factory, Trafilatura) intentionally return less "
                "than the full page - read their scores as preservation, not quality."
            ),
            "search": (
                "Coverage rewards canonical sources anywhere in the first page and "
                "weights primary sources again when they rank in the top five. Search "
                "adapters retain up to 1,200 characters of provider-supplied excerpts; "
                "discovery does not trigger separate page scraping."
            ),
            "pdf_extraction": (
                "OCRia-nano-1 and pdftotext ran on all 5 PDFs (3 full digital manuals + 2 image-only scans where pdftotext scores 0%). "
                "Firecrawl /v2/parse and SpecStream extract (PDF) ran on the 2 image-only scans only; July baselines (Extend, LlamaParse, Marker, Surya, LangExtract) ran on the 3 digital manuals only. "
                "Page-capped OCR (Surya, Marker) and extraction tools (LangExtract) trade min-chars probes for speed or precision by design."
            ),
            "knowledge_search": (
                "Compares structured information engines (Firecrawl Alexandria) against live web "
                "search APIs (Exa, SpecStream) across entities, registries, official time series, "
                "and non-US coverage gaps (Alexandria scored 100% on all 7 covered providers and 0% on Swiss Zefix, which has no provider)."
            ),
            "social_collection": (
                "Bounded public social-media collection (<=25 items per call) across 6 active targets on X, Instagram, TikTok, Facebook, and LinkedIn. "
                "treg.to ($0.0075 total) and Firecrawl Alexandria (10 credits) both returned 100% live structured posts; "
                "SpecStream API has no dedicated social collectors so its /v1/web-search and /v1/extract endpoints hit login walls or stale top tweets on most platforms. Platform ToS caveats apply."
            ),
        }
        fairness_html = (
            f"<p class='section-note'>{html.escape(fairness_notes[category])}</p>"
            if category in fairness_notes
            else ""
        )
        cat_title = html.escape(category_title(category))
        category_sections.append(
            f"<section class='category' id='{html.escape(category)}'>"
            "<div class='file-rule'>"
            "<span class='file-rule__left'><span class='file-rule__no' aria-hidden='true'></span><span class='file-rule__line'></span></span>"
            f"<h2 class='section-eyebrow'>{cat_title}</h2>"
            "<span class='file-rule__right'><span class='file-rule__line'></span><span class='file-rule__reg' aria-hidden='true'></span></span>"
            "</div>"
            f"<div class='section-intro'>{fairness_html}</div>"
            f"{task_brief_html(category)}"
            "<div class='chart lb lb-tool' aria-label='Tool leaderboard'>"
            + "\n".join(lb_rows)
            + "</div>"
            "</section>"
        )

    overview_html = "\n".join(overview_rows) or "<tr><td colspan='5'>No benchmark results yet.</td></tr>"
    category_html = "\n".join(category_sections)

    tpl = Path(__file__).resolve().parent / "templates"
    head = (tpl / "head.html").read_text(encoding="utf-8")
    decisions = (tpl / "decisions.html").read_text(encoding="utf-8")
    models = (tpl / "models.html").read_text(encoding="utf-8")
    footer = (tpl / "footer.html").read_text(encoding="utf-8")
    return head + category_html + decisions + models + footer


def ratio(value: Any) -> str:
    if value is None or value == "":
        return "n/a"
    return f"{float(value):.6f}"


def cmd_pdf_audit(args: argparse.Namespace) -> int:
    pdfs = [Path(p) for p in args.paths]
    if not pdfs:
        pdfs = sorted((ROOT.parent / "fine-tuning" / "source-pdfs").glob("*.pdf"))
    rows = []
    for pdf in pdfs:
        if not pdf.exists():
            continue
        raw = pdf.read_bytes()
        pages = len(re.findall(rb"/Type\s*/Page\b", raw))
        images = len(re.findall(rb"/Subtype\s*/Image\b", raw))
        text_ops = raw.count(b"BT")
        size_mb = pdf.stat().st_size / 1_000_000
        rows.append((images, pages, text_ops, size_mb, pdf))
    rows.sort(reverse=True)
    for images, pages, text_ops, size_mb, pdf in rows:
        print(
            f"{pdf} pages={pages} images={images} text_ops={text_ops} size_mb={size_mb:.1f}"
        )
    return 0


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="bs-bench")
    sub = p.add_subparsers(dest="cmd", required=True)

    p_list = sub.add_parser("list", help="List benchmark cases and tools.")
    p_list.add_argument("--category", action="append")
    p_list.set_defaults(func=cmd_list)

    p_doctor = sub.add_parser("doctor", help="Show which tools are runnable.")
    p_doctor.add_argument("--category", action="append")
    p_doctor.add_argument("--tool", action="append")
    p_doctor.add_argument("--allow-network", action="store_true")
    p_doctor.add_argument("--allow-paid", action="store_true")
    p_doctor.add_argument("--include-unconfigured", action="store_true")
    p_doctor.add_argument("--env-file")
    p_doctor.set_defaults(func=cmd_doctor)

    p_run = sub.add_parser("run", help="Run selected benchmarks.")
    p_run.add_argument("--category", action="append")
    p_run.add_argument("--case", action="append")
    p_run.add_argument("--tool", action="append")
    p_run.add_argument("--timeout", type=int, default=90)
    p_run.add_argument("--allow-network", action="store_true")
    p_run.add_argument("--allow-paid", action="store_true")
    p_run.add_argument("--include-unconfigured", action="store_true")
    p_run.add_argument("--env-file")
    p_run.set_defaults(func=cmd_run)

    p_report = sub.add_parser("report", help="Render an HTML report.")
    p_report.add_argument("--input", default="results/latest.json")
    p_report.add_argument("--output", default="public/index.html")
    p_report.set_defaults(func=cmd_report)

    p_combine = sub.add_parser(
        "combine",
        help="Combine multiple result JSON files into one report payload.",
    )
    p_combine.add_argument("inputs", nargs="+")
    p_combine.add_argument("--output", default=f"results/combined-{stamp()}.json")
    p_combine.add_argument("--update-latest", action="store_true")
    p_combine.set_defaults(func=cmd_combine)

    p_export = sub.add_parser(
        "export-site",
        help="Copy the latest static report and JSON to another static directory.",
    )
    p_export.add_argument("--input", default="results/latest.json")
    p_export.add_argument("--html", default="public/index.html")
    p_export.add_argument(
        "--target",
        default="site-static/benchmarks",
    )
    p_export.set_defaults(func=cmd_export_site)

    p_pdf = sub.add_parser("pdf-audit", help="Rank local PDFs by rough OCR/layout difficulty.")
    p_pdf.add_argument("paths", nargs="*")
    p_pdf.set_defaults(func=cmd_pdf_audit)
    return p


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
