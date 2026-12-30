"""Reading a chat line from the screen with the built-in Windows OCR.

In instances and in combat the game hides chat text from addons ("secret values"), so the
addon can only send the line's position. For such lines the app captures that rectangle
of the screen and reads it with Windows.Media.Ocr (no extra models, works offline).
"""

from __future__ import annotations

import asyncio
import logging
import re
from typing import Optional

import numpy as np

log = logging.getLogger(__name__)

# Windows OCR misses small text: upscale so the letters are ~35-45 px tall
TARGET_TEXT_PX = 40.0
MIN_SCALE, MAX_SCALE = 2, 4

# "[Party] [Name]: ", "[2. Trade] [Name]: ", "Name says: ", "Name whispers: "
# Two or more bracket groups need no colon: OCR often swallows "]:" of the sender's name.
_PREFIX = re.compile(
    r"^\s*((?:\[[^\]]{1,40}\]\s*){1,3}:\s*"
    r"|(?:\[[^\]]{1,40}\]\s*){2,3}"
    r"|(?:\[[^\]]{1,40}\]|[^\s:\[\]][^:\[\]]{0,40}?)\s(?:says|yells|whispers|whisper):\s*)",
    re.IGNORECASE,
)
# a "[" whose "]" OCR read as l, I, |, 1 or r: "[Partyl", "[Thrallgarr"; skipped when a real "]"
# follows before the next "[" ("[Real Name]" stays as it is)
_OPEN_BRACKET = re.compile(r"\[([^\[\]\s][^\[\]]{0,38}?)[lI|1r\]]([:;]?)(?=\s|$)(?![^\[]*\])")


def fix_brackets(line: str) -> str:
    """Close channel/name brackets that OCR misread at the start of a chat line."""
    head = re.match(r"^(?:\s*\[[^\[]{1,40}){1,3}", line)
    if not head:
        return line
    fixed = _OPEN_BRACKET.sub(lambda m: f"[{m.group(1)}]{':' if m.group(2) else ''}", line[: head.end() + 2])
    return fixed + line[head.end() + 2 :]


def split_prefix(line: str) -> tuple[str, str]:
    """Split OCR text into (channel/sender prefix, message body)."""
    line = fix_brackets(" ".join(line.split()))
    m = _PREFIX.match(line)
    if not m or m.end() >= len(line):
        return "", line
    return m.group(1).strip(), line[m.end():].strip()


def scale_for(text_px: float) -> int:
    if text_px <= 0:
        return 3
    return int(min(MAX_SCALE, max(MIN_SCALE, round(TARGET_TEXT_PX / text_px))))


def _upscale(gray: np.ndarray, scale: int) -> np.ndarray:
    """Bilinear upscale (smooth edges read better than blocky pixels)."""
    h, w = gray.shape
    ys = (np.arange(h * scale) + 0.5) / scale - 0.5
    xs = (np.arange(w * scale) + 0.5) / scale - 0.5
    y0 = np.clip(np.floor(ys).astype(int), 0, h - 1)
    x0 = np.clip(np.floor(xs).astype(int), 0, w - 1)
    y1, x1 = np.minimum(y0 + 1, h - 1), np.minimum(x0 + 1, w - 1)
    fy = np.clip(ys - y0, 0, 1)[:, None]
    fx = np.clip(xs - x0, 0, 1)[None, :]
    g = gray.astype(np.float32)
    top = g[y0][:, x0] * (1 - fx) + g[y0][:, x1] * fx
    bot = g[y1][:, x0] * (1 - fx) + g[y1][:, x1] * fx
    return np.clip(top * (1 - fy) + bot * fy + 0.5, 0, 255).astype(np.uint8)


def preprocess(rgb: np.ndarray, text_px: float) -> np.ndarray:
    """Coloured chat text on a dark background -> dark text on white, upscaled."""
    g = rgb.max(axis=2).astype(np.float32)  # brightest channel keeps every chat colour visible
    lo, hi = float(np.percentile(g, 5)), float(g.max())
    g = np.clip((g - lo) / max(1.0, hi - lo) * 255.0, 0, 255).astype(np.uint8)
    return _upscale(255 - g, scale_for(text_px))


class LineOcr:
    """Windows OCR engine for English chat lines. ``available`` is False when WinRT is missing."""

    def __init__(self, language: str = "en-US"):
        self.language = language
        self._engine = None
        self._error: Optional[str] = None
        try:
            from winrt.windows.globalization import Language
            from winrt.windows.media.ocr import OcrEngine

            self._engine = OcrEngine.try_create_from_language(Language(language))
            if self._engine is None:
                self._error = f"brak języka OCR {language} w Windows"
        except Exception as exc:  # winrt packages not installed or not on Windows
            self._error = str(exc)
        if self._engine is None:
            log.info("OCR unavailable: %s", self._error)

    @property
    def available(self) -> bool:
        return self._engine is not None

    @property
    def error(self) -> Optional[str]:
        return self._error

    def read_gray(self, gray: np.ndarray) -> str:
        if self._engine is None:
            raise RuntimeError(self._error or "OCR unavailable")
        from winrt.windows.graphics.imaging import BitmapPixelFormat, SoftwareBitmap
        from winrt.windows.storage.streams import DataWriter

        h, w = gray.shape
        bgra = np.dstack([gray, gray, gray, np.full((h, w), 255, np.uint8)])
        writer = DataWriter()
        writer.write_bytes(bgra.tobytes())
        bmp = SoftwareBitmap.create_copy_from_buffer(writer.detach_buffer(), BitmapPixelFormat.BGRA8, w, h)
        engine = self._engine

        async def recognize():
            return await engine.recognize_async(bmp)

        result = asyncio.run(recognize())
        return " ".join((result.text or "").split())

    def read_line(self, rgb: np.ndarray, text_px: float) -> str:
        """OCR one captured chat line (RGB array)."""
        if rgb.size == 0:
            return ""
        return self.read_gray(preprocess(rgb, text_px))
