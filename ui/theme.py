"""Look and feel: colours, the orange swirl background, knobs and faders.

Visual only. Nothing here changes what a control does:

* ``PatternBackground`` paints the swirl (``assets/theme/pattern.png``) behind
  the whole window under a dark veil, so panels stay readable.
* ``HeaderBanner`` shows the swirl at full colour with the app name.
* ``Knob`` is a rotary control bound to an existing ``QDoubleSpinBox``: turning
  it sets the spin box, and the spin box stays the source of the value (and
  stays usable by keyboard and screen readers).
* ``FaderSlider`` is a ``QSlider`` that also draws a dB scale beside its slot.
"""
from __future__ import annotations

import math
import sys
from pathlib import Path

from PySide6.QtCore import QEvent, QObject, QPointF, QRectF, Qt
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPalette,
    QPen,
    QPixmap,
    QRadialGradient,
)
from PySide6.QtWidgets import QDoubleSpinBox, QSlider, QWidget

# ---------------------------------------------------------------- palette
DEEP = "#D94F00"       # deep orange
LIGHT = "#FF9A3C"      # light orange
GLOW = "#FFB46B"
GREEN = "#3DBB5C"      # from the dark green speckles, brightened for status
GREEN_DARK = "#0E3B16"
INK = "#120E0B"        # deepest background
PANEL = "#1E1916"
TEXT = "#F2E6DC"
MUTED = "#A8978A"


def asset_dir() -> Path:
    """``assets`` next to the code, or inside the packaged app."""
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[1]))
    return base / "assets"


def theme_dir() -> Path:
    return asset_dir() / "theme"


_pattern: QPixmap | None = None


def pattern_pixmap() -> QPixmap:
    global _pattern
    if _pattern is None:
        _pattern = QPixmap(str(theme_dir() / "pattern.png"))
    return _pattern


def _cover(pm: QPixmap, w: int, h: int) -> tuple[QRectF, QRectF]:
    """Source/target rects that fill w x h with the pixmap, cropped, aspect kept."""
    if pm.isNull() or w <= 0 or h <= 0:
        return QRectF(), QRectF()
    scale = max(w / pm.width(), h / pm.height())
    sw, sh = w / scale, h / scale
    src = QRectF((pm.width() - sw) / 2, (pm.height() - sh) / 2, sw, sh)
    return src, QRectF(0, 0, w, h)


