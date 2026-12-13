"""Authentic in-game Arknights: Endfield UI tokens and stylesheets (V5).

Derived directly from live in-game Endfield captures (endfield-ingame-ui skill):
  - Studio backdrops: Cool titanium-concrete gradient (#A4A8AE -> #D3D6DA -> #B4B8BE)
    in Light, obsidian Dijiang studio (#14171D -> #222730) in Dark.
  - Settings overlay: Frosted dark charcoal (#2B2D31) + translucent slate rows
    (rgba(72,74,78,0.58)) + pure-white full-capsule (#EFEFEF, 999px) controls.
  - Archive / Notice: Matte charcoal key-value bars (#393B3F) + concrete gray
    reading plate (#C6C9CD).
  - Accents: Industrial Yellow (#FFDE00 / #FFE600), Acid-Lime status bar (#A4D925),
    Holographic Cyan (#38E0F0), 45-deg Orange Diamond pip (#FF6B1A).
"""
from __future__ import annotations

import subprocess
import sys
import weakref

from PySide6.QtCore import Qt
from PySide6.QtGui import QFontDatabase, QPalette
from PySide6.QtWidgets import QApplication

from .storage import resource_root

try:
    import winreg
except ImportError:  # pragma: no cover - non-Windows
    winreg = None

_FONT_LOADED = False
_SAIRA_FAMILY = 'Saira'

LIGHT_COLORS = {
    'window_bg': '#c6c9ce',
    'dialog_bg': '#c8cbd0',
    'sidebar_bg': '#26292e',
    'card_bg': '#f2f4f7',
    'concrete_bg': '#f2f4f7',
    'plate_bg': 'rgba(244, 246, 249, 0.84)',
    'plate_border': 'rgba(255, 255, 255, 0.85)',
    'tile_bg': '#e5e8ed',
    'tile_border': '#cfd4dc',
    'tile_text': '#1d1f22',
    'charcoal_bar': '#32353a',
    'charcoal_row': '#393b3f',
    'settings_bg': '#2b2d31',
    'settings_row': 'rgba(74, 77, 82, 0.72)',
    'input_bg': '#efefef',
    'text': '#1f2226',
    'brand_text': '#1f2226',
    'headline_text': '#181a1e',
    'muted_text': '#4d525a',
    'nav_text': '#3a3d42',
    'nav_checked_bg': '#2a2c30',
    'nav_checked_text': '#ffffff',
    'border': '#8e939b',
    'border_soft': '#aeb3ba',
    'chip_bg': '#dcdee0',
    'btn_bg': '#32353a',
    'btn_hover': '#ffde00',
    'btn_hover_border': '#ffde00',
    'btn_pressed': '#e5c700',
    'btn_disabled_text': '#858a92',
    'primary_bg': '#efefef',
    'primary_hover': '#ffde00',
    'primary_text': '#191919',
    'primary_hover_text': '#191919',
    'gold_accent': '#ffde00',
    'seal_bg': '#ffde00',
    'seal_text': '#191919',
    'jade_accent': '#38e0f0',
    'lime_accent': '#a4d925',
    'orange_pip': '#ff6b1a',
    'trace': '#ffe600',
    'danger': '#f96f68',
    'slider_groove': '#5a5d63',
    'slider_fill': '#a4d925',
    'slider_handle': '#efefef',
    'check_bg': '#26282c',
    'check_border': '#8a8e96',
    'check_checked': '#ffde00',
    'progress_bg': '#52555a',
    'progress_chunk': '#a4d925',
    'selection_bg': '#ffde00',
    'selection_text': '#191919',
    'menu_bg': '#2b2d31',
    'menu_text': '#f0f2f5',
    'menu_border': '#52565e',
    'menu_selected': '#ffde00',
    'preview_grad0': '#a8acb2',
    'preview_grad1': '#d5d8dc',
    'preview_glow': (255, 222, 0, 26),
    'preview_text': '#3a3d42',
    'journal_meta': '#4d525a',
    'bubble_user_bg': '#393b3f',
    'bubble_user_text': '#f2f4f8',
    'bubble_pet_bg': '#efefef',
    'bubble_pet_border': '#aeb3ba',
    'bubble_pet_text': '#1c1e22',
}

