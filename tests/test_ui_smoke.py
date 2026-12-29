"""Headless PySide6 smoke tests for the minimalist Interview Coach UI."""

from __future__ import annotations

import os
import threading
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from src.ai_client import GeminiAssistantClient
from src.audio import LoopbackAudioCapture, TARGET_SAMPLE_RATE, pcm16_to_wav_bytes
from src.config import AppConfig
from src.hotkeys import GlobalHotkeyManager
from src.prompts import ParsedResponse
from src.ui import CVVacancyDialog, MainWindow, format_blocks_html


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    yield app


def _make_mock_ai(
    responses: list[str],
    gate: threading.Event | None = None,
) -> tuple[GeminiAssistantClient, MagicMock]:
    mock_sdk = MagicMock()
    idx = {"n": 0}

    def _stream(**_):
        if gate is not None:
            gate.wait(timeout=3.0)
        text = responses[min(idx["n"], len(responses) - 1)]
        idx["n"] += 1
        yield SimpleNamespace(text=text)

    mock_sdk.models.generate_content_stream.side_effect = _stream
    mock_sdk.models.generate_content.return_value = SimpleNamespace(text="OK")
    return GeminiAssistantClient(api_key="test-key", model="gemini-3.5-flash-lite", client=mock_sdk), mock_sdk


def test_minimalist_coach_ui_blocks_history_capture_and_language(qapp, tmp_path: Path) -> None:
    cfg = AppConfig(
        gemini_api_key="test-key",
        language="es",
        cv_text="Pfizer: SCCM, Intune, PowerShell, 25 aplicaciones críticas.",
        vacancy_text="Getecsa: Ing. de Soporte y Pruebas TI.",
    )
    audio = LoopbackAudioCapture(buffer_seconds=25.0)
    audio.buffer.append(np.full(TARGET_SAMPLE_RATE * 2, 1200, dtype=np.int16))

    resp1 = (
        "Pregunta: Cuéntame de un reto en parcheo\n"
        "Método: STAR · Conductual\n"
        "Proyecto: Pfizer · Parcheo mensual\n"
        "Problema: Actualizar Windows sin romper 25 apps críticas.\n"
        "Qué resolví: Validé compatibilidad en laboratorio antes de producción.\n"
        "Cómo: Usé SCCM, Intune y scripts PowerShell para pruebas de humo.\n"
        "Resultado: Mantuve estabilidad operativa con [métrica exacta].\n"
    )
    resp2 = (
        "Pregunta: ¿Por qué Getecsa?\n"
        "Método: Motivacional\n"
        "Proyecto: Pfizer + COMECYT\n"
        "Por qué la empresa: Busco aportar en soporte L2 y crecer hacia automatización.\n"
        "Qué aporto: Experiencia directa en SCCM, M365 y pruebas post-parcheo.\n"
        "Evidencia: En Pfizer validé 25 aplicaciones críticas y automaticé reportes con PowerShell.\n"
    )
    ai, mock_sdk = _make_mock_ai([resp1, resp2])

    win = MainWindow(
        config=cfg,
        audio_capture=audio,
        ai_client=ai,
        hotkey_manager=GlobalHotkeyManager(),
        screen_capturer=lambda: b"\xff\xd8\xff\xe0SCREENSHOT",
        start_services=False,
    )
    win.show()
    qapp.processEvents()

    # 1. Clean initial state (ES, CV loaded, Always-on-Top, 0/0 history)
    assert win.lang_es_btn.isChecked() is True
    assert "CV ✓" in win.cv_btn.text()
    assert bool(win.windowFlags() & Qt.WindowType.WindowStaysOnTopHint) is True
    assert win.history_label.text() == "0/0"
    assert win.prev_btn.isEnabled() is False

    # 2. First question -> renders Method pill, Project pill, amber [métrica exacta], history 1/1
    win.trigger_audio_answer()
    assert win._active_worker is not None
    win._active_worker.wait(5000)
    qapp.processEvents()

    assert win.method_pill.text() == "STAR · Conductual"
    assert "Pfizer" in win.project_pill.text()
    assert "PROBLEMA" in win.blocks_label.text()
    assert "#FBBF24" in win.blocks_label.text()  # amber highlight for [métrica exacta]
    assert win.history_label.text() == "1/1"

    # 3. Second typed question -> history becomes 2/2 and ← / → navigates cleanly!
    win.question_input.setText("¿Por qué Getecsa?")
    win.trigger_typed_question()
    assert win._active_worker is not None
    win._active_worker.wait(5000)
    qapp.processEvents()

    assert win.method_pill.text() == "Motivacional"
    assert win.history_label.text() == "2/2"
    assert win.prev_btn.isEnabled() is True

    win.show_previous_history()
    assert win.history_label.text() == "1/2"
    assert win.method_pill.text() == "STAR · Conductual"

    win.show_next_history()
    assert win.history_label.text() == "2/2"
    assert win.method_pill.text() == "Motivacional"

    # 4. Discreet 📷 screen capture toggle pins and clears cleanly
    win.trigger_capture_screen()
    assert win.has_captured_screen() is True
    assert win.screen_pill.isVisible() is True
    win.clear_captured_screen()
    assert win.has_captured_screen() is False
    assert win.screen_pill.isVisible() is False

    # 5. Language toggle ES -> EN updates UI & AI client live
    win.lang_en_btn.click()
    qapp.processEvents()
    assert win.ai_client.language == "en"
    assert win.answer_btn.text() == "Answer"

    # 6. NO_QUESTION preserves current blocks untouched
    before_html = win.blocks_label.text()
    win._on_ai_finished(win._request_counter, ParsedResponse(raw_text="NO_QUESTION", is_no_question=True))
    assert win.blocks_label.text() == before_html

    # 7. Real-time CV upload via CVVacancyDialog
    cv_file = tmp_path / "nuevo_cv.txt"
    cv_file.write_text("Nuevo CV: Experiencia en Python y SQL.", encoding="utf-8")
    dlg = CVVacancyDialog(cfg, parent=win)
    assert dlg.load_cv_from_path(cv_file) is True
    assert "Nuevo CV: Experiencia en Python y SQL." in dlg.cv_edit.toPlainText()
    dlg.close()
    dlg.deleteLater()

    win.close()
    win.deleteLater()
    qapp.processEvents()


