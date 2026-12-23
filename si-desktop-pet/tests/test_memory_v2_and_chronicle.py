import io
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

from PySide6.QtWidgets import QApplication

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / 'src'
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from si_pet.bond import SNACKS
from si_pet.context_sense import try_generate_ai_check_in
from si_pet.controller import Controller
from si_pet.memory import (
    CATEGORY_LABELS,
    MemoryStore,
    classify_user_emotion,
    extract_memories_from_turn,
    extract_nickname_from_text,
    format_recall_line,
)
from si_pet.panel import Panel
from si_pet.pet_window import PetWindow
from si_pet.sprites import Sprites
from si_pet.storage import Store


class MemoryV2AndChronicleTests(unittest.TestCase):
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
        self.panel = Panel(self.ctrl, self.pet)
        self.panel.timer.stop()

    def tearDown(self):
        self.panel.close()
        self.pet.bubble.hide()
        self.pet.hide()
        self.pet.close()
        self.tmp.cleanup()

    def test_episode_extraction_nickname_and_emotion_classification(self):
        self.assertIn('episode', CATEGORY_LABELS)
        facts = extract_memories_from_turn('我今天好累而且有点感冒，还在做一个叫终末地桌宠的项目')
        cats = {c for _, c, _ in facts}
        self.assertIn('episode', cats)
        self.assertIn('goal', cats)

        self.assertEqual(extract_nickname_from_text('以后叫我阿舟吧'), '阿舟')
        self.assertIsNone(extract_nickname_from_text('你叫我什么？'))
        self.assertEqual(classify_user_emotion('今天好累，头疼得厉害'), 'tired_sad')
        self.assertEqual(classify_user_emotion('太棒了，终于搞定了！'), 'happy_proud')
        self.assertEqual(classify_user_emotion('明天九点开会'), 'neutral')

    def test_legacy_db_schema_migration_and_recall_rotation(self):
        db_path = self.root / 'legacy_memory.db'
        # Create old v2.6 schema WITHOUT last_recalled_at column
        conn = sqlite3.connect(str(db_path))
        conn.execute(
            '''
            CREATE TABLE memories (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                category TEXT NOT NULL DEFAULT 'life',
                fact TEXT NOT NULL UNIQUE,
                keywords TEXT NOT NULL DEFAULT '',
                salience REAL NOT NULL DEFAULT 1.0,
                pinned INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                last_used_at TEXT NOT NULL
            )
            '''
        )
        conn.execute(
            "INSERT INTO memories (category, fact, keywords, salience, pinned, created_at, last_used_at) "
            "VALUES ('goal', '复习线性代数', '线性', 1.6, 1, '2026-12-20 10:00:00', '2026-12-20 10:00:00')"
        )
        conn.execute(
            "INSERT INTO memories (category, fact, keywords, salience, pinned, created_at, last_used_at) "
            "VALUES ('episode', '今天有点感冒', '感冒', 1.5, 0, '2026-12-21 10:00:00', '2026-12-21 10:00:00')"
        )
        conn.commit()
        conn.close()

        ms = MemoryStore(db_path)
        first = ms.pick_recall_candidate()
        second = ms.pick_recall_candidate()
        self.assertIsNotNone(first)
        self.assertIsNotNone(second)
        self.assertNotEqual(first['id'], second['id'], 'Recall must rotate across memories instead of repeating #1')

        line_ep = format_recall_line({'category': 'episode', 'fact': '今天有点感冒'}, nickname='阿舟')
        self.assertIn('阿舟', line_ep)
        self.assertIn('缓过来', line_ep)

    def test_chat_turn_syncs_nickname_and_emotional_ripple(self):
        self.ctrl._last_chat_reward_at = 0.0
        self.store['mood'] = 80.0
        self.ctrl.on_chat_turn_completed('以后叫我小舟吧，今天考试通过了好开心！', '恭喜你呀')
        self.assertEqual(self.store['user_nickname'], '小舟')
        self.assertEqual(self.ctrl.effective_nickname(), '小舟')
        self.assertGreaterEqual(self.store['mood'], 84.0)

    def test_hybrid_ai_check_in_mocked_and_offline_fallback(self):
        # Without multimodal_conversation.json -> clean None fallback
        self.assertIsNone(try_generate_ai_check_in(self.root, self.store, self.ctrl))

        # Write local session config and mock urllib opener
        (self.root / 'multimodal_conversation.json').write_text(
            json.dumps({
                'provider': 'local',
                'endpoint': 'http://127.0.0.1:11434/v1',
                'model': 'si-qwen2.5:latest',
                'turns': [],
            }),
            encoding='utf-8',
        )

        class _FakeResp:
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def read(self, _n=65536):
                return json.dumps({
                    'choices': [{'message': {'content': '[mood:happy][pose:wave]桌边的热茶刚泡好，忙完这段记得喝一口呀。'}}]
                }).encode('utf-8')

        class _FakeOpener:
            def open(self, req, timeout=4.5):
                return _FakeResp()

        with patch('si_pet.conversation._opener', return_value=_FakeOpener()):
            res = try_generate_ai_check_in(self.root, self.store, self.ctrl, memory_fact='复习线性代数', fg_category='coding')
        self.assertIsNotNone(res)
        line, pose = res
        self.assertIn('热茶', line)
        self.assertNotIn('[mood:', line)
        self.assertEqual(pose, 'wave')

        # Respect opt-out toggle
        self.store['proactive_ai_chat'] = False
        self.assertIsNone(try_generate_ai_check_in(self.root, self.store, self.ctrl))

    def test_panel_bond_strip_snacks_nickname_and_chronicle_ui(self):
        self.store['affinity'] = 120
        self.store['companion_streak_days'] = 5
        self.store['today_seconds'] = 1800.0
        self.panel.refresh()

        # Preserve strict numeric stat_labels[0] contract!
        self.assertEqual(self.panel.stat_labels[0].text(), '120')
        self.assertIn('Lv.3 墨韵知交', self.panel.bond_badge.text())
        self.assertIn('精力', self.panel.activity_text.text())
        self.assertEqual(len(self.panel.snack_menu.actions()), len(SNACKS))
        self.assertIn('连续相伴 5 天', self.panel.chronicle_summary.text())
        self.assertIn('今日共伴 30 分钟', self.panel.chronicle_summary.text())

        # Nickname edit saves cleanly
        self.panel.nickname_edit.setText('小墨')
        self.panel._apply_nickname_edit()
        self.assertEqual(self.store['user_nickname'], '小墨')
        self.assertIn('pet_fx_enabled', self.panel.checks)
        self.assertIn('proactive_ai_chat', self.panel.checks)


if __name__ == '__main__':
    unittest.main()
