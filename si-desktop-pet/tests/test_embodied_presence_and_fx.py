import datetime
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from PySide6.QtCore import QRect
from PySide6.QtGui import QImage, QPainter
from PySide6.QtWidgets import QApplication

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / 'src'
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from si_pet.bond import set_runtime_api_key
from si_pet.controller import Controller
from si_pet.interactions import TouchInteractionTracker
from si_pet.pet_fx import PetFxEngine
from si_pet.pet_window import PetWindow
from si_pet.quick_ask import QuickAskBar
from si_pet.sprites import Sprites
from si_pet.storage import Store
from si_pet import native


class EmbodiedPresenceAndFxTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.store = Store(self.root / 'settings.json')
        self.sprites = Sprites()
        self.ctrl = Controller(self.store, self.sprites)
        self.pet = PetWindow(self.ctrl, lambda: None)
        self.pet.timer.stop()

    def tearDown(self):
        self.pet.bubble.hide()
        self.pet.hide()
        self.pet.close()
        set_runtime_api_key('deepseek', '')
        self.tmp.cleanup()

    def test_pet_fx_engine_emits_steps_and_paints_cleanly(self):
        fx = PetFxEngine()
        fx.emit_petals(6)
        fx.emit_alert('!')
        self.assertGreaterEqual(len(fx.particles), 7)

        for _ in range(10):
            fx.step(0.16, sleeping=True, thinking=True, mood=90.0)
        self.assertTrue(any(p.kind == 'sleep_z' for p in fx.particles))

        img = QImage(384, 416, QImage.Format.Format_ARGB32)
        img.fill(0)
        p = QPainter(img)
        fx.paint(p, 384, 416, 2.0)
        p.end()
        # Verify pixels were actually drawn
        raw = bytes(img.constBits())
        self.assertTrue(any(b != 0 for b in raw))

        # Expire particles
        for _ in range(30):
            fx.step(0.15, sleeping=False, thinking=False)
        self.assertEqual(len(fx.particles), 0)

    def test_hover_stroke_rejects_single_pass_and_triggers_on_petting_reversals(self):
        tracker = TouchInteractionTracker()
        mrect = QRect(40, 20, 300, 360)

        # Single monotonic pass across head should NOT trigger
        res = None
        for i, x in enumerate((140, 165, 190, 215, 240)):
            res = tracker.update_hover_stroke(x, 60, 2.0, mrect, now_mono=10.0 + i * 0.1)
            self.assertIsNone(res)

        # Smooth back-and-forth petting strokes over crown triggers once, then respects cooldown
        xs = (150, 195, 150, 195, 150, 195)
        triggered = []
        for i, x in enumerate(xs):
            r = tracker.update_hover_stroke(x, 55, 2.0, mrect, now_mono=20.0 + i * 0.18)
            if r is not None:
                triggered.append(r)
        self.assertEqual(len(triggered), 1)
        self.assertEqual(triggered[0].mood, 'blush')

        # Immediately repeating within cooldown does not re-trigger
        for i, x in enumerate(xs):
            r = tracker.update_hover_stroke(x, 55, 2.0, mrect, now_mono=22.0 + i * 0.15)
            self.assertIsNone(r)

    def test_user_idle_seconds_is_non_negative_float(self):
        val = native.user_idle_seconds()
        self.assertIsInstance(val, float)
        self.assertGreaterEqual(val, 0.0)

    def test_startup_greeting_and_afk_reunion_and_flow_deferral(self):
        self.store['user_nickname'] = '阿明'
        self.ctrl._startup_first_meet = False
        self.ctrl._startup_absence_hours = 60.0
        line = self.ctrl.startup_greeting(now_dt=datetime.datetime(2026, 12, 23, 9, 0))
        self.assertIsNotNone(line)
        self.assertIn('阿明', line)
        self.assertEqual(self.ctrl.last_proactive_utterance, line)

        # AFK transition: idle >= 900s -> returns < 5s triggers warm reunion
        spoken = []
        self.ctrl.speech.connect(spoken.append)
        self.ctrl._idle_check_at = 0.0
        self.ctrl._afk_greet_cooldown_until = 0.0
        with patch('si_pet.controller.native.user_idle_seconds', return_value=1200.0):
            self.ctrl.update(0.016)
        self.assertTrue(self.ctrl._was_afk)

        self.ctrl._idle_check_at = 0.0
        self.ctrl.last_speech = 0.0
        with patch('si_pet.controller.native.user_idle_seconds', return_value=1.0):
            self.ctrl.update(0.016)
        self.assertFalse(self.ctrl._was_afk)
        self.assertTrue(any('阿明' in s for s in spoken))

        # Flow protection defers ordinary check_in while user actively types (idle < 5s)
        now_m = time.monotonic()
        self.ctrl.next_check_in = now_m - 1.0
        self.ctrl._flow_deferrals = 0
        with patch('si_pet.controller.native.user_idle_seconds', return_value=1.0):
            self.ctrl.update(0.016)
        self.assertEqual(self.ctrl._flow_deferrals, 1)
        self.assertGreater(self.ctrl.next_check_in, now_m + 60.0)

    def test_quick_ask_shows_proactive_context_and_uses_runtime_api_key(self):
        self.ctrl.last_proactive_utterance = '写代码盯这么久了，进展顺不顺？'
        self.ctrl.last_proactive_at = time.monotonic()
        bar = QuickAskBar(self.pet, self.ctrl, self.root)
        try:
            bar.toggle()
            self.assertIn('接祀刚才的话', bar.status_lbl.text())
            self.assertIn('写代码盯这么久', bar.status_lbl.text())

            # Runtime API key bridge works for DeepSeek without failing key check
            set_runtime_api_key('deepseek', 'sk-shared-key-test')
            session = bar._load_session()
            session.provider = 'deepseek'
            session.endpoint = 'https://api.deepseek.com/v1'
            session.model = 'deepseek-chat'
            session.save()
            bar.input.setText('刚修完一个大 bug')
            with patch('si_pet.quick_ask.threading.Thread') as mock_thread:
                bar.submit()
                self.assertTrue(mock_thread.called)
                self.assertTrue(self.ctrl.is_thinking)
            bar.cancel()
            self.assertFalse(self.ctrl.is_thinking)
        finally:
            bar.close()


if __name__ == '__main__':
    unittest.main()
