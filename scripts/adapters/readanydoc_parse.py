from __future__ import annotations

import re
import subprocess
import sys


def one_based_pages(page_range: str) -> str:
    """The cases use 0-based ranges ("0-5"); ReadAnyDoc takes a 1-based list ("1,2,3,4,5,6")."""
    pages: list[int] = []
    for part in page_range.split(","):
        first, _, last = part.strip().partition("-")
        pages.extend(range(int(first) + 1, int(last or first) + 2))
    return ",".join(str(page) for page in pages)


def metrics_line(stderr: str) -> str:
    """ReadAnyDoc ends with "6 pages, 13 model calls, $0.021, 48.2 s"; the cost is "?" when it is not known."""
    match = re.search(r"(\d+) pages, \d+ model calls, \$([0-9.]+|\?)", stderr)
    if not match:
        return ""
    pages, cost = match.groups()
    return f"[bench metrics] pages={pages}" + ("" if cost == "?" else f" cost={cost}")


def main() -> int:
    if len(sys.argv) != 4:
        print("usage: readanydoc_parse.py <pdf-path> <page-range> <timeout-seconds>", file=sys.stderr)
        return 2
    pdf_path, page_range, timeout_seconds = sys.argv[1:4]
    command = ["uvx", "--from", "readanydoc[engine]", "readanydoc", "parse", pdf_path, "--markdown"]
    if page_range:
        command += ["--pages", one_based_pages(page_range)]
    proc = subprocess.run(
        command,
        capture_output=True,
        text=True,
        timeout=max(60, int(float(timeout_seconds)) - 30),
    )
    if proc.stderr:
        print(proc.stderr[-2000:], file=sys.stderr)
    if line := metrics_line(proc.stderr):
        print(line, file=sys.stderr)
    if proc.returncode != 0:
        return proc.returncode
    if not proc.stdout.strip():
        print("readanydoc read no text", file=sys.stderr)
        return 1
    print(proc.stdout)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
