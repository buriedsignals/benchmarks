#!/usr/bin/env python3
"""LlamaIndex LiteParse + OCRia-nano-1 local CPU PDF/OCR adapter.

Usage: ocria_nano_parse.py <pdf-path> [page-range]

Expects `lit` on PATH (installed via `pip install liteparse` / `uv tool install liteparse`)
with OCRia-nano-1 weights pulled (`lit models pull ocria-nano`).
"""
from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path


def _find_lit() -> str | None:
    found = shutil.which("lit")
    if found:
        return found
    for candidate in (
        Path.home() / ".local" / "bin" / "lit",
        Path("/opt/homebrew/bin/lit"),
    ):
        if candidate.is_file():
            return str(candidate)
    return None


def main() -> int:
    if len(sys.argv) < 2:
        print("usage: ocria_nano_parse.py <pdf-path> [page-range]", file=sys.stderr)
        return 2
    pdf_path = Path(sys.argv[1])
    if not pdf_path.exists():
        print(f"PDF not found: {pdf_path}", file=sys.stderr)
        return 2

    lit_bin = _find_lit()
    if not lit_bin:
        print("lit executable not found; install liteparse and run `lit models pull ocria-nano`", file=sys.stderr)
        return 2

    cmd = [lit_bin, "parse", str(pdf_path), "--format", "markdown", "--ocr-backend", "ocria-nano", "-q"]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if proc.stderr:
        print(proc.stderr, file=sys.stderr, end="")
    if proc.returncode != 0:
        if proc.stdout:
            print(proc.stdout, file=sys.stderr, end="")
        return proc.returncode
    print(proc.stdout, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
