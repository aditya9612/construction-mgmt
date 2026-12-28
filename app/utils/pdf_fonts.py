"""Shared ReportLab font registration and Devanagari shaping helpers for PDF exports."""

from __future__ import annotations

import logging
import re
import threading
from pathlib import Path
from typing import Any, Optional
from xml.sax.saxutils import escape

from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import Paragraph

logger = logging.getLogger(__name__)

_FONT_DIR = Path(__file__).resolve().parent.parent / "fonts"
_REGULAR_FONT_FILE = _FONT_DIR / "NotoSansDevanagari-Regular.ttf"
_BOLD_FONT_FILE = _FONT_DIR / "NotoSansDevanagari-Bold.ttf"

DEVANAGARI_REGULAR_FONT = "NotoSansDevanagari"
DEVANAGARI_BOLD_FONT = "NotoSansDevanagariBold"

_DEVANAGARI_RE = re.compile(r"[\u0900-\u097F\uA8E0-\uA8FF\u1CD0-\u1CFF]")

_FONT_LOCK = threading.Lock()
_FONTS_REGISTERED: Optional[bool] = None
_DERIVED_STYLE_CACHE: dict[tuple, ParagraphStyle] = {}


def contains_devanagari(value: Any) -> bool:
    """Return True if value contains any Devanagari (Marathi/Hindi) script characters."""
    if value is None:
        return False
    return bool(_DEVANAGARI_RE.search(str(value)))


def ensure_devanagari_fonts() -> bool:
    """Idempotently register bundled NotoSansDevanagari Regular/Bold fonts for ReportLab.

    Returns False without raising if font files cannot be loaded, allowing callers
    to safely fall back to standard built-in fonts.
    """
    global _FONTS_REGISTERED
    if _FONTS_REGISTERED is not None:
        return _FONTS_REGISTERED

    with _FONT_LOCK:
        if _FONTS_REGISTERED is not None:
            return _FONTS_REGISTERED
        try:
            if not _REGULAR_FONT_FILE.is_file() or not _BOLD_FONT_FILE.is_file():
                logger.warning(
                    "Devanagari font files missing in %s; falling back to default PDF fonts",
                    _FONT_DIR,
                )
                _FONTS_REGISTERED = False
                return False

            registered = set(pdfmetrics.getRegisteredFontNames())
            if DEVANAGARI_REGULAR_FONT not in registered:
                pdfmetrics.registerFont(
                    TTFont(DEVANAGARI_REGULAR_FONT, str(_REGULAR_FONT_FILE))
                )
            if DEVANAGARI_BOLD_FONT not in registered:
                pdfmetrics.registerFont(
                    TTFont(DEVANAGARI_BOLD_FONT, str(_BOLD_FONT_FILE))
                )
            pdfmetrics.registerFontFamily(
                DEVANAGARI_REGULAR_FONT,
                normal=DEVANAGARI_REGULAR_FONT,
                bold=DEVANAGARI_BOLD_FONT,
            )
            _FONTS_REGISTERED = True
        except Exception:
            logger.exception("Failed to register Devanagari PDF fonts; falling back to defaults")
            _FONTS_REGISTERED = False
        return _FONTS_REGISTERED


def _is_bold_style(style: ParagraphStyle) -> bool:
    font_name = (getattr(style, "fontName", "") or "").lower()
    style_name = (getattr(style, "name", "") or "").lower()
    return (
        "bold" in font_name
        or "heading" in style_name
        or style_name == "title"
    )


def style_for_pdf_text(base_style: ParagraphStyle, text: Any = None) -> ParagraphStyle:
    """Return a HarfBuzz-shaping Devanagari style when text contains Devanagari, else base_style."""
    if not contains_devanagari(text) or not ensure_devanagari_fonts():
        return base_style

    target_font = (
        DEVANAGARI_BOLD_FONT if _is_bold_style(base_style) else DEVANAGARI_REGULAR_FONT
    )
    cache_key = (
        base_style.name,
        target_font,
        base_style.fontSize,
        base_style.leading,
        base_style.alignment,
        repr(base_style.textColor),
        base_style.spaceBefore,
        base_style.spaceAfter,
        getattr(base_style, "wordWrap", None),
        bool(getattr(base_style, "keepWithNext", False)),
    )
    with _FONT_LOCK:
        cached = _DERIVED_STYLE_CACHE.get(cache_key)
        if cached is not None:
            return cached

        derived = ParagraphStyle(
            f"{base_style.name}_{target_font}_{len(_DERIVED_STYLE_CACHE)}",
            parent=base_style,
            fontName=target_font,
            shaping=1,
            wordWrap=None,
        )
        _DERIVED_STYLE_CACHE[cache_key] = derived
        return derived


def make_pdf_paragraph(
    text: Any,
    base_style: ParagraphStyle,
    *,
    escape_html: bool = True,
    empty_fallback: str = "",
) -> Paragraph:
    """Create a ReportLab Paragraph using Devanagari font + shaping whenever needed."""
    if isinstance(text, Paragraph):
        return text
    raw = empty_fallback if (text is None or text == "") else str(text)
    markup = escape(raw) if escape_html else raw
    style = style_for_pdf_text(base_style, raw)
    return Paragraph(markup, style)


def draw_pdf_footer_text(
    canvas,
    x: float,
    y: float,
    text: str,
    max_width: float,
    font_name: str = "Helvetica",
    font_size: float = 8,
) -> None:
    """Draw canvas footer text, using shaped Paragraph rendering if text contains Devanagari."""
    if not text:
        return
    if not contains_devanagari(text) or not ensure_devanagari_fonts():
        canvas.drawString(x, y, text)
        return

    footer_style = style_for_pdf_text(
        ParagraphStyle(
            "CanvasFooterDevanagari",
            fontName=font_name,
            fontSize=font_size,
            leading=font_size + 2,
        ),
        text,
    )
    para = Paragraph(escape(text), footer_style)
    _, h = para.wrapOn(canvas, max(max_width, 50), font_size * 3)
    para.drawOn(canvas, x, y - max(0, h - font_size) * 0.5)
