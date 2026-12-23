import html
import math
import time
from PySide6.QtCore import Qt, QTimer, QUrl, QRectF, QPointF, QSize
from PySide6.QtGui import (
    QPainter, QColor, QFont, QDesktopServices, QPen, QPolygonF, QPixmap,
    QImage, QPainterPath, QLinearGradient, QRadialGradient,
)
from PySide6.QtWidgets import (
    QWidget, QFrame, QLabel, QPushButton, QVBoxLayout, QHBoxLayout,
    QGridLayout, QStackedWidget, QSlider, QCheckBox, QComboBox, QScrollArea,
    QTextBrowser, QProgressBar, QFileDialog, QMessageBox, QButtonGroup,
    QLineEdit, QMenu, QApplication, QSizePolicy,
)
try:
    from PySide6.QtSvg import QSvgRenderer
except ImportError:  # pragma: no cover - optional fallback
    QSvgRenderer = None

from .storage import app_root, data_root, resource_root
from .bond import SNACKS, bond_progress, bond_stage_for
from .companion import CONTACT_OPTIONS
from .controller import MOVE_FREQUENCY_OPTIONS
from .genai_status_widget import GenAIStatusWidget
from .theme import (
    bind_theme, panel_stylesheet, menu_stylesheet, theme_colors,
    ensure_ui_fonts,
)
from . import native, __version__

STYLE = panel_stylesheet(False)

_CONTOUR_PIX_CACHE: dict[tuple[str, int, int, int], QPixmap | None] = {}


def _saira_font(pt: float, weight=QFont.Weight.Bold, stretch: int = 108) -> QFont:
    f = QFont(ensure_ui_fonts(), int(round(pt)), weight)
    f.setPointSizeF(pt)
    f.setStretch(stretch)
    return f


def _ui_font(pt: float, weight=QFont.Weight.Normal) -> QFont:
    f = QFont('Microsoft YaHei UI', int(round(pt)), weight)
    f.setPointSizeF(pt)
    return f


def _is_dark() -> bool:
    return theme_colors()['window_bg'].lower() == '#15181e'


def _get_contour_pixmap(filename: str, color_hex: str, alpha: int, w: int, h: int) -> QPixmap | None:
    key = (filename, color_hex, alpha, w * 10000 + h)
    if key in _CONTOUR_PIX_CACHE:
        return _CONTOUR_PIX_CACHE[key]
    pix = None
    if QSvgRenderer is not None:
        svg_path = resource_root() / 'assets' / filename
        if svg_path.is_file():
            renderer = QSvgRenderer(str(svg_path))
            if renderer.isValid():
                img = QImage(w, h, QImage.Format.Format_ARGB32_Premultiplied)
                img.fill(Qt.GlobalColor.transparent)
                rp = QPainter(img)
                renderer.render(rp, QRectF(0, 0, w, h))
                rp.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceIn)
                tint = QColor(color_hex)
                tint.setAlpha(alpha)
                rp.fillRect(img.rect(), tint)
                rp.end()
                pix = QPixmap.fromImage(img)
    _CONTOUR_PIX_CACHE[key] = pix
    return pix


def _paint_diag_hatch(p: QPainter, rect: QRectF, color: QColor, step: float = 5.5, pen_w: float = 1.0) -> None:
    p.save()
    p.setClipRect(rect)
    p.setPen(QPen(color, pen_w))
    x0, y0, w, h = rect.x(), rect.y(), rect.width(), rect.height()
    off = -h
    while off < w + h:
        p.drawLine(QPointF(x0 + off, y0 + h), QPointF(x0 + off + h, y0))
        off += step
    p.restore()


def label(text, kind=None, wrap=False):
    w = QLabel(text)
    if kind:
        w.setObjectName(kind)
    w.setWordWrap(wrap)
    return w


def button(text, fn, primary=False, name=None):
    w = QPushButton(text)
    w.setCursor(Qt.CursorShape.PointingHandCursor)
    if primary:
        w.setObjectName('primary')
    elif name:
        w.setObjectName(name)
    w.clicked.connect(fn)
    return w


def card(accent=False):
    w = QFrame()
    w.setObjectName('card')
    return w


class InGameDoubleCapsuleButton(QPushButton):
    """Signature pure-white double-rimmed full-capsule CTA (from 02_settings_open.png)."""
    def __init__(self, text: str, fn):
        super().__init__(text)
        self.setObjectName('primary')
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedHeight(38)
        self.setMinimumWidth(190)
        self.clicked.connect(fn)

    def sizeHint(self):
        sz = super().sizeHint()
        return QSize(max(198, sz.width() + 58), 38)

    def paintEvent(self, event):
        c = theme_colors()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = float(self.width()), float(self.height())
        r = h / 2.0
        hovered = self.underMouse() and self.isEnabled()
        pressed = self.isDown() and self.isEnabled()

        bg = '#e5c700' if pressed else (c['gold_accent'] if hovered else '#efefef')
        # Outer capsule
        p.setPen(QPen(QColor(255, 255, 255, 220) if not hovered else QColor(c['gold_accent']), 1.2))
        p.setBrush(QColor(bg))
        p.drawRoundedRect(QRectF(1.0, 1.0, w - 2.0, h - 2.0), r - 1.0, r - 1.0)
        # Signature inner fine hairline rim (3px inset)
        p.setPen(QPen(QColor(25, 25, 25, 58), 1.0))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(QRectF(3.5, 3.5, w - 7.0, h - 7.0), r - 3.5, r - 3.5)

        # Left decorative dot + wire (`•───`, straight from 02_settings_open.png)
        p.setPen(QPen(QColor(25, 25, 25, 85), 1.0))
        p.drawLine(QPointF(16.0, h / 2.0), QPointF(34.0, h / 2.0))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(25, 25, 25, 115))
        p.drawEllipse(QPointF(15.0, h / 2.0), 2.0, 2.0)

        # Label text
        p.setPen(QColor('#191919'))
        p.setFont(_ui_font(9.6, QFont.Weight.Bold))
        p.drawText(QRectF(38.0, 0.0, w - 74.0, h), Qt.AlignmentFlag.AlignCenter, self.text())

        # Right dark circular play/focus badge
        bx, by, br = w - 20.0, h / 2.0, 11.0
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor('#1d1f22'))
        p.drawEllipse(QPointF(bx, by), br, br)
        p.setBrush(QColor('#ffffff'))
        tri = QPolygonF([QPointF(bx - 3.0, by - 4.5), QPointF(bx + 5.0, by), QPointF(bx - 3.0, by + 4.5)])
        p.drawPolygon(tri)


class InGameCircleCloseBtn(QPushButton):
    """Signature pure-white circular close/hide button (`✕`, 07_operators.png & 02_settings_open.png)."""
    def __init__(self, fn):
        super().__init__('')
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedSize(32, 32)
        self.setToolTip('收起到托盘')
        self.clicked.connect(fn)

    def paintEvent(self, event):
        c = theme_colors()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = float(self.width()), float(self.height())
        hovered = self.underMouse()
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(c['gold_accent'] if hovered else '#f2f3f5'))
        p.drawEllipse(QRectF(1.0, 1.0, w - 2.0, h - 2.0))
        # Crisp notched X
        p.setPen(QPen(QColor('#1d1f22'), 2.4))
        p.drawLine(QPointF(10.5, 10.5), QPointF(w - 10.5, h - 10.5))
        p.drawLine(QPointF(w - 10.5, 10.5), QPointF(10.5, h - 10.5))


