"""Global hotkey listener using pynput (works while Teams/Meet/WhatsApp is focused)."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Callable, Optional

logger = logging.getLogger("live_english_assistant.hotkeys")


@dataclass
class HotkeyStatus:
    """Diagnostic status of the global hotkey listener."""

    active: bool
    bindings: dict[str, str]
    error: str = ""


class GlobalHotkeyManager:
    """Registers and manages background global keyboard shortcuts."""

    DEFAULT_BINDINGS: dict[str, str] = {
        "answer_now": "<ctrl>+<shift>+a",
        "alternative": "<ctrl>+<shift>+r",
        "capture_screen": "<ctrl>+<shift>+s",
        "clear": "<ctrl>+<shift>+x",
    }

    def __init__(
        self,
        on_answer_now: Optional[Callable[[], None]] = None,
        on_alternative: Optional[Callable[[], None]] = None,
        on_capture_screen: Optional[Callable[[], None]] = None,
        on_clear: Optional[Callable[[], None]] = None,
    ) -> None:
        self._callbacks: dict[str, Optional[Callable[[], None]]] = {
            "answer_now": on_answer_now,
            "alternative": on_alternative,
            "capture_screen": on_capture_screen,
            "clear": on_clear,
        }
        self._listener = None
        self._active = False
        self._error = ""

    def _make_safe_handler(self, action: str) -> Callable[[], None]:
        def _handler() -> None:
            cb = self._callbacks.get(action)
            if cb is None:
                return
            try:
                logger.info("Global hotkey triggered: %s", action)
                cb()
            except Exception as exc:  # noqa: BLE001
                logger.exception("Error inside hotkey handler '%s': %s", action, exc)

        return _handler

    def start(self) -> bool:
        """Start the global hotkey listener in a background daemon thread."""
        if self._active:
            return True

        try:
            from pynput import keyboard
        except Exception as exc:  # noqa: BLE001
            self._error = f"pynput unavailable: {exc}"
            self._active = False
            logger.warning("Global hotkeys disabled: %s", self._error)
            return False

        hotkey_map = {
            combo: self._make_safe_handler(action)
            for action, combo in self.DEFAULT_BINDINGS.items()
        }

        try:
            self._listener = keyboard.GlobalHotKeys(hotkey_map)
            self._listener.daemon = True
            self._listener.start()
            self._active = True
            self._error = ""
            logger.info("Global hotkeys registered: %s", ", ".join(self.DEFAULT_BINDINGS.values()))
            return True
        except Exception as exc:  # noqa: BLE001
            self._error = str(exc)
            self._active = False
            self._listener = None
            logger.warning("Failed to start global hotkeys: %s", exc)
            return False

    def stop(self) -> None:
        """Stop the global hotkey listener cleanly."""
        if self._listener is not None:
            try:
                self._listener.stop()
            except Exception as exc:  # noqa: BLE001
                logger.debug("Ignoring hotkey listener stop error: %s", exc)
            finally:
                self._listener = None
        self._active = False

    def get_status(self) -> HotkeyStatus:
        """Return live status for diagnostics."""
        alive = bool(self._active and self._listener is not None and self._listener.is_alive())
        return HotkeyStatus(
            active=alive,
            bindings=dict(self.DEFAULT_BINDINGS),
            error=self._error,
        )
