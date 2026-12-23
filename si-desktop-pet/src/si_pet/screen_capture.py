"""Explicit, user-triggered screen capture helper for Si's vision & Task modes.

Privacy boundary:
- NEVER invoked on any background timer.
- Runs ONLY when the user clicks the ``📷 看当前屏`` button or approves the L3
  ``capture_screen`` tool in Task mode.
"""
from __future__ import annotations

import ctypes
import sys
import time
from typing import Iterable

from PySide6.QtCore import QBuffer, QIODevice
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QApplication


def _active_window_rect() -> tuple[int, int, int, int] | None:
    if sys.platform != 'win32':
        return None
    try:
        from ctypes import wintypes
        user32 = ctypes.windll.user32
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return None
        rect = wintypes.RECT()
        if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            return None
        w = rect.right - rect.left
        h = rect.bottom - rect.top
        if w < 60 or h < 60:
            return None
        return (rect.left, rect.top, w, h)
    except Exception:
        return None


def capture_screen_bytes(
    target: str = 'primary',
    hide_widgets: Iterable = (),
) -> bytes:
    """Capture the primary screen (or active foreground window) and return PNG bytes."""
    app = QApplication.instance()
    screen = QGuiApplication.primaryScreen()
    if screen is None:
        raise RuntimeError('当前环境无法获取主显示器画面。')

    hidden = []
    for widget in hide_widgets:
        try:
            if widget is not None and widget.isVisible():
                widget.setWindowOpacity(0.0)
                hidden.append(widget)
        except Exception:
            pass
    if hidden and app is not None:
        app.processEvents()
        time.sleep(0.04)

    try:
        if target == 'active_window':
            rect = _active_window_rect()
            if rect is not None:
                x, y, w, h = rect
                pix = screen.grabWindow(0, x, y, w, h)
            else:
                pix = screen.grabWindow(0)
        else:
            pix = screen.grabWindow(0)
    finally:
        for widget in hidden:
            try:
                widget.setWindowOpacity(1.0)
            except Exception:
                pass
        if hidden and app is not None:
            app.processEvents()

    if pix.isNull():
        raise RuntimeError('截屏返回空画面，请稍后重试。')

    buf = QBuffer()
    buf.open(QIODevice.OpenMode.WriteOnly)
    ok = pix.save(buf, 'PNG')
    buf.close()
    raw = bytes(buf.data())
    if not ok or not raw:
        raise RuntimeError('无法将截屏编码为 PNG 图片。')
    return raw
