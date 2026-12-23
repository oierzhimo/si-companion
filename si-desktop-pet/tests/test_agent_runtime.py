"""Unit tests for Si v2.4.0 Agent tools (L1-L4), zero-MCP 4-target slave bridge,
ReAct runtime, and unified Chat / Task UI mode switching.
"""
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import MagicMock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

from si_pet.agent_runtime import AgentRuntime, AgentStep, parse_fallback_tool_call
from si_pet.agent_slaves import (
    ALLOWED_SLAVE_AGENTS,
    AgyBackgroundSlave,
    DesktopAgentUiaSlave,
    SlaveManager,
)
from si_pet.agent_tools import (
    AgentConfig,
    ToolContext,
    build_default_registry,
    load_agent_config,
    resolve_whitelisted_path,
    save_agent_config,
    tick_reminders,
)


class FakeCtrl:
    def __init__(self):
        self.performed = []
        self.said = []
        self.docked = False
        self.quiet = False
        self.move_freq = 'normal'
        self.focus_end = None
        self.store = {'focus_minutes': 25}

    def perform(self, action, announce=True):
        self.performed.append((action, announce))

    def say(self, text, force=False):
        self.said.append((text, force))

    def dock(self):
        self.docked = True

    def recover(self):
        self.docked = False

    def focus(self):
        self.focus_end = None if self.focus_end else time.monotonic() + 1500

    def set_quiet_mode(self, val):
        self.quiet = bool(val)

    def set_move_frequency(self, freq):
        self.move_freq = freq