class InGameTopTab(QPushButton):
    """In-game segmented top tab (08_operator_archive.png charcoal+yellow bar / 02_settings_open.png yellow topo)."""
    def __init__(self, icon_kind: str, zh_label: str, yellow_when_active: bool = False):
        super().__init__(zh_label)
        self._kind = icon_kind
        self._zh = zh_label
        self._yellow_active = yellow_when_active
        self.setObjectName('nav')
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedHeight(38)
        self.setMinimumWidth(116)

    def _draw_icon(self, p: QPainter, cx: float, cy: float, color: QColor) -> None:
        p.save()
        p.setPen(QPen(color, 1.5))
        p.setBrush(Qt.BrushStyle.NoBrush)
        if self._kind == 'overview':
            p.drawEllipse(QPointF(cx, cy - 3.0), 3.0, 3.0)
            p.drawArc(QRectF(cx - 6.0, cy + 1.0, 12.0, 8.0), 0, 180 * 16)
        elif self._kind == 'settings':
            p.drawRect(QRectF(cx - 6.5, cy - 5.0, 13.0, 8.5))
            p.drawLine(QPointF(cx - 3.0, cy + 6.0), QPointF(cx + 3.0, cy + 6.0))
            p.drawLine(QPointF(cx, cy + 3.5), QPointF(cx, cy + 6.0))
        elif self._kind == 'journal':
            p.drawRect(QRectF(cx - 5.5, cy - 6.5, 11.0, 13.0))
            p.drawLine(QPointF(cx - 2.5, cy - 2.0), QPointF(cx + 2.5, cy - 2.0))
            p.drawLine(QPointF(cx - 2.5, cy + 2.0), QPointF(cx + 1.5, cy + 2.0))
        else:
            p.drawEllipse(QPointF(cx, cy), 6.0, 6.0)
            p.drawLine(QPointF(cx, cy - 1.0), QPointF(cx, cy + 3.2))
            p.setBrush(color)
            p.drawEllipse(QPointF(cx, cy - 3.3), 0.9, 0.9)
        p.restore()

    def paintEvent(self, event):
        dark = _is_dark()
        on_settings_bg = getattr(self.window(), '_active_page_idx', 0) == 1
        c = theme_colors()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = float(self.width()), float(self.height())
        checked = self.isChecked()
        hovered = self.underMouse()

        if checked and self._yellow_active:
            # 02_settings_open.png signature: solid #FFDE00 active tab with engraved contour lines
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(c['gold_accent']))
            p.drawRoundedRect(QRectF(0, 0, w, h), 3.0, 3.0)
            cpix = _get_contour_pixmap('contour-a.svg', '#191919', 26, int(w) + 20, int(h) + 20)
            if cpix is not None:
                p.save()
                p.setClipRect(QRectF(0, 0, w, h))
                p.drawPixmap(-8, -8, cpix)
                p.restore()
            fg = QColor('#191919')
            self._draw_icon(p, 22.0, h / 2.0, fg)
            p.setPen(fg)
            p.setFont(_ui_font(9.5, QFont.Weight.Bold))
            p.drawText(QRectF(36, 0, w - 42, h), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, self._zh)
        elif checked:
            # 08_operator_archive.png signature: matte dark charcoal #2A2C30 + 2.5px yellow vertical bar
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor('#2a2c30'))
            p.drawRoundedRect(QRectF(0, 0, w, h), 3.0, 3.0)
            fg = QColor('#ffffff')
            self._draw_icon(p, 20.0, h / 2.0, fg)
            p.setBrush(QColor(c['gold_accent']))
            p.drawRect(QRectF(33.0, 10.0, 2.5, h - 20.0))
            p.setPen(fg)
            p.setFont(_ui_font(9.5, QFont.Weight.Bold))
            p.drawText(QRectF(42, 0, w - 48, h), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, self._zh)
        else:
            # Inactive frosted diagonal-hatched tab (08_operator_archive.png)
            bg = QColor(255, 255, 255, 36 if hovered else 20) if (dark or on_settings_bg) else QColor(255, 255, 255, 115 if hovered else 75)
            p.setPen(QPen(QColor(255, 255, 255, 45) if (dark or on_settings_bg) else QColor(255, 255, 255, 120), 1.0))
            p.setBrush(bg)
            p.drawRoundedRect(QRectF(0.5, 0.5, w - 1.0, h - 1.0), 3.0, 3.0)
            hatch_col = QColor(255, 255, 255, 24) if (dark or on_settings_bg) else QColor(0, 0, 0, 18)
            _paint_diag_hatch(p, QRectF(1, 1, w - 2, h - 2), hatch_col, step=5.5, pen_w=1.0)
            fg = QColor('#eef0f4' if hovered else '#b4bac4') if (dark or on_settings_bg) else QColor('#191919' if hovered else '#42464c')
            self._draw_icon(p, 20.0, h / 2.0, fg)
            p.setPen(fg)
            p.setFont(_ui_font(9.2, QFont.Weight.Medium))
            p.drawText(QRectF(36, 0, w - 42, h), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, self._zh)


class InGameKeycap(QLabel):
    """Tiny `[Q]` / `[E]` keycap indicator beside top tab strip."""
    def __init__(self, key: str):
        super().__init__(key)
        self.setFixedSize(22, 22)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setFont(_saira_font(8.0, QFont.Weight.Bold, 100))
        self.setStyleSheet('background:#2b2e33;color:#d6dae0;border:1px solid rgba(255,255,255,0.22);border-radius:3px;')


class InGameTopBar(QWidget):
    """Floating top bar matching 07_operators.png, 08_operator_archive.png & 02_settings_open.png."""
    def __init__(self, nav_buttons: list[InGameTopTab], recover_fn, hide_fn):
        super().__init__()
        self.setFixedHeight(58)
        self._page_idx = 0
        self._nav_buttons = nav_buttons

        lay = QHBoxLayout(self)
        lay.setContentsMargins(22, 8, 20, 8)
        lay.setSpacing(10)

        # Left breadcrumb (`祀 / 总览`, `//设置`, etc.)
        self.crumb = QLabel('祀 / 总览')
        self.crumb.setFont(_ui_font(12.0, QFont.Weight.Bold))
        lay.addWidget(self.crumb)
        lay.addStretch(1)

        # Center segmented tab strip with [Q] ... [E]
        lay.addWidget(InGameKeycap('Q'))
        tab_row = QHBoxLayout()
        tab_row.setSpacing(4)
        for b in nav_buttons:
            tab_row.addWidget(b)
        lay.addLayout(tab_row)
        lay.addWidget(InGameKeycap('E'))

        lay.addStretch(1)

        # Right capsule CTA (`唤到身边` echoing `培养总览`) + pure-white circular close button
        self.recover_btn = button('唤到身边', recover_fn, name='capsuleDark')
        lay.addWidget(self.recover_btn)
        lay.addWidget(InGameCircleCloseBtn(hide_fn))

    def set_page(self, idx: int):
        self._page_idx = idx
        titles = ['祀 / 总览', '//设置', '祀 / 手记', '祀 / 档案']
        self.crumb.setText(titles[idx] if 0 <= idx < len(titles) else '祀 / 总览')
        on_dark = _is_dark() or idx == 1
        self.crumb.setStyleSheet('color:#f2f4f8;font-size:15px;font-weight:700;' if on_dark else 'color:#23262b;font-size:15px;font-weight:700;')
        for b in self._nav_buttons:
            b.update()
        self.update()

    def paintEvent(self, event):
        dark = _is_dark()
        on_settings = self._page_idx == 1
        p = QPainter(self)
        w, h = float(self.width()), float(self.height())
        if on_settings:
            p.fillRect(self.rect(), QColor('#25272b'))
            # Subtle diagonal hatched center backdrop behind settings tabs (02_settings_open.png)
            _paint_diag_hatch(p, QRectF(w * 0.24, 0, w * 0.52, h), QColor(255, 255, 255, 16), step=5.0, pen_w=1.0)
            p.setPen(QPen(QColor(255, 255, 255, 36), 1.0))
            p.drawLine(QPointF(0, h - 1), QPointF(w, h - 1))
        else:
            bg = QColor(18, 21, 27, 235) if dark else QColor(156, 160, 166, 235)
            p.fillRect(self.rect(), bg)
            # Crisp thin white bottom baseline + tiny yellow end square under center tabs (08_operator_archive.png)
            line_w = min(560.0, w * 0.54)
            lx = (w - line_w) / 2.0
            p.setPen(QPen(QColor(255, 255, 255, 165), 1.5))
            p.drawLine(QPointF(lx, h - 2.0), QPointF(lx + line_w - 8.0, h - 2.0))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor('#ffe600'))
            p.drawRect(QRectF(lx + line_w - 5.0, h - 4.0, 4.0, 4.0))


class InGameOperatorIdentity(QWidget):
    """Left-column Operator Header matching 07_operators.png: Caster icon + 祀 + 6 tri-stars + pills."""
    def __init__(self):
        super().__init__()
        self.setFixedHeight(86)

    def _draw_tri_star(self, p: QPainter, cx: float, cy: float, r: float) -> None:
        pts = []
        for i in range(6):
            ang = math.radians(-90 + i * 60)
            rad = r if i % 2 == 0 else r * 0.28
            pts.append(QPointF(cx + rad * math.cos(ang), cy + rad * math.sin(ang)))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor('#e8ebef'))
        p.drawPolygon(QPolygonF(pts))
        hi = QPolygonF([pts[0], pts[1], QPointF(cx, cy), pts[5]])
        p.setBrush(QColor('#ffffff'))
        p.drawPolygon(hi)

    def paintEvent(self, event):
        dark = _is_dark()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)

        # Crisp Si Cryo-Crystal emblem badge (dark charcoal square + 6-point frost crystal + yellow corner tick)
        p.setPen(QPen(QColor(255, 255, 255, 65), 1.0))
        p.setBrush(QColor('#22252a'))
        p.drawRoundedRect(QRectF(1, 4, 42, 42), 5.0, 5.0)
        # Subtle yellow corner tick
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor('#ffde00'))
        p.drawRect(QRectF(1, 4, 4.0, 11.0))
        # Crisp 6-point Cryo snowflake / Sui star emblem in Si's official cyan (#38E0F0)
        cx, cy = 22.0, 25.0
        p.setPen(QPen(QColor('#38e0f0'), 1.8))
        for deg in (0, 60, 120):
            rad = math.radians(deg)
            dx, dy = 10.5 * math.cos(rad), 10.5 * math.sin(rad)
            p.drawLine(QPointF(cx - dx, cy - dy), QPointF(cx + dx, cy + dy))
        # Inner crisp white diamond core
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor('#ffffff'))
        p.drawPolygon(QPolygonF([QPointF(cx, cy - 4.0), QPointF(cx + 4.0, cy), QPointF(cx, cy + 4.0), QPointF(cx - 4.0, cy)]))

        # Bold crisp name `祀`
        p.setPen(QColor('#ffffff' if dark else '#1b1d21'))
        p.setFont(_ui_font(22.0, QFont.Weight.Bold))
        p.drawText(QRectF(54, 0, 180, 32), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, '祀  Si')

        # 6 crisp Endfield 3D rarity stars
        for i in range(6):
            self._draw_tri_star(p, 62.0 + i * 20.0, 41.0, 8.2)

        # Two frosted light-gray role pills (`宏山科学院`, `岁之代理人`, matching 猛击 / 控制 in 07_operators.png)
        pill_bg = QColor(255, 255, 255, 28) if dark else QColor(255, 255, 255, 120)
        pill_fg = QColor('#e6e9ef' if dark else '#23262b')
        for idx, text in enumerate(('宏山科学院', '岁之代理人')):
            px = idx * 124.0
            p.setPen(QPen(QColor(255, 255, 255, 95), 1.0))
            p.setBrush(pill_bg)
            p.drawRoundedRect(QRectF(px, 58, 114, 22), 2.0, 2.0)
            p.setPen(pill_fg)
            p.setFont(_ui_font(8.8, QFont.Weight.DemiBold))
            p.drawText(QRectF(px, 58, 114, 22), Qt.AlignmentFlag.AlignCenter, text)


