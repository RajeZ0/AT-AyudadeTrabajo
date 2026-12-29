"""Low-latency Gemini streaming client with automatic 404/429/503 Flash failover."""

from __future__ import annotations

import logging
import threading
import time
from typing import Any, Callable, Optional

from google import genai
from google.genai import types

from src.prompts import (
    ParsedResponse,
    build_alternative_user_prompt,
    build_audio_user_prompt,
    build_coach_system_prompt,
    build_typed_question_prompt,
    normalize_language,
    parse_response,
)

logger = logging.getLogger("live_english_assistant.ai_client")

DEFAULT_MODEL = "gemini-3.5-flash-lite"
FALLBACK_MODELS: tuple[str, ...] = (
    "gemini-3.5-flash-lite",
    "gemini-3.1-flash-lite",
    "gemini-3.6-flash",
    "gemini-3.8-flash",
)


class AIClientError(RuntimeError):
    """Raised when Gemini API calls fail cleanly (network, auth, timeout, etc.)."""


def _is_retryable_model_error(exc: Exception) -> bool:
    """Return True if the error is a deprecated-model 404, 429 quota, or 503 overload."""
    msg = str(exc).upper()
    return (
        "404" in msg
        or "NOT_FOUND" in msg
        or "NO LONGER AVAILABLE" in msg
        or "429" in msg
        or "RESOURCE_EXHAUSTED" in msg
        or "QUOTA" in msg
        or "503" in msg
        or "UNAVAILABLE" in msg
        or "OVERLOADED" in msg
    )


def _is_permanent_model_error(exc: Exception) -> bool:
    """Return True only when the model itself does not exist (404)."""
    msg = str(exc).upper()
    return "404" in msg or "NOT_FOUND" in msg or "NO LONGER AVAILABLE" in msg