DARK_COLORS = {
    'window_bg': '#15181e',
    'dialog_bg': '#1a1d24',
    'sidebar_bg': '#1c1f25',
    'card_bg': '#232730',
    'concrete_bg': '#232730',
    'plate_bg': 'rgba(36, 40, 48, 0.88)',
    'plate_border': 'rgba(255, 255, 255, 0.14)',
    'tile_bg': '#323640',
    'tile_border': 'rgba(255, 255, 255, 0.14)',
    'tile_text': '#f0f2f5',
    'charcoal_bar': '#2a2d34',
    'charcoal_row': '#2f333a',
    'settings_bg': '#212327',
    'settings_row': 'rgba(64, 67, 73, 0.72)',
    'input_bg': '#efefef',
    'text': '#eef0f4',
    'brand_text': '#ffffff',
    'headline_text': '#ffffff',
    'muted_text': '#a4aab4',
    'nav_text': '#a8aeb8',
    'nav_checked_bg': '#ffde00',
    'nav_checked_text': '#191919',
    'border': '#484d56',
    'border_soft': '#343840',
    'chip_bg': '#2e323a',
    'btn_bg': '#2f333a',
    'btn_hover': '#ffde00',
    'btn_hover_border': '#ffde00',
    'btn_pressed': '#e5c700',
    'btn_disabled_text': '#646972',
    'primary_bg': '#efefef',
    'primary_hover': '#ffde00',
    'primary_text': '#191919',
    'primary_hover_text': '#191919',
    'gold_accent': '#ffde00',
    'seal_bg': '#ffde00',
    'seal_text': '#191919',
    'jade_accent': '#38e0f0',
    'lime_accent': '#a4d925',
    'orange_pip': '#ff6b1a',
    'trace': '#ffe600',
    'danger': '#f96f68',
    'slider_groove': '#4c5058',
    'slider_fill': '#a4d925',
    'slider_handle': '#efefef',
    'check_bg': '#1c1e22',
    'check_border': '#787d86',
    'check_checked': '#ffde00',
    'progress_bg': '#3c4047',
    'progress_chunk': '#a4d925',
    'selection_bg': '#ffde00',
    'selection_text': '#191919',
    'menu_bg': '#25282e',
    'menu_text': '#f0f2f5',
    'menu_border': '#4a4e56',
    'menu_selected': '#ffde00',
    'preview_grad0': '#14171d',
    'preview_grad1': '#22262f',
    'preview_glow': (255, 222, 0, 28),
    'preview_text': '#a4aab4',
    'journal_meta': '#a4aab4',
    'bubble_user_bg': '#2e323a',
    'bubble_user_text': '#eef0f4',
    'bubble_pet_bg': '#23272f',
    'bubble_pet_border': '#424752',
    'bubble_pet_text': '#eef0f4',
}


def ensure_ui_fonts() -> str:
    """Register bundled Saira variable font (SIL OFL 1.1) once per Qt session."""
    global _FONT_LOADED, _SAIRA_FAMILY
    if _FONT_LOADED:
        return _SAIRA_FAMILY
    if QApplication.instance() is None:
        return _SAIRA_FAMILY
    _FONT_LOADED = True
    try:
        font_path = resource_root() / 'assets' / 'fonts' / 'Saira.ttf'
        if font_path.is_file():
            fid = QFontDatabase.addApplicationFont(str(font_path))
            fams = QFontDatabase.applicationFontFamilies(fid) if fid >= 0 else []
            if fams:
                _SAIRA_FAMILY = fams[0]
    except Exception:
        pass
    return _SAIRA_FAMILY


def _windows_apps_dark_mode() -> bool | None:
    if sys.platform != 'win32' or winreg is None:
        return None
    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r'Software\Microsoft\Windows\CurrentVersion\Themes\Personalize',
        ) as key:
            value, _ = winreg.QueryValueEx(key, 'AppsUseLightTheme')
            return int(value) == 0
    except OSError:
        return None