class InGameStatTile(QWidget):
    """Single stat column matching 07_operators.png (`敏捷 510` yellow highlight / dark tiles)."""
    def __init__(self, icon_glyph: str, title: str, highlight_yellow: bool = False):
        super().__init__()
        self._glyph = icon_glyph
        self._highlight = highlight_yellow
        self.setFixedHeight(78)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(2)
        lay.setAlignment(Qt.AlignmentFlag.AlignHCenter)

        self.icon_box = QLabel(icon_glyph)
        self.icon_box.setFixedSize(34, 34)
        self.icon_box.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(self.icon_box, 0, Qt.AlignmentFlag.AlignHCenter)

        self.title_lbl = QLabel(title)
        self.title_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(self.title_lbl)

        self.val_lbl = QLabel('0')
        self.val_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.val_lbl.setFont(_saira_font(13.5, QFont.Weight.ExtraBold, 105))
        lay.addWidget(self.val_lbl)
        self.refresh_style()

    def refresh_style(self):
        dark = _is_dark()
        if self._highlight:
            self.icon_box.setStyleSheet('background:#ffde00;color:#191919;font-size:15px;font-weight:800;border-radius:3px;')
        else:
            self.icon_box.setStyleSheet('background:#32353a;color:#f0f2f5;font-size:14px;font-weight:700;border-radius:3px;')
        self.title_lbl.setStyleSheet('color:#a4aab4;font-size:11px;' if dark else 'color:#464b52;font-size:11px;font-weight:600;')
        self.val_lbl.setStyleSheet('color:#ffffff;font-weight:800;' if dark else 'color:#191c20;font-weight:800;')


class InGameOperatorStudio(QWidget):
    """Full-bleed Endfield in-game Operator Overview backdrop (07_operators.png):
    - Cool titanium-concrete studio gradient + subtle 1px perspective drafting grid
    - Iconic right-side 45-deg diagonal-top #FFDE00 architectural wing + vertical white ENDFIELD
    - Far-right slim charcoal rail with white active slot & orange 45-deg diamond pip!
    """
    def __init__(self, ctrl):
        super().__init__()
        self.ctrl = ctrl

    def paintEvent(self, event):
        dark = _is_dark()
        c = theme_colors()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = float(self.width()), float(self.height())

        # 1. Architectural studio gradient backdrop (cool titanium-concrete in Light, obsidian in Dark)
        bg = QLinearGradient(0, 0, 0, h)
        if not dark:
            bg.setColorAt(0.00, QColor('#9ea2a8'))
            bg.setColorAt(0.45, QColor('#d5d8dc'))
            bg.setColorAt(0.82, QColor('#c5c9ce'))
            bg.setColorAt(1.00, QColor('#aeb2b8'))
        else:
            bg.setColorAt(0.00, QColor('#12151b'))
            bg.setColorAt(0.50, QColor('#1f242d'))
            bg.setColorAt(1.00, QColor('#14171e'))
        p.fillRect(self.rect(), bg)

        # 2. Subtle architectural perspective drafting lines & concentric studio reticle
        line_col = QColor(255, 255, 255, 16) if dark else QColor(0, 0, 0, 16)
        p.setPen(QPen(line_col, 1.0))
        p.drawLine(QPointF(0, h * 0.22), QPointF(w * 0.85, h * 0.08))
        p.drawLine(QPointF(0, h * 0.72), QPointF(w * 0.85, h * 0.84))
        for vx in (0.14, 0.42, 0.68):
            p.drawLine(QPointF(w * vx, 0), QPointF(w * vx, h))

        # Subtle concentric drafting ring behind Si (echoing 08_operator_archive.png & 06_esc_menu.png)
        cx, cy = w * 0.62, h * 0.48
        r_out = min(w, h) * 0.34
        p.setPen(QPen(QColor(255, 255, 255, 22) if dark else QColor(0, 0, 0, 18), 1.0))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawEllipse(QPointF(cx, cy), r_out, r_out)
        p.drawEllipse(QPointF(cx, cy), r_out * 0.70, r_out * 0.70)

        # 3. ICONIC RIGHT-SIDE 45-DEG DIAGONAL-TOP #FFDE00 ARCHITECTURAL WING (clean, no unused decorative rail)
        wing_w = max(210.0, w * 0.25)
        wing_x = w - wing_w
        diag = 118.0
        wing_poly = QPolygonF([
            QPointF(wing_x, diag),
            QPointF(wing_x + diag, 0.0),
            QPointF(w, 0.0),
            QPointF(w, h),
            QPointF(wing_x, h),
        ])
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(c['gold_accent']))
        p.drawPolygon(wing_poly)

        # Subtle engraved contours inside the yellow wing
        cpix = _get_contour_pixmap('contour-a.svg', '#191919', 16, int(wing_w) + 60, int(h))
        if cpix is not None:
            p.save()
            path = QPainterPath()
            path.addPolygon(wing_poly)
            p.setClipPath(path)
            p.drawPixmap(int(wing_x - 20), 20, cpix)
            p.restore()

        # Giant vertical white `ENDFIELD` + slim `INDUSTRIES` along the left edge of the yellow wing!
        p.save()
        p.translate(wing_x + 42.0, h - 38.0)
        p.rotate(-90.0)
        p.setPen(QColor('#ffffff'))
        p.setFont(_saira_font(38.0, QFont.Weight.Black, 108))
        p.drawText(QRectF(0, -40, 320, 44), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, 'ENDFIELD')
        p.setPen(QColor(255, 255, 255, 215))
        p.setFont(_saira_font(8.5, QFont.Weight.Bold, 120))
        p.drawText(QRectF(4, 2, 260, 14), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, 'I N D U S T R I E S')
        p.restore()

        # Compact dark scale/status plate tucked cleanly in the wing's flat top-right
        s_x = wing_x + diag - 4.0
        s_y = 16.0
        s_w = max(116.0, (w - 16.0) - s_x)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(34, 37, 42, 225))
        p.drawRoundedRect(QRectF(s_x, s_y, s_w, 50.0), 4.0, 4.0)
        p.setPen(QColor('#ffffff'))
        p.setFont(_saira_font(15.0, QFont.Weight.ExtraBold, 105))
        p.drawText(QRectF(s_x + 12, s_y + 2, 70, 26), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, f'{self.ctrl.store["scale"]:.1f}×')
        p.setPen(QColor('#b4bac4'))
        p.setFont(_saira_font(6.8, QFont.Weight.Bold, 110))
        p.drawText(QRectF(s_x + 12, s_y + 30, s_w - 16, 16), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, 'SCALE / 2D RIFE')
        p.setBrush(QColor('#ffffff'))
        p.setPen(Qt.PenStyle.NoPen)
        for i in range(4):
            dx, dy = s_x + 74.0 + i * 11.0, s_y + 15.0
            if dx + 4 > s_x + s_w - 6:
                break
            p.drawPolygon(QPolygonF([QPointF(dx, dy - 3.5), QPointF(dx + 3.5, dy), QPointF(dx, dy + 3.5), QPointF(dx - 3.5, dy)]))


class InGameSettingsBackdrop(QWidget):
    """Deep frosted dark charcoal backdrop for Settings page (02_settings_open.png)."""
    def paintEvent(self, event):
        p = QPainter(self)
        bg = QLinearGradient(0, 0, 0, float(self.height()))
        bg.setColorAt(0.0, QColor('#292b2f'))
        bg.setColorAt(0.5, QColor('#31343a'))
        bg.setColorAt(1.0, QColor('#26282c'))
        p.fillRect(self.rect(), bg)


class InGameSettingRow(QFrame):
    """Translucent slate setting block with 1px light rim & left faint topographic contours (02_settings_open.png)."""
    def __init__(self):
        super().__init__()
        self.setObjectName('settingRow')

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = float(self.width()), float(self.height())
        p.setPen(QPen(QColor(255, 255, 255, 52), 1.0))
        p.setBrush(QColor(74, 77, 82, 165))
        p.drawRoundedRect(QRectF(0.5, 0.5, w - 1.0, h - 1.0), 3.0, 3.0)
        # Signature ultra-faint white topographic contours on the left side of each setting block!
        cpix = _get_contour_pixmap('contour-b.svg', '#ffffff', 16, 260, max(120, int(h)))
        if cpix is not None:
            p.save()
            p.setClipRect(QRectF(1, 1, min(250.0, w - 2), h - 2))
            p.drawPixmap(-20, -10, cpix)
            p.restore()


