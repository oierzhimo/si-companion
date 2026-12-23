import datetime
from pathlib import Path
import sys
import tempfile
import time
import unittest

from PySide6.QtWidgets import QApplication

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / 'src'
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from si_pet.bond import (
    BOND_STAGES,
    SNACKS,
    bond_progress,
    bond_stage_for,
    build_live_context_prompt,
    current_inner_activity,
    get_runtime_api_key,
    milestone_line,
    pick_snack_reaction,
    set_runtime_api_key,
    tick_vitality,
    update_daily_presence,
)
from si_pet.chat_backend import ChatSession
from si_pet.companion import Companion, format_nickname
from si_pet.controller import Controller
from si_pet.sprites import Sprites
from si_pet.storage import Store


class BondAndLivingStateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.store = Store(self.root / 'settings.json')
        self.sprites = Sprites()
        self.ctrl = Controller(self.store, self.sprites)

    def tearDown(self):
        self.tmp.cleanup()

    def test_five_bond_stages_and_progress_ratio(self):
        self.assertEqual(len(BOND_STAGES), 5)
        self.assertEqual(bond_stage_for(0).level, 1)
        self.assertEqual(bond_stage_for(30).level, 2)
        self.assertEqual(bond_stage_for(100).level, 3)
        self.assertEqual(bond_stage_for(250).level, 4)
        self.assertEqual(bond_stage_for(620).level, 5)

        st, ratio, label = bond_progress(65)
        self.assertEqual(st.level, 2)
        self.assertAlmostEqual(ratio, 35 / 70)
        self.assertIn('Lv.2 桌边熟客', label)
        self.assertIn('65/100', label)

        st5, ratio5, label5 = bond_progress(520)
        self.assertEqual(st5.level, 5)
        self.assertEqual(ratio5, 1.0)
        self.assertIn('MAX', label5)

    def test_bond_milestone_unlocks_and_announces_once(self):
        self.store['affinity'] = 29
        self.store['unlocked_bond_level'] = 1
        spoken = []
        self.ctrl.speech.connect(spoken.append)

        self.ctrl.pat()
        self.assertEqual(self.store['affinity'], 30)
        self.assertEqual(self.store['unlocked_bond_level'], 2)
        self.assertTrue(any('桌边' in s for s in spoken))
        self.assertTrue(any('Lv.2' in row['text'] for row in self.store['history']))

        # Second pat should not re-trigger Lv.2 milestone
        prev_count = len(spoken)
        self.ctrl.last_pat = 0
        self.ctrl.pat()
        self.assertEqual(len(spoken), prev_count + 1)

    def test_five_snacks_catalog_and_backwards_compatible_feed(self):
        self.assertEqual(len(SNACKS), 5)
        snack, line = pick_snack_reaction('bitter_hotpot', nickname='小舟')
        self.assertEqual(snack['id'], 'bitter_hotpot')
        self.assertIn('小舟', line)

        # 0-arg feed stays backward compatible
        self.ctrl.last_feed = 0
        self.ctrl.feed()
        self.assertEqual(self.store['snacks'], 1)
        self.assertEqual(self.store['affinity'], 3)

        # Specific snack applies snack affinity & energy
        self.ctrl.last_feed = 0
        self.store['energy'] = 60.0
        self.ctrl.feed('bitter_hotpot')
        self.assertEqual(self.store['snacks'], 2)
        self.assertEqual(self.store['affinity'], 7)
        self.assertAlmostEqual(self.store['energy'], 70.0)

    def test_vitality_sleep_recovery_and_late_night_drowsiness(self):
        self.store['energy'] = 50.0
        self.store['mood'] = 90.0
        tick_vitality(self.store, 600.0, now_dt=datetime.datetime(2026, 12, 23, 15, 0), state='sleeping')
        self.assertGreater(self.store['energy'], 65.0)

        self.store['energy'] = 70.0
        tick_vitality(self.store, 600.0, now_dt=datetime.datetime(2026, 12, 23, 2, 0), state='idle')
        self.assertLess(self.store['energy'], 68.0)

        act_sleep = current_inner_activity(datetime.datetime(2026, 12, 23, 14, 0), energy=60, mood=80, state='sleeping')
        self.assertIn('打盹', act_sleep)
        act_night = current_inner_activity(datetime.datetime(2026, 12, 23, 2, 30), energy=32, mood=80, state='idle')
        self.assertIn('困', act_night)

    def test_daily_streak_and_nickname_formatting(self):
        s = Store(self.root / 'streak.json')
        d1 = datetime.datetime(2026, 12, 20, 10, 0)
        _, first = update_daily_presence(s, now_dt=d1)
        self.assertTrue(first)
        self.assertEqual(s['companion_streak_days'], 1)

        d2 = datetime.datetime(2026, 12, 21, 9, 0)
        absence, first2 = update_daily_presence(s, now_dt=d2)
        self.assertFalse(first2)
        self.assertGreater(absence, 20.0)
        self.assertEqual(s['companion_streak_days'], 2)

        self.assertEqual(format_nickname('早呀，管理员。', '阿明'), '早呀，阿明。')
        comp = Companion()
        greet = comp.choose_greeting('morning', nickname='阿明', streak_days=4)
        self.assertIn('阿明', greet)
        self.assertIn('4', greet)
        self.assertIn('阿明', milestone_line(3, '阿明'))

    def test_live_context_prompt_and_chat_session_injection(self):
        self.store['user_nickname'] = '阿明'
        self.store['affinity'] = 120
        self.store['mood'] = 88
        self.store['energy'] = 77
        self.ctrl.last_proactive_utterance = '写代码盯这么久了，进展顺不顺？'
        self.ctrl.last_proactive_at = time.monotonic()

        block = build_live_context_prompt(
            self.store,
            self.ctrl,
            now_dt=datetime.datetime(2026, 12, 23, 10, 30),
        )
        self.assertIn('阿明', block)
        self.assertIn('Lv.3 墨韵知交', block)
        self.assertIn('写代码盯这么久了', block)

        session = ChatSession(self.root / 'mm.json')
        msgs = session.messages('刚修完那个 bug', live_context=block)
        self.assertIn('此刻桌面实时状态', msgs[0]['content'])
        self.assertIn('Lv.3 墨韵知交', msgs[0]['content'])

    def test_runtime_api_key_bridge_is_in_memory_only(self):
        set_runtime_api_key('deepseek', 'sk-demo-test-123')
        self.assertEqual(get_runtime_api_key('deepseek'), 'sk-demo-test-123')
        set_runtime_api_key('deepseek', '')
        self.assertEqual(get_runtime_api_key('deepseek'), '')


if __name__ == '__main__':
    unittest.main()
