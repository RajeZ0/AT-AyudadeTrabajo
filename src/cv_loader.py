"""Resume / CV file loader supporting PDF and plain text files in real time."""

from __future__ import annotations

import re
from pathlib import Path


class CVLoadError(RuntimeError):
    """Raised when a CV file cannot be read or contains no extractable text."""


def extract_text_from_file(path: str | Path) -> str:
    """Extract clean, normalized text from a .pdf, .txt, or .md file."""
    file_path = Path(path)
    if not file_path.exists():
        raise CVLoadError(f"Archivo no encontrado: {file_path.name}")

    suffix = file_path.suffix.lower()
    if suffix == ".pdf":
        raw_text = _extract_pdf_text(file_path)
    elif suffix in {".txt", ".md"}:
        try:
            raw_text = file_path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            raw_text = file_path.read_text(encoding="latin-1")
    else:
        raise CVLoadError(
            f"Formato '{suffix}' no soportado. Usa un archivo PDF (.pdf) o texto (.txt)."
        )

    cleaned = _normalize_text(raw_text)
    if not cleaned:
        raise CVLoadError(
            "No se pudo extraer texto del archivo (si es un PDF escaneado como imagen, pega el texto manualmente)."
        )
    return cleaned


def _extract_pdf_text(file_path: Path) -> str:
    try:
        from pypdf import PdfReader
    except ImportError as exc:
        raise CVLoadError("Dependencia 'pypdf' no instalada.") from exc

    try:
        reader = PdfReader(str(file_path))
        pages: list[str] = []
        for page in reader.pages:
            text = page.extract_text() or ""
            if text.strip():
                pages.append(text.strip())
        return "\n\n".join(pages)
    except Exception as exc:  # noqa: BLE001
        raise CVLoadError(f"No se pudo leer el PDF: {exc}") from exc


def _normalize_text(text: str) -> str:
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in (text or "").splitlines()]
    compact: list[str] = []
    prev_empty = False
    for line in lines:
        if not line:
            if not prev_empty and compact:
                compact.append("")
            prev_empty = True
        else:
            compact.append(line)
            prev_empty = False
    return "\n".join(compact).strip()