class InGameSettingsSectionHead(QWidget):
    """Yellow vertical bar + yellow title + 1px hairline ending in `//=== []` (02_settings_open.png)."""
    def __init__(self, title: str):
        super().__init__()
        self._title = title
        self.setFixedHeight(28)

    def paintEvent(self, event):
        c = theme_colors()
        p = QPainter(self)
        w, h = float(self.width()), float(self.height())
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(c['gold_accent']))
        p.drawRect(QRectF(0, 4, 3.0, 14.0))
        p.setPen(QColor(c['gold_accent']))
        p.setFont(_ui_font(10.0, QFont.Weight.Bold))
        p.drawText(QRectF(10, 0, 260, 22), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, self._title)
        p.setPen(QPen(QColor(255, 255, 255, 68), 1.0))
        p.drawLine(QPointF(0, h - 2.0), QPointF(w - 42.0, h - 2.0))
        p.setPen(QColor(255, 255, 255, 110))
        p.setFont(_saira_font(7.0, QFont.Weight.Bold, 100))
        p.drawText(QRectF(w - 40.0, h - 11.0, 40.0, 11.0), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, '//== []')


class InGameArchiveBackdrop(QWidget):
    """Titanium-concrete studio backdrop with large concentric drafting circles (08_operator_archive.png)."""
    def paintEvent(self, event):
        dark = _is_dark()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = float(self.width()), float(self.height())
        bg = QLinearGradient(0, 0, 0, h)
        if not dark:
            bg.setColorAt(0.0, QColor('#a6aab0'))
            bg.setColorAt(0.55, QColor('#d2d5da'))
            bg.setColorAt(1.0, QColor('#b6bac0'))
        else:
            bg.setColorAt(0.0, QColor('#14171d'))
            bg.setColorAt(1.0, QColor('#1f232b'))
        p.fillRect(self.rect(), bg)
        cx, cy = w * 0.44, h * 0.50
        p.setPen(QPen(QColor(255, 255, 255, 18) if dark else QColor(0, 0, 0, 18), 1.0))
        p.setBrush(Qt.BrushStyle.NoBrush)
        for rad in (h * 0.42, h * 0.28, h * 0.14):
            p.drawEllipse(QPointF(cx, cy), rad, rad)
        p.drawLine(QPointF(0, cy), QPointF(w, cy))
        p.drawLine(QPointF(cx, 0), QPointF(cx, h))


class InGameCharcoalKVRow(QFrame):
    """Full-width matte dark charcoal key-value bar (08_operator_archive.png: `阵营 | 终末地工业`)."""
    def __init__(self, key_text: str, sub_en: str, val_text: str):
        super().__init__()
        self.setFixedHeight(42)
        self.setStyleSheet('QFrame{background:#2d3036;border-radius:6px;border:1px solid rgba(255,255,255,0.10);}')
        lay = QHBoxLayout(self)
        lay.setContentsMargins(16, 4, 16, 4)
        left = QVBoxLayout()
        left.setSpacing(0)
        k_lbl = QLabel(key_text)
        k_lbl.setStyleSheet('color:#d4d8de;font-size:13px;font-weight:600;border:0;background:transparent;')
        s_lbl = QLabel(sub_en)
        s_lbl.setStyleSheet('color:#858a92;font-size:8.5px;border:0;background:transparent;')
        left.addWidget(k_lbl)
        left.addWidget(s_lbl)
        lay.addLayout(left)
        lay.addStretch(1)
        v_lbl = QLabel(val_text)
        v_lbl.setStyleSheet('color:#ffffff;font-size:13.5px;font-weight:700;border:0;background:transparent;')
        lay.addWidget(v_lbl)


def _current_move_frequency(ctrl):
    if hasattr(ctrl, 'effective_move_frequency'):
        return ctrl.effective_move_frequency()
    if not ctrl.store.get('wander', True):
        return 'off'
    return ctrl.store.get('move_frequency', 'normal')


class Preview(QWidget):
    """Open floating Si 2D figure standing inside the titanium studio + right yellow wing."""
    def __init__(self, ctrl):
        super().__init__()
        self.ctrl = ctrl
        self.setMinimumSize(280, 280)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.update)
        self.timer.start(80)

    def frame_layout(self, state, index):
        bounds = QRectF(self.ctrl.sprites.mask(state, index, 1).boundingRect())
        area = QRectF(8, 12, max(1, self.width() - 48), max(1, self.height() - 28))
        scale = min(area.width() / max(1, bounds.width()), area.height() / max(1, bounds.height()))
        pix = self.ctrl.sprites.pixmap(state, index, scale, self.devicePixelRatioF())
        position = QPointF(area.center().x() - bounds.center().x() * scale, area.center().y() - bounds.center().y() * scale)
        visible = QRectF(position.x() + bounds.x() * scale, position.y() + bounds.y() * scale, bounds.width() * scale, bounds.height() * scale)
        return pix, position, visible, area

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        state, index = self.ctrl.animation()
        pix, position, _, _ = self.frame_layout(state, index)
        p.drawPixmap(position, pix)


