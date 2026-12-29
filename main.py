"""Application entry point for Live English Assistant."""

from __future__ import annotations

import ctypes
import sys

from PySide6.QtWidgets import QApplication

from src.config import AppConfig, setup_logging
from src.ui import MainWindow


def _force_visible_on_windows(window: MainWindow) -> None:
    """Ensure the GUI window is visible on screen even when launched from hidden runners."""
    screen = QApplication.primaryScreen()
    if screen is not None:
        geo = screen.availableGeometry()
        x = geo.x() + max(20, (geo.width() - window.width()) // 2)
        y = geo.y() + max(20, (geo.height() - window.height()) // 2)
        window.move(x, y)

    window.showNormal()
    window.raise_()
    window.activateWindow()

    if sys.platform == "win32":
        try:
            hwnd = int(window.winId())
            user32 = ctypes.windll.user32
            user32.ShowWindow(hwnd, 9)  # SW_RESTORE
            user32.ShowWindow(hwnd, 5)  # SW_SHOW
            user32.SetForegroundWindow(hwnd)
        except Exception:  # noqa: BLE001
            pass


def main() -> int:
    logger = setup_logging()
    logger.info("Starting Live English Assistant...")

    config = AppConfig.load()
    app = QApplication(sys.argv)
    app.setApplicationName("Coach de Entrevistas")

    window = MainWindow(config=config, start_services=True)
    _force_visible_on_windows(window)

    exit_code = app.exec()
    logger.info("Application exited with code %d.", exit_code)
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
