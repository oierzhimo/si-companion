"""Unit tests for v2.7.0: Anatomical touch zones, 3-pat combo, drag lift/shake,
explicit screen capture, WinMM WAV builder + VoiceStudio STT client, and Task quick chips.
"""
import json
import os
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

from si_pet.agent_tools import build_default_registry
from si_pet.asr_input import AsrUnavailableError, build_wav_bytes, transcribe_wav_via_voicestudio
from si_pet.interactions import TouchInteractionTracker, classify_touch_zone


class TestTouchZonesAndDragGestures(unittest.TestCase):
    def test_classify_all_five_zones(self):
        class Rect:
            def left(self): return 20
            def top(self): return 10
            def width(self): return 100
            def height(self): return 200

        r = Rect()
        self.assertEqual(classify_touch_zone(35, 30, 1.0, r), 'horns')
        self.assertEqual(classify_touch_zone(105, 30, 1.0, r), 'horns')
        self.assertEqual(classify_touch_zone(70, 35, 1.0, r), 'head')
        self.assertEqual(classify_touch_zone(70, 80, 1.0, r), 'face')
        self.assertEqual(classify_touch_zone(70, 130, 1.0, r), 'wings_jade')
        self.assertEqual(classify_touch_zone(70, 185, 1.0, r), 'tail_hem')

    def test_three_pat_combo_and_drag_shake_lift(self):
        tracker = TouchInteractionTracker()
        r1 = tracker.react_zone('head', now_mono=10.0)
        r2 = tracker.react_zone('head', now_mono=12.0)
        r3 = tracker.react_zone('head', now_mono=14.0)
        self.assertEqual(r1.affinity_delta, 1)
        self.assertEqual(r2.affinity_delta, 1)
        self.assertEqual(r3.affinity_delta, 2)
        self.assertEqual(r3.mood, 'blush')

        # Shake detection (4 rapid reversals)
        tracker.reset_drag()
        hit = None
        xs = [100, 140, 100, 140, 100, 140, 100]
        for i, x in enumerate(xs):
            res = tracker.update_drag(x, now_mono=20.0 + i * 0.08)
            if res is not None:
                hit = res
                break
        self.assertIsNotNone(hit)
        self.assertEqual(hit.pose, 'failed')

        # Sustained lift detection (> 1.8s)
        tracker.reset_drag()
        self.assertIsNone(tracker.update_drag(200, now_mono=50.0))
        lift = tracker.update_drag(205, now_mono=52.2)
        self.assertIsNotNone(lift)
        self.assertEqual(lift.pose, 'jumping')


class TestAsrVoiceStudioClientAndScreenCapture(unittest.TestCase):
    def test_build_wav_and_transcribe_loopback_success_and_409(self):
        wav = build_wav_bytes(b'\x10\x02' * 2000, sample_rate=16000)
        self.assertTrue(wav.startswith(b'RIFF'))

        status_code = [200]
        seen_paths = []

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                seen_paths.append(self.path)
                _ = self.rfile.read(int(self.headers.get('Content-Length', 0)))
                self.send_response(status_code[0])
                self.send_header('Content-Type', 'application/json')
                self.end_headers()
                if status_code[0] == 200:
                    self.wfile.write(json.dumps({'text': '帮我设个十五分钟提醒'}, ensure_ascii=False).encode('utf-8'))
                else:
                    self.wfile.write(json.dumps({'detail': {'message': 'missing asr'}}).encode('utf-8'))

        srv = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            url = f'http://127.0.0.1:{srv.server_port}'
            text = transcribe_wav_via_voicestudio(wav, base_url=url)
            self.assertEqual(text, '帮我设个十五分钟提醒')
            self.assertEqual(seen_paths[-1], '/v1/audio/transcriptions')

            status_code[0] = 409
            with self.assertRaisesRegex(AsrUnavailableError, '离线听写模型'):
                transcribe_wav_via_voicestudio(wav, base_url=url)
        finally:
            srv.shutdown()
            srv.server_close()

        with self.assertRaises(AsrUnavailableError):
            transcribe_wav_via_voicestudio(wav, base_url='https://example.com')

    def test_capture_screen_tool_requires_confirmation_and_chat_ui_controls(self):
        reg = build_default_registry(include_slaves=True)
        spec = reg.get('capture_screen')
        self.assertIsNotNone(spec)
        self.assertTrue(spec.requires_confirmation)
        self.assertEqual(spec.risk_level, 'L3')

        try:
            from PySide6.QtWidgets import QApplication
            from si_pet.chat_ui import MultimodalDialog
            from si_pet.controller import Controller
            from si_pet.sprites import Sprites
            from si_pet.storage import Store
        except ImportError:
            self.skipTest('PySide6 not installed')

        app = QApplication.instance() or QApplication(['test', '-platform', 'offscreen'])
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ctrl = Controller(Store(root / 'settings.json'), Sprites())
            dlg = MultimodalDialog(ctrl, root / 'mm.json')
            self.assertTrue(hasattr(dlg, 'screen_capture_btn'))
            self.assertTrue(hasattr(dlg, 'mic_btn'))
            self.assertTrue(hasattr(dlg, 'memory_btn'))
            self.assertTrue(dlg.task_chips_host.isHidden())

            dlg.set_mode('task')
            app.processEvents()
            self.assertFalse(dlg.task_chips_host.isHidden())

            react = ctrl.touch_zone('horns')
            self.assertIsNotNone(react)
            self.assertEqual(react.mood, 'blush')
            dlg.close()


if __name__ == '__main__':
    unittest.main()