def test_auto_vad_queues_pending_question_without_overlap(qapp) -> None:
    cfg = AppConfig(gemini_api_key="test-key", auto_mode=True, language="es")
    audio = LoopbackAudioCapture(buffer_seconds=25.0)
    gate = threading.Event()
    resp = (
        "Pregunta: Háblame de ti\n"
        "Método: Sobre mí\n"
        "Proyecto: Pfizer\n"
        "Presente: Trabajo en soporte TI.\n"
        "Pasado: Administré parches con SCCM.\n"
        "Futuro: Quiero crecer en automatización.\n"
    )
    ai, mock_sdk = _make_mock_ai([resp, resp], gate=gate)

    win = MainWindow(
        config=cfg,
        audio_capture=audio,
        ai_client=ai,
        hotkey_manager=GlobalHotkeyManager(),
        screen_capturer=lambda: None,
        start_services=False,
    )

    wav = pcm16_to_wav_bytes(np.full(TARGET_SAMPLE_RATE, 2000, dtype=np.int16))
    win._on_vad_segment_ready(wav)
    assert win.is_answering() is True

    # Second Auto VAD trigger queues cleanly instead of overlapping
    win._on_vad_segment_ready(wav)
    assert win._pending_auto_trigger is True
    audio.buffer.append(np.full(TARGET_SAMPLE_RATE * 2, 1500, dtype=np.int16))

    gate.set()
    assert win._active_worker is not None
    win._active_worker.wait(5000)
    qapp.processEvents()
    if win._active_worker is not None:
        win._active_worker.wait(5000)
        qapp.processEvents()

    assert mock_sdk.models.generate_content_stream.call_count == 2
    assert win.history_label.text() == "2/2"

    win.close()
    win.deleteLater()
    qapp.processEvents()


def test_format_blocks_html_highlights_missing_placeholders() -> None:
    parsed = ParsedResponse(
        blocks=[("Resultado", "Reduje tiempos en [dato que falta] sin incidentes.")]
    )
    rendered = format_blocks_html(parsed)
    assert "RESULTADO" in rendered
    assert "[dato que falta]" in rendered
    assert "#FBBF24" in rendered
