"""Optional, fault-tolerant screen capture using mss and Pillow."""

from __future__ import annotations

import io
import logging
from typing import Optional

logger = logging.getLogger("live_english_assistant.screen")


def capture_screen_jpeg(
    monitor_index: int = 1,
    max_width: int = 1280,
    jpeg_quality: int = 75,
) -> Optional[bytes]:
    """Capture the primary screen as compressed JPEG bytes.

    Designed as a strictly optional secondary feature: returns None cleanly
    if screen capture is unavailable, protected, or fails for any reason.
    """
    try:
        import mss
        from PIL import Image
    except ImportError as exc:
        logger.warning("Screen capture dependencies missing: %s", exc)
        return None

    try:
        with mss.mss() as sct:
            monitors = sct.monitors
            if not monitors:
                logger.warning("No monitors detected for optional screen capture.")
                return None
            idx = monitor_index if 0 <= monitor_index < len(monitors) else 0
            raw_shot = sct.grab(monitors[idx])
            image = Image.frombytes("RGB", raw_shot.size, raw_shot.bgra, "raw", "BGRX")

        if max_width > 0 and image.width > max_width:
            ratio = max_width / float(image.width)
            new_height = max(1, int(image.height * ratio))
            image = image.resize((max_width, new_height), Image.Resampling.LANCZOS)

        buf = io.BytesIO()
        image.save(buf, format="JPEG", quality=jpeg_quality, optimize=True)
        payload = buf.getvalue()
        logger.info("Optional screenshot captured (%d bytes, %dx%d).", len(payload), image.width, image.height)
        return payload
    except Exception as exc:  # noqa: BLE001 — never crash audio-only workflow
        logger.warning("Optional screen capture skipped/failed gracefully: %s", exc)
        return None
