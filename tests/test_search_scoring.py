from pathlib import Path

from benchmarkers.cli import score_output


def score(stdout: str, probes: list[dict]) -> dict:
    return score_output(
        {"probes": probes},
        stdout,
        "",
        {"output_dir": str(Path("/tmp"))},
        100,
    )


def test_contains_in_top_respects_normalized_result_rank():
    stdout = (
        "#1 Other\nhttps://example.com\n\nExcerpt\n\n"
        "#2 Authority\nhttps://official.example/report\n\nExcerpt\n\n"
        "#3 Analysis\nhttps://analysis.example/story\n\nExcerpt\n"
    )
    result = score(
        stdout,
        [
            {"kind": "contains_in_top", "value": "official.example", "top": 2},
            {"kind": "contains_in_top", "value": "analysis.example", "top": 2},
        ],
    )
    assert result["matched_weight"] == 1
    assert result["score"] == 0.5


def test_contains_in_top_does_not_match_adapter_preamble():
    stdout = (
        "official.example diagnostic\n"
        "#1 Other\nhttps://example.com\n\nExcerpt\n"
    )
    result = score(
        stdout,
        [{"kind": "contains_in_top", "value": "official.example", "top": 1}],
    )
    assert result["score"] == 0