def _macos_dark_mode() -> bool | None:
    if sys.platform != 'darwin':
        return None
    try:
        res = subprocess.run(
            ['defaults', 'read', '-g', 'AppleInterfaceStyle'],
            capture_output=True,
            text=True,
            encoding='utf-8',
            errors='replace',
            timeout=1.0,
            check=False,
        )
        if res.returncode == 0 and 'dark' in (res.stdout or '').lower():
            return True
        return False
    except Exception:
        return None


def is_dark_theme(app=None) -> bool:
    """Return True when the active OS/Qt theme is dark mode."""
    app = app or QApplication.instance()
    if app is not None:
        try:
            hints = app.styleHints()
            if hasattr(hints, 'colorScheme'):
                scheme = hints.colorScheme()
                color_scheme_enum = getattr(Qt, 'ColorScheme', None)
                if color_scheme_enum is not None:
                    if scheme == color_scheme_enum.Dark:
                        return True
                    if scheme == color_scheme_enum.Light:
                        return False
        except (RuntimeError, AttributeError):
            pass

    win_dark = _windows_apps_dark_mode()
    if win_dark is not None:
        return win_dark

    mac_dark = _macos_dark_mode()
    if mac_dark is not None:
        return mac_dark

    if app is not None:
        try:
            return app.palette().color(QPalette.ColorRole.Window).lightness() < 128
        except (RuntimeError, AttributeError):
            pass
    return False


def theme_colors(dark: bool | None = None) -> dict:
    if dark is None:
        dark = is_dark_theme()
    return dict(DARK_COLORS if dark else LIGHT_COLORS)


