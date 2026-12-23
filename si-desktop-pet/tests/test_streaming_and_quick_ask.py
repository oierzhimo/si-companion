"""Unit tests for v2.5.0: SSE streaming, emotion/pose tags, sentence TTS queue,
WAV RMS envelope, VoiceEngine barge-in interrupt, Bubble speaking visualizer,
and QuickAskBar.
"""
import io
import json
import os
import struct
import sys
import tempfile
import threading
import time
import unittest
import wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

from si_pet.streaming import (
    SentenceChunker,
    extract_stream_tags,
    stream_chat_reply,
)
from si_pet.voice import SentenceVoiceStreamer, wav_duration_and_envelope


def _make_wav_bytes(duration_sec: float = 0.25, rate: int = 16000, amp: int = 8000) -> bytes:
    buf = io.BytesIO()
    nframes = int(rate * duration_sec)
    with wave.open(buf, 'wb') as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        frames = struct.pack('<' + 'h' * nframes, *([amp, -amp] * (nframes // 2)))
        w.writeframes(frames)
    return buf.getvalue()


class TestStreamingProtocol(unittest.TestCase):
    def test_extract_stream_tags_and_hide_incomplete_tail(self):
        clean, mood, pose = extract_stream_tags('[mood:blush][pose:wave]咳，才不是专门等你的。')
        self.assertEqual(clean, '咳，才不是专门等你的。')
        self.assertEqual(mood, 'blush')
        self.assertEqual(pose, 'wave')

        partial_clean, _, _ = extract_stream_tags('[mood:hap', final=False)
        self.assertEqual(partial_clean, '')

        mid_clean, mid_mood, _ = extract_stream_tags('[mood:happy]正在写[pos', final=False)
        self.assertEqual(mid_clean, '正在写')
        self.assertEqual(mid_mood, 'happy')

    def test_sentence_chunker_merges_short_and_splits_natural_clauses(self):
        chunker = SentenceChunker(min_chars=6, soft_max_chars=40)
        self.assertEqual(chunker.feed('嗯。'), [])
        chunks = chunker.feed('茶刚泡好，别盯着屏幕发呆了。快歇会儿！')
        self.assertEqual(len(chunks), 1)
        self.assertIn('茶刚泡好', chunks[0])
        rem = chunker.flush()
        self.assertEqual(rem, ['快歇会儿！'])

    def test_real_sse_stream_and_json_fallback(self):
        mode = ['sse']

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                _ = self.rfile.read(int(self.headers.get('Content-Length', 0)))
                if mode[0] == 'sse':
                    self.send_response(200)
                    self.send_header('Content-Type', 'text/event-stream; charset=utf-8')
                    self.end_headers()
                    parts = [
                        '[mood:blush]',
                        '[pose:wave]',
                        '管理员，',
                        '茶已经温好了。',
                        '忙完这段记得喝一口！',
                    ]
                    for piece in parts:
                        line = 'data: ' + json.dumps({'choices': [{'delta': {'content': piece}}]}, ensure_ascii=False) + '\n\n'
                        self.wfile.write(line.encode('utf-8'))
                        self.wfile.flush()
                    self.wfile.write(b'data: [DONE]\n\n')
                    self.wfile.flush()
                else:
                    body = json.dumps(
                        {'choices': [{'message': {'content': '[mood:thinking]让我先理一理头绪。'}}]},
                        ensure_ascii=False,
                    ).encode('utf-8')
                    self.send_response(200)
                    self.send_header('Content-Type', 'application/json')
                    self.end_headers()
                    self.wfile.write(body)

        server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            endpoint = f'http://127.0.0.1:{server.server_port}/v1'
            deltas, sentences, tags = [], [], []
            reply = stream_chat_reply(
                endpoint,
                'test-model',
                [{'role': 'user', 'content': '你好'}],
                on_delta=deltas.append,
                on_sentence=sentences.append,
                on_tag=lambda m, p: tags.append((m, p)),
            )
            self.assertEqual(reply, '管理员，茶已经温好了。忙完这段记得喝一口！')
            self.assertTrue(any(m == 'blush' and p == 'wave' for m, p in tags))
            self.assertGreaterEqual(len(deltas), 2)
            self.assertGreaterEqual(len(sentences), 2)

            mode[0] = 'json'
            tags2 = []
            reply2 = stream_chat_reply(
                endpoint,
                'test-model',
                [{'role': 'user', 'content': '你好'}],
                on_tag=lambda m, p: tags2.append((m, p)),
            )
            self.assertEqual(reply2, '让我先理一理头绪。')
            self.assertEqual(tags2[-1][0], 'thinking')
        finally:
            server.shutdown()
            server.server_close()


class TestVoiceEnvelopeAndStreamer(unittest.TestCase):
    def test_wav_duration_and_envelope(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / 'tone.wav'
            p.write_bytes(_make_wav_bytes(0.30, amp=9000))
            dur, env = wav_duration_and_envelope(p, step_ms=60)
            self.assertAlmostEqual(dur, 0.30, delta=0.05)
            self.assertGreaterEqual(len(env), 4)
            self.assertTrue(all(0.0 < v <= 1.0 for v in env))

    def test_sentence_voice_streamer_interrupt(self):
        synth_calls = []

        def fake_synth(text, profile_id='06332768'):
            synth_calls.append(text)
            return _make_wav_bytes(0.15)

        streamer = SentenceVoiceStreamer(
            synthesize_fn=fake_synth,
            allowed_fn=lambda: False,  # no real audio playback in CI/offscreen
        )
        streamer.push('第一句测试。')
        streamer.push('第二句测试。')
        streamer.finish()
        time.sleep(0.15)
        streamer.interrupt()
        self.assertGreaterEqual(len(synth_calls), 1)
        self.assertTrue(streamer.produced_any)


class TestQuickAskAndBubbleUI(unittest.TestCase):
    def test_quick_ask_bar_and_bubble_speaking_level(self):
        try:
            from PySide6.QtWidgets import QApplication
            from si_pet.controller import Controller
            from si_pet.pet_window import PetWindow
            from si_pet.quick_ask import QuickAskBar
            from si_pet.sprites import Sprites
            from si_pet.storage import Store
        except ImportError:
            self.skipTest('PySide6 not installed')

        app = QApplication.instance() or QApplication(['test', '-platform', 'offscreen'])
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            store = Store(root / 'settings.json')
            ctrl = Controller(store, Sprites())
            pet = PetWindow(ctrl, lambda: None)
            pet.timer.stop()
            bar = QuickAskBar(pet, ctrl, root)
            bar.toggle()
            app.processEvents()
            self.assertTrue(bar.isVisible())

            pet.bubble.speak('流式回复测试中', pet, mood_override='blush', hold_ms=6000)
            pet.bubble.set_speaking_level(0.75)
            app.processEvents()
            pix = pet.bubble.grab()
            self.assertFalse(pix.isNull())

            bar.toggle()
            self.assertFalse(bar.isVisible())
            pet.bubble.hide()
            bar.close()
            pet.close()


if __name__ == '__main__':
    unittest.main()