class GeminiAssistantClient:
    """Streams concise, CV-grounded interview answers directly from audio or text."""

    def __init__(
        self,
        api_key: str,
        model: str = DEFAULT_MODEL,
        timeout_sec: float = 25.0,
        client: Optional[Any] = None,
        language: str = "es",
        cv_text: str = "",
        vacancy_text: str = "",
    ) -> None:
        self._api_key = (api_key or "").strip()
        self._model = (model or DEFAULT_MODEL).strip() or DEFAULT_MODEL
        self._timeout_sec = max(5.0, float(timeout_sec))
        self._injected_client = client
        self._client = client
        self._language = normalize_language(language)
        self._cv_text = (cv_text or "").strip()
        self._vacancy_text = (vacancy_text or "").strip()

    @property
    def api_key(self) -> str:
        return self._api_key

    @property
    def model(self) -> str:
        return self._model

    @property
    def language(self) -> str:
        return self._language

    @property
    def cv_text(self) -> str:
        return self._cv_text

    @property
    def vacancy_text(self) -> str:
        return self._vacancy_text

    def update_context(
        self,
        cv_text: Optional[str] = None,
        vacancy_text: Optional[str] = None,
        language: Optional[str] = None,
    ) -> None:
        """Update CV, vacancy, or interview language in real time."""
        if cv_text is not None:
            self._cv_text = cv_text.strip()
        if vacancy_text is not None:
            self._vacancy_text = vacancy_text.strip()
        if language is not None:
            self._language = normalize_language(language)

    def update_credentials(
        self,
        api_key: Optional[str] = None,
        model: Optional[str] = None,
        timeout_sec: Optional[float] = None,
    ) -> None:
        """Update API key / model and reset underlying SDK client."""
        if api_key is not None:
            self._api_key = api_key.strip()
        if model is not None and model.strip():
            self._model = model.strip()
        if timeout_sec is not None:
            self._timeout_sec = max(5.0, float(timeout_sec))
        if self._injected_client is None:
            self._client = None

    def _get_client(self) -> Any:
        if self._client is not None:
            return self._client
        if not self._api_key:
            raise AIClientError(
                "Falta GEMINI_API_KEY. Abre ⚙ Configuración o agrégala en .env."
            )
        http_options = types.HttpOptions(timeout=int(self._timeout_sec * 1000))
        self._client = genai.Client(api_key=self._api_key, http_options=http_options)
        return self._client

    def _build_config(
        self,
        model_name: Optional[str] = None,
        has_screenshot: bool = False,
        temperature: float = 0.35,
        max_output_tokens: int = 780,
    ) -> types.GenerateContentConfig:
        target_model = (model_name or self._model).lower()
        system_instruction = build_coach_system_prompt(
            cv_text=self._cv_text,
            vacancy_text=self._vacancy_text,
            language=self._language,
            has_screenshot=has_screenshot,
        )
        kwargs: dict[str, Any] = {
            "system_instruction": system_instruction,
            "temperature": temperature,
            "max_output_tokens": max_output_tokens,
        }
        if "gemini-2.5" in target_model:
            try:
                kwargs["thinking_config"] = types.ThinkingConfig(thinking_budget=0)
            except Exception:  # noqa: BLE001
                pass
        return types.GenerateContentConfig(**kwargs)

    def _candidate_models(self) -> list[str]:
        if self._injected_client is not None:
            return [self._model]
        models = [self._model]
        for fb in FALLBACK_MODELS:
            if fb != self._model:
                models.append(fb)
        return models

    def _stream_request(
        self,
        contents: list[Any],
        has_screenshot: bool = False,
        temperature: float = 0.35,
        max_output_tokens: int = 780,
        on_chunk: Optional[Callable[[str, ParsedResponse], None]] = None,
        cancel_event: Optional[threading.Event] = None,
    ) -> ParsedResponse:
        client = self._get_client()
        candidates = self._candidate_models()
        last_exc: Optional[Exception] = None
        permanent_fail_on_primary = False
        accumulated: list[str] = []
        started = time.perf_counter()

        for idx, model_name in enumerate(candidates):
            accumulated.clear()
            config = self._build_config(
                model_name=model_name,
                has_screenshot=has_screenshot,
                temperature=temperature,
                max_output_tokens=max_output_tokens,
            )
            try:
                stream = client.models.generate_content_stream(
                    model=model_name,
                    contents=contents,
                    config=config,
                )
                for chunk in stream:
                    if cancel_event is not None and cancel_event.is_set():
                        logger.info("Gemini stream cancelled by newer request.")
                        break
                    text_piece = getattr(chunk, "text", None) or ""
                    if not text_piece:
                        continue
                    accumulated.append(text_piece)
                    full_text = "".join(accumulated)
                    parsed = parse_response(full_text)
                    if on_chunk is not None:
                        on_chunk(full_text, parsed)

                if model_name != self._model and permanent_fail_on_primary:
                    logger.info("Switched active Gemini model to working fallback: %s", model_name)
                    self._model = model_name
                last_exc = None
                break
            except AIClientError:
                raise
            except TimeoutError as exc:
                logger.warning("Gemini API request timed out on %s: %s", model_name, exc)
                raise AIClientError("Tiempo de espera agotado. Revisa tu conexión.") from exc
            except Exception as exc:  # noqa: BLE001
                last_exc = exc
                if idx == 0 and _is_permanent_model_error(exc):
                    permanent_fail_on_primary = True
                if idx + 1 < len(candidates) and _is_retryable_model_error(exc):
                    logger.warning(
                        "Model '%s' unavailable (%s); falling back to '%s'...",
                        model_name,
                        exc,
                        candidates[idx + 1],
                    )
                    continue
                msg = str(exc).strip() or exc.__class__.__name__
                logger.error("Gemini API error on %s: %s", model_name, msg)
                raise AIClientError(f"Error de Gemini API: {msg}") from exc

        if last_exc is not None:
            msg = str(last_exc).strip() or last_exc.__class__.__name__
            raise AIClientError(f"Error de Gemini API: {msg}") from last_exc

        elapsed_ms = (time.perf_counter() - started) * 1000.0
        final_text = "".join(accumulated).strip()
        final_parsed = parse_response(final_text)
        logger.info(
            "Gemini response completed on %s in %.0f ms (no_question=%s, blocks=%d).",
            self._model,
            elapsed_ms,
            final_parsed.is_no_question,
            len(final_parsed.blocks),
        )
        return final_parsed

    def stream_audio_answer(
        self,
        wav_bytes: bytes,
        image_bytes: Optional[bytes] = None,
        on_chunk: Optional[Callable[[str, ParsedResponse], None]] = None,
        cancel_event: Optional[threading.Event] = None,
    ) -> ParsedResponse:
        """Stream structured interview coach response directly from system audio WAV."""
        if not wav_bytes:
            raise AIClientError("Aún no se ha capturado audio del sistema.")

        has_screenshot = bool(image_bytes)
        contents: list[Any] = [
            build_audio_user_prompt(language=self._language, has_screenshot=has_screenshot),
            types.Part.from_bytes(data=wav_bytes, mime_type="audio/wav"),
        ]
        if image_bytes:
            contents.append(types.Part.from_bytes(data=image_bytes, mime_type="image/jpeg"))

        return self._stream_request(
            contents=contents,
            has_screenshot=has_screenshot,
            temperature=0.32,
            max_output_tokens=780,
            on_chunk=on_chunk,
            cancel_event=cancel_event,
        )

    def stream_text_question(
        self,
        question: str,
        image_bytes: Optional[bytes] = None,
        on_chunk: Optional[Callable[[str, ParsedResponse], None]] = None,
        cancel_event: Optional[threading.Event] = None,
    ) -> ParsedResponse:
        """Stream structured interview coach response for a typed/practiced question."""
        cleaned = (question or "").strip()
        if not cleaned:
            raise AIClientError("Escribe una pregunta primero.")

        has_screenshot = bool(image_bytes)
        contents: list[Any] = [
            build_typed_question_prompt(
                cleaned,
                language=self._language,
                has_screenshot=has_screenshot,
            )
        ]
        if image_bytes:
            contents.append(types.Part.from_bytes(data=image_bytes, mime_type="image/jpeg"))

        return self._stream_request(
            contents=contents,
            has_screenshot=has_screenshot,
            temperature=0.32,
            max_output_tokens=780,
            on_chunk=on_chunk,
            cancel_event=cancel_event,
        )

    def stream_alternative_answer(
        self,
        last_question: str,
        previous_answer: str = "",
        image_bytes: Optional[bytes] = None,
        on_chunk: Optional[Callable[[str, ParsedResponse], None]] = None,
        cancel_event: Optional[threading.Event] = None,
    ) -> ParsedResponse:
        """Generate an alternative angle/CV project for the last detected question (Ctrl+Shift+R)."""
        if not (last_question or "").strip():
            raise AIClientError("Aún no hay una pregunta previa para generar otra versión.")

        has_screenshot = bool(image_bytes)
        prompt = build_alternative_user_prompt(
            last_question=last_question,
            previous_answer=previous_answer,
            language=self._language,
        )
        contents: list[Any] = [prompt]
        if image_bytes:
            contents.append(types.Part.from_bytes(data=image_bytes, mime_type="image/jpeg"))

        return self._stream_request(
            contents=contents,
            has_screenshot=has_screenshot,
            temperature=0.65,
            max_output_tokens=780,
            on_chunk=on_chunk,
            cancel_event=cancel_event,
        )

    def test_connection(self) -> dict[str, Any]:
        """Run a lightweight live connectivity & latency test against Gemini."""
        started = time.perf_counter()
        try:
            client = self._get_client()
        except Exception as exc:  # noqa: BLE001
            return {
                "ok": False,
                "latency_ms": 0.0,
                "model": self._model,
                "message": str(exc).strip() or exc.__class__.__name__,
            }

        candidates = self._candidate_models()
        last_err = ""
        for idx, model_name in enumerate(candidates):
            try:
                cfg_kwargs: dict[str, Any] = {"max_output_tokens": 16, "temperature": 0.0}
                if "gemini-2.5" in model_name.lower():
                    try:
                        cfg_kwargs["thinking_config"] = types.ThinkingConfig(thinking_budget=0)
                    except Exception:  # noqa: BLE001
                        pass
                resp = client.models.generate_content(
                    model=model_name,
                    contents="Reply with OK.",
                    config=types.GenerateContentConfig(**cfg_kwargs),
                )
                latency_ms = round((time.perf_counter() - started) * 1000.0, 1)
                reply = (getattr(resp, "text", None) or "").strip()
                if model_name != self._model and idx > 0:
                    self._model = model_name
                return {
                    "ok": True,
                    "latency_ms": latency_ms,
                    "model": model_name,
                    "message": f"Conectado ({latency_ms:.0f} ms) — {reply or 'OK'}",
                }
            except Exception as exc:  # noqa: BLE001
                last_err = str(exc).strip() or exc.__class__.__name__
                if idx + 1 < len(candidates) and _is_retryable_model_error(exc):
                    continue
                break

        latency_ms = round((time.perf_counter() - started) * 1000.0, 1)
        return {
            "ok": False,
            "latency_ms": latency_ms,
            "model": self._model,
            "message": last_err,
        }