def panel_stylesheet(dark: bool | None = None) -> str:
    saira = ensure_ui_fonts()
    c = theme_colors(dark)
    return (
        f'QWidget{{font-family:"Microsoft YaHei UI","PingFang SC","{saira}","Noto Sans SC",sans-serif;font-size:13px;color:{c["text"]};}}'
        f'QWidget#panel{{background:{c["window_bg"]};}}'
        f'QLabel{{background:transparent;color:{c["text"]};}}'
        f'QLabel#seal{{background:{c["seal_bg"]};color:{c["seal_text"]};font-size:16px;font-weight:800;border-radius:3px;}}'
        f'QLabel#muted{{color:{c["muted_text"]};font-size:12px;}}'
        f'QLabel#quote{{color:{c["text"]};font-size:12.5px;}}'
        f'QLabel#headline{{font-size:24px;font-weight:700;color:{c["headline_text"]};}}'
        f'QLabel#eyebrow{{font-family:"{saira}",sans-serif;font-size:10px;font-weight:700;color:{c["muted_text"]};letter-spacing:1.6px;}}'
        f'QLabel#secTag{{font-family:"{saira}",sans-serif;font-size:10px;font-weight:700;color:{c["muted_text"]};letter-spacing:1.4px;}}'
        f'QLabel#subhead{{font-size:14.5px;font-weight:700;color:{c["headline_text"]};}}'
        f'QLabel#sectionBarTitle{{background:{c["charcoal_bar"]};color:#f2f4f8;font-size:12.5px;font-weight:700;padding:4px 10px;border-radius:2px;}}'
        f'QLabel#settingsSec{{color:{c["gold_accent"]};font-size:14px;font-weight:700;padding-left:8px;border-left:3px solid {c["gold_accent"]};}}'
        f'QFrame#card{{background:{c["card_bg"]};border:1px solid {c["border_soft"]};border-radius:6px;}}'
        f'QFrame#controlPlate{{background:{c["plate_bg"]};border:1px solid {c["plate_border"]};border-radius:8px;}}'
        f'QFrame#vSep{{background:{c["border_soft"]};border:0;}}'
        # Default dark matte buttons (hover -> Endfield Industrial Yellow #FFDE00)
        f'QPushButton{{background:{c["btn_bg"]};color:#f0f2f5;border:1px solid rgba(255,255,255,0.16);border-radius:4px;padding:7px 14px;text-align:center;font-weight:600;}}'
        f'QPushButton:hover{{background:{c["gold_accent"]};border-color:{c["gold_accent"]};color:#191919;}}'
        f'QPushButton:pressed{{background:{c["btn_pressed"]};color:#191919;}}'
        f'QPushButton:disabled{{color:{c["btn_disabled_text"]};}}'
        # Signature pure-white full-capsule primary CTA (matching 02_settings_open.png)
        f'QPushButton#primary{{background:#efefef;color:#191919;border:2px solid #ffffff;border-radius:18px;padding:6px 20px;font-weight:700;min-height:24px;}}'
        f'QPushButton#primary:hover{{background:{c["gold_accent"]};border-color:{c["gold_accent"]};color:#191919;}}'
        # Signature dark frosted full-capsule pill (matching 07_operators.png 培养总览 / 被动标)
        f'QPushButton#capsuleDark{{background:rgba(42,45,50,0.86);color:#f2f4f8;border:1px solid rgba(255,255,255,0.22);border-radius:16px;padding:5px 16px;font-size:12.5px;font-weight:600;min-height:22px;}}'
        f'QPushButton#capsuleDark:hover{{background:{c["gold_accent"]};border-color:{c["gold_accent"]};color:#191919;}}'
        # Ceramic frosted tile inside elevated control plate
        f'QPushButton#actionTile{{background:{c["tile_bg"]};color:{c["tile_text"]};border:1px solid {c["tile_border"]};border-radius:6px;padding:6px 10px;min-height:30px;font-size:12.5px;font-weight:600;}}'
        f'QPushButton#actionTile:hover{{background:{c["gold_accent"]};border-color:{c["gold_accent"]};color:#191919;}}'
        f'QPushButton#topicBtn{{background:rgba(46,49,54,0.86);color:#f0f2f5;border:1px solid rgba(255,255,255,0.20);border-radius:16px;padding:6px 14px;text-align:left;font-size:12.5px;font-weight:600;}}'
        f'QPushButton#topicBtn:hover{{border-color:{c["gold_accent"]};background:#393d44;}}'
        f'QPushButton#chip{{background:#efefef;color:#191919;border:1px solid #d4d8dd;border-radius:14px;padding:4px 14px;font-size:12px;font-weight:700;}}'
        f'QPushButton#chip:hover{{background:{c["gold_accent"]};border-color:{c["gold_accent"]};color:#191919;}}'
        # In-game Settings Overlay Page (02_settings_open.png: frosted dark slate + pure white capsules!)
        f'QWidget#settingsBody{{background:transparent;color:#eef0f4;}}'
        f'QWidget#settingsBody QLabel{{color:#eef0f4;}}'
        f'QWidget#settingsBody QLabel#muted{{color:#b4bac4;}}'
        f'QWidget#settingsBody QLabel#settingsSec{{color:{c["gold_accent"]};}}'
        f'QWidget#settingsBody QCheckBox{{color:#eef0f4;spacing:10px;padding:5px 0;}}'
        f'QWidget#settingsBody QCheckBox::indicator{{width:16px;height:16px;border:1.5px solid rgba(255,255,255,0.45);border-radius:3px;background:rgba(30,32,36,0.75);}}'
        f'QWidget#settingsBody QCheckBox::indicator:checked{{background:{c["gold_accent"]};border-color:{c["gold_accent"]};}}'
        f'QWidget#settingsBody QComboBox{{background:#efefef;color:#191919;border:0;border-radius:15px;padding:5px 16px;font-weight:600;min-height:20px;min-width:140px;}}'
        f'QWidget#settingsBody QComboBox:hover{{background:{c["gold_accent"]};}}'
        f'QWidget#settingsBody QComboBox::drop-down{{border:0;width:24px;}}'
        f'QWidget#settingsBody QLineEdit{{background:rgba(34,36,40,0.85);color:#f2f4f8;border:1px solid rgba(255,255,255,0.22);border-radius:14px;padding:6px 12px;}}'
        f'QWidget#settingsBody QLineEdit:focus{{border-color:{c["gold_accent"]};}}'
        f'QWidget#settingsBody QPushButton{{background:rgba(58,61,66,0.88);color:#f0f2f5;border:1px solid rgba(255,255,255,0.22);border-radius:15px;padding:5px 14px;}}'
        f'QWidget#settingsBody QPushButton:hover{{background:{c["gold_accent"]};border-color:{c["gold_accent"]};color:#191919;}}'
        f'QWidget#settingsBody QPushButton#chip{{background:#efefef;color:#191919;border:0;border-radius:14px;padding:4px 14px;font-weight:700;}}'
        f'QWidget#settingsBody QPushButton#chip:hover{{background:{c["gold_accent"]};}}'
        # White horizontal capsule slider thumb (02_settings_open.png signature!)
        f'QSlider::groove:horizontal{{height:3px;background:{c["slider_groove"]};border-radius:1px;}}'
        f'QSlider::sub-page:horizontal{{background:{c["lime_accent"]};border-radius:1px;}}'
        f'QSlider::handle:horizontal{{background:#efefef;width:24px;height:11px;margin:-4px 0;border-radius:5px;}}'
        f'QCheckBox{{spacing:10px;padding:5px 0;background:transparent;color:{c["text"]};}}'
        f'QCheckBox::indicator{{width:16px;height:16px;border:1.5px solid {c["check_border"]};border-radius:3px;background:{c["check_bg"]};}}'
        f'QCheckBox::indicator:checked{{background:{c["gold_accent"]};border-color:{c["gold_accent"]};}}'
        f'QLineEdit,QTextEdit,QPlainTextEdit,QSpinBox{{background:{c["card_bg"]};color:{c["text"]};border:1px solid {c["border"]};border-radius:4px;padding:7px 10px;selection-background-color:{c["selection_bg"]};selection-color:{c["selection_text"]};}}'
        f'QComboBox{{background:#efefef;color:#191919;border:1px solid #d4d8dd;border-radius:14px;padding:5px 14px;font-weight:600;}}'
        f'QComboBox QAbstractItemView{{background:#2b2d31;color:#f0f2f5;border:1px solid #52565e;selection-background-color:{c["gold_accent"]};selection-color:#191919;}}'
        f'QScrollArea{{border:0;background:transparent;}}QScrollArea>QWidget>QWidget{{background:transparent;}}'
        f'QScrollArea#settingsScroll{{background:#2b2d31;}}'
        f'QWidget#settingsViewport{{background:qlineargradient(x1:0,y1:0,x2:0,y2:1,stop:0 #292b2f,stop:0.5 #31343a,stop:1 #26282c);}}'
        # Elevated high-contrast reading plate (clean hierarchy over titanium studio backdrop)
        f'QTextBrowser{{background:{c["concrete_bg"]};color:{c["text"]};border:1px solid {c["plate_border"]};border-radius:8px;padding:16px;selection-background-color:{c["selection_bg"]};selection-color:{c["selection_text"]};}}'
        # Acid-lime segmented progress bar (02_settings_open.png #A4D925)
        f'QProgressBar{{background:{c["progress_bg"]};color:#ffffff;border:1px solid rgba(255,255,255,0.22);border-radius:2px;height:10px;text-align:center;}}'
        f'QProgressBar::chunk{{background:{c["lime_accent"]};border-radius:1px;}}'
    )


