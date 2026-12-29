"""Unit tests for real-time CV file loader (PDF and TXT)."""

from __future__ import annotations

from pathlib import Path

import pytest

from src.cv_loader import CVLoadError, extract_text_from_file


def _write_minimal_pdf(path: Path, text: str) -> None:
    """Create a valid minimal single-page PDF containing `text` with zero extra deps."""
    escaped = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    stream = f"BT /F1 12 Tf 50 700 Td ({escaped}) Tj ET".encode("latin-1")

    objects = [
        b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n",
        b"2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj\n",
        b"3 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >> endobj\n",
        b"4 0 obj << /Type /Font /Subtype /Type1 /BaseFont /Helvetica >> endobj\n",
        b"5 0 obj << /Length " + str(len(stream)).encode("ascii") + b" >> stream\n" + stream + b"\nendstream endobj\n",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for obj in objects:
        offsets.append(len(out))
        out.extend(obj)
    xref_pos = len(out)
    out.extend(f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode("ascii"))
    for off in offsets[1:]:
        out.extend(f"{off:010d} 00000 n \n".encode("ascii"))
    out.extend(
        f"trailer << /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode("ascii")
    )
    path.write_bytes(bytes(out))


def test_extract_text_from_txt(tmp_path: Path) -> None:
    txt = tmp_path / "cv.txt"
    txt.write_text("Juan Pablo\n\n\nPfizer   -   SCCM / Intune\n", encoding="utf-8")
    extracted = extract_text_from_file(txt)
    assert "Juan Pablo" in extracted
    assert "Pfizer - SCCM / Intune" in extracted


def test_extract_text_from_pdf(tmp_path: Path) -> None:
    pdf = tmp_path / "resume.pdf"
    _write_minimal_pdf(pdf, "Juan Pablo - Pfizer SCCM PowerShell ITIL")
    extracted = extract_text_from_file(pdf)
    assert "Juan Pablo" in extracted
    assert "PowerShell" in extracted


def test_extract_errors_on_missing_or_unsupported_or_empty(tmp_path: Path) -> None:
    with pytest.raises(CVLoadError, match="no encontrado"):
        extract_text_from_file(tmp_path / "missing.pdf")

    bad = tmp_path / "cv.docx"
    bad.write_text("hello", encoding="utf-8")
    with pytest.raises(CVLoadError, match="no soportado"):
        extract_text_from_file(bad)

    empty = tmp_path / "empty.txt"
    empty.write_text("   \n  ", encoding="utf-8")
    with pytest.raises(CVLoadError, match="No se pudo extraer texto"):
        extract_text_from_file(empty)
