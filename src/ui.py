"""Minimalist dark-theme Real-Time Interview Coach UI (PySide6 + QThread)."""

from __future__ import annotations

import html
import logging
import os
import re
import threading
import time
from pathlib import Path
from typing import Callable, Optional

from PySide6.QtCore import QObject, Qt, QThread, Signal
from PySide6.QtGui import QCloseEvent, QFont
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSlider,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from src.ai_client import AIClientError, GeminiAssistantClient
from src.audio import AudioDeviceInfo, LoopbackAudioCapture
from src.config import AppConfig
from src.cv_loader import CVLoadError, extract_text_from_file
from src.hotkeys import GlobalHotkeyManager
from src.prompts import ParsedResponse, normalize_language
from src.screen import capture_screen_jpeg

logger = logging.getLogger("live_english_assistant.ui")

SENSITIVITY_MIN_RMS = 0.004  # Highest sensitivity (100%)
SENSITIVITY_MAX_RMS = 0.060  # Lowest sensitivity (1%)

# Accent colors per block index for ultra-fast visual scanning
BLOCK_ACCENTS: tuple[str, ...] = ("#38BDF8", "#818CF8", "#C084FC", "#34D399", "#FBBF24")


def sensitivity_to_rms(slider_value: int) -> float:
    """Convert 1..100 Sensitivity slider value to RMS threshold (higher = more sensitive)."""
    clamped = max(1, min(100, int(slider_value)))
    ratio = (clamped - 1) / 99.0
    return round(SENSITIVITY_MAX_RMS - ratio * (SENSITIVITY_MAX_RMS - SENSITIVITY_MIN_RMS), 4)


def rms_to_sensitivity(rms_threshold: float) -> int:
    """Convert RMS threshold back to 1..100 Sensitivity slider value."""
    clamped = max(SENSITIVITY_MIN_RMS, min(SENSITIVITY_MAX_RMS, float(rms_threshold)))
    ratio = (SENSITIVITY_MAX_RMS - clamped) / (SENSITIVITY_MAX_RMS - SENSITIVITY_MIN_RMS)
    return max(1, min(100, int(round(1 + ratio * 99.0))))


MINIMAL_DARK_QSS = """
QMainWindow, QDialog {
    background-color: #0B0E14;
    color: #F8FAFC;
    font-family: "Segoe UI", "Inter", sans-serif;
}
QWidget {
    color: #F8FAFC;
}
QFrame#CoachCanvas {
    background-color: #121722;
    border: 1px solid #1E293B;
    border-radius: 14px;
}
QFrame#SubtleBar {
    background-color: #121722;
    border: 1px solid #1E293B;
    border-radius: 10px;
}
QLabel#StatusBadge {
    background-color: #161E2E;
    color: #38BDF8;
    border: 1px solid #233044;
    border-radius: 11px;
    padding: 4px 10px;
    font-size: 12px;
    font-weight: 600;
}
QLabel#MethodPill {
    background-color: #0F2922;
    color: #34D399;
    border: 1px solid #1E4D3E;
    border-radius: 8px;
    padding: 3px 9px;
    font-size: 11px;
    font-weight: 700;
}
QLabel#ProjectPill {
    background-color: #1A2233;
    color: #93C5FD;
    border: 1px solid #2A3852;
    border-radius: 8px;
    padding: 3px 9px;
    font-size: 11px;
    font-weight: 600;
}
QLabel#QuestionLine {
    color: #94A3B8;
    font-size: 13px;
    font-weight: 500;
}
QLabel#BlocksView {
    color: #F8FAFC;
    font-size: 16px;
}
QPushButton {
    background-color: #161C29;
    color: #E2E8F0;
    border: 1px solid #263144;
    border-radius: 8px;
    padding: 5px 10px;
    font-size: 12px;
    font-weight: 600;
}
QPushButton:hover {
    background-color: #1F283A;
    border-color: #3B4B66;
}
QPushButton:pressed {
    background-color: #0F141E;
}
QPushButton:checked {
    background-color: #1D4ED8;
    border-color: #3B82F6;
    color: #FFFFFF;
}
QPushButton:disabled {
    color: #475569;
    background-color: #111621;
    border-color: #1A2232;
}
QPushButton#PrimaryBtn {
    background-color: #15803D;
    border-color: #22C55E;
    color: #FFFFFF;
}
QPushButton#PrimaryBtn:hover {
    background-color: #16A34A;
}
QPushButton#GhostBtn {
    background-color: transparent;
    border: 1px solid #232D3F;
    color: #94A3B8;
    padding: 3px 8px;
    font-size: 12px;
}
QPushButton#GhostBtn:hover {
    background-color: #1A2233;
    color: #F8FAFC;
}
QPushButton#LangBtn {
    padding: 4px 8px;
    font-size: 11px;
    font-weight: 700;
    border-radius: 6px;
}
QLineEdit, QPlainTextEdit, QComboBox {
    background-color: #0E131D;
    color: #F8FAFC;
    border: 1px solid #243044;
    border-radius: 8px;
    padding: 6px 10px;
    font-size: 13px;
}
QLineEdit:focus, QPlainTextEdit:focus {
    border-color: #38BDF8;
}
QComboBox QAbstractItemView {
    background-color: #121722;
    color: #F8FAFC;
    selection-background-color: #1D4ED8;
}
QProgressBar#ThinLevel {
    background-color: #141A26;
    border: none;
    border-radius: 2px;
    max-height: 4px;
    min-height: 4px;
}
QProgressBar#ThinLevel::chunk {
    background-color: #38BDF8;
    border-radius: 2px;
}
QCheckBox {
    spacing: 6px;
    font-size: 12px;
    font-weight: 600;
}
QCheckBox::indicator {
    width: 16px;
    height: 16px;
    border-radius: 4px;
    border: 1px solid #3B4B66;
    background-color: #0E131D;
}
QCheckBox::indicator:checked {
    background-color: #16A34A;
    border-color: #22C55E;
}
QScrollArea {
    border: none;
    background-color: transparent;
}
"""


