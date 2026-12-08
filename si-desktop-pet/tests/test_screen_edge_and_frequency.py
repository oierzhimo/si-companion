"""Regression tests for screen-boundary anti-stuck walking and movement frequency."""
from __future__ import annotations

import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

from PySide6.QtCore import QRect
from PySide6.QtGui import QGuiApplication, QRegion
from PySide6.QtWidgets import QApplication

from si_pet.controller import Controller, MOVE_FREQUENCY_OPTIONS, MOVE_FREQUENCY_PROFILES
from si_pet.panel import Panel
from si_pet.pet_window import PetWindow
from si_pet.physics import Platform
from si_pet.sprites import Sprites
from si_pet.storage import Store

_QT_APP = None


def qt_application():
    global _QT_APP
    if _QT_APP is None:
        _QT_APP = QApplication.instance() or QApplication([])
    return _QT_APP


class FakeSprites:
    def __init__(self, scale=2.0):
        names = (
            'idle', 'jumping', 'walk-right', 'walk-left', 'sitting',
            'sleeping', 'waving', 'running', 'review', 'special', 'failed',
        )
        self.frames = {name: [0] for name in names}
        self.durations = {name: [100] for name in names}
        self._mask = QRegion(0, 0, round(192 * scale), round(208 * scale))

    def mask(self, state, index, scale):
        return QRegion(self._mask)

    def index(self, state, elapsed_ms):
        return 0


class FakeScreen:
    def __init__(self, name, rect: QRect):
        self._name = name
        self._rect = rect

    def name(self):
        return self._name

    def geometry(self):
        return QRect(self._rect)

    def availableGeometry(self):
        return QRect(self._rect)


class ScreenBoundaryAntiStuckTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        qt_application()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='edge-guard-')
        self.addCleanup(self.tmp.cleanup)
        self.store = Store(Path(self.tmp.name) / 'settings.json')
        self.store['scale'] = 2.0
        self.store['speed'] = 65.0
        self.store['gravity'] = 1250.0
        self.store['window_edges'] = True
        self.store['wander'] = True
        self.store['move_frequency'] = 'normal'
        self.store['manual'] = False
        self.store['bottom_offset'] = 0
        with patch('si_pet.controller.native.window_platforms', return_value=[]):
            self.ctrl = Controller(self.store, FakeSprites(scale=2.0))
        self.screen = FakeScreen('DISPLAY-1', QRect(0, 0, 1920, 1040))
        self.ctrl.scenes = [self.screen]
        self.floor = Platform('floor:DISPLAY-1', 16, 1903, 1039, True)
        self.ctrl.physics.set_platforms([self.floor])
        self.ctrl.last_save = time.monotonic() + 3600
        self.safe_left, self.safe_right = self.ctrl._screen_walk_bounds(960, 1038)

    def place(self, platform, x, vx=0.0):
        b = self.ctrl.physics.body
        b.x = float(x)
        b.y = float(platform.top)
        b.vx = float(vx)
        b.vy = 0.0
        b.support = platform.key
        b.dragging = False

    def arm_auto_walk(self, direction):
        self.ctrl.action = 'walk'
        self.ctrl.direction = direction
        self.ctrl.override_until = 0
        self.ctrl.decision_at = time.monotonic() + 3600
        self.ctrl.sleeping = False
        self.ctrl.focus_end = None
        self.ctrl.store['manual'] = False
        self.ctrl.keys.clear()

    def step_many(self, seconds, dt=1 / 60):
        frames = []
        prev_dir = self.ctrl.direction
        turns = 0
        for _ in range(max(1, round(seconds / dt))):
            self.ctrl.update(dt)
            b = self.ctrl.physics.body
            if self.ctrl.direction != prev_dir:
                turns += 1
                prev_dir = self.ctrl.direction
            frames.append((b.x, b.y, b.vx, b.support, self.ctrl.direction, self.ctrl.action, self.ctrl.state, turns))
        return frames

    def test_full_speed_approach_to_bottom_edges_never_oscillates_or_exits_screen(self):
        for speed in (65.0, 220.0):
            for direction, start_x in ((1, self.safe_right - 40), (-1, self.safe_left + 40)):
                with self.subTest(speed=speed, direction=direction):
                    self.store['speed'] = speed
                    self.place(self.floor, start_x, vx=direction * speed)
                    self.arm_auto_walk(direction)
                    frames = self.step_many(1.5)
                    xs = [f[0] for f in frames]
                    self.assertLessEqual(max(xs), self.safe_right + 0.5)
                    self.assertGreaterEqual(min(xs), self.safe_left - 0.5)
                    self.assertEqual(frames[-1][7], 1, 'should turn cleanly once instead of oscillating at edge')
                    self.assertEqual(frames[-1][4], -direction)

    def test_bottom_corners_already_past_margin_cannot_walk_outward_and_escape_cleanly(self):
        # Bottom-right corner past safe_right
        start_right = self.safe_right + 50.0
        self.place(self.floor, start_right, vx=65.0)
        self.arm_auto_walk(1)
        frames = self.step_many(1.5)
        self.assertLessEqual(max(f[0] for f in frames), start_right + 1e-6)
        self.assertLess(frames[-1][0], self.safe_right, 'failed to escape bottom-right corner')
        self.assertEqual(frames[-1][7], 1)

        # Bottom-left corner past safe_left
        start_left = self.safe_left - 50.0
        self.place(self.floor, start_left, vx=-65.0)
        self.arm_auto_walk(-1)
        frames = self.step_many(1.5)
        self.assertGreaterEqual(min(f[0] for f in frames), start_left - 1e-6)
        self.assertGreater(frames[-1][0], self.safe_left, 'failed to escape bottom-left corner')
        self.assertEqual(frames[-1][7], 1)

    def test_top_corner_windows_settle_idle_instead_of_walking_in_place(self):
        # Top-right tiny window wholly inside screen right margin
        tr_win = Platform('window:tr:0', self.safe_right + 20, 1919, 260, origin_x=self.safe_right + 20)
        # Top-left tiny window wholly inside screen left margin
        tl_win = Platform('window:tl:0', 0, self.safe_left - 20, 260, origin_x=0)
        for win, direction in ((tr_win, 1), (tl_win, -1)):
            with self.subTest(win=win.key):
                self.ctrl.physics.set_platforms([self.floor, win])
                mid = (win.left + win.right) / 2.0
                self.place(win, mid, vx=direction * 65.0)
                self.arm_auto_walk(direction)
                frames = self.step_many(1.0)
                self.assertEqual(frames[-1][5], 'idle')
                self.assertEqual(frames[-1][6], 'idle')
                self.assertLess(abs(frames[-1][2]), 1.0)
                if direction > 0:
                    self.assertLessEqual(max(f[0] for f in frames), mid + 1e-6)
                else:
                    self.assertGreaterEqual(min(f[0] for f in frames), mid - 1e-6)

    def test_manual_mode_cannot_walk_outward_past_screen_edges_and_stops_walk_anim(self):
        self.store['manual'] = True
        self.ctrl.override_until = 0
        self.ctrl.decision_at = time.monotonic() + 3600

        # Holding right at right edge
        self.place(self.floor, self.safe_right, vx=0.0)
        self.ctrl.keys = {'right'}
        frames = self.step_many(0.6)
        self.assertLessEqual(max(f[0] for f in frames), self.safe_right + 1e-6)
        self.assertEqual(frames[-1][2], 0.0)
        self.assertEqual(frames[-1][6], 'idle')

        # Holding left at left edge
        self.place(self.floor, self.safe_left, vx=0.0)
        self.ctrl.keys = {'left'}
        frames = self.step_many(0.6)
        self.assertGreaterEqual(min(f[0] for f in frames), self.safe_left - 1e-6)
        self.assertEqual(frames[-1][2], 0.0)
        self.assertEqual(frames[-1][6], 'idle')

        # Pressing inward key from left edge immediately walks right
        self.ctrl.keys = {'right'}
        frames = self.step_many(0.5)
        self.assertGreater(frames[-1][0], self.safe_left + 10.0)
        self.assertEqual(frames[-1][6], 'walk-right')

    def test_airborne_throw_toward_corner_stays_within_visible_screen_bounds(self):
        b = self.ctrl.physics.body
        b.x = self.safe_right - 10
        b.y = 300
        b.support = None
        b.dragging = False
        self.ctrl.physics.release(900.0, -700.0)
        frames = self.step_many(1.2)
        self.assertLessEqual(max(f[0] for f in frames), self.safe_right + 0.5)
        self.assertGreaterEqual(min(f[1] for f in frames), self.screen.availableGeometry().top() + 8 - 0.5)

    def test_contiguous_dual_monitors_merge_seam_and_block_outer_edges(self):
        s1 = FakeScreen('LEFT', QRect(0, 0, 1920, 1040))
        s2 = FakeScreen('RIGHT', QRect(1920, 0, 1920, 1040))
        self.ctrl.scenes = [s1, s2]
        lo, hi = self.ctrl._screen_walk_bounds(1915, 1000)
        self.assertEqual(lo, 192.0)
        self.assertEqual(hi, 3839 - 192.0)
        self.assertTrue(self.ctrl._walk_inside(1920, 1000))
        self.assertFalse(self.ctrl._walk_inside(100, 1000))
        self.assertFalse(self.ctrl._walk_inside(3800, 1000))


class MovementFrequencyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        qt_application()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='move-freq-')
        self.addCleanup(self.tmp.cleanup)
        self.settings_path = Path(self.tmp.name) / 'settings.json'

    def test_store_validation_and_legacy_wander_false_migration(self):
        self.settings_path.write_text(json.dumps({'wander': False}), encoding='utf-8')
        s = Store(self.settings_path)
        self.assertEqual(s['move_frequency'], 'off')
        self.assertFalse(s['wander'])

        self.settings_path.write_text(json.dumps({'move_frequency': 'bogus', 'wander': True}), encoding='utf-8')
        s2 = Store(self.settings_path)
        self.assertEqual(s2['move_frequency'], 'normal')

        self.settings_path.write_text(json.dumps({'move_frequency': 'low'}), encoding='utf-8')
        s3 = Store(self.settings_path)
        self.assertEqual(s3['move_frequency'], 'low')
        self.assertTrue(s3['wander'])

    def test_frequency_profiles_and_off_mode_never_walks_autonomously(self):
        off_p = MOVE_FREQUENCY_PROFILES['off']
        low_p = MOVE_FREQUENCY_PROFILES['low']
        norm_p = MOVE_FREQUENCY_PROFILES['normal']
        high_p = MOVE_FREQUENCY_PROFILES['high']
        self.assertEqual(off_p['walk_weight'], (0, 0))
        self.assertLess(low_p['walk_weight'][0], norm_p['walk_weight'][0])
        self.assertLess(norm_p['walk_weight'][0], high_p['walk_weight'][0])
        self.assertGreater(low_p['idle_interval'][0], norm_p['idle_interval'][0])
        self.assertGreater(norm_p['idle_interval'][0], high_p['idle_interval'][0])

        store = Store(self.settings_path)
        with patch('si_pet.controller.native.window_platforms', return_value=[]):
            ctrl = Controller(store, FakeSprites(scale=2.0))
        ctrl.action = 'walk'
        ctrl.set_move_frequency('off')
        self.assertEqual(ctrl.effective_move_frequency(), 'off')
        self.assertFalse(store['wander'])
        self.assertEqual(ctrl.action, 'idle')

        # 200 autonomous decisions in 'off' mode should never choose 'walk'
        for _ in range(200):
            ctrl.decision_at = 0
            ctrl.update(1 / 60)
            self.assertNotEqual(ctrl.action, 'walk')

    def test_panel_and_context_menu_sync_movement_frequency_and_wander(self):
        store = Store(self.settings_path)
        sprites = Sprites()
        with patch('si_pet.controller.native.window_platforms', return_value=[]):
            ctrl = Controller(store, sprites)
        pet = PetWindow(ctrl, lambda: None)
        pet.timer.stop()
        panel = Panel(ctrl, pet)
        panel.timer.stop()
        try:
            self.assertEqual(panel.move_freq_combo.count(), len(MOVE_FREQUENCY_OPTIONS))
            # Switch to 'low' from panel
            low_idx = panel.move_freq_combo.findData('low')
            self.assertGreaterEqual(low_idx, 0)
            panel.move_freq_combo.setCurrentIndex(low_idx)
            self.assertEqual(store['move_frequency'], 'low')
            self.assertTrue(store['wander'])

            # Switch to 'off' from pet context menu option
            pet.option('move_frequency', 'off')
            self.assertEqual(store['move_frequency'], 'off')
            self.assertFalse(store['wander'])
            self.assertEqual(panel.move_freq_combo.currentData(), 'off')
            self.assertFalse(panel.checks['wander'].isChecked())

            # Re-enable wander checkbox -> restores 'normal'
            panel.setting('wander', True)
            self.assertEqual(store['move_frequency'], 'normal')
            self.assertTrue(store['wander'])
            self.assertEqual(panel.move_freq_combo.currentData(), 'normal')

            # Verify right-click menu exposes the movement frequency submenu
            menu = pet.menu()
            modes_menu = next(a.menu() for a in menu.actions() if a.menu() and '模式' in a.text())
            freq_menu = next(a.menu() for a in modes_menu.actions() if a.menu() and '移动频率' in a.text())
            self.assertEqual([a.data() for a in freq_menu.actions()], [k for k, _ in MOVE_FREQUENCY_OPTIONS])
        finally:
            panel.close()
            pet.bubble.close()
            pet.close()


if __name__ == '__main__':
    unittest.main(verbosity=2)