def dialog_stylesheet(dark: bool | None = None) -> str:
    saira = ensure_ui_fonts()
    c = theme_colors(dark)
    return (
        f'QDialog{{background:{c["settings_bg"]};color:#eef0f4;font-family:"Microsoft YaHei UI","PingFang SC","{saira}","Noto Sans SC",sans-serif;font-size:13px;}}'
        f'QDialog QLabel{{background:transparent;color:#eef0f4;}}'
        f'QDialog QLabel#muted{{color:#a8aeb8;font-size:12px;}}'
        f'QDialog QFrame#drawer{{background:rgba(64,67,73,0.72);border:1px solid rgba(255,255,255,0.18);border-radius:4px;}}'
        f'QDialog QLineEdit,QDialog QTextEdit,QDialog QPlainTextEdit,QDialog QSpinBox,QDialog QListWidget{{background:#222428;color:#f2f4f8;border:1px solid rgba(255,255,255,0.20);border-radius:4px;padding:7px 9px;selection-background-color:{c["selection_bg"]};selection-color:{c["selection_text"]};}}'
        f'QDialog QLineEdit:focus,QDialog QTextEdit:focus,QDialog QPlainTextEdit:focus{{border-color:{c["gold_accent"]};}}'
        f'QDialog QTextBrowser{{background:#222428;color:#f0f2f5;border:1px solid rgba(255,255,255,0.16);border-radius:4px;padding:12px;selection-background-color:{c["selection_bg"]};selection-color:{c["selection_text"]};}}'
        f'QDialog QComboBox{{background:#efefef;color:#191919;border:0;border-radius:14px;padding:5px 14px;font-weight:600;}}'
        f'QDialog QComboBox QAbstractItemView,QListView{{background:#2b2d31;color:#f0f2f5;border:1px solid #52565e;selection-background-color:{c["selection_bg"]};selection-color:{c["selection_text"]};}}'
        f'QDialog QPushButton{{background:#393c42;color:#f0f2f5;border:1px solid rgba(255,255,255,0.18);border-radius:15px;padding:6px 14px;text-align:center;font-weight:600;}}'
        f'QDialog QPushButton:hover{{background:{c["gold_accent"]};border-color:{c["gold_accent"]};color:#191919;}}'
        f'QDialog QPushButton:disabled{{color:#767b84;}}'
        f'QDialog QPushButton#primary{{background:#efefef;color:#191919;border:0;border-radius:16px;font-weight:700;}}'
        f'QDialog QPushButton#primary:hover{{background:{c["gold_accent"]};color:#191919;}}'
        f'QDialog QPushButton#chip{{padding:4px 12px;font-size:12px;border-radius:14px;}}'
        f'QDialog QCheckBox{{background:transparent;color:#eef0f4;spacing:8px;}}'
        f'QDialog QCheckBox::indicator{{width:16px;height:16px;border:1.5px solid rgba(255,255,255,0.45);border-radius:3px;background:#222428;}}'
        f'QDialog QCheckBox::indicator:checked{{background:{c["gold_accent"]};border-color:{c["gold_accent"]};}}'
    )