class Panel(QWidget):
    def __init__(self, ctrl, pet, voice=None):
        super().__init__()
        self.ctrl = ctrl
        self.pet = pet
        self.voice = voice
        self._active_page_idx = 0
        self.setObjectName('panel')
        self.setWindowTitle('祀 · 终末地终端')
        self.setWindowIcon(ctrl.sprites.icon())
        self.setMinimumSize(860, 640)
        self.resize(1100, 760)

        root = QVBoxLayout(self)
        root.setSpacing(0)
        root.setContentsMargins(0, 0, 0, 0)

        self.stack = QStackedWidget()
        self.nav = QButtonGroup(self)
        self.nav.setExclusive(True)
        nav_specs = [
            ('overview', '相伴此刻', False),
            ('settings', '行为与显示', True),
            ('journal', '陪伴手记', False),
            ('about', '关于祀', False),
        ]
        nav_btns = []
        for i, (kind, zh, yellow_act) in enumerate(nav_specs):
            b = InGameTopTab(kind, zh, yellow_when_active=yellow_act)
            self.nav.addButton(b, i)
            nav_btns.append(b)
            b.clicked.connect(lambda checked=False, n=i: self._switch_page(n))
        self.nav.button(0).setChecked(True)

        self.top_bar = InGameTopBar(nav_btns, pet.recover, self.hide)
        root.addWidget(self.top_bar)
        root.addWidget(self.stack, 1)

        self.stack.addWidget(self.home())
        self.stack.addWidget(self.settings())
        self.stack.addWidget(self.journal())
        self.stack.addWidget(self.about())
        self.stack.currentChanged.connect(self._on_page_changed)

        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self.timer.start(1000)
        self._reminder_timer = QTimer(self)
        self._reminder_timer.timeout.connect(self._tick_reminders)
        self._reminder_timer.start(5000)
        self._scale_commit_timer = QTimer(self)
        self._scale_commit_timer.setSingleShot(True)
        self._scale_commit_timer.setInterval(150)
        self._scale_commit_timer.timeout.connect(self._commit_scale)
        ctrl.changed.connect(self.refresh)
        bind_theme(self, self.apply_theme)
        self._on_page_changed(0)
        self.refresh()

    def _switch_page(self, idx: int):
        self.stack.setCurrentIndex(idx)

    def _on_page_changed(self, idx: int):
        self._active_page_idx = idx
        if self.nav.button(idx) is not None:
            self.nav.button(idx).setChecked(True)
        self.top_bar.set_page(idx)

    def apply_theme(self):
        self.setStyleSheet(panel_stylesheet())
        self._history_html = None
        if hasattr(self, '_stat_tiles'):
            for t in self._stat_tiles:
                t.refresh_style()
        if hasattr(self, 'top_bar'):
            self.top_bar.set_page(self._active_page_idx)
        if hasattr(self, 'contact_menu'):
            self.contact_menu.setStyleSheet(menu_stylesheet())
        if hasattr(self, 'history'):
            self.refresh()
        if hasattr(self, 'preview'):
            self.preview.update()
        self.update()

    def home(self):
        page = InGameOperatorStudio(self.ctrl)
        outer = QHBoxLayout(page)
        outer.setContentsMargins(28, 18, 44, 18)
        outer.setSpacing(14)

        # Left column: Operator Identity + Elevated Lighter Frosted Control Plate (with clean 8px radius)
        left = QVBoxLayout()
        left.setSpacing(10)

        left.addWidget(InGameOperatorIdentity())

        plate = QFrame()
        plate.setObjectName('controlPlate')
        pl = QVBoxLayout(plate)
        pl.setContentsMargins(16, 14, 16, 14)
        pl.setSpacing(10)

        # Dark charcoal section bar (`能力与羁绊   ···`)
        bar1 = QFrame()
        bar1.setFixedHeight(26)
        bar1.setStyleSheet('QFrame{background:#32353a;border-radius:4px;}')
        b1l = QHBoxLayout(bar1)
        b1l.setContentsMargins(10, 0, 10, 0)
        b1_t = QLabel('能力与羁绊')
        b1_t.setStyleSheet('color:#f2f4f8;font-size:12px;font-weight:700;')
        b1_d = QLabel('···')
        b1_d.setStyleSheet('color:#a4aab4;font-size:14px;font-weight:800;')
        b1l.addWidget(b1_t)
        b1l.addStretch(1)
        b1l.addWidget(b1_d)
        pl.addWidget(bar1)

        # 3-Column Stat Tiles (Affinity highlighted in #FFDE00 yellow square!)
        stat_row = QHBoxLayout()
        stat_row.setSpacing(14)
        t_aff = InGameStatTile('✦', '亲密度', highlight_yellow=True)
        t_foc = InGameStatTile('◷', '一起专注', highlight_yellow=False)
        t_up = InGameStatTile('◈', '相伴时间', highlight_yellow=False)
        self._stat_tiles = [t_aff, t_foc, t_up]
        self.stat_labels = [t_aff.val_lbl, t_foc.val_lbl, t_up.val_lbl]
        for t in self._stat_tiles:
            stat_row.addWidget(t, 1)
        pl.addLayout(stat_row)

        # Compact Endfield Bond Progression Strip (keeps stat_labels[0] strictly numeric affinity!)
        bond_wrap = QFrame()
        bond_wrap.setObjectName('bondStrip')
        bond_wrap.setStyleSheet('QFrame#bondStrip{background:#292c32;border:1px solid rgba(255,255,255,0.10);border-radius:5px;}')
        bwl = QVBoxLayout(bond_wrap)
        bwl.setContentsMargins(10, 6, 10, 6)
        bwl.setSpacing(4)
        bw_top = QHBoxLayout()
        bw_top.setSpacing(8)
        self.bond_badge = QLabel('Lv.1 初识同行 · 0/30')
        self.bond_badge.setStyleSheet('color:#ffde00;font-size:11.5px;font-weight:700;background:transparent;border:none;')
        self.activity_text = QLabel('精力 88 · 在舷窗边洗砚试新墨')
        self.activity_text.setStyleSheet('color:#c7cdd6;font-size:11px;background:transparent;border:none;')
        bw_top.addWidget(self.bond_badge)
        bw_top.addStretch(1)
        bw_top.addWidget(self.activity_text)
        bwl.addLayout(bw_top)
        self.bond_bar = QProgressBar()
        self.bond_bar.setRange(0, 100)
        self.bond_bar.setValue(0)
        self.bond_bar.setTextVisible(False)
        self.bond_bar.setFixedHeight(4)
        self.bond_bar.setStyleSheet(
            'QProgressBar{background:#1b1e23;border:none;border-radius:2px;}'
            'QProgressBar::chunk{background:#ffde00;border-radius:2px;}'
        )
        bwl.addWidget(self.bond_bar)
        pl.addWidget(bond_wrap)

        # Inline Live Status & Mood Row (charcoal pill style)
        status_bar = QFrame()
        status_bar.setStyleSheet('QFrame{background:#2d3036;border:1px solid rgba(255,255,255,0.14);border-radius:6px;}')
        sbl = QHBoxLayout(status_bar)
        sbl.setContentsMargins(12, 7, 12, 7)
        sbl.setSpacing(10)
        self.state_text = QLabel('正在看看四周')
        self.state_text.setStyleSheet('color:#ffffff;font-size:12.5px;font-weight:600;')
        self.mood_badge = QLabel('心情 85 · 神采很好')
        self.mood_badge.setStyleSheet('color:#a4d925;font-size:12px;font-weight:700;')
        sbl.addWidget(self.state_text)
        sbl.addStretch(1)
        sbl.addWidget(self.mood_badge)
        pl.addWidget(status_bar)

        # Quote / Live Topic Reply
        self.contact_reply_text = label('“哼，惹了麻烦，才想起来找我？”', 'quote', True)
        self.ctrl.contact_reply.connect(self.contact_reply_text.setText)
        pl.addWidget(self.contact_reply_text)

        # Signature Pure-White Double-Rimmed Focus Capsule CTA
        focus_row = QHBoxLayout()
        focus_row.setSpacing(12)
        self.focus_button = InGameDoubleCapsuleButton('陪我专注 · 25 分钟', lambda: self.ctrl.focus())
        focus_row.addWidget(self.focus_button)
        self.focus_text = label('专注时，安静陪在旁边。', 'muted', True)
        focus_row.addWidget(self.focus_text, 1)
        pl.addLayout(focus_row)

        # Section bar 2: Dialogue & Daily Actions
        bar2 = QFrame()
        bar2.setFixedHeight(26)
        bar2.setStyleSheet('QFrame{background:#32353a;border-radius:4px;}')
        b2l = QHBoxLayout(bar2)
        b2l.setContentsMargins(10, 0, 10, 0)
        b2_t = QLabel('对话与日常姿态')
        b2_t.setStyleSheet('color:#f2f4f8;font-size:12px;font-weight:700;')
        b2_d = QLabel('INTERACTION')
        b2_d.setStyleSheet('color:#9ba1ab;font-size:9.5px;font-weight:700;letter-spacing:1px;')
        b2l.addWidget(b2_t)
        b2l.addStretch(1)
        b2l.addWidget(b2_d)
        pl.addWidget(bar2)

        # Dark frosted full-capsule Dialogue buttons (Chat / Task unified workspace)
        chat_row = QHBoxLayout()
        chat_row.setSpacing(8)
        chat_row.addWidget(button('Chat（图文对话）', lambda: self.open_multimodal_chat('chat'), name='capsuleDark'), 1)
        chat_row.addWidget(button('Task（Agent 任务）', self.open_agent_task, name='capsuleDark'), 1)
        pl.addLayout(chat_row)

        # 6 Frosted Ceramic Action Tiles
        grid = QGridLayout()
        grid.setSpacing(7)
        actions = [
            ('散散步', lambda: self.ctrl.perform('walk')),
            ('坐一会儿', lambda: self.ctrl.perform('sit')),
            ('打个盹', lambda: self.ctrl.perform('sleep')),
            ('摸摸头', self.ctrl.pat),
            ('送一份点心', self.ctrl.feed),
            ('靠边坐好', self.ctrl.dock),
        ]
        for idx, (title, fn) in enumerate(actions):
            btn = button(title, fn, name='actionTile')
            if title == '送一份点心':
                self.snack_menu = QMenu(btn)
                self.snack_menu.setStyleSheet(menu_stylesheet())
                for snack in SNACKS:
                    self.snack_menu.addAction(
                        snack['name'],
                        lambda checked=False, sid=snack['id']: self.ctrl.feed(sid),
                    )
                btn.setMenu(self.snack_menu)
                self.snack_btn = btn
            grid.addWidget(btn, idx // 3, idx % 3)
        pl.addLayout(grid)

        contact = button('和祀说一句（本地话题）', lambda: None, name='topicBtn')
        self.contact_menu = QMenu(contact)
        self.contact_menu.setStyleSheet(menu_stylesheet())
        for title, topic in CONTACT_OPTIONS:
            self.contact_menu.addAction(title, lambda checked=False, t=topic: self.ctrl.contact(t))
        contact.setMenu(self.contact_menu)
        pl.addWidget(contact)

        left.addWidget(plate)
        left.addStretch(1)
        left.addWidget(label('拖动她到任意位置松开自然下落 · 右键动作菜单 · 双击轻轻跃起', 'muted', True))

        # Center-right open floating Si standing over studio + 45-deg yellow wing
        self.preview = Preview(self.ctrl)
        outer.addLayout(left, 10)
        outer.addWidget(self.preview, 11)
        return page

    def open_conversation(self):
        from .conversation_ui import ConversationDialog
        from .conversation import ConversationError
        try:
            if not hasattr(self, 'conversation_dialog'):
                self.conversation_dialog = ConversationDialog(self.ctrl, self.ctrl.store.path.parent / 'conversation.json', self)
            self.conversation_dialog.show()
            self.conversation_dialog.raise_()
            self.conversation_dialog.activateWindow()
        except ConversationError as exc:
            QMessageBox.warning(self, '对话暂不可用', str(exc))

    def open_multimodal_chat(self, initial_mode: str = 'chat'):
        from .chat_ui import MultimodalDialog
        from .conversation import ConversationError
        try:
            if not hasattr(self, 'multimodal_dialog'):
                self.multimodal_dialog = MultimodalDialog(
                    self.ctrl,
                    self.ctrl.store.path.parent / 'multimodal_conversation.json',
                    self,
                    initial_mode=initial_mode,
                )
            else:
                self.multimodal_dialog.set_mode(initial_mode)
            self.multimodal_dialog.show()
            self.multimodal_dialog.raise_()
            self.multimodal_dialog.activateWindow()
        except ConversationError as exc:
            QMessageBox.warning(self, '对话窗口暂不可用', str(exc))

    def open_agent_task(self):
        self.open_multimodal_chat('task')

    def _tick_reminders(self):
        try:
            from .agent_tools import tick_reminders
            tick_reminders(self.ctrl.store.path.parent, self.ctrl)
        except Exception:
            pass

    def settings(self):
        # 1:1 02_settings_open.png: Frosted dark charcoal overlay + contour rows + pure-white capsule controls
        body = QWidget()
        body.setObjectName('settingsBody')
        l = QVBoxLayout(body)
        l.setContentsMargins(36, 18, 36, 24)
        l.setSpacing(12)
        self.checks = {}
        self.sliders = {}
        self.value_labels = {}

        # Section 1: 外观与显示
        l.addWidget(InGameSettingsSectionHead('外观与显示'))
        appear = InGameSettingRow()
        al = QVBoxLayout(appear)
        al.setContentsMargins(18, 14, 18, 14)
        al.setSpacing(10)
        row = QHBoxLayout()
        row.addWidget(label('显示大小（桌宠画布尺寸）'))
        row.addStretch()
        v = label('', 'muted')
        row.addWidget(v)
        al.addLayout(row)
        scale_slider = QSlider(Qt.Orientation.Horizontal)
        scale_slider.setRange(75, 300)
        scale_slider.setValue(round(self.ctrl.store['scale'] * 100))
        scale_slider.valueChanged.connect(self._on_scale_slider_changed)
        scale_slider.sliderReleased.connect(self._commit_scale)
        self.sliders['scale'] = scale_slider
        self.value_labels['scale'] = v
        al.addWidget(scale_slider)
        preset_row = QHBoxLayout()
        preset_row.setSpacing(8)
        for ptitle, pval in [('小 · S (1.0×)', 1.0), ('标准 · M (2.0×)', 2.0), ('大 · L (3.0×)', 3.0)]:
            pb = button(ptitle, lambda checked=False, s=pval: self._apply_scale_preset(s), name='chip')
            preset_row.addWidget(pb)
        preset_row.addStretch()
        al.addLayout(preset_row)
        chk_row1 = QHBoxLayout()
        for title, key in [
            ('选中轮廓', 'outline'),
            ('脚下轻影', 'shadow'),
            ('互动微光特效（星屑/思考点/zZz）', 'pet_fx_enabled'),
        ]:
            cb = QCheckBox(title)
            cb.setChecked(self.ctrl.store[key])
            cb.toggled.connect(lambda value, k=key: self.setting(k, value))
            self.checks[key] = cb
            chk_row1.addWidget(cb)
        chk_row1.addStretch(1)
        al.addLayout(chk_row1)
        l.addWidget(appear)

        # Section 2: 动作与物理参数
        l.addWidget(InGameSettingsSectionHead('动作与物理参数'))
        phys = InGameSettingRow()
        pl = QVBoxLayout(phys)
        pl.setContentsMargins(18, 14, 18, 14)
        pl.setSpacing(9)
        for title, key, lo, hi, desc in [
            ('散步速度', 'speed', 15, 180, '桌宠在桌面和窗口边缘行走时的水平速度（像素/秒）'),
            ('重力强度', 'gravity', 100, 2500, '拖动松手或跳跃下落时的重力加速度（像素/秒²）'),
            ('下边界微调', 'bottom_offset', 0, 160, '抬高落脚基准线以适配底部工具栏（像素 px）'),
        ]:
            srow = QHBoxLayout()
            srow.addWidget(label(title))
            srow.addStretch()
            sv = label('', 'muted')
            srow.addWidget(sv)
            pl.addLayout(srow)
            sl = QSlider(Qt.Orientation.Horizontal)
            sl.setRange(lo, hi)
            sl.setValue(round(self.ctrl.store[key]))
            sl.valueChanged.connect(lambda val, k=key: self.setting(k, val))
            self.sliders[key] = sl
            self.value_labels[key] = sv
            pl.addWidget(sl)
            pl.addWidget(label(desc, 'muted', True))
        l.addWidget(phys)

        # Section 3: 自主行为与系统集成
        l.addWidget(InGameSettingsSectionHead('自主行为与系统集成'))
        behav = InGameSettingRow()
        bl = QVBoxLayout(behav)
        bl.setContentsMargins(18, 14, 18, 14)
        bl.setSpacing(6)
        freq_row = QHBoxLayout()
        freq_row.addWidget(label('移动频率（防遮挡）'))
        freq_row.addStretch(1)
        self.move_freq_combo = QComboBox()
        for fkey, flabel in MOVE_FREQUENCY_OPTIONS:
            self.move_freq_combo.addItem(flabel, fkey)
        cur_idx = self.move_freq_combo.findData(_current_move_frequency(self.ctrl))
        if cur_idx >= 0:
            self.move_freq_combo.setCurrentIndex(cur_idx)
        self.move_freq_combo.currentIndexChanged.connect(
            lambda idx: self.setting('move_frequency', self.move_freq_combo.itemData(idx))
        )
        freq_row.addWidget(self.move_freq_combo)
        bl.addLayout(freq_row)
        bl.addWidget(label('工作或阅读时建议设为“低频”或“静止”，减少在屏幕上移动造成的遮挡。', 'muted', True))
        nick_row = QHBoxLayout()
        nick_row.setSpacing(8)
        nick_row.addWidget(label('专属称呼（祀怎么称呼你）'))
        self.nickname_edit = QLineEdit(str(self.ctrl.store.get('user_nickname', '') or ''))
        self.nickname_edit.setPlaceholderText('默认：管理员（可改为你想让祀叫你的名字）')
        self.nickname_edit.setMaxLength(20)
        self.nickname_edit.editingFinished.connect(self._apply_nickname_edit)
        nick_row.addWidget(self.nickname_edit, 1)
        nick_row.addWidget(button('保存称呼', self._apply_nickname_edit, name='chip'))
        bl.addLayout(nick_row)
        for title, key in [
            ('自动散步与随机小动作', 'wander'),
            ('眼神跟随鼠标', 'cursor_follow'),
            ('显示陪伴短句气泡', 'bubbles'),
            ('情境感知陪伴（结合时间作息与前台应用类别贴心搭话，不截屏不留存隐私）', 'context_awareness'),
            ('联网时允许祀偶尔自发生成鲜活闲聊（离线自动回落本地台词）', 'proactive_ai_chat'),
            ('悬浮快聊热键（Alt+S 呼出桌宠旁轻聊条）', 'quick_ask_hotkey'),
            ('安静陪伴：停在桌边，降低存在感', 'quiet_mode'),
            ('专注时自动靠边', 'auto_dock'),
        ]:
            cb = QCheckBox(title)
            cb.setChecked(self.ctrl.store[key])
            cb.toggled.connect(lambda value, k=key: self.setting(k, value))
            self.checks[key] = cb
            bl.addWidget(cb)
        click_label = '鼠标穿透（从顶部菜单栏图标找回）' if native.MACOS else '鼠标穿透（从托盘找回；快捷键 Ctrl+Alt+S）'
        start_label = '登录 macOS 时启动' if native.MACOS else ('登录 Windows 时启动' if native.WINDOWS else '开机登录时启动')
        for title, key in [
            ('可站在普通窗口顶边', 'window_edges'),
            ('全屏应用时自动隐藏，退出全屏后恢复', 'hide_fullscreen'),
            ('始终在其他窗口上方', 'topmost'),
            (click_label, 'clickthrough'),
            ('手动控制（选中桌宠后使用方向键）', 'manual'),
            (start_label, 'auto_start'),
        ]:
            cb = QCheckBox(title)
            cb.setChecked(self.ctrl.store[key])
            cb.toggled.connect(lambda value, k=key: self.setting(k, value))
            self.checks[key] = cb
            bl.addWidget(cb)
        l.addWidget(behav)

        # Section 4: 语音与模型
        l.addWidget(InGameSettingsSectionHead('语音与模型服务'))
        voice_card = InGameSettingRow()
        vl = QVBoxLayout(voice_card)
        vl.setContentsMargins(18, 14, 18, 14)
        vl.setSpacing(8)
        voice_auto = QCheckBox('智能语音：接入耳机且未打开 Apex / 彩六等本地游戏时默认同时输出语音与文本')
        voice_auto.setChecked(self.ctrl.store['voice_auto_headphone'])
        voice_auto.toggled.connect(lambda value: self.setting('voice_auto_headphone', value))
        self.checks['voice_auto_headphone'] = voice_auto
        vl.addWidget(voice_auto)
        voice_toggle = QCheckBox('未插耳机时也强制外放语音（运行本地游戏时仍自动静音避让）')
        voice_toggle.setChecked(self.ctrl.store['voice_enabled'])
        voice_toggle.toggled.connect(lambda value: self.setting('voice_enabled', value))
        self.checks['voice_enabled'] = voice_toggle
        vl.addWidget(voice_toggle)
        self.voice_env_label = label(native.voice_output_allowed(self.ctrl.store)[1], 'muted', True)
        vl.addWidget(self.voice_env_label)
        profile_row = QHBoxLayout()
        profile_row.addWidget(label('声线 ID'))
        self.voice_profile = QLineEdit(str(self.ctrl.store['voice_profile_id']))
        self.voice_profile.editingFinished.connect(lambda: self.setting('voice_profile_id', self.voice_profile.text().strip()))
        profile_row.addWidget(self.voice_profile, 1)
        vl.addLayout(profile_row)
        games_row = QHBoxLayout()
        games_row.addWidget(label('附加避让进程'))
        self.voice_games = QLineEdit(str(self.ctrl.store['voice_blocked_games']))
        self.voice_games.setPlaceholderText('已内置 Apex / 彩六 / CS2 / 瓦罗兰特 / 永劫等；可填额外 exe（逗号分隔）')
        self.voice_games.editingFinished.connect(lambda: self.setting('voice_blocked_games', self.voice_games.text().strip()))
        games_row.addWidget(self.voice_games, 1)
        vl.addLayout(games_row)
        volume_row = QHBoxLayout()
        volume_row.addWidget(label('语音音量'))
        volume = QSlider(Qt.Orientation.Horizontal)
        volume.setRange(0, 100)
        volume.setValue(round(self.ctrl.store['voice_volume']))
        volume.valueChanged.connect(lambda value: self.setting('voice_volume', value))
        volume_row.addWidget(volume, 1)
        vl.addLayout(volume_row)
        v_btn_row = QHBoxLayout()
        v_btn_row.setSpacing(8)
        audition = button('试听一句（含拟声词与动作声）', lambda: self.voice.speak('（祀执笔在宣纸上轻轻一划，推过一杯热茶）||哼，管理员，咳咳……我在呢。', force_audition=True) if self.voice else None)
        audition.setEnabled(self.voice is not None)
        v_btn_row.addWidget(audition)
        connect = button('连接本机 VoiceStudio 引擎', self.voice.start_backend if self.voice else lambda: None)
        connect.setEnabled(self.voice is not None)
        v_btn_row.addWidget(connect)
        v_btn_row.addStretch(1)
        vl.addLayout(v_btn_row)
        self.voice_status = label('已开启耳机智能同步语音，接入耳机后自动就绪。', 'muted', True)
        vl.addWidget(self.voice_status)
        if self.voice:
            self.voice.status.connect(self.voice_status.setText)
        l.addWidget(voice_card)

        self.genai_status = GenAIStatusWidget()
        l.addWidget(self.genai_status)

        perf = InGameSettingRow()
        pfl = QHBoxLayout(perf)
        pfl.setContentsMargins(18, 12, 18, 12)
        pfl.addWidget(label('帧率上限'))
        fps = QComboBox()
        fps.addItems(['15', '30', '60'])
        fps.setCurrentText(str(int(self.ctrl.store['fps'])))
        fps.currentTextChanged.connect(lambda t: self.setting('fps', int(t)))
        pfl.addWidget(fps)
        pfl.addSpacing(24)
        pfl.addWidget(label('专注时长（分钟）'))
        minutes = QComboBox()
        minutes.addItems(['5', '15', '25', '45', '60'])
        minutes.setCurrentText(str(int(self.ctrl.store['focus_minutes'])))
        minutes.currentTextChanged.connect(lambda t: self.setting('focus_minutes', int(t)))
        pfl.addWidget(minutes)
        pfl.addStretch(1)
        l.addWidget(perf)

        l.addWidget(label('手动模式：← → 移动 · ↑ ↓ 切换动作 · 空格跳跃 · Esc 返回自动（仅在桌宠获得焦点时响应）', 'muted', True))
        l.addStretch()

        scroll = QScrollArea()
        scroll.setObjectName('settingsScroll')
        scroll.setWidgetResizable(True)
        scroll.setWidget(body)
        scroll.viewport().setObjectName('settingsViewport')
        return scroll

    def journal(self):
        # 08_operator_archive.png titanium studio + 02_settings_open.png acid-lime mood bar + 03_notice.png concrete reading plate
        w = InGameArchiveBackdrop()
        l = QVBoxLayout(w)
        l.setContentsMargins(36, 22, 36, 20)
        l.setSpacing(12)

        self.chronicle_card = QFrame()
        self.chronicle_card.setObjectName('chronicleCard')
        self.chronicle_card.setStyleSheet('QFrame#chronicleCard{background:#2d3036;border:1px solid rgba(255,255,255,0.14);border-radius:5px;}')
        ccl = QHBoxLayout(self.chronicle_card)
        ccl.setContentsMargins(16, 10, 16, 10)
        ccl.setSpacing(14)
        self.chronicle_summary = QLabel('连续相伴 1 天 · 今日共伴 0 分钟 · 当前羁绊 Lv.1 初识同行 · 长期记忆 0 条')
        self.chronicle_summary.setStyleSheet('color:#ffde00;font-size:12.5px;font-weight:700;background:transparent;border:none;')
        ccl.addWidget(self.chronicle_summary, 1)
        l.addWidget(self.chronicle_card)

        mood_bar = QFrame()
        mood_bar.setStyleSheet('QFrame{background:#393b3f;border-radius:3px;border:1px solid rgba(255,255,255,0.12);}')
        ml = QHBoxLayout(mood_bar)
        ml.setContentsMargins(16, 10, 16, 10)
        ml.setSpacing(14)
        m_lbl = QLabel('此刻心情')
        m_lbl.setStyleSheet('color:#f2f4f8;font-size:13px;font-weight:700;')
        ml.addWidget(m_lbl)
        self.mood = QProgressBar()
        self.mood.setRange(0, 100)
        self.mood.setTextVisible(False)
        ml.addWidget(self.mood, 1)
        l.addWidget(mood_bar)

        self.history = QTextBrowser()
        self.history.setOpenExternalLinks(False)
        l.addWidget(self.history, 1)

        row = QHBoxLayout()
        row.setSpacing(8)
        row.addWidget(button('祀的长期记忆库', self.open_memory_manager, name='capsuleDark'))
        row.addWidget(button('打开存档文件夹', lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(data_root()))), name='capsuleDark'))
        row.addWidget(InGameDoubleCapsuleButton('导出陪伴存档', self.export_save))
        row.addStretch(1)
        l.addLayout(row)

        if self.ctrl.store.sync_ledger is not None:
            l.addWidget(label('同步预览 · 仅由你手动交换事件包，不会同步桌宠位置与本机设置。', 'muted', True))
            sync_row = QHBoxLayout()
            sync_row.setSpacing(8)
            sync_row.addWidget(button('导出同步事件包', self.export_sync, name='capsuleDark'))
            sync_row.addWidget(button('导入同步事件包', self.import_sync, name='capsuleDark'))
            sync_row.addWidget(button('局域网配对与同步', self.open_lan_sync, name='capsuleDark'))
            sync_row.addStretch(1)
            l.addLayout(sync_row)
        return w

    def about(self):
        # 1:1 08_operator_archive.png: full-width matte dark charcoal key-value bars + concrete reading block
        w = InGameArchiveBackdrop()
        l = QVBoxLayout(w)
        l.setContentsMargins(36, 22, 36, 20)
        l.setSpacing(10)

        l.addWidget(InGameCharcoalKVRow('代号', 'CODENAME', '祀  /  Si'))
        l.addWidget(InGameCharcoalKVRow('阵营', 'FACTION', '宏山科学院 · 终末地桌面终端'))
        l.addWidget(InGameCharcoalKVRow('版本', 'BUILD', f'v{__version__} · Windows / Mac mini / iOS'))
        l.addWidget(InGameCharcoalKVRow('动作资产', 'ANIMATION', '14 组 · 138 帧 2D 旗舰原画（含 GPU RIFE 补帧）'))

        text = QTextBrowser()
        text.setOpenExternalLinks(True)
        text.setHtml(
            f'<h3>▼// 独立的桌面伙伴（{html.escape(__version__)}）</h3>'
            '<p>一款支持 Windows 与 Mac mini（Apple Silicon / Intel）的绿色便携跨端桌宠，并配套 iOS（PWA + SwiftUI）、Android 与 HarmonyOS 客户端。基础陪伴完全离线运行；可选联网对话支持本机 Ollama、DeepSeek 官方 API、Google Cloud Run 托管及自定义 OpenAI 兼容接口，也可搭配本机 VoiceStudio 合成语音。</p>'
            '<h3>▼// 署名与许可</h3>'
            '<p>行为设计参考 <a href="https://github.com/isHarryh/Ark-Pets">Ark-Pets</a>。界面视觉体系参考《明日方舟：终末地》实机风格。代码：GPL-3.0。图形框架：PySide6 / Qt，LGPL-3.0。角色“祀”及《明日方舟：终末地》相关权利属于鹰角网络 / 原权利人，本项目仅供非商业同人交流。</p>'
        )
        l.addWidget(text, 1)
        row = QHBoxLayout()
        row.addWidget(button('查看项目文件', lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(app_root()))), name='capsuleDark'))
        row.addStretch(1)
        l.addLayout(row)
        return w

    def _apply_nickname_edit(self):
        if hasattr(self, 'nickname_edit') and hasattr(self.ctrl, 'set_user_nickname'):
            self.ctrl.set_user_nickname(self.nickname_edit.text())

    def _on_scale_slider_changed(self, val):
        s = round(max(0.75, min(3.0, val / 100.0)), 2)
        self.ctrl.store['scale'] = s
        if 'scale' in self.value_labels:
            self.value_labels['scale'].setText(f'{s:.2f} 倍 ({round(192 * s)}×{round(208 * s)} px)')
        if hasattr(self.pet, 'apply_scale'):
            self.pet.apply_scale(s)
        self._scale_commit_timer.start(150)

    def _apply_scale_preset(self, s):
        s = round(max(0.75, min(3.0, float(s))), 2)
        sl = self.sliders.get('scale')
        if sl is not None:
            sl.blockSignals(True)
            sl.setValue(round(s * 100))
            sl.blockSignals(False)
        self.setting('scale', s)

    def _commit_scale(self):
        if getattr(self, '_scale_commit_timer', None) is not None and self._scale_commit_timer.isActive():
            self._scale_commit_timer.stop()
        s = float(self.ctrl.store['scale'])
        if hasattr(self.ctrl.sprites, 'prune_scale_caches'):
            self.ctrl.sprites.prune_scale_caches(s)
        self.ctrl.store.save()
        self.ctrl.refresh_platforms()
        self.ctrl.changed.emit()

    def setting(self, key, value):
        if key == 'quiet_mode':
            self.ctrl.set_quiet_mode(value)
            return
        if key == 'move_frequency' and hasattr(self.ctrl, 'set_move_frequency'):
            self.ctrl.set_move_frequency(value)
            return
        if key == 'wander' and hasattr(self.ctrl, 'set_wander'):
            self.ctrl.set_wander(value)
            return
        if key == 'auto_start':
            try:
                native.set_startup(value)
            except OSError as exc:
                QMessageBox.warning(self, '未能修改启动设置', str(exc))
                return
        if key == 'scale':
            if getattr(self, '_scale_commit_timer', None) is not None and self._scale_commit_timer.isActive():
                self._scale_commit_timer.stop()
            if hasattr(self.ctrl.sprites, 'prune_scale_caches'):
                self.ctrl.sprites.prune_scale_caches(value)
            else:
                self.ctrl.sprites.cache.clear()
                self.ctrl.sprites.mask_cache.clear()
                self.ctrl.sprites.outline_cache.clear()
        self.ctrl.store[key] = value
        self.ctrl.store.save()
        if key in {'voice_enabled', 'voice_auto_headphone'} and not self.ctrl.store['voice_enabled'] and not self.ctrl.store['voice_auto_headphone'] and self.voice:
            self.voice.stop()
        elif key in {'voice_enabled', 'voice_auto_headphone'} and self.voice and self.voice.effective_enabled(force_refresh=True):
            self.voice.start_backend()
        if key in {'scale', 'window_edges', 'bottom_offset'}:
            self.ctrl.refresh_platforms()
        self.ctrl.changed.emit()
        if key == 'manual' and value:
            self.pet.activateWindow()
            self.pet.setFocus()

    def refresh(self):
        states = {
            'idle': '正在看看四周', 'walk-right': '正在向右散步', 'walk-left': '正在向左散步',
            'running-right': '正在向右轻跑', 'running-left': '正在向左轻跑',
            'sitting': '在桌边坐一会儿', 'sleeping': '正安静打着盹', 'jumping': '轻轻腾空，又落下',
            'waving': '正在向你招手', 'running': '灵光一闪，记下一笔', 'review': '认真端详着',
            'waiting': '静静等候着', 'failed': '好像被什么卡住了', 'look': '四下张望',
        }
        self.state_text.setText(states.get(self.ctrl.state, '自在相伴'))
        if hasattr(self, 'mood_badge'):
            mood = int(self.ctrl.store['mood'])
            self.mood_badge.setText(f'心情 {mood} · ' + ('神采很好' if mood >= 80 else ('心情平稳' if mood >= 45 else '有些疲倦')))
        if self.ctrl.focus_end:
            sec = max(0, math.ceil(self.ctrl.focus_end - time.monotonic()))
            self.focus_button.setText('结束本次专注')
            self.focus_text.setText(f'还有 {sec // 60:02d}:{sec % 60:02d} · 她在这里')
        else:
            self.focus_button.setText(f'陪我专注 · {int(self.ctrl.store["focus_minutes"])} 分钟')
            self.focus_text.setText('专注时，安静陪在旁边。')
        self.stat_labels[0].setText(str(int(self.ctrl.store['affinity'])))
        self.stat_labels[1].setText(f'{int(self.ctrl.store["focus_sessions"])} 次')
        self.stat_labels[2].setText(f'{int(self.ctrl.store["total_seconds"] // 60)} 分钟')
        if hasattr(self, 'bond_badge'):
            stage, ratio, label_txt = bond_progress(self.ctrl.store['affinity'])
            self.bond_badge.setText(label_txt)
            self.bond_bar.setValue(round(ratio * 100))
        if hasattr(self, 'activity_text'):
            energy = round(float(self.ctrl.store.get('energy', 88.0) or 88.0))
            act = self.ctrl.current_inner_activity() if hasattr(self.ctrl, 'current_inner_activity') else '在桌边陪着你'
            self.activity_text.setText(f'精力 {energy} · {act}')
        if hasattr(self, 'nickname_edit') and not self.nickname_edit.hasFocus():
            cur_nick = str(self.ctrl.store.get('user_nickname', '') or '')
            if self.nickname_edit.text() != cur_nick:
                self.nickname_edit.setText(cur_nick)
        if hasattr(self, 'chronicle_summary'):
            streak = max(1, int(float(self.ctrl.store.get('companion_streak_days', 1) or 1)))
            today_min = int(float(self.ctrl.store.get('today_seconds', 0.0) or 0.0) // 60)
            st = bond_stage_for(self.ctrl.store['affinity'])
            mem_cnt = 0
            try:
                mem_db = self.ctrl.store.path.parent / 'memory.db'
                if mem_db.is_file():
                    from .memory import MemoryStore
                    mem_cnt = len(MemoryStore(mem_db).list_all(limit=200))
            except Exception:
                mem_cnt = 0
            self.chronicle_summary.setText(
                f'连续相伴 {streak} 天 · 今日共伴 {today_min} 分钟 · 当前羁绊 Lv.{st.level} {st.name} · 长期记忆 {mem_cnt} 条'
            )
        for key, cb in self.checks.items():
            cb.blockSignals(True)
            cb.setChecked(self.ctrl.store[key])
            cb.blockSignals(False)
        if hasattr(self, 'move_freq_combo'):
            idx = self.move_freq_combo.findData(_current_move_frequency(self.ctrl))
            if idx >= 0 and self.move_freq_combo.currentIndex() != idx:
                self.move_freq_combo.blockSignals(True)
                self.move_freq_combo.setCurrentIndex(idx)
                self.move_freq_combo.blockSignals(False)
        if hasattr(self, 'voice_env_label'):
            self.voice_env_label.setText('当前环境：' + native.voice_output_allowed(self.ctrl.store)[1])
        for key, v in self.value_labels.items():
            if key == 'scale':
                s = float(self.ctrl.store[key])
                v.setText(f'{s:.2f} 倍 ({round(192 * s)}×{round(208 * s)} px)')
                sl = self.sliders.get('scale')
                if sl is not None and not sl.isSliderDown() and not self._scale_commit_timer.isActive():
                    target_val = round(s * 100)
                    if sl.value() != target_val:
                        sl.blockSignals(True)
                        sl.setValue(target_val)
                        sl.blockSignals(False)
            elif key == 'speed':
                v.setText(f'{int(self.ctrl.store[key])} px/s')
            elif key == 'gravity':
                v.setText(f'{int(self.ctrl.store[key])} px/s²')
            else:
                v.setText(f'{int(self.ctrl.store[key])} px')
        self.mood.setValue(int(self.ctrl.store['mood']))
        rows = self.ctrl.store['history'][-35:]
        meta_color = theme_colors()['journal_meta']
        content = '<h3>▼// 相伴手记</h3>' + ''.join(
            f'<p><span style="color:{meta_color}">{html.escape(str(r.get("at", "")))}</span><br>{html.escape(str(r.get("text", "")))}</p>'
            for r in reversed(rows) if isinstance(r, dict)
        )
        if not rows:
            content += '<p>第一段相伴，从现在开始。</p>'
        if getattr(self, '_history_html', None) != content:
            self.history.setHtml(content)
            self._history_html = content

    def open_memory_manager(self):
        from .memory import open_memory_manager_dialog
        dlg = open_memory_manager_dialog(self.ctrl.store.path.parent, self)
        dlg.exec()

    def export_save(self):
        filename, _ = QFileDialog.getSaveFileName(self, '导出陪伴存档', '祀-陪伴存档.json', 'JSON (*.json)')
        if filename:
            import json
            from pathlib import Path
            Path(filename).write_text(json.dumps(self.ctrl.store.values, ensure_ascii=False, indent=2), encoding='utf-8')

    def export_sync(self):
        filename, _ = QFileDialog.getSaveFileName(self, '导出祀的同步事件包', '祀-同步事件包.json', 'JSON (*.json)')
        if not filename:
            return
        from pathlib import Path
        try:
            with Path(filename).open('xb') as target:
                target.write(self.ctrl.store.sync_ledger.export())
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, '未能导出同步事件包', str(exc))

    def open_lan_sync(self):
        try:
            from .sync_lan_ui import LanSync, LanSyncDialog
            if not getattr(self, 'lan_manager', None):
                self.lan_manager = LanSync(self.ctrl, self)
                self.lan_dialog = LanSyncDialog(self.lan_manager, self)
            self.lan_dialog.show()
            self.lan_dialog.raise_()
            self.lan_dialog.activateWindow()
        except (ValueError, OSError, ImportError) as exc:
            QMessageBox.warning(self, '未能打开设备配对', str(exc))

    def import_sync(self):
        filename, _ = QFileDialog.getOpenFileName(self, '导入祀的同步事件包', '', 'JSON (*.json)')
        if not filename:
            return
        from pathlib import Path
        try:
            added = self.ctrl.store.import_sync_bundle(Path(filename).read_bytes())
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, '未能导入同步事件包', str(exc))
            return
        self.ctrl.changed.emit()
        self.refresh()
        QMessageBox.information(self, '同步事件已合并', f'新增 {added} 条事件。')

    def hideEvent(self, event):
        if getattr(self, '_scale_commit_timer', None) is not None and self._scale_commit_timer.isActive():
            self._commit_scale()
        if hasattr(self, 'genai_status'):
            self.genai_status.cancel_check(update_status=False)
        super().hideEvent(event)

    def closeEvent(self, event):
        if getattr(self, '_scale_commit_timer', None) is not None and self._scale_commit_timer.isActive():
            self._commit_scale()
        if getattr(self, 'can_hide', True) and not QApplication.instance().property('si_quitting'):
            event.ignore()
            self.hide()
        else:
            super().closeEvent(event)
