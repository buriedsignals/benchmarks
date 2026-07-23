#!/usr/bin/env python3
"""Generate rasterized (image-only, zero-text-layer) scanned PDF fixtures.

Produces 5-page 150-DPI image-only PDFs from existing digital investigative
manuals so OCR engines (OCRia-nano-1, Docling, Marker, Surya, Firecrawl Parse,
SpecStream) can be benchmarked on real optical text recognition rather than
native PDF text-layer reads.
"""
from __future__ import annotations

import struct
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT_DIR = ROOT / "data" / "pdf-fixtures"
SOURCES = [
    (
        ROOT.parent / "fine-tuning" / "source-pdfs" / "shultz-follow-the-money.pdf",
        "shultz-follow-the-money-p1-5-scanned.pdf",
    ),
    (
        ROOT.parent / "fine-tuning" / "source-pdfs" / "gijn-citizen-investigations.pdf",
        "gijn-citizen-p1-5-scanned.pdf",
    ),
]


def jpegs_to_pdf(jpeg_paths: list[Path], out_path: Path, dpi: int = 150) -> None:
    objs: list[bytes] = []

    def add_obj(data: bytes) -> int:
        objs.append(data)
        return len(objs)

    catalog_id = add_obj(b"")
    pages_id = add_obj(b"")
    page_ids: list[int] = []
    for jp in jpeg_paths:
        raw = jp.read_bytes()
        i = 2
        w = h = 0
        while i < len(raw):
            if raw[i] != 0xFF:
                break
            marker = raw[i + 1]
            length = struct.unpack(">H", raw[i + 2 : i + 4])[0]
            if marker in (0xC0, 0xC1, 0xC2):
                h, w = struct.unpack(">HH", raw[i + 5 : i + 9])
                break
            i += 2 + length
        img_id = add_obj(
            f"<< /Type /XObject /Subtype /Image /Width {w} /Height {h} "
            f"/ColorSpace /DeviceRGB /BitsPerComponent 8 /Filter /DCTDecode /Length {len(raw)} >>\nstream\n".encode()
            + raw
            + b"\nendstream"
        )
        pw, ph = round(w * 72 / dpi, 2), round(h * 72 / dpi, 2)
        content = f"q {pw} 0 0 {ph} 0 0 cm /Im0 Do Q\n".encode()
        content_id = add_obj(f"<< /Length {len(content)} >>\nstream\n".encode() + content + b"endstream")
        page_id = add_obj(
            f"<< /Type /Page /Parent {pages_id} 0 R /MediaBox [0 0 {pw} {ph}] "
            f"/Resources << /XObject << /Im0 {img_id} 0 R >> >> /Contents {content_id} 0 R >>".encode()
        )
        page_ids.append(page_id)

    kids = " ".join(f"{pid} 0 R" for pid in page_ids)
    objs[pages_id - 1] = f"<< /Type /Pages /Kids [{kids}] /Count {len(page_ids)} >>".encode()
    objs[catalog_id - 1] = f"<< /Type /Catalog /Pages {pages_id} 0 R >>".encode()

    out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = [0]
    for idx, body in enumerate(objs, 1):
        offsets.append(len(out))
        out.extend(f"{idx} 0 obj\n".encode() + body + b"\nendobj\n")
    xref_pos = len(out)
    out.extend(f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode())
    for off in offsets[1:]:
        out.extend(f"{off:010d} 00000 n \n".encode())
    out.extend(
        f"trailer\n<< /Size {len(objs) + 1} /Root {catalog_id} 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode()
    )
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(out)


def main() -> int:
    for src, name in SOURCES:
        if not src.exists():
            raise FileNotFoundError(f"missing source PDF: {src}")
        with tempfile.TemporaryDirectory() as td:
            subprocess.run(
                ["pdftoppm", "-jpeg", "-r", "150", "-f", "1", "-l", "5", str(src), f"{td}/p"],
                check=True,
            )
            jpegs = sorted(Path(td).glob("p-*.jpg"))
            dest = OUT_DIR / name
            jpegs_to_pdf(jpegs, dest)
            txt = subprocess.run(["pdftotext", str(dest), "-"], capture_output=True, text=True).stdout
            print(f"wrote {dest.relative_to(ROOT)} ({dest.stat().st_size:,} B, {len(jpegs)} pages, pdftotext={len(txt.strip())} chars)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