class TestAgentToolsAndWhitelist(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.data_dir = Path(self.tmp.name) / 'data'
        self.data_dir.mkdir()
        self.outside_dir = Path(self.tmp.name) / 'outside'
        self.outside_dir.mkdir()
        self.config = AgentConfig(whitelist_dirs=[str(self.data_dir)])
        self.ctrl = FakeCtrl()
        self.clip_box = ['initial clip']
        self.ctx = ToolContext(
            data_dir=self.data_dir,
            config=self.config,
            ctrl=self.ctrl,
            clipboard_reader=lambda: self.clip_box[0],
            clipboard_writer=lambda t: self.clip_box.__setitem__(0, t),
        )
        self.reg = build_default_registry(include_slaves=True)

    def tearDown(self):
        self.tmp.cleanup()

    def test_config_roundtrip(self):
        save_agent_config(self.data_dir, self.config)
        loaded = load_agent_config(self.data_dir)
        self.assertEqual(loaded.whitelist_dirs, [str(self.data_dir)])

    def test_l1_pet_control_notes_reminders_clipboard_sysinfo(self):
        r1 = self.reg.get('pet_control').handler({'action': 'dock'}, self.ctx)
        self.assertTrue(r1['ok'])
        self.assertTrue(self.ctrl.docked)

        r2 = self.reg.get('notes_manage').handler({'action': 'add', 'content': '买青柠苦瓜火锅'}, self.ctx)
        self.assertTrue(r2['ok'])
        r3 = self.reg.get('notes_manage').handler({'action': 'search', 'query': '火锅'}, self.ctx)
        self.assertEqual(r3['count'], 1)

        r4 = self.reg.get('reminders_manage').handler(
            {'action': 'add', 'message': '喝水休息', 'delay_minutes': 0.01}, self.ctx
        )
        self.assertTrue(r4['ok'])
        due = tick_reminders(self.data_dir, self.ctrl, now_ts=time.time() + 120)
        self.assertEqual(len(due), 1)
        self.assertTrue(any('喝水休息' in msg for msg, _ in self.ctrl.said))

        r5 = self.reg.get('clipboard_write').handler({'text': 'Si Clipboard'}, self.ctx)
        self.assertTrue(r5['ok'])
        r6 = self.reg.get('clipboard_read').handler({}, self.ctx)
        self.assertEqual(r6['text'], 'Si Clipboard')

        r7 = self.reg.get('system_info').handler({}, self.ctx)
        self.assertTrue(r7['ok'])
        self.assertIn('local_time', r7)

    def test_whitelist_blocks_outside_and_traversal(self):
        secret = self.outside_dir / 'secret.txt'
        secret.write_text('top secret', encoding='utf-8')
        with self.assertRaises(PermissionError):
            resolve_whitelisted_path(str(secret), self.config.whitelist_dirs, self.data_dir)
        with self.assertRaises(PermissionError):
            resolve_whitelisted_path(str(self.data_dir / '..' / 'outside' / 'secret.txt'), self.config.whitelist_dirs, self.data_dir)

        res = self.reg.get('read_document').handler({'path': str(secret)}, self.ctx)
        self.assertFalse(res['ok'])
        self.assertIn('安全拦截', res['error'])

    def test_l2_and_l3_file_operations_inside_whitelist(self):
        target = self.data_dir / 'demo.md'
        w_res = self.reg.get('write_file').handler({'path': str(target), 'content': 'Hello Endfield'}, self.ctx)
        self.assertTrue(w_res['ok'])
        r_res = self.reg.get('read_document').handler({'path': str(target)}, self.ctx)
        self.assertTrue(r_res['ok'])
        self.assertIn('Hello Endfield', r_res['content'])

        s_res = self.reg.get('search_files').handler({'query': 'Endfield', 'search_content': True}, self.ctx)
        self.assertEqual(s_res['count'], 1)

        moved = self.data_dir / 'sub' / 'renamed.md'
        m_res = self.reg.get('move_or_rename_file').handler({'source': str(target), 'destination': str(moved)}, self.ctx)
        self.assertTrue(m_res['ok'])
        self.assertTrue(moved.exists())

    def test_l25_ssrf_and_l3_dangerous_shell_blocked(self):
        ssrf = self.reg.get('fetch_webpage').handler({'url': 'http://127.0.0.1:8000/secret'}, self.ctx)
        self.assertFalse(ssrf['ok'])
        self.assertIn('安全拦截', ssrf['error'])

        for bad_cmd in ('format c:', 'shutdown /s /t 0', 'rm -rf /', 'reg delete HKLM\\Software'):
            err = self.reg.preflight_check('run_shell_command', {'command': bad_cmd})
            self.assertIsNotNone(err, f'Expected block for {bad_cmd}')


class TestZeroMcpFourTargetSlaveBridge(unittest.TestCase):
    def test_strict_four_target_whitelist(self):
        self.assertEqual(ALLOWED_SLAVE_AGENTS, ('agy', 'workbuddy', 'gemini', 'gpt'))
        reg = build_default_registry(include_slaves=True)
        for bad in ('dsh', 'notepad', 'cmd', 'wechat', ''):
            self.assertIsNotNone(reg.preflight_check('ask_slave_agent', {'target': bad, 'prompt': 'hi'}))

        mgr = SlaveManager()
        blocked = mgr.ask('dsh', 'hello')
        self.assertFalse(blocked['ok'])
        self.assertIn('安全拦截', blocked['error'])

    def test_agy_background_and_desktop_uia_dispatch_mocked(self):
        agy_mock = MagicMock(spec=AgyBackgroundSlave)
        agy_mock.run.return_value = {'ok': True, 'target': 'agy', 'channel': 'conversation_service', 'reply': 'AGY_DONE'}
        uia_mock = MagicMock(spec=DesktopAgentUiaSlave)
        uia_mock.run.return_value = {'ok': True, 'target': 'gpt', 'channel': 'windows_uia', 'reply': 'GPT_DONE'}

        mgr = SlaveManager(agy_slave=agy_mock, uia_slave=uia_mock)
        r_agy = mgr.ask('agy', '帮我总结代码')
        self.assertTrue(r_agy['ok'])
        self.assertEqual(r_agy['reply'], 'AGY_DONE')
        agy_mock.run.assert_called_once()

        r_gpt = mgr.ask('gpt', '写一首诗')
        self.assertTrue(r_gpt['ok'])
        self.assertEqual(r_gpt['reply'], 'GPT_DONE')
        uia_mock.run.assert_called_once()


class TestAgentRuntimeLoop(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.data_dir = Path(self.tmp.name)
        self.config = AgentConfig(whitelist_dirs=[str(self.data_dir)])
        self.reg = build_default_registry(include_slaves=True)
        self.ctx = ToolContext(data_dir=self.data_dir, config=self.config, ctrl=FakeCtrl())

    def tearDown(self):
        self.tmp.cleanup()

    def test_native_tool_call_and_confirmation_deny_vs_allow(self):
        turns = [
            (
                '',
                [{
                    'id': 'call_1',
                    'type': 'function',
                    'function': {
                        'name': 'write_file',
                        'arguments': json.dumps({'path': str(self.data_dir / 'out.txt'), 'content': 'hello'}),
                    },
                }],
            ),
            ('已按你的决定处理完成。', []),
        ]
        idx = [0]

        def fake_llm(*_a, **_kw):
            res = turns[idx[0]]
            idx[0] += 1
            return res

        # 1) Denied by user
        poses = []
        rt = AgentRuntime(self.reg, self.ctx, llm_caller=fake_llm)
        res_deny = rt.run(
            'http://127.0.0.1:11434/v1', 'deepseek-chat',
            [{'role': 'user', 'content': '写个文件'}],
            on_confirm=lambda *_a: False,
            on_pose=poses.append,
        )
        self.assertTrue(res_deny.ok)
        self.assertEqual(res_deny.steps[0].status, 'denied')
        self.assertFalse((self.data_dir / 'out.txt').exists())
        self.assertIn('waiting', poses)

        # 2) Allowed by user
        idx[0] = 0
        res_allow = rt.run(
            'http://127.0.0.1:11434/v1', 'deepseek-chat',
            [{'role': 'user', 'content': '写个文件'}],
            on_confirm=lambda *_a: True,
        )
        self.assertTrue(res_allow.ok)
        self.assertEqual(res_allow.steps[0].status, 'ok')
        self.assertEqual((self.data_dir / 'out.txt').read_text(encoding='utf-8'), 'hello')

    def test_fallback_json_tool_call_for_small_local_models(self):
        parsed = parse_fallback_tool_call(
            '好的，我先看一下时间：\n```json\n{"tool": "system_info", "arguments": {}}\n```',
            {'system_info', 'notes_manage'},
        )
        self.assertIsNotNone(parsed)
        self.assertEqual(parsed['function']['name'], 'system_info')

        calls = [
            ('```json\n{"tool": "system_info", "arguments": {}}\n```', []),
            ('现在时间已经查好了。', []),
        ]
        i = [0]
        rt = AgentRuntime(self.reg, self.ctx, llm_caller=lambda *_a, **_kw: calls[i.__setitem__(0, i[0] + 1) or (i[0] - 1)])
        res = rt.run('http://127.0.0.1:11434/v1', 'si-qwen2.5-3b-lang-lora:latest', [{'role': 'user', 'content': '几点了'}])
        self.assertTrue(res.ok)
        self.assertEqual(len(res.steps), 1)
        self.assertEqual(res.steps[0].tool_name, 'system_info')

    def test_cancel_stops_runtime(self):
        rt = AgentRuntime(self.reg, self.ctx, llm_caller=lambda *_a, **_kw: ('never', []))
        res = rt.run(
            'http://127.0.0.1:11434/v1', 'deepseek-chat',
            [{'role': 'user', 'content': 'test'}],
            cancel_check=lambda: True,
        )
        self.assertFalse(res.ok)
        self.assertTrue(res.cancelled)


class TestChatTaskWorkspaceUI(unittest.TestCase):
    def test_chat_and_task_mode_switching(self):
        try:
            from PySide6.QtWidgets import QApplication
            from si_pet.chat_ui import MultimodalDialog
        except ImportError:
            self.skipTest('PySide6 not installed')
        app = QApplication.instance() or QApplication(['test', '-platform', 'offscreen'])
        with tempfile.TemporaryDirectory() as tmp:
            dlg = MultimodalDialog(FakeCtrl(), Path(tmp) / 'mm.json')
            self.assertEqual(dlg.mode, 'chat')
            self.assertEqual(dlg.windowTitle(), '和祀聊聊 · 多模态聊聊')
            self.assertFalse(dlg.trace_box.isVisible())

            dlg.set_mode('task')
            app.processEvents()
            self.assertEqual(dlg.mode, 'task')
            self.assertEqual(dlg.windowTitle(), '和祀协作 · Agent 任务模式')
            self.assertFalse(dlg.trace_box.isHidden())
            self.assertEqual(dlg.send.text(), '执行任务')

            dlg.active_generation = 0
            dlg._on_agent_step(0, AgentStep(1, 'system_info', 'L1', {}, 'ok', '2026-12-14 18:35', 12))
            self.assertIn('system_info', dlg.trace_browser.toPlainText())
            dlg.close()


if __name__ == '__main__':
    unittest.main()
