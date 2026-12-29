"""Configuration, .env management, CV/Vacancy persistence, and logging setup."""

from __future__ import annotations

import logging
import os
import sys
from dataclasses import dataclass
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Optional

from dotenv import dotenv_values, load_dotenv, set_key


def get_app_root() -> Path:
    """Return the root directory of the application (supports PyInstaller builds)."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


APP_ROOT = get_app_root()
ENV_FILE = APP_ROOT / ".env"
CV_FILE = APP_ROOT / "cv_text.txt"
VACANCY_FILE = APP_ROOT / "vacancy_text.txt"
LOGS_DIR = APP_ROOT / "logs"
LOG_FILE = LOGS_DIR / "app.log"

DEFAULT_MODEL = "gemini-3.5-flash-lite"


def _read_text_if_exists(path: Path) -> str:
    if not path.exists():
        return ""
    try:
        return path.read_text(encoding="utf-8").strip()
    except OSError:
        return ""


@dataclass
class AppConfig:
    """Runtime configuration loaded from .env, cv_text.txt, and vacancy_text.txt."""

    gemini_api_key: str = ""
    gemini_model: str = DEFAULT_MODEL
    language: str = "es"  # "es" or "en"
    cv_text: str = ""
    vacancy_text: str = ""
    cv_filename: str = ""
    auto_mode: bool = True
    vad_rms_threshold: float = 0.012
    vad_min_speech_sec: float = 0.8
    vad_silence_pause_sec: float = 0.8
    buffer_seconds: float = 25.0
    hotkey_answer_seconds: float = 20.0
    request_timeout_sec: float = 25.0
    always_on_top: bool = True
    window_opacity: float = 0.96

    @classmethod
    def load(cls, env_path: Optional[Path] = None) -> "AppConfig":
        """Load configuration from .env, cv_text.txt, and vacancy_text.txt."""
        path = env_path or ENV_FILE
        if path.exists():
            load_dotenv(dotenv_path=path, override=True)

        def _float_env(name: str, default: float) -> float:
            raw = os.getenv(name)
            if raw is None:
                return default
            try:
                return float(raw)
            except ValueError:
                return default

        def _bool_env(name: str, default: bool) -> bool:
            raw = os.getenv(name)
            if raw is None:
                return default
            return raw.strip().lower() in {"1", "true", "yes", "on"}

        lang = os.getenv("INTERVIEW_LANGUAGE", "es").strip().lower()
        if lang not in {"es", "en"}:
            lang = "es"

        root = path.parent
        cv_text = _read_text_if_exists(root / "cv_text.txt")
        vacancy_text = _read_text_if_exists(root / "vacancy_text.txt")

        # Legacy fallback if old candidate_profile.txt exists and cv_text.txt doesn't
        if not cv_text:
            cv_text = _read_text_if_exists(root / "candidate_profile.txt")

        return cls(
            gemini_api_key=os.getenv("GEMINI_API_KEY", "").strip(),
            gemini_model=os.getenv("GEMINI_MODEL", DEFAULT_MODEL).strip() or DEFAULT_MODEL,
            language=lang,
            cv_text=cv_text,
            vacancy_text=vacancy_text,
            cv_filename=os.getenv("CV_FILENAME", "").strip(),
            auto_mode=_bool_env("AUTO_MODE", True),
            vad_rms_threshold=_float_env("VAD_RMS_THRESHOLD", 0.012),
            vad_min_speech_sec=_float_env("VAD_MIN_SPEECH_SEC", 0.8),
            vad_silence_pause_sec=_float_env("VAD_SILENCE_PAUSE_SEC", 0.8),
            buffer_seconds=_float_env("AUDIO_BUFFER_SECONDS", 25.0),
            hotkey_answer_seconds=_float_env("HOTKEY_ANSWER_SECONDS", 20.0),
            request_timeout_sec=_float_env("REQUEST_TIMEOUT_SEC", 25.0),
            always_on_top=_bool_env("ALWAYS_ON_TOP", True),
            window_opacity=max(0.55, min(1.0, _float_env("WINDOW_OPACITY", 0.96))),
        )

    def save_cv_and_vacancy(self, base_dir: Optional[Path] = None) -> None:
        """Persist CV and Vacancy text files cleanly."""
        root = base_dir or ENV_FILE.parent
        root.mkdir(parents=True, exist_ok=True)
        (root / "cv_text.txt").write_text(
            (self.cv_text.strip() + "\n") if self.cv_text.strip() else "",
            encoding="utf-8",
        )
        (root / "vacancy_text.txt").write_text(
            (self.vacancy_text.strip() + "\n") if self.vacancy_text.strip() else "",
            encoding="utf-8",
        )

    def save_to_env(self, env_path: Optional[Path] = None) -> None:
        """Persist editable settings back to .env and CV/Vacancy files safely."""
        path = env_path or ENV_FILE
        path.parent.mkdir(parents=True, exist_ok=True)
        if not path.exists():
            path.write_text("", encoding="utf-8")

        self.save_cv_and_vacancy(base_dir=path.parent)

        values = {
            "GEMINI_API_KEY": self.gemini_api_key,
            "GEMINI_MODEL": self.gemini_model,
            "INTERVIEW_LANGUAGE": self.language,
            "CV_FILENAME": self.cv_filename,
            "AUTO_MODE": "true" if self.auto_mode else "false",
            "VAD_RMS_THRESHOLD": f"{self.vad_rms_threshold:.4f}",
            "VAD_MIN_SPEECH_SEC": f"{self.vad_min_speech_sec:.2f}",
            "VAD_SILENCE_PAUSE_SEC": f"{self.vad_silence_pause_sec:.2f}",
            "WINDOW_OPACITY": f"{self.window_opacity:.2f}",
        }
        for key, val in values.items():
            set_key(str(path), key, val, quote_mode="never")
            os.environ[key] = val


def setup_logging(log_file: Optional[Path] = None, level: int = logging.INFO) -> logging.Logger:
    """Configure rotating file + console logging in logs/app.log."""
    target = log_file or LOG_FILE
    target.parent.mkdir(parents=True, exist_ok=True)

    root_logger = logging.getLogger("live_english_assistant")
    root_logger.setLevel(level)

    if not root_logger.handlers:
        fmt = logging.Formatter(
            "%(asctime)s | %(levelname)-7s | %(name)s | %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S",
        )
        file_handler = RotatingFileHandler(
            target,
            maxBytes=2 * 1024 * 1024,
            backupCount=3,
            encoding="utf-8",
        )
        file_handler.setFormatter(fmt)
        root_logger.addHandler(file_handler)

        stream_handler = logging.StreamHandler()
        stream_handler.setFormatter(fmt)
        root_logger.addHandler(stream_handler)

    return root_logger


def read_env_dict(env_path: Optional[Path] = None) -> dict[str, Optional[str]]:
    """Read key-value pairs from .env if it exists."""
    path = env_path or ENV_FILE
    if not path.exists():
        return {}
    return dict(dotenv_values(path))