def format_blocks_html(parsed: ParsedResponse) -> str:
    """Render structured Coach blocks as ultra-scannable HTML with color-coded labels."""
    if not parsed.blocks:
        if parsed.raw_text:
            return f'<div style="color:#E2E8F0;font-size:16px;line-height:1.45;">{html.escape(parsed.raw_text)}</div>'
        return ""

    parts: list[str] = []
    for idx, (label, text) in enumerate(parsed.blocks):
        accent = BLOCK_ACCENTS[idx % len(BLOCK_ACCENTS)]
        safe_label = html.escape(label.upper())
        safe_text = html.escape(text)
        # Highlight [missing detail] / [dato que falta] placeholders cleanly in amber
        safe_text = re.sub(
            r"\[([^\]]+)\]",
            r'<span style="color:#FBBF24;background-color:#2C2210;font-weight:700;">[\1]</span>',
            safe_text,
        )
        parts.append(
            f'<div style="margin-bottom:12px;">'
            f'<div style="color:{accent};font-size:11px;font-weight:700;letter-spacing:0.8px;margin-bottom:2px;">'
            f"{safe_label}</div>"
            f'<div style="color:#F8FAFC;font-size:16px;line-height:1.42;">{safe_text}</div>'
            f"</div>"
        )
    return "".join(parts)


class SignalBridge(QObject):
    """Marshals background thread callbacks onto the Qt GUI thread safely."""

    level_updated = Signal(float, float, str)
    vad_segment_ready = Signal(bytes)
    audio_status_changed = Signal(str, str)
    devices_refreshed = Signal(object)

    hotkey_answer = Signal()
    hotkey_alternative = Signal()
    hotkey_capture_screen = Signal()
    hotkey_clear = Signal()


class AIStreamWorker(QThread):
    """Runs Gemini streaming API calls off the main UI thread."""

    chunk_received = Signal(int, object)
    finished_response = Signal(int, object)
    error_occurred = Signal(int, str)

    def __init__(
        self,
        request_id: int,
        ai_client: GeminiAssistantClient,
        mode: str,
        wav_bytes: Optional[bytes] = None,
        image_bytes: Optional[bytes] = None,
        last_question: str = "",
        previous_answer: str = "",
        parent: Optional[QObject] = None,
    ) -> None:
        super().__init__(parent)
        self.request_id = request_id
        self._ai_client = ai_client
        self._mode = mode  # "audio" | "text" | "alternative"
        self._wav_bytes = wav_bytes
        self._image_bytes = image_bytes
        self._last_question = last_question
        self._previous_answer = previous_answer
        self.cancel_event = threading.Event()

    def cancel(self) -> None:
        self.cancel_event.set()

    def run(self) -> None:
        def _on_chunk(_raw: str, parsed: ParsedResponse) -> None:
            if not self.cancel_event.is_set():
                self.chunk_received.emit(self.request_id, parsed)

        try:
            if self._mode == "text":
                result = self._ai_client.stream_text_question(
                    question=self._last_question,
                    image_bytes=self._image_bytes,
                    on_chunk=_on_chunk,
                    cancel_event=self.cancel_event,
                )
            elif self._mode == "alternative":
                result = self._ai_client.stream_alternative_answer(
                    last_question=self._last_question,
                    previous_answer=self._previous_answer,
                    image_bytes=self._image_bytes,
                    on_chunk=_on_chunk,
                    cancel_event=self.cancel_event,
                )
            else:
                result = self._ai_client.stream_audio_answer(
                    wav_bytes=self._wav_bytes or b"",
                    image_bytes=self._image_bytes,
                    on_chunk=_on_chunk,
                    cancel_event=self.cancel_event,
                )
            if not self.cancel_event.is_set():
                self.finished_response.emit(self.request_id, result)
        except AIClientError as exc:
            if not self.cancel_event.is_set():
                self.error_occurred.emit(self.request_id, str(exc))
        except Exception as exc:  # noqa: BLE001
            logger.exception("Unexpected AI worker error")
            if not self.cancel_event.is_set():
                self.error_occurred.emit(self.request_id, f"Error inesperado: {exc}")


class SelfTestWorker(QThread):
    """Runs live Loopback + Gemini API + Global Hotkeys diagnostics off the UI thread."""

    completed = Signal(dict)

    def __init__(
        self,
        ai_client: GeminiAssistantClient,
        audio_capture: LoopbackAudioCapture,
        hotkey_manager: GlobalHotkeyManager,
        parent: Optional[QObject] = None,
    ) -> None:
        super().__init__(parent)
        self._ai_client = ai_client
        self._audio_capture = audio_capture
        self._hotkey_manager = hotkey_manager

    def run(self) -> None:
        audio_diag = self._audio_capture.get_diagnostics()
        hotkey_status = self._hotkey_manager.get_status()
        api_diag = self._ai_client.test_connection()
        self.completed.emit(
            {
                "audio": audio_diag,
                "api": api_diag,
                "hotkeys": {
                    "active": hotkey_status.active,
                    "bindings": hotkey_status.bindings,
                    "error": hotkey_status.error,
                },
            }
        )


