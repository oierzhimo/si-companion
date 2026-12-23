from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from PySide6.QtCore import QRect
from PySide6.QtGui import QRegion
from PySide6.QtWidgets import QApplication

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / 'src'
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from si_pet.controller import Controller
from si_pet.panel import Panel
from si_pet.pet_window import PetWindow, _USE_REGION_MASK
from si_pet.sprites import Sprites
from si_pet.storage import Store


class SmoothScaleResizeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name) / 'settings.json')
        self.sprites = Sprites()
        self.ctrl = Controller(self.store, self.sprites)
        self.pet = PetWindow(self.ctrl, lambda: None)
        self.pet.timer.stop()
        self.panel = Panel(self.ctrl, self.pet)
        self.panel.timer.stop()

    def tearDown(self):
        self.panel._scale_commit_timer.stop()
        self.panel.close()
        self.pet.bubble.hide()
        self.pet.hide()
        self.pet.close()
        self.tmp.cleanup()

    def test_apply_scale_moves_and_resizes_atomically_around_feet(self):
        floor = next(p for p in self.ctrl.physics.platforms if p.floor)
        b = self.ctrl.physics.body
        b.x = (floor.left + floor.right) / 2.0
        b.y = floor.top
        b.support = floor.key

        self.pet.apply_scale(1.0)
        self.store['scale'] = 1.0
        self.pet.apply_scale(1.0)

        for target_s in (2.5, 1.0, 2.75, 0.75):
            self.store['scale'] = target_s
            self.pet.apply_scale(target_s)
            self.assertEqual(self.pet.width(), round(192 * target_s))
            self.assertEqual(self.pet.height(), round(208 * target_s))
            self.assertEqual(self.pet.x(), round(b.x - 96 * target_s))
            self.assertEqual(self.pet.y(), round(b.y - 202 * target_s))
            if not _USE_REGION_MASK:
                self.assertTrue(self.pet.mask().isEmpty())

    def test_floor_grounded_pet_does_not_bounce_during_scale_sweep(self):
        floor = next(p for p in self.ctrl.physics.platforms if p.floor)
        screen = self.ctrl.scenes[0]
        g = screen.availableGeometry()
        b = self.ctrl.physics.body
        # Stand at right side near edge on the floor
        b.x = g.right() - 110.0
        b.y = floor.top
        b.support = floor.key

        sweep = [x / 100.0 for x in range(75, 301, 15)] + [x / 100.0 for x in range(300, 74, -15)]
        for s in sweep:
            self.store['scale'] = s
            self.pet.apply_scale(s)
            self.assertEqual(b.y, floor.top, f'Pet bounced off floor at scale={s}')
            self.assertLessEqual(b.x + 96 * s, g.right() - 7.5, f'Right edge clipped at scale={s}')
            self.assertGreaterEqual(b.x - 96 * s, g.left() + 7.5, f'Left edge clipped at scale={s}')

    def test_slider_drag_debounces_disk_save_and_commits_on_release(self):
        # Warm scale=1 mask cache (used by Panel.Preview)
        self.sprites.mask('idle', 0, 1.0)
        self.assertIn(('idle', 0, 1.0), self.sprites.mask_cache)

        with patch.object(self.store, 'save') as mock_save, \
             patch.object(self.ctrl, 'refresh_platforms') as mock_refresh:
            for val in range(100, 260, 8):
                self.panel._on_scale_slider_changed(val)
                self.assertEqual(self.pet.width(), round(192 * (val / 100.0)))
                self.sprites.pixmap('idle', 0, val / 100.0, 1.0)
                self.sprites.mask('idle', 0, val / 100.0)
            self.assertEqual(mock_save.call_count, 0)
            self.assertEqual(mock_refresh.call_count, 0)
            self.assertTrue(self.panel._scale_commit_timer.isActive())

            # Simulate releasing the slider
            self.panel.sliders['scale'].sliderReleased.emit()
            self.assertEqual(mock_save.call_count, 1)
            self.assertEqual(mock_refresh.call_count, 1)
            self.assertFalse(self.panel._scale_commit_timer.isActive())

        # scale=1 mask stays intact while intermediate drag scales are pruned
        self.assertIn(('idle', 0, 1.0), self.sprites.mask_cache)
        final_s = round(self.store['scale'], 2)
        for key in self.sprites.mask_cache.keys():
            self.assertIn(key[2], (1, 1.0, final_s))

    def test_paint_during_rapid_scale_produces_opaque_centered_sprite(self):
        floor = next(p for p in self.ctrl.physics.platforms if p.floor)
        b = self.ctrl.physics.body
        b.x = (floor.left + floor.right) / 2.0
        b.y = floor.top
        b.support = floor.key
        self.ctrl.state = 'idle'
        self.ctrl.idle_until = 0.0
        self.ctrl.idle_next = 1e9

        for s in (0.75, 1.43, 2.67, 3.0):
            self.store['scale'] = s
            self.pet.apply_scale(s)
            pix = self.pet.grab()
            self.assertFalse(pix.isNull())
            expected_w = round(192 * s)
            expected_h = round(208 * s)
            self.assertEqual(pix.width(), expected_w)
            self.assertEqual(pix.height(), expected_h)
            bounds = QRect(QRegion(pix.mask()).boundingRect())
            self.assertGreater(bounds.width(), expected_w * 0.45, f'Cropped horizontally at {s}x: {bounds}')
            self.assertGreater(bounds.height(), expected_h * 0.70, f'Cropped vertically at {s}x: {bounds}')
            # Sprite should be centered horizontally within canvas tolerance
            self.assertLess(abs(bounds.center().x() - expected_w / 2.0), expected_w * 0.12, f'Off-center at {s}x: {bounds}')


if __name__ == '__main__':
    unittest.main()