def menu_stylesheet(dark: bool | None = None) -> str:
    saira = ensure_ui_fonts()
    c = theme_colors(dark)
    return (
        f'QMenu{{background:{c["menu_bg"]};color:{c["menu_text"]};font-family:"Microsoft YaHei UI","{saira}",sans-serif;padding:6px 4px;border:1px solid {c["menu_border"]};border-radius:4px;}}'
        f'QMenu::separator{{height:1px;background:rgba(255,255,255,0.12);margin:4px 8px;}}'
        f'QMenu::item{{padding:7px 24px 7px 14px;border-radius:3px;}}'
        f'QMenu::item:selected{{background:{c["gold_accent"]};color:#191919;font-weight:700;}}'
    )


def bind_theme(widget, apply_fn) -> None:
    """Apply theme immediately and subscribe safely to OS color-scheme changes."""
    apply_fn()
    app = QApplication.instance()
    if app is None:
        return
    try:
        hints = app.styleHints()
        sig = getattr(hints, 'colorSchemeChanged', None)
        if sig is None:
            return
    except (RuntimeError, AttributeError):
        return

    ref = weakref.ref(widget)

    def _on_scheme_changed(*_args):
        target = ref()
        if target is None:
            try:
                sig.disconnect(_on_scheme_changed)
            except (RuntimeError, TypeError):
                pass
            return
        try:
            apply_fn()
        except RuntimeError:
            pass

    sig.connect(_on_scheme_changed)

    def _cleanup(*_args):
        try:
            sig.disconnect(_on_scheme_changed)
        except (RuntimeError, TypeError):
            pass

    try:
        widget.destroyed.connect(_cleanup)
    except (RuntimeError, AttributeError):
        pass
