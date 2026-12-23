from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image
from PySide6.QtWidgets import QApplication

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / 'src'
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from si_pet.controller import Controller
from si_pet.sprites import Sprites
from si_pet.storage import Store


class FlowWalkCalibrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name) / 'settings.json')
        self.sprites = Sprites()
        self.ctrl = Controller(self.store, self.sprites)

    def tearDown(self):
        self.tmp.cleanup()

    def test_walk_stride_scales_linearly_with_scale_and_has_floor(self):
        self.store['scale'] = 1.0
        self.assertAlmostEqual(self.ctrl.walk_stride(False), 112.0)
        self.assertAlmostEqual(self.ctrl.walk_stride(True), 148.0)

        self.store['scale'] = 2.0
        self.assertAlmostEqual(self.ctrl.walk_stride(False), 224.0)
        self.assertAlmostEqual(self.ctrl.walk_stride(True), 296.0)

        self.store['scale'] = 0.1
        self.assertAlmostEqual(self.ctrl.walk_stride(False), 28.0)
        self.assertAlmostEqual(self.ctrl.walk_stride(True), 28.0)

    def test_walk_frame_index_advances_count_frames_per_stride(self):
        self.store['scale'] = 1.0
        self.ctrl.state = 'walk-right'
        stride = self.ctrl.walk_stride(False)
        count = len(self.sprites.frames['walk-right'])
        self.assertEqual(count, 16)

        self.ctrl.walk_distance = 0.0
        self.assertEqual(self.ctrl.animation(), ('walk-right', 0))

        self.ctrl.walk_distance = stride / 16.0 + 1e-6
        self.assertEqual(self.ctrl.animation(), ('walk-right', 1))

        self.ctrl.walk_distance = stride
        self.assertEqual(self.ctrl.animation(), ('walk-right', 0))

    def test_walk_right_frames_0_and_8_alternate_in_lower_body(self):
        p0 = self.sprites.frames['walk-right'][0]
        p8 = self.sprites.frames['walk-right'][8]
        im0 = Image.open(p0).convert('RGBA')
        im8 = Image.open(p8).convert('RGBA')
        self.assertEqual(im0.size, (1536, 1664))
        self.assertEqual(im8.size, (1536, 1664))

        # Lower 40% of the canvas (legs and boots)
        box = (0, int(1664 * 0.60), 1536, 1664)
        c0 = im0.crop(box).resize((192, 84), Image.Resampling.BILINEAR).tobytes()
        c8 = im8.crop(box).resize((192, 84), Image.Resampling.BILINEAR).tobytes()
        mean_diff = sum(abs(a - b) for a, b in zip(c0, c8)) / len(c0)
        self.assertGreater(mean_diff, 4.0, f'Lower-body diff too small ({mean_diff:.2f}); legs may not alternate')

    def test_idle_fluid_loop_advances_across_32_frames(self):
        self.assertEqual(len(self.sprites.frames['idle']), 32)
        self.store['cursor_follow'] = False
        self.ctrl.state = 'idle'
        self.ctrl.state_started = 100.0
        self.ctrl.idle_until = 90.0
        self.ctrl.idle_next = 200.0

        seen = set()
        for step in range(16):
            with patch('si_pet.controller.time.monotonic', return_value=100.0 + step * 0.5):
                st, idx = self.ctrl.animation()
                self.assertEqual(st, 'idle')
                self.assertGreaterEqual(idx, 0)
                self.assertLess(idx, 32)
                seen.add(idx)
        self.assertGreaterEqual(len(seen), 10)


if __name__ == '__main__':
    unittest.main()