class CVVacancyDialog(QDialog):
    """Real-time CV (PDF/TXT upload) and Target Vacancy editor."""

    def __init__(self, config: AppConfig, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Mi CV y Vacante — Coach de Entrevistas")
        self.resize(560, 520)
        self._config = config
        self._loaded_filename = config.cv_filename

        layout = QVBoxLayout(self)
        layout.setSpacing(10)

        # CV header + Upload PDF/TXT button
        cv_hdr = QHBoxLayout()
        cv_title = QLabel("MI CV (solo hechos reales)")
        cv_title.setStyleSheet("color:#38BDF8;font-size:11px;font-weight:700;letter-spacing:0.8px;")
        self.cv_file_badge = QLabel(self._format_cv_badge(config.cv_text, config.cv_filename))
        self.cv_file_badge.setStyleSheet("color:#94A3B8;font-size:11px;")
        self.upload_cv_btn = QPushButton("Subir CV (PDF / TXT)")
        self.upload_cv_btn.setObjectName("PrimaryBtn")
        self.upload_cv_btn.clicked.connect(self._browse_cv_file)
        cv_hdr.addWidget(cv_title)
        cv_hdr.addWidget(self.cv_file_badge, 1)
        cv_hdr.addWidget(self.upload_cv_btn)
        layout.addLayout(cv_hdr)

        self.cv_edit = QPlainTextEdit(config.cv_text)
        self.cv_edit.setPlaceholderText(
            "Haz clic en 'Subir CV (PDF / TXT)' o pega aquí tu experiencia real..."
        )
        layout.addWidget(self.cv_edit, 3)

        # Vacancy section
        vac_title = QLabel("VACANTE OBJETIVO (puesto, empresa y requisitos)")
        vac_title.setStyleSheet("color:#34D399;font-size:11px;font-weight:700;letter-spacing:0.8px;")
        layout.addWidget(vac_title)

        self.vacancy_edit = QPlainTextEdit(config.vacancy_text)
        self.vacancy_edit.setPlaceholderText(
            "Pega aquí la descripción de la vacante para conectar mejor tus proyectos del CV..."
        )
        layout.addWidget(self.vacancy_edit, 2)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel
        )
        save_btn = buttons.button(QDialogButtonBox.StandardButton.Save)
        if save_btn is not None:
            save_btn.setText("Guardar y Aplicar")
        cancel_btn = buttons.button(QDialogButtonBox.StandardButton.Cancel)
        if cancel_btn is not None:
            cancel_btn.setText("Cancelar")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    @staticmethod
    def _format_cv_badge(text: str, filename: str) -> str:
        chars = len((text or "").strip())
        if not chars:
            return "Sin CV cargado"
        prefix = f"{filename} · " if filename else ""
        return f"({prefix}{chars:,} caracteres)"

    def load_cv_from_path(self, file_path: str | Path) -> bool:
        """Load a PDF or TXT resume into the editor; returns True on success."""
        try:
            extracted = extract_text_from_file(file_path)
        except CVLoadError as exc:
            QMessageBox.warning(self, "Error al leer CV", str(exc))
            return False
        self._loaded_filename = Path(file_path).name
        self.cv_edit.setPlainText(extracted)
        self.cv_file_badge.setText(self._format_cv_badge(extracted, self._loaded_filename))
        return True

    def _browse_cv_file(self) -> None:
        file_path, _ = QFileDialog.getOpenFileName(
            self,
            "Seleccionar tu CV (PDF o TXT)",
            "",
            "Currículum (*.pdf *.txt *.md);;Todos los archivos (*.*)",
        )
        if file_path:
            self.load_cv_from_path(file_path)

    def apply_to_config(self) -> AppConfig:
        self._config.cv_text = self.cv_edit.toPlainText().strip()
        self._config.vacancy_text = self.vacancy_edit.toPlainText().strip()
        self._config.cv_filename = self._loaded_filename
        return self._config


