"""Regression tests for Phase 6 2D RIFE frames & playback logic upgrades."""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PySide6.QtWidgets import QApplication

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / 'src') not in sys.path:
    sys.path.insert(0, str(ROOT / 'src'))

from si_pet.controller import Controller
from si_pet.pet_window import PetWindow
from si_pet.sprites import Sprites
from si_pet.storage import Store


class TestPhase6PlaybackUpgrades(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name) / 'settings.json')
        self.sprites = Sprites()
        self.ctrl = Controller(self.store, self.sprites)
        self.pet = PetWindow(self.ctrl, lambda: None)

    def tearDown(self):
        self.pet.timer.stop()
        self.pet.close()
        self.tmp.cleanup()

    def test_rife_16_frame_walk_and_run_cycles_loaded(self):
        for st in ('walk-right', 'walk-left', 'running-right', 'running-left'):
            self.assertEqual(len(self.sprites.frames[st]), 16, st)
        self.assertEqual(len(self.sprites.frames['waving']), 24, 'waving')
        for st in ('sitting', 'sleeping'):
            self.assertEqual(len(self.sprites.frames[st]), 7, st)
        self.assertEqual(len(self.sprites.frames['jumping']), 5)

    def test_jumping_binds_to_vertical_velocity_vy(self):
        b = self.ctrl.physics.body
        self.ctrl.state = 'jumping'
        b.support = None

        b.vy = -360.0
        self.assertEqual(self.ctrl.animation(), ('jumping', 1))

        b.vy = 20.0
        self.assertEqual(self.ctrl.animation(), ('jumping', 2))

        b.vy = 320.0
        self.assertEqual(self.ctrl.animation(), ('jumping', 3))

        b.support = 'floor:test'
        b.vy = 0.0
        with patch('si_pet.controller.time.monotonic', return_value=200.0):
            self.ctrl._land_until = 200.12
            self.assertEqual(self.ctrl.animation(), ('jumping', 4))
            self.ctrl._land_until = 199.0
            self.assertEqual(self.ctrl.animation(), ('jumping', 0))

    def test_waving_plays_full_24_frame_clip_and_holds_end(self):
        self.ctrl.state = 'waving'
        self.ctrl.state_started = 100.0
        total_ms = sum(self.sprites.durations['waving'])
        seq = []
        elapsed_ms = 0
        while elapsed_ms <= total_ms + 300:
            with patch('si_pet.controller.time.monotonic', return_value=100.0 + elapsed_ms / 1000.0):
                st, idx = self.ctrl.animation()
                self.assertEqual(st, 'waving')
                seq.append((elapsed_ms, idx))
            elapsed_ms += 45
        indices = [idx for _, idx in seq]
        self.assertEqual(indices[0], 0)
        self.assertIn(23, indices)
        for a, b in zip(indices, indices[1:]):
            self.assertLessEqual(a, b, f'Waving index regressed: {indices}')
        for ms, idx in seq:
            if ms >= total_ms:
                self.assertEqual(idx, 23, f'Expected hold at 23 after {total_ms}ms, got {idx} at {ms}ms')

    def test_high_speed_triggers_running_right_and_running_left(self):
        floor = next(p for p in self.ctrl.physics.platforms if p.floor)
        b = self.ctrl.physics.body
        b.x = (floor.left + floor.right) / 2
        b.y = floor.top
        b.support = floor.key

        b.vx = 240.0
        self.ctrl.update(0.0)
        self.assertEqual(self.ctrl.state, 'running-right')

        b.vx = -240.0
        self.ctrl.update(0.0)
        self.assertEqual(self.ctrl.state, 'running-left')

        # Normal walk speed stays walk-right
        b.vx = float(self.store['speed'])
        self.ctrl.update(0.0)
        self.assertEqual(self.ctrl.state, 'walk-right')


if __name__ == '__main__':
    unittest.main()
