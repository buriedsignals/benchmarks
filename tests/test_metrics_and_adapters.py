from pathlib import Path
from unittest import mock
import subprocess

from benchmarkers.cli import adapter_metrics, build_variables


def test_adapter_metrics_parses_bench_metrics_and_micro_usd():
    stderr = (
        "[bench metrics] cost_micro_usd=1900 credits=5 rows=20 "
        "dated=12/20 newest_ts=2026-12-09T14:30:00Z cached=false\n"
    )
    metrics = adapter_metrics(stderr)
    assert metrics["cost_micro_usd"] == 1900
    assert abs(metrics["cost_dollars"] - 0.0019) < 1e-9
    assert metrics["credits"] == 5
    assert metrics["rows"] == 20
    assert metrics["dated"] == 12
    assert metrics["dated_total"] == 20
    assert metrics["newest_ts"] == "2026-12-09T14:30:00Z"
    assert metrics["cached"] is False


def test_adapter_metrics_preserves_legacy_search_and_exa_formats():
    assert adapter_metrics("[exa metrics] cost=0.0070")["cost_dollars"] == 0.007
    search = adapter_metrics("[search metrics] credits=2 dated=6/10")
    assert search["credits"] == 2
    assert search["dated"] == 6
    assert search["dated_total"] == 10


def test_build_variables_json_encodes_structured_case_inputs():
    case = {
        "id": "companies_house_openai",
        "category": "knowledge_search",
        "input": {
            "alexandria_tool": "find-and-update-company-information-service-gov-uk/companies/search",
            "alexandria_options": {"query": "OPENAI UK LTD", "page": 1},
        },
    }
    tool = {"id": "firecrawl_alexandria"}
    variables = build_variables(case, tool, Path("/tmp"), 60)
    assert variables["alexandria_options"] == '{"query": "OPENAI UK LTD", "page": 1}'


def test_firecrawl_search_pins_web_source_explicitly():
    import importlib.util

    adapter_path = (
        Path(__file__).resolve().parents[1]
        / "scripts"
        / "adapters"
        / "firecrawl_search.py"
    )
    spec = importlib.util.spec_from_file_location("firecrawl_search_adapter", adapter_path)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)

    captured = {}

    def fake_run(cmd, **kwargs):
        captured["cmd"] = cmd
        return subprocess.CompletedProcess(
            cmd,
            0,
            stdout='{"data": {"web": []}}',
            stderr="",
        )

    with mock.patch.object(mod.subprocess, "run", side_effect=fake_run):
        with mock.patch.object(mod.sys, "argv", ["firecrawl_search.py", "test query"]):
            rc = mod.main()

    assert rc == 0
    assert "--sources" in captured["cmd"]
    idx = captured["cmd"].index("--sources")
    assert captured["cmd"][idx + 1] == "web"


def test_readanydoc_adapter_pages_metrics_and_empty_output(monkeypatch, capsys):
    import importlib.util

    adapter_path = (
        Path(__file__).resolve().parents[1]
        / "scripts"
        / "adapters"
        / "readanydoc_parse.py"
    )
    spec = importlib.util.spec_from_file_location("readanydoc_adapter", adapter_path)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)

    assert mod.one_based_pages("0-2,5") == "1,2,3,6"
    assert mod.metrics_line("3 pages, 7 model calls, $?, 9.0 s") == "[bench metrics] pages=3"

    def run_with(stdout):
        stderr = "3 pages, 7 model calls, $0.0123, 41.0 s\n"
        done = subprocess.CompletedProcess([], 0, stdout=stdout, stderr=stderr)
        with mock.patch.object(mod.subprocess, "run", return_value=done) as run:
            return mod.main(), run.call_args.args[0]

    monkeypatch.setattr(mod.sys, "argv", ["readanydoc_parse.py", "a.pdf", "0-2", "300"])
    code, command = run_with("# Title\n")
    out = capsys.readouterr()
    assert code == 0
    assert command[-2:] == ["--pages", "1,2,3"]
    assert "# Title" in out.out
    metrics = adapter_metrics(out.err)
    assert metrics["pages"] == 3
    assert metrics["cost_dollars"] == 0.0123

    # A page that could not be read must not count as a pass.
    assert run_with("\n")[0] == 1