class SettingsDialog(QDialog):
    """Compact settings dialog housing Audio Device, VAD tuning, API key, Opacity, and Self-Test."""

    def __init__(
        self,
        config: AppConfig,
        audio_capture: LoopbackAudioCapture,
        ai_client: GeminiAssistantClient,
        hotkey_manager: GlobalHotkeyManager,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Configuración — Coach de Entrevistas")
        self.setMinimumWidth(470)
        self._config = config
        self._audio_capture = audio_capture
        self._ai_client = ai_client
        self._hotkey_manager = hotkey_manager
        self._self_test_worker: Optional[SelfTestWorker] = None

        layout = QVBoxLayout(self)
        form = QFormLayout()
        form.setSpacing(10)

        # Audio output device
        dev_row = QHBoxLayout()
        self.device_combo = QComboBox()
        self.refresh_dev_btn = QPushButton("↻")
        self.refresh_dev_btn.setFixedWidth(34)
        self.refresh_dev_btn.clicked.connect(self._populate_devices)
        dev_row.addWidget(self.device_combo, 1)
        dev_row.addWidget(self.refresh_dev_btn)
        form.addRow("Salida de Audio:", dev_row)
        self._populate_devices()

        # Auto Listen toggle
        self.auto_check = QCheckBox("Responder automáticamente al terminar la pregunta")
        self.auto_check.setChecked(config.auto_mode)
        form.addRow("Modo Automático:", self.auto_check)

        # Sensitivity slider
        sens_row = QHBoxLayout()
        self.sens_slider = QSlider(Qt.Orientation.Horizontal)
        self.sens_slider.setRange(1, 100)
        self.sens_slider.setValue(rms_to_sensitivity(config.vad_rms_threshold))
        self.sens_lbl = QLabel(f"{self.sens_slider.value()}%")
        self.sens_lbl.setFixedWidth(38)
        self.sens_slider.valueChanged.connect(lambda v: self.sens_lbl.setText(f"{v}%"))
        sens_row.addWidget(self.sens_slider, 1)
        sens_row.addWidget(self.sens_lbl)
        form.addRow("Sensibilidad Voz:", sens_row)

        # Pause delay slider
        pause_row = QHBoxLayout()
        self.pause_slider = QSlider(Qt.Orientation.Horizontal)
        self.pause_slider.setRange(5, 25)  # 0.5s .. 2.5s
        p_val = max(5, min(25, int(round(config.vad_silence_pause_sec * 10))))
        self.pause_slider.setValue(p_val)
        self.pause_lbl = QLabel(f"{p_val / 10.0:.1f}s")
        self.pause_lbl.setFixedWidth(38)
        self.pause_slider.valueChanged.connect(lambda v: self.pause_lbl.setText(f"{v / 10.0:.1f}s"))
        pause_row.addWidget(self.pause_slider, 1)
        pause_row.addWidget(self.pause_lbl)
        form.addRow("Pausa de Disparo:", pause_row)

        # Gemini API Key + Model
        key_row = QHBoxLayout()
        self.api_key_input = QLineEdit(config.gemini_api_key)
        self.api_key_input.setEchoMode(QLineEdit.EchoMode.Password)
        self.toggle_key_btn = QPushButton("Ver")
        self.toggle_key_btn.setCheckable(True)
        self.toggle_key_btn.setFixedWidth(56)
        self.toggle_key_btn.toggled.connect(self._toggle_key_visibility)
        key_row.addWidget(self.api_key_input, 1)
        key_row.addWidget(self.toggle_key_btn)
        form.addRow("Gemini API Key:", key_row)

        self.model_input = QLineEdit(config.gemini_model)
        form.addRow("Modelo Gemini:", self.model_input)

        # Opacity slider
        op_row = QHBoxLayout()
        self.opacity_slider = QSlider(Qt.Orientation.Horizontal)
        self.opacity_slider.setRange(55, 100)
        self.opacity_slider.setValue(int(round(config.window_opacity * 100)))
        self.opacity_lbl = QLabel(f"{self.opacity_slider.value()}%")
        self.opacity_lbl.setFixedWidth(38)
        self.opacity_slider.valueChanged.connect(lambda v: self.opacity_lbl.setText(f"{v}%"))
        op_row.addWidget(self.opacity_slider, 1)
        op_row.addWidget(self.opacity_lbl)
        form.addRow("Opacidad:", op_row)

        layout.addLayout(form)

        # Inline Self-Test diagnostics box
        diag_frame = QFrame()
        diag_frame.setObjectName("SubtleBar")
        diag_layout = QVBoxLayout(diag_frame)
        diag_layout.setContentsMargins(10, 8, 10, 8)
        diag_layout.setSpacing(4)

        diag_top = QHBoxLayout()
        diag_hdr = QLabel("DIAGNÓSTICO EN VIVO")
        diag_hdr.setStyleSheet("color:#94A3B8;font-size:11px;font-weight:700;")
        self.self_test_btn = QPushButton("Ejecutar Autoprueba")
        self.self_test_btn.clicked.connect(self._run_self_test)
        diag_top.addWidget(diag_hdr)
        diag_top.addStretch(1)
        diag_top.addWidget(self.self_test_btn)
        diag_layout.addLayout(diag_top)

        self.diag_label = QLabel("Pulsa 'Ejecutar Autoprueba' para verificar audio, Gemini y atajos.")
        self.diag_label.setWordWrap(True)
        self.diag_label.setStyleSheet("color:#94A3B8;font-size:12px;")
        diag_layout.addWidget(self.diag_label)
        layout.addWidget(diag_frame)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel
        )
        save_btn = buttons.button(QDialogButtonBox.StandardButton.Save)
        if save_btn is not None:
            save_btn.setText("Guardar")
        cancel_btn = buttons.button(QDialogButtonBox.StandardButton.Cancel)
        if cancel_btn is not None:
            cancel_btn.setText("Cancelar")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _populate_devices(self) -> None:
        self.device_combo.clear()
        self.device_combo.addItem("Predeterminado del sistema (Auto-Follow)", userData=None)
        for dev in self._audio_capture.list_loopback_devices():
            suffix = " [Default]" if dev.is_default else ""
            self.device_combo.addItem(f"{dev.name}{suffix}", userData=(dev.index, dev.name))

    def _toggle_key_visibility(self, checked: bool) -> None:
        self.api_key_input.setEchoMode(
            QLineEdit.EchoMode.Normal if checked else QLineEdit.EchoMode.Password
        )
        self.toggle_key_btn.setText("Ocultar" if checked else "Ver")

    def _run_self_test(self) -> None:
        self.self_test_btn.setEnabled(False)
        self.diag_label.setText("Probando audio Loopback, conexión Gemini y atajos globales...")
        self._self_test_worker = SelfTestWorker(
            ai_client=self._ai_client,
            audio_capture=self._audio_capture,
            hotkey_manager=self._hotkey_manager,
            parent=self,
        )
        self._self_test_worker.completed.connect(self._on_self_test_done)
        self._self_test_worker.start()

    def _on_self_test_done(self, report: dict) -> None:
        self.self_test_btn.setEnabled(True)
        audio = report["audio"]
        api = report["api"]
        hk = report["hotkeys"]
        a_txt = (
            f"Audio: OK ({audio['device']} · {audio['level_pct']}%)"
            if audio["streaming"]
            else f"Audio: {audio['error'] or 'Sin stream'}"
        )
        g_txt = f"Gemini ({api['model']}): {'OK · ' if api['ok'] else 'ERROR · '}{api['message']}"
        h_txt = (
            "Atajos: OK (Ctrl+Shift+A / R / S / X)"
            if hk["active"]
            else f"Atajos: inactivos ({hk['error'] or 'usa botones'})"
        )
        self.diag_label.setText(f"{a_txt}\n{g_txt}\n{h_txt}")
        self.diag_label.setStyleSheet(
            "color:#4ADE80;font-size:12px;" if api["ok"] else "color:#FBBF24;font-size:12px;"
        )

    def selected_device(self) -> Optional[tuple[int, str]]:
        return self.device_combo.currentData()

    def apply_to_config(self) -> AppConfig:
        self._config.auto_mode = self.auto_check.isChecked()
        self._config.vad_rms_threshold = sensitivity_to_rms(self.sens_slider.value())
        self._config.vad_silence_pause_sec = round(self.pause_slider.value() / 10.0, 1)
        self._config.gemini_api_key = self.api_key_input.text().strip()
        self._config.gemini_model = self.model_input.text().strip() or "gemini-3.5-flash-lite"
        self._config.window_opacity = self.opacity_slider.value() / 100.0
        return self._config

    def closeEvent(self, event: QCloseEvent) -> None:
        if self._self_test_worker is not None and self._self_test_worker.isRunning():
            self._self_test_worker.wait(1500)
        super().closeEvent(event)