class PatternBackground(QWidget):
    """Window backdrop: the swirl, then a dark veil (darker in the middle where panels sit)."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WA_StyledBackground, False)
        self._cache: QPixmap | None = None

    def resizeEvent(self, e) -> None:  # noqa: N802
        self._cache = None
        super().resizeEvent(e)

    def _render(self) -> QPixmap:
        w, h = max(1, self.width()), max(1, self.height())
        out = QPixmap(w, h)
        out.fill(QColor(INK))
        p = QPainter(out)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        pm = pattern_pixmap()
        src, dst = _cover(pm, w, h)
        if not src.isNull():
            p.drawPixmap(dst, pm, src)
        veil = QLinearGradient(0, 0, w, h)
        veil.setColorAt(0.0, QColor(18, 12, 8, 150))
        veil.setColorAt(0.5, QColor(16, 11, 8, 200))
        veil.setColorAt(1.0, QColor(18, 12, 8, 160))
        p.fillRect(0, 0, w, h, veil)
        p.end()
        return out

    def paintEvent(self, _e) -> None:  # noqa: N802
        if self._cache is None or self._cache.size() != self.size():
            self._cache = self._render()
        QPainter(self).drawPixmap(0, 0, self._cache)


class HeaderBanner(QWidget):
    """Top strip: full-colour swirl fading into the dark, with the app name."""

    def __init__(self, title: str = "TONEMATCH", accent: str = "AI",
                 subtitle: str = "Bass tones for the NAM Rack", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.title, self.accent, self.subtitle = title, accent, subtitle
        self.setFixedHeight(64)
        self._cache: QPixmap | None = None

    def resizeEvent(self, e) -> None:  # noqa: N802
        self._cache = None
        super().resizeEvent(e)

    def _render(self) -> QPixmap:
        w, h = max(1, self.width()), self.height()
        out = QPixmap(w, h)
        out.fill(Qt.transparent)
        p = QPainter(out)
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform | QPainter.TextAntialiasing)
        clip = QPainterPath()
        clip.addRoundedRect(QRectF(0.5, 0.5, w - 1, h - 1), 12, 12)
        p.setClipPath(clip)
        pm = pattern_pixmap()
        # a band from the middle of the swirl, not the whole picture squashed
        band_h = pm.height() * 0.22
        src = QRectF(0, pm.height() * 0.30, pm.width(), band_h)
        scale = h / band_h
        sw = min(pm.width(), w / scale)
        src.setWidth(sw)
        p.drawPixmap(QRectF(0, 0, w, h), pm, src)
        fade = QLinearGradient(0, 0, w, 0)
        fade.setColorAt(0.0, QColor(18, 12, 8, 120))
        fade.setColorAt(0.30, QColor(18, 12, 8, 150))
        fade.setColorAt(0.62, QColor(18, 12, 8, 238))
        fade.setColorAt(1.0, QColor(18, 12, 8, 250))
        p.fillRect(0, 0, w, h, fade)
        p.setClipping(False)
        p.setPen(QPen(QColor(255, 154, 60, 110), 1))
        p.setBrush(Qt.NoBrush)
        p.drawRoundedRect(QRectF(0.5, 0.5, w - 1, h - 1), 12, 12)

        # logo mark: a small knob
        cx, cy, r = 34.0, h / 2, 17.0
        g = QRadialGradient(QPointF(cx - 5, cy - 6), r * 1.4)
        g.setColorAt(0, QColor("#4a3d35"))
        g.setColorAt(1, QColor("#141010"))
        p.setPen(QPen(QColor(0, 0, 0, 200), 1.5))
        p.setBrush(g)
        p.drawEllipse(QPointF(cx, cy), r, r)
        p.setPen(QPen(QColor(LIGHT), 3, Qt.SolidLine, Qt.RoundCap))
        p.drawArc(QRectF(cx - r - 5, cy - r - 5, 2 * r + 10, 2 * r + 10), 225 * 16, -200 * 16)
        p.drawLine(QPointF(cx, cy), QPointF(cx + 0.62 * r * math.cos(math.radians(25)),
                                            cy - 0.62 * r * math.sin(math.radians(25))))

        f = QFont(self.font())
        f.setPointSizeF(17)
        f.setWeight(QFont.Black)
        f.setLetterSpacing(QFont.AbsoluteSpacing, 2.5)
        p.setFont(f)
        x = 66
        base = h / 2 + 2
        p.setPen(QColor(0, 0, 0, 170))
        p.drawText(QPointF(x + 1, base + 1), self.title)
        p.setPen(QColor("#FFF4EA"))
        p.drawText(QPointF(x, base), self.title)
        tw = p.fontMetrics().horizontalAdvance(self.title)
        p.setPen(QColor(GLOW))
        p.drawText(QPointF(x + tw + 8, base), self.accent)
        f2 = QFont(self.font())
        f2.setPointSizeF(8.5)
        f2.setLetterSpacing(QFont.AbsoluteSpacing, 1.5)
        p.setFont(f2)
        p.setPen(QColor(255, 236, 220, 210))
        p.drawText(QPointF(x + 1, base + 17), self.subtitle.upper())
        p.end()
        return out

    def paintEvent(self, _e) -> None:  # noqa: N802
        if self._cache is None or self._cache.size() != self.size():
            self._cache = self._render()
        QPainter(self).drawPixmap(0, 0, self._cache)


# ---------------------------------------------------------------- knob
class Knob(QWidget):
    """A rotary control that drives an existing ``QDoubleSpinBox``.

    Drag up/down or use the mouse wheel to turn it; double-click resets it to
    the value it had when bound. The spin box keeps the value, its range and
    its enabled state, so the knob never changes what the app reads.
    """

    START, SWEEP = 225.0, -270.0   # degrees: 7 o'clock round to 5 o'clock

    def __init__(self, spin: QDoubleSpinBox, size: int = 54, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.spin = spin
        self._default = spin.value()
        self._drag: tuple[float, float] | None = None
        self.setFixedSize(size, size)
        self.setFocusPolicy(Qt.NoFocus)
        self.setCursor(Qt.SizeVerCursor)
        self.setToolTip(spin.toolTip())
        spin.valueChanged.connect(self.update)
        spin.installEventFilter(self)
        self.setEnabled(spin.isEnabled())

    def eventFilter(self, obj: QObject, ev: QEvent) -> bool:  # noqa: N802
        if obj is self.spin and ev.type() == QEvent.EnabledChange:
            self.setEnabled(self.spin.isEnabled())
            self.update()
        return False

    # -- value as 0..1
    def _frac(self) -> float:
        lo, hi = self.spin.minimum(), self.spin.maximum()
        return 0.0 if hi <= lo else (self.spin.value() - lo) / (hi - lo)

    def _set_frac(self, f: float) -> None:
        lo, hi = self.spin.minimum(), self.spin.maximum()
        self.spin.setValue(lo + max(0.0, min(1.0, f)) * (hi - lo))

    def _bipolar(self) -> bool:
        return self.spin.minimum() < 0 < self.spin.maximum()

    # -- mouse
    def mousePressEvent(self, e) -> None:  # noqa: N802
        if e.button() == Qt.LeftButton and self.isEnabled():
            self._drag = (e.position().y(), self._frac())

    def mouseMoveEvent(self, e) -> None:  # noqa: N802
        if self._drag is not None:
            y0, f0 = self._drag
            fine = 0.25 if e.modifiers() & Qt.ShiftModifier else 1.0
            self._set_frac(f0 + (y0 - e.position().y()) / 160.0 * fine)

    def mouseReleaseEvent(self, _e) -> None:  # noqa: N802
        self._drag = None

    def mouseDoubleClickEvent(self, _e) -> None:  # noqa: N802
        if self.isEnabled():
            self.spin.setValue(self._default)

    def wheelEvent(self, e) -> None:  # noqa: N802
        if not self.isEnabled():
            e.ignore()
            return
        steps = e.angleDelta().y() / 120.0
        self.spin.setValue(self.spin.value() + steps * self.spin.singleStep())
        e.accept()

    # -- paint
    def paintEvent(self, _e) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        on = self.isEnabled()
        s = min(self.width(), self.height())
        c = QPointF(self.width() / 2, self.height() / 2)
        ring = QRectF(c.x() - s / 2 + 3, c.y() - s / 2 + 3, s - 6, s - 6)
        body_r = s / 2 - 9

        # track
        p.setPen(QPen(QColor("#0b0806"), 4, Qt.SolidLine, Qt.RoundCap))
        p.drawArc(ring, int(self.START * 16), int(self.SWEEP * 16))
        # value arc + glow
        f = self._frac()
        if self._bipolar():
            zero = -self.spin.minimum() / (self.spin.maximum() - self.spin.minimum())
            a0, span = self.START + self.SWEEP * zero, self.SWEEP * (f - zero)
        else:
            a0, span = self.START, self.SWEEP * f
        col = QColor(LIGHT) if on else QColor("#5a4433")
        if on and abs(span) > 0.5:
            glow = QColor(LIGHT)
            glow.setAlpha(60)
            p.setPen(QPen(glow, 8, Qt.SolidLine, Qt.RoundCap))
            p.drawArc(ring, int(a0 * 16), int(span * 16))
        p.setPen(QPen(col, 3, Qt.SolidLine, Qt.RoundCap))
        p.drawArc(ring, int(a0 * 16), int(span * 16))

        # body: soft drop shadow, raised dome, rim
        shadow = QRadialGradient(QPointF(c.x() + 2, c.y() + 3), body_r + 5)
        shadow.setColorAt(0.75, QColor(0, 0, 0, 150))
        shadow.setColorAt(1.0, QColor(0, 0, 0, 0))
        p.setPen(Qt.NoPen)
        p.setBrush(shadow)
        p.drawEllipse(QPointF(c.x() + 2, c.y() + 3), body_r + 5, body_r + 5)
        dome = QRadialGradient(QPointF(c.x() - body_r * 0.35, c.y() - body_r * 0.45), body_r * 1.6)
        dome.setColorAt(0.0, QColor("#4d423b") if on else QColor("#35302c"))
        dome.setColorAt(0.55, QColor("#2a231f"))
        dome.setColorAt(1.0, QColor("#141010"))
        p.setBrush(dome)
        rim = QLinearGradient(0, c.y() - body_r, 0, c.y() + body_r)
        rim.setColorAt(0, QColor(255, 255, 255, 40))
        rim.setColorAt(1, QColor(0, 0, 0, 160))
        p.setPen(QPen(QBrush(rim), 1.2))
        p.drawEllipse(c, body_r, body_r)

        # pointer
        ang = math.radians(self.START + self.SWEEP * f)
        tip = QPointF(c.x() + math.cos(ang) * body_r * 0.78, c.y() - math.sin(ang) * body_r * 0.78)
        mid = QPointF(c.x() + math.cos(ang) * body_r * 0.30, c.y() - math.sin(ang) * body_r * 0.30)
        p.setPen(QPen(QColor(GLOW) if on else QColor("#6b5a4d"), 2.4, Qt.SolidLine, Qt.RoundCap))
        p.drawLine(mid, tip)
        p.end()


# ---------------------------------------------------------------- fader
class FaderSlider(QSlider):
    """A ``QSlider`` that also draws scale marks on both sides of its slot."""

    def paintEvent(self, e) -> None:  # noqa: N802
        if self.orientation() == Qt.Vertical and self.tickInterval() > 0:
            p = QPainter(self)
            p.setRenderHint(QPainter.Antialiasing)
            lo, hi = self.minimum(), self.maximum()
            handle = 22   # matches the handle height in styles.qss
            top, bottom = handle / 2, self.height() - handle / 2
            cx = self.width() / 2
            step = max(1, self.tickInterval() // 2)
            v = lo
            while v <= hi:
                y = bottom - (v - lo) / max(1, hi - lo) * (bottom - top)
                major = (v - lo) % self.tickInterval() == 0
                is_zero = v == 0 and lo < 0 < hi
                c = QColor(LIGHT if is_zero else ("#7a5a44" if major else "#4a3a30"))
                p.setPen(QPen(c, 1.4 if (major or is_zero) else 1))
                ln = 9 if is_zero else (7 if major else 4)
                p.drawLine(QPointF(cx - 9 - ln, y), QPointF(cx - 9, y))
                p.drawLine(QPointF(cx + 9, y), QPointF(cx + 9 + ln, y))
                v += step
            p.end()
        super().paintEvent(e)


def apply_palette(app) -> None:
    """Dark warm palette, so anything the stylesheet does not cover is dark too."""
    pal = QPalette()
    for role, col in ((QPalette.Window, "#16110E"), (QPalette.WindowText, TEXT), (QPalette.Base, "#0B0806"),
                      (QPalette.AlternateBase, "#1E1814"), (QPalette.Text, TEXT), (QPalette.Button, "#2E2520"),
                      (QPalette.ButtonText, TEXT), (QPalette.Highlight, DEEP), (QPalette.HighlightedText, "#FFF4EA"),
                      (QPalette.ToolTipBase, PANEL), (QPalette.ToolTipText, TEXT), (QPalette.Link, LIGHT),
                      (QPalette.PlaceholderText, "#7A6A5E"), (QPalette.BrightText, GLOW)):
        pal.setColor(role, QColor(col))
    for role in (QPalette.WindowText, QPalette.Text, QPalette.ButtonText):
        pal.setColor(QPalette.Disabled, role, QColor("#6E6058"))
    app.setPalette(pal)


def load_stylesheet(qss_path: Path) -> str:
    """Read ``styles.qss`` and point its ``@THEME@`` image paths at ``assets/theme``."""
    if not qss_path.is_file():
        return ""
    return qss_path.read_text(encoding="utf-8").replace("@THEME@", theme_dir().as_posix())
