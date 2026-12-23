"""Unit tests for v2.6.0: Offline SQLite long-term memory, heuristic fact extraction,
prompt injection, memory_manage agent tool, MemoryManagerDialog, and ContextCompanion.
"""
import datetime
import os
import sys
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

from si_pet.agent_tools import AgentConfig, ToolContext, build_default_registry
from si_pet.chat_backend import ChatSession
from si_pet.context_sense import ContextCompanion, classify_process_name, time_bucket
from si_pet.memory import (
    MemoryStore,
    auto_remember_turn,
    extract_memories_from_turn,
    open_memory_manager_dialog,
)


class TestMemoryStoreAndExtraction(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.store = MemoryStore(self.root / 'memory.db')

    def tearDown(self):
        self.tmp.cleanup()

    def test_crud_pin_and_retrieval_ranking(self):
        a = self.store.add_or_touch('我最近在备考线性代数期末考试', category='goal', salience=1.5)
        b = self.store.add_or_touch('我不吃香菜，但喜欢青柠火锅', category='preference', salience=1.4, pinned=True)
        c = self.store.add_or_touch('家里养了一只橘猫叫团子', category='life', salience=1.2)

        all_rows = self.store.list_all()
        self.assertEqual(len(all_rows), 3)
        self.assertEqual(all_rows[0]['id'], b['id'])  # pinned first

        top = self.store.retrieve('线性代数复习进度', limit=2)
        self.assertTrue(any('线性代数' in x['fact'] for x in top))

        self.assertTrue(self.store.update(c['id'], fact='家里养了一只胖橘猫叫团子', pinned=True))
        updated = [x for x in self.store.list_all() if x['id'] == c['id']][0]
        self.assertIn('胖橘猫', updated['fact'])
        self.assertTrue(updated['pinned'])

        self.assertTrue(self.store.delete(a['id']))
        self.assertEqual(len(self.store.list_all()), 2)

    def test_heuristic_extraction_and_chat_session_prompt_injection(self):
        facts = extract_memories_from_turn('记住我下周三要交算法实验报告，另外我不吃香菜。')
        self.assertGreaterEqual(len(facts), 1)
        self.assertEqual(extract_memories_from_turn('你今天开心吗？'), [])

        saved = auto_remember_turn(self.root, '我最近在学线性代数，而且我喜欢喝热乌龙茶。')
        self.assertGreaterEqual(len(saved), 1)

        session = ChatSession(self.root / 'multimodal_conversation.json')
        msgs = session.messages('今晚继续复习线性代数')
        self.assertEqual(msgs[0]['role'], 'system')
        self.assertIn('祀记得的关于管理员的事', msgs[0]['content'])
        self.assertIn('线性代数', msgs[0]['content'])

    def test_memory_manage_l1_tool(self):
        reg = build_default_registry(include_slaves=False)
        ctx = ToolContext(data_dir=self.root, config=AgentConfig(whitelist_dirs=[str(self.root)]))
        r1 = reg.get('memory_manage').handler(
            {'action': 'remember', 'fact': '以后叫我小墨', 'category': 'preference', 'pinned': True},
            ctx,
        )
        self.assertTrue(r1['ok'])
        r2 = reg.get('memory_manage').handler({'action': 'recall', 'query': '小墨'}, ctx)
        self.assertEqual(r2['count'], 1)
        r3 = reg.get('memory_manage').handler({'action': 'forget', 'id': r1['memory']['id']}, ctx)
        self.assertTrue(r3['ok'])

    def test_memory_manager_dialog_ui(self):
        try:
            from PySide6.QtWidgets import QApplication
        except ImportError:
            self.skipTest('PySide6 not installed')
        app = QApplication.instance() or QApplication(['test', '-platform', 'offscreen'])
        self.store.add_or_touch('我喜欢喝热茶', category='preference', pinned=True)
        dlg = open_memory_manager_dialog(self.root)
        self.assertEqual(dlg.list_widget.count(), 1)
        dlg.fact_input.setText('周末去看画展')
        dlg._on_add()
        app.processEvents()
        self.assertEqual(dlg.list_widget.count(), 2)
        dlg.close()


class TestContextCompanion(unittest.TestCase):
    def test_process_classification_and_time_buckets(self):
        self.assertEqual(classify_process_name(r'C:\Games\Endfield.exe'), 'endfield')
        self.assertEqual(classify_process_name(r'C:\Users\me\Code.exe'), 'coding')
        self.assertEqual(classify_process_name('Obsidian.exe'), 'writing_docs')
        self.assertEqual(classify_process_name('Photoshop.exe'), 'creative')
        self.assertEqual(classify_process_name('msedge.exe'), 'browsing')
        self.assertEqual(classify_process_name('explorer.exe'), 'idle')

        self.assertEqual(time_bucket(datetime.datetime(2026, 12, 19, 2, 15)), 'deep_night')
        self.assertEqual(time_bucket(datetime.datetime(2026, 12, 19, 8, 10)), 'morning')
        self.assertEqual(time_bucket(datetime.datetime(2026, 12, 19, 12, 30)), 'lunch')
        self.assertEqual(time_bucket(datetime.datetime(2026, 12, 19, 18, 20)), 'dinner')

    def test_context_companion_respects_toggle_game_exit_and_memory_callback(self):
        cc = ContextCompanion()
        self.assertIsNone(cc.pick_proactive_line({'context_awareness': False}, fg_category='coding'))

        # Active game -> silent
        self.assertIsNone(cc.pick_proactive_line({'context_awareness': True}, fg_category='endfield', now_mono=100.0))
        # Returned from Endfield -> warm welcome back
        ret = cc.pick_proactive_line(
            {'context_awareness': True},
            now_dt=datetime.datetime(2026, 12, 19, 15, 0),
            fg_category='idle',
            now_mono=200.0,
        )
        self.assertIsNotNone(ret)
        self.assertIn(ret[1], ('wave', 'sit', 'happy'))

        # Long coding streak (>= 70 min)
        cc2 = ContextCompanion()
        cc2.observe('coding', now_mono=0.0)
        res_code = cc2.pick_proactive_line(
            {'context_awareness': True},
            now_dt=datetime.datetime(2026, 12, 19, 15, 0),
            fg_category='coding',
            now_mono=75 * 60.0,
        )
        self.assertIsNotNone(res_code)

        # Memory callback
        with tempfile.TemporaryDirectory() as tmp:
            ms = MemoryStore(Path(tmp) / 'memory.db')
            ms.add_or_touch('下周准备线代考试', category='goal')
            cc3 = ContextCompanion()
            res_mem = cc3.pick_proactive_line(
                {'context_awareness': True},
                memory_store=ms,
                now_dt=datetime.datetime(2026, 12, 19, 15, 0),
                fg_category='idle',
                now_mono=100.0,
            )
            self.assertIsNotNone(res_mem)
            self.assertIn('下周准备线代考试', res_mem[0])


if __name__ == '__main__':
    unittest.main()