class MainWindow(QMainWindow):
    """Minimalist floating Real-Time Interview Coach window."""

    def __init__(
        self,
        config: AppConfig,
        audio_capture: Optional[LoopbackAudioCapture] = None,
        ai_client: Optional[GeminiAssistantClient] = None,
        hotkey_manager: Optional[GlobalHotkeyManager] = None,
        screen_capturer: Callable[[], Optional[bytes]] = capture_screen_jpeg,
        start_services: bool = True,
    ) -> None:
        super().__init__()
        self.config = config
        self._screen_capturer = screen_capturer
        self._language = normalize_language(config.language)

        self._pinned_screenshot_bytes: Optional[bytes] = None
        self._history: list[ParsedResponse] = []
        self._history_index: int = -1
        self._last_question: str = ""
        self._last_plain_answer: str = ""

        self._pending_auto_trigger: bool = False
        self._request_counter: int = 0
        self._active_worker: Optional[AIStreamWorker] = None
        self._tracked_workers: list[QThread] = []

        self.bridge = SignalBridge(self)

        self.ai_client = ai_client or GeminiAssistantClient(
            api_key=config.gemini_api_key,
            model=config.gemini_model,
            timeout_sec=config.request_timeout_sec,
            language=self._language,
            cv_text=config.cv_text,
            vacancy_text=config.vacancy_text,
        )
        self.ai_client.update_context(
            cv_text=config.cv_text,
            vacancy_text=config.vacancy_text,
            language=self._language,
        )

        self.audio_capture = audio_capture or LoopbackAudioCapture(
            buffer_seconds=config.buffer_seconds,
            rms_threshold=config.vad_rms_threshold,
            min_speech_sec=config.vad_min_speech_sec,
            silence_pause_sec=config.vad_silence_pause_sec,
            on_level=lambda lvl, rms, st: self.bridge.level_updated.emit(lvl, rms, st),
            on_vad_segment=lambda wav: self.bridge.vad_segment_ready.emit(wav),
            on_status=lambda st, msg: self.bridge.audio_status_changed.emit(st, msg),
        )
        self.audio_capture.set_auto_mode(config.auto_mode)
        self.audio_capture.set_live_transcript(False)

        self.hotkey_manager = hotkey_manager or GlobalHotkeyManager(
            on_answer_now=lambda: self.bridge.hotkey_answer.emit(),
            on_alternative=lambda: self.bridge.hotkey_alternative.emit(),
            on_capture_screen=lambda: self.bridge.hotkey_capture_screen.emit(),
            on_clear=lambda: self.bridge.hotkey_clear.emit(),
        )

        self._setup_window()
        self._build_ui()
        self._connect_signals()
        self._apply_language_ui()
        self._refresh_cv_indicator()
        self._show_welcome_state()
        self.setStyleSheet(MINIMAL_DARK_QSS)

        if start_services:
            self.audio_capture.start()
            self.hotkey_manager.start()

    def _setup_window(self) -> None:
        self.setWindowTitle("Coach de Entrevistas")
        self.resize(600, 620)
        self.setMinimumSize(460, 420)
        self.setWindowOpacity(self.config.window_opacity)
        if self.config.always_on_top:
            self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)

    def _build_ui(self) -> None:
        central = QWidget(self)
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(14, 12, 14, 12)
        root.setSpacing(10)

        # === ZONE 1: ULTRA-CLEAN TOP BAR ===
        top_bar = QHBoxLayout()
        top_bar.setSpacing(6)

        self.status_badge = QLabel("● Escuchando")
        self.status_badge.setObjectName("StatusBadge")

        self.lang_es_btn = QPushButton("ES")
        self.lang_es_btn.setObjectName("LangBtn")
        self.lang_es_btn.setCheckable(True)
        self.lang_es_btn.setFixedWidth(34)

        self.lang_en_btn = QPushButton("EN")
        self.lang_en_btn.setObjectName("LangBtn")
        self.lang_en_btn.setCheckable(True)
        self.lang_en_btn.setFixedWidth(34)

        self.cv_btn = QPushButton("CV y Vacante")
        self.cv_btn.setToolTip("Subir tu CV (PDF/TXT) y pegar la vacante en tiempo real")

        self.capture_btn = QPushButton("📷")
        self.capture_btn.setFixedWidth(34)
        self.capture_btn.setCheckable(True)
        self.capture_btn.setToolTip(
            "Capturar pantalla para pruebas técnicas o código (Ctrl+Shift+S). Clic de nuevo para quitar."
        )

        self.pin_btn = QPushButton("📌")
        self.pin_btn.setFixedWidth(34)
        self.pin_btn.setCheckable(True)
        self.pin_btn.setChecked(self.config.always_on_top)
        self.pin_btn.setToolTip("Fijar ventana siempre encima (Always-on-Top)")

        self.settings_btn = QPushButton("⚙")
        self.settings_btn.setFixedWidth(34)
        self.settings_btn.setToolTip("Configuración de audio, sensibilidad, API y autoprueba")

        top_bar.addWidget(self.status_badge)
        top_bar.addStretch(1)
        top_bar.addWidget(self.lang_es_btn)
        top_bar.addWidget(self.lang_en_btn)
        top_bar.addWidget(self.cv_btn)
        top_bar.addWidget(self.capture_btn)
        top_bar.addWidget(self.pin_btn)
        top_bar.addWidget(self.settings_btn)
        root.addLayout(top_bar)

        # Hairline 4px live audio meter
        self.volume_bar = QProgressBar()
        self.volume_bar.setObjectName("ThinLevel")
        self.volume_bar.setRange(0, 100)
        self.volume_bar.setValue(0)
        self.volume_bar.setTextVisible(False)
        root.addWidget(self.volume_bar)

        # === ZONE 2: TELEPROMPTER ANSWER CANVAS (80% OF WINDOW) ===
        self.canvas_card = QFrame()
        self.canvas_card.setObjectName("CoachCanvas")
        canvas_layout = QVBoxLayout(self.canvas_card)
        canvas_layout.setContentsMargins(16, 14, 16, 14)
        canvas_layout.setSpacing(10)

        # Meta pills row: [Method] [Project]      [← 2/4 →]
        meta_row = QHBoxLayout()
        meta_row.setSpacing(6)

        self.method_pill = QLabel("Coach Listo")
        self.method_pill.setObjectName("MethodPill")

        self.project_pill = QLabel("")
        self.project_pill.setObjectName("ProjectPill")
        self.project_pill.setVisible(False)

        self.screen_pill = QLabel("📷 Pantalla activa")
        self.screen_pill.setStyleSheet(
            "background-color:#172554;color:#60A5FA;border:1px solid #1E40AF;"
            "border-radius:8px;padding:3px 8px;font-size:11px;font-weight:600;"
        )
        self.screen_pill.setVisible(False)

        self.prev_btn = QPushButton("←")
        self.prev_btn.setObjectName("GhostBtn")
        self.prev_btn.setFixedWidth(30)
        self.prev_btn.setToolTip("Respuesta anterior")

        self.history_label = QLabel("0/0")
        self.history_label.setStyleSheet("color:#64748B;font-size:11px;font-weight:600;")
        self.history_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.history_label.setFixedWidth(34)

        self.next_btn = QPushButton("→")
        self.next_btn.setObjectName("GhostBtn")
        self.next_btn.setFixedWidth(30)
        self.next_btn.setToolTip("Siguiente respuesta")

        meta_row.addWidget(self.method_pill)
        meta_row.addWidget(self.project_pill)
        meta_row.addWidget(self.screen_pill)
        meta_row.addStretch(1)
        meta_row.addWidget(self.prev_btn)
        meta_row.addWidget(self.history_label)
        meta_row.addWidget(self.next_btn)
        canvas_layout.addLayout(meta_row)

        # Detected question (1 subtle line)
        self.question_label = QLabel("")
        self.question_label.setObjectName("QuestionLine")
        self.question_label.setWordWrap(True)
        self.question_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        canvas_layout.addWidget(self.question_label)

        # Subtle divider
        divider = QFrame()
        divider.setFrameShape(QFrame.Shape.HLine)
        divider.setStyleSheet("background-color:#1E293B;max-height:1px;border:none;")
        canvas_layout.addWidget(divider)

        # Scrollable structured answer blocks
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        blocks_wrap = QWidget()
        blocks_wrap.setStyleSheet("background-color: transparent;")
        blocks_vbox = QVBoxLayout(blocks_wrap)
        blocks_vbox.setContentsMargins(0, 4, 4, 4)
        blocks_vbox.setSpacing(0)

        self.blocks_label = QLabel()
        self.blocks_label.setObjectName("BlocksView")
        self.blocks_label.setWordWrap(True)
        self.blocks_label.setTextFormat(Qt.TextFormat.RichText)
        self.blocks_label.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        self.blocks_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.blocks_label.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        blocks_vbox.addWidget(self.blocks_label, 1)

        scroll.setWidget(blocks_wrap)
        canvas_layout.addWidget(scroll, 1)

        root.addWidget(self.canvas_card, 1)

        # === ZONE 3: MINIMALIST BOTTOM BAR ===
        bottom_bar = QHBoxLayout()
        bottom_bar.setSpacing(6)

        self.question_input = QLineEdit()
        self.question_input.setPlaceholderText("Practicar o escribir pregunta... (Enter)")

        self.alt_btn = QPushButton("Otra")
        self.alt_btn.setToolTip("Otra versión u otro proyecto de tu CV (Ctrl+Shift+R)")

        self.answer_btn = QPushButton("Responder")
        self.answer_btn.setObjectName("PrimaryBtn")
        self.answer_btn.setToolTip("Forzar respuesta inmediata con últimos 20 s de audio (Ctrl+Shift+A)")

        bottom_bar.addWidget(self.question_input, 1)
        bottom_bar.addWidget(self.alt_btn)
        bottom_bar.addWidget(self.answer_btn)
        root.addLayout(bottom_bar)

        self._update_history_controls()

    def _connect_signals(self) -> None:
        self.lang_es_btn.clicked.connect(lambda: self.set_language("es"))
        self.lang_en_btn.clicked.connect(lambda: self.set_language("en"))
        self.cv_btn.clicked.connect(self.open_cv_dialog)
        self.capture_btn.clicked.connect(self._on_capture_button_clicked)
        self.pin_btn.toggled.connect(self.set_always_on_top)
        self.settings_btn.clicked.connect(self.open_settings)

        self.prev_btn.clicked.connect(self.show_previous_history)
        self.next_btn.clicked.connect(self.show_next_history)

        self.question_input.returnPressed.connect(self.trigger_typed_question)
        self.alt_btn.clicked.connect(self.trigger_alternative_answer)
        self.answer_btn.clicked.connect(self.trigger_audio_answer)

        # Thread-safe bridged signals
        self.bridge.level_updated.connect(self._on_level_updated)
        self.bridge.vad_segment_ready.connect(self._on_vad_segment_ready)
        self.bridge.audio_status_changed.connect(self._on_audio_status_changed)

        self.bridge.hotkey_answer.connect(self.trigger_audio_answer)
        self.bridge.hotkey_alternative.connect(self.trigger_alternative_answer)
        self.bridge.hotkey_capture_screen.connect(self.trigger_capture_screen)
        self.bridge.hotkey_clear.connect(self.clear_response)

    # --- Language & Status Helpers ---

    def _is_es(self) -> bool:
        return self._language == "es"

    def _tr(self, es: str, en: str) -> str:
        return es if self._is_es() else en

    def _set_status(self, text: str, color: str = "#38BDF8") -> None:
        self.status_badge.setText(text)
        self.status_badge.setStyleSheet(
            f"background-color:#161E2E;color:{color};border:1px solid #233044;"
            f"border-radius:11px;padding:4px 10px;font-size:12px;font-weight:600;"
        )

    def _refresh_cv_indicator(self) -> None:
        has_cv = bool(self.config.cv_text.strip())
        if self._is_es():
            self.cv_btn.setText("CV ✓" if has_cv else "Subir CV")
        else:
            self.cv_btn.setText("CV ✓" if has_cv else "Upload CV")

    def _apply_language_ui(self) -> None:
        self.lang_es_btn.setChecked(self._is_es())
        self.lang_en_btn.setChecked(not self._is_es())
        self.setWindowTitle(self._tr("Coach de Entrevistas", "Interview Coach"))
        self.question_input.setPlaceholderText(
            self._tr(
                "Practicar o escribir pregunta... (Enter)",
                "Practice or type a question... (Enter)",
            )
        )
        self.alt_btn.setText(self._tr("Otra", "Alt"))
        self.answer_btn.setText(self._tr("Responder", "Answer"))
        self.screen_pill.setText(self._tr("📷 Pantalla activa", "📷 Screen active"))
        self._refresh_cv_indicator()
        if not self.is_answering():
            self._set_status(
                self._tr("● Escuchando", "● Listening")
                if self.config.auto_mode
                else self._tr("● Manual", "● Manual"),
                "#38BDF8",
            )

    def set_language(self, language: str) -> None:
        self._language = normalize_language(language)
        self.config.language = self._language
        self.ai_client.update_context(language=self._language)
        self._apply_language_ui()
        if not self._history:
            self._show_welcome_state()

    def set_always_on_top(self, enabled: bool) -> None:
        self.config.always_on_top = bool(enabled)
        was_visible = self.isVisible()
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, bool(enabled))
        if was_visible:
            self.show()

    def _show_welcome_state(self) -> None:
        self.method_pill.setText(self._tr("Coach Listo", "Coach Ready"))
        self.project_pill.setVisible(False)
        has_cv = bool(self.config.cv_text.strip())
        if self._is_es():
            self.question_label.setText(
                "Escucha automática activa — no necesitas presionar nada."
                if self.config.auto_mode
                else "Modo manual — presiona Responder (Ctrl+Shift+A) o escribe abajo."
            )
            tip = (
                "Tu CV está cargado. En cuanto el entrevistador haga una pregunta, verás aquí la metodología (STAR, Técnica, Sobre mí o Motivacional) y los bloques listos para hablar."
                if has_cv
                else "Haz clic en 'Subir CV' arriba para cargar tu PDF y pegar la vacante antes de empezar."
            )
        else:
            self.question_label.setText(
                "Auto-listen active — hands-free mode."
                if self.config.auto_mode
                else "Manual mode — press Answer (Ctrl+Shift+A) or type below."
            )
            tip = (
                "Your CV is loaded. As soon as the interviewer asks a question, you'll see the method (STAR, Technical, About Me, or Motivational) and 1-line blocks ready to speak."
                if has_cv
                else "Click 'Upload CV' above to load your PDF resume and paste the vacancy first."
            )
        self.blocks_label.setText(
            f'<div style="color:#94A3B8;font-size:15px;line-height:1.5;margin-top:6px;">{html.escape(tip)}</div>'
        )

    # --- Audio & Auto-VAD ---

    def is_answering(self) -> bool:
        return self._active_worker is not None

    def _on_level_updated(self, level: float, _rms: float, vad_state: str) -> None:
        pct = max(0, min(100, int(round(level * 100))))
        self.volume_bar.setValue(pct)
        if not self.is_answering() and self.config.auto_mode:
            if vad_state in ("speech", "trailing_silence"):
                self._set_status(self._tr("● Detectando...", "● Detecting..."), "#FBBF24")
            elif vad_state == "idle":
                self._set_status(self._tr("● Escuchando", "● Listening"), "#38BDF8")

    def _on_audio_status_changed(self, state: str, _message: str) -> None:
        if state == "listening" and not self.is_answering():
            self._set_status(
                self._tr("● Escuchando", "● Listening")
                if self.config.auto_mode
                else self._tr("● Manual", "● Manual"),
                "#38BDF8",
            )
        elif state == "reconnecting":
            self._set_status(self._tr("● Reconectando...", "● Reconnecting..."), "#F59E0B")
        elif state == "error":
            self._set_status(self._tr("● Error audio", "● Audio error"), "#F87171")

    def _on_vad_segment_ready(self, wav_bytes: bytes) -> None:
        if not self.config.auto_mode:
            return
        if self.is_answering():
            self._pending_auto_trigger = True
            logger.info("Queued pending Auto VAD trigger while answering.")
            return
        context_wav = self.audio_capture.get_snapshot_wav(15.0)
        payload_wav = context_wav if (context_wav and len(context_wav) > len(wav_bytes)) else wav_bytes
        logger.info("Auto VAD triggered (vad=%d bytes, sent=%d bytes)", len(wav_bytes), len(payload_wav))
        self._start_ai_worker(
            mode="audio",
            wav_bytes=payload_wav,
            image_bytes=self._pinned_screenshot_bytes,
        )

    def _flush_pending_auto_trigger(self) -> None:
        if not self._pending_auto_trigger or not self.config.auto_mode or self.is_answering():
            return
        self._pending_auto_trigger = False
        wav = self.audio_capture.get_snapshot_wav(15.0)
        if wav:
            logger.info("Running queued Auto VAD trigger (%d bytes)", len(wav))
            self._start_ai_worker(
                mode="audio",
                wav_bytes=wav,
                image_bytes=self._pinned_screenshot_bytes,
            )

    # --- Screen Capture (Discreet optional button + Ctrl+Shift+S) ---

    def has_captured_screen(self) -> bool:
        return bool(self._pinned_screenshot_bytes)

    def _on_capture_button_clicked(self) -> None:
        if self._pinned_screenshot_bytes:
            self.clear_captured_screen()
        else:
            self.trigger_capture_screen()

    def clear_captured_screen(self) -> None:
        self._pinned_screenshot_bytes = None
        self.capture_btn.setChecked(False)
        self.screen_pill.setVisible(False)

    def trigger_capture_screen(self) -> None:
        """Ctrl+Shift+S: Capture screen cleanly for technical/code interviews."""
        was_visible = self.isVisible()
        is_offscreen = os.environ.get("QT_QPA_PLATFORM", "").lower() == "offscreen"

        if was_visible and not is_offscreen:
            self.hide()
            QApplication.processEvents()
            time.sleep(0.12)

        try:
            screenshot = self._screen_capturer()
        finally:
            if was_visible and not is_offscreen:
                self.show()
                self.raise_()
                self.activateWindow()
                QApplication.processEvents()

        if not screenshot:
            self.capture_btn.setChecked(False)
            self._set_status(self._tr("● Sin captura", "● Capture failed"), "#F59E0B")
            return

        self._pinned_screenshot_bytes = screenshot
        self.capture_btn.setChecked(True)
        self.screen_pill.setVisible(True)
        self.question_input.setFocus()

        if self.question_input.text().strip():
            self.trigger_typed_question()

    # --- Actions (Audio / Typed / Alternative / Clear) ---

    def trigger_audio_answer(self) -> None:
        """Ctrl+Shift+A: Force immediate answer on the last 20s of system audio."""
        wav = self.audio_capture.get_snapshot_wav(self.config.hotkey_answer_seconds)
        if not wav:
            self._set_status(self._tr("● Sin audio aún", "● No audio yet"), "#F59E0B")
            return
        self._start_ai_worker(
            mode="audio",
            wav_bytes=wav,
            image_bytes=self._pinned_screenshot_bytes,
        )

    def trigger_typed_question(self) -> None:
        """Send a typed/practiced question immediately."""
        question = self.question_input.text().strip()
        if not question:
            self.question_input.setFocus()
            return
        self.question_input.clear()
        self._last_question = question
        self._start_ai_worker(
            mode="text",
            last_question=question,
            image_bytes=self._pinned_screenshot_bytes,
        )

    def trigger_alternative_answer(self) -> None:
        """Ctrl+Shift+R: Generate an alternative angle/CV project for the last question."""
        if not self._last_question:
            self._set_status(self._tr("● Sin pregunta previa", "● No prior question"), "#F59E0B")
            return
        self._start_ai_worker(
            mode="alternative",
            last_question=self._last_question,
            previous_answer=self._last_plain_answer,
            image_bytes=self._pinned_screenshot_bytes,
        )

    def clear_response(self) -> None:
        """Ctrl+Shift+X: Clear displayed response and reset view."""
        self._cancel_active_worker()
        self._pending_auto_trigger = False
        self._show_welcome_state()
        self._set_status(
            self._tr("● Escuchando", "● Listening")
            if self.config.auto_mode
            else self._tr("● Manual", "● Manual"),
            "#38BDF8",
        )

    # --- History Navigation (← / →) ---

    def _update_history_controls(self) -> None:
        total = len(self._history)
        if total == 0 or self._history_index < 0:
            self.history_label.setText("0/0")
            self.prev_btn.setEnabled(False)
            self.next_btn.setEnabled(False)
            return
        self.history_label.setText(f"{self._history_index + 1}/{total}")
        self.prev_btn.setEnabled(self._history_index > 0)
        self.next_btn.setEnabled(self._history_index < total - 1)

    def show_previous_history(self) -> None:
        if self._history_index > 0:
            self._history_index -= 1
            self.render_parsed_response(self._history[self._history_index], is_final=False)
            self._update_history_controls()

    def show_next_history(self) -> None:
        if 0 <= self._history_index < len(self._history) - 1:
            self._history_index += 1
            self.render_parsed_response(self._history[self._history_index], is_final=False)
            self._update_history_controls()

    # --- AI Worker Management ---

    def _cancel_active_worker(self) -> None:
        if self._active_worker is not None:
            old = self._active_worker
            self._active_worker = None
            old.cancel()

    def _on_worker_thread_finished(self, worker: QThread) -> None:
        if worker in self._tracked_workers:
            self._tracked_workers.remove(worker)
        if worker is self._active_worker:
            self._active_worker = None
        worker.deleteLater()

    def _start_ai_worker(
        self,
        mode: str,
        wav_bytes: Optional[bytes] = None,
        image_bytes: Optional[bytes] = None,
        last_question: str = "",
        previous_answer: str = "",
    ) -> None:
        self._cancel_active_worker()
        self._request_counter += 1
        req_id = self._request_counter
        self._set_status(self._tr("● Respondiendo...", "● Answering..."), "#A78BFA")

        worker = AIStreamWorker(
            request_id=req_id,
            ai_client=self.ai_client,
            mode=mode,
            wav_bytes=wav_bytes,
            image_bytes=image_bytes,
            last_question=last_question,
            previous_answer=previous_answer,
            parent=self,
        )
        worker.chunk_received.connect(self._on_ai_chunk)
        worker.finished_response.connect(self._on_ai_finished)
        worker.error_occurred.connect(self._on_ai_error)
        worker.finished.connect(lambda w=worker: self._on_worker_thread_finished(w))
        self._active_worker = worker
        self._tracked_workers.append(worker)
        worker.start()

    def render_parsed_response(self, parsed: ParsedResponse, is_final: bool = True) -> None:
        """Render structured Coach response (Method, Project, Question, and Blocks)."""
        if parsed.is_no_question:
            return

        if parsed.method:
            self.method_pill.setText(parsed.method)
        if parsed.project:
            self.project_pill.setText(parsed.project)
            self.project_pill.setVisible(True)
        elif is_final and not parsed.project:
            self.project_pill.setVisible(False)

        if parsed.question:
            self.question_label.setText(f'"{parsed.question}"')
            if is_final:
                self._last_question = parsed.question

        rendered_html = format_blocks_html(parsed)
        if rendered_html:
            self.blocks_label.setText(rendered_html)
            if is_final:
                self._last_plain_answer = parsed.plain_answer

    def _on_ai_chunk(self, req_id: int, parsed: ParsedResponse) -> None:
        if req_id != self._request_counter:
            return
        self.render_parsed_response(parsed, is_final=False)

    def _on_ai_finished(self, req_id: int, parsed: ParsedResponse) -> None:
        if req_id != self._request_counter:
            return
        self._active_worker = None
        if parsed.is_no_question:
            self._set_status(
                self._tr("● Escuchando", "● Listening")
                if self.config.auto_mode
                else self._tr("● Manual", "● Manual"),
                "#38BDF8",
            )
            self._flush_pending_auto_trigger()
            return

        self.render_parsed_response(parsed, is_final=True)
        if parsed.blocks or parsed.question:
            self._history.append(parsed)
            self._history_index = len(self._history) - 1
            self._update_history_controls()

        self._set_status(
            self._tr("● Escuchando", "● Listening")
            if self.config.auto_mode
            else self._tr("● Listo", "● Ready"),
            "#34D399",
        )
        self._flush_pending_auto_trigger()

    def _on_ai_error(self, req_id: int, message: str) -> None:
        if req_id != self._request_counter:
            return
        self._active_worker = None
        self._set_status(self._tr("● Error API", "● API Error"), "#F87171")
        self.question_label.setText(message)
        self._flush_pending_auto_trigger()

    # --- Dialogs (CV & Vacancy / Settings) ---

    def open_cv_dialog(self) -> None:
        dialog = CVVacancyDialog(self.config, parent=self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            updated = dialog.apply_to_config()
            updated.save_to_env()
            self.ai_client.update_context(
                cv_text=updated.cv_text,
                vacancy_text=updated.vacancy_text,
            )
            self._refresh_cv_indicator()
            if not self._history:
                self._show_welcome_state()
            self._set_status(self._tr("● CV actualizado", "● CV updated"), "#34D399")

    def open_settings(self) -> None:
        dialog = SettingsDialog(
            config=self.config,
            audio_capture=self.audio_capture,
            ai_client=self.ai_client,
            hotkey_manager=self.hotkey_manager,
            parent=self,
        )
        if dialog.exec() == QDialog.DialogCode.Accepted:
            updated = dialog.apply_to_config()
            updated.save_to_env()
            self.ai_client.update_credentials(
                api_key=updated.gemini_api_key,
                model=updated.gemini_model,
            )
            self.audio_capture.set_auto_mode(updated.auto_mode)
            self.audio_capture.configure_vad(
                rms_threshold=updated.vad_rms_threshold,
                min_speech_sec=updated.vad_min_speech_sec,
                silence_pause_sec=updated.vad_silence_pause_sec,
            )
            selected = dialog.selected_device()
            if selected is None:
                self.audio_capture.select_device(None, "")
            else:
                self.audio_capture.select_device(int(selected[0]), str(selected[1]))
            self.setWindowOpacity(updated.window_opacity)
            self._apply_language_ui()

    def closeEvent(self, event: QCloseEvent) -> None:
        self._cancel_active_worker()
        self.hotkey_manager.stop()
        self.audio_capture.stop()
        for worker in list(self._tracked_workers):
            if hasattr(worker, "cancel"):
                worker.cancel()
            if worker.isRunning():
                worker.wait(2000)
        super().closeEvent(event)
