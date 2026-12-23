"""Privacy-safe context-aware companionship sensor for Si.

Reads ONLY:
- Local clock (time-of-day bucket)
- Continuous desktop activity duration
- Foreground executable basename mapped strictly to a coarse activity category
  (``endfield``, ``coding``, ``writing_docs``, ``creative``, ``browsing``,
  ``gaming``, ``media_social``, ``idle``, ``general``)

Never takes screenshots in the background, never reads or persists raw window
titles or URLs, and can be toggled off at any time via ``store['context_awareness']``.
"""
from __future__ import annotations

import ctypes
import datetime
import os
import random
import sys
import time
from pathlib import Path
from typing import Any

from . import native

_CATEGORY_EXECUTABLES: dict[str, frozenset[str]] = {
    'endfield': frozenset(('endfield.exe', 'arknightsendfield.exe')),
    'coding': frozenset((
        'code.exe', 'antigravity.exe', 'cursor.exe', 'pycharm64.exe', 'idea64.exe',
        'devenv.exe', 'clion64.exe', 'webstorm64.exe', 'goland64.exe',
        'windowsterminal.exe', 'wt.exe', 'powershell.exe', 'pwsh.exe', 'nvim.exe',
    )),
    'writing_docs': frozenset((
        'winword.exe', 'wps.exe', 'obsidian.exe', 'notion.exe', 'typora.exe',
        'acrobat.exe', 'acrord32.exe', 'foxitpdfreader.exe', 'excel.exe', 'powerpnt.exe',
        'onenote.exe', 'zotero.exe',
    )),
    'creative': frozenset((
        'photoshop.exe', 'blender.exe', 'sai2.exe', 'clipstudiopaint.exe',
        'krita.exe', 'figma.exe', 'afterfx.exe', 'premiere.exe', 'aseprite.exe',
    )),
    'browsing': frozenset((
        'msedge.exe', 'chrome.exe', 'firefox.exe', 'arc.exe', 'brave.exe', 'vivaldi.exe',
    )),
    'media_social': frozenset((
        'qq.exe', 'wechat.exe', 'weixin.exe', 'discord.exe', 'telegram.exe',
        'cloudmusic.exe', 'qqmusic.exe', 'spotify.exe', 'potplayermini64.exe', 'bilibili.exe',
    )),
}

_SHELL_EXES = frozenset(('explorer.exe', 'searchhost.exe', 'shellexperiencehost.exe', 'startmenuexperiencehost.exe'))


def classify_process_name(exe_name: str) -> str:
    """Map an executable basename into a coarse privacy-safe activity category."""
    name = Path(str(exe_name or '')).name.strip().lower()
    if not name or name in _SHELL_EXES:
        return 'idle'
    for cat, exes in _CATEGORY_EXECUTABLES.items():
        if name in exes:
            return cat
    if name in getattr(native, 'BLOCKED_GAME_PROCESSES', frozenset()):
        return 'gaming'
    return 'general'


def detect_foreground_category() -> str:
    """Read ONLY the foreground executable basename on Windows and map to a coarse category."""
    if sys.platform != 'win32':
        return 'general'
    try:
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return 'idle'
        pid = ctypes.c_ulong(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if not pid.value or pid.value == os.getpid():
            return 'idle'
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value)
        if not handle:
            return 'general'
        try:
            buf_len = ctypes.c_ulong(512)
            buf = ctypes.create_unicode_buffer(512)
            ok = kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(buf_len))
            if not ok:
                return 'general'
            return classify_process_name(buf.value)
        finally:
            kernel32.CloseHandle(handle)
    except Exception:
        return 'general'


CONTEXT_LINES: dict[str, tuple[tuple[str, str], ...]] = {
    'endfield_return': (
        ('从塔卫二回来了？帝江号这边的热茶还温着，先歇口气吧。', 'wave'),
        ('刚才忙完协议的事了吧？先别急着切下一件事，坐我旁边缓两分钟。', 'sit'),
        ('回来啦，管理员。外头风沙大，桌面上这盏灯一直给你留着呢。', 'happy'),
    ),
    'game_return': (
        ('这一局打完啦？手腕转一转，顺便喝口水再继续。', 'wave'),
        ('战况怎么样？赢了算你厉害，没打顺也别上头，我陪你吹会儿风。', 'sit'),
        ('总算听见动静停下来了——刚怕吵你一直没出声，现在可以聊两句了吧？', 'special'),
    ),
    'deep_night': (
        ('都后半夜了还亮着屏……咳，我可不是管你，只是熬太晚明天头会疼的。', 'review'),
        ('凌晨这会儿连墨都容易干，你也别硬扛啦，早点去睡好不好？', 'sit'),
        ('再不合眼，天都要亮了。把眼前这一小步收个尾，咱们今天就到这儿吧。', 'sleep'),
    ),
    'late_night': (
        ('夜深了，手边的水杯空了没有？别一忙起来就把时间忘了。', 'sit'),
        ('外头已经彻底静下来了，你要是困了就说一声，不用硬撑。', 'review'),
    ),
    'morning': (
        ('早呀，管理员。今天打算先动哪一笔？我把桌边收拾好了，陪你开个好头。', 'wave'),
        ('晨光刚落到窗台上，睡得还好吗？不急，先喝口温水醒醒神。', 'happy'),
    ),
    'lunch': (
        ('差不多到午饭点了——就算手头正顺，也别拿空肚子硬顶呀。', 'wave'),
        ('中午记得好好吃口热乎的。你要是懒得想吃什么，我倒是可以推荐青柠苦瓜火锅……咳，开玩笑的。', 'special'),
    ),
    'dinner': (
        ('傍晚啦，今天忙到现在辛苦了。晚饭想好着落了吗？', 'wave'),
        ('天色沉下来了，先放一放手头的活，去吃顿踏实饭吧。', 'sit'),
    ),
    'coding_streak': (
        ('写代码盯这么久了，眼神都快粘在行号上了——起来倒杯水，顺便让脑子松半拍。', 'review'),
        ('逻辑越绕的时候越容易钻牛角尖，站起来走两步，没准回来一眼就看出毛病了。', 'special'),
        ('键盘敲得这么密，进展顺不顺？要卡壳了随时点我一下，我陪你一起拆。', 'wave'),
    ),
    'writing_streak': (
        ('看资料写文档这么久，脖子发紧了吧？抬头望两秒远处，我帮你看着桌面。', 'sit'),
        ('伏案太久可不行，连我画长卷都得时不时停笔洗砚呢。歇三分钟再继续？', 'review'),
    ),
    'creative': (
        ('也在琢磨创作呀？手感顺的时候最难得，我在旁边静静陪你，不打断灵感。', 'special'),
        ('构图卡住的话别急着擦，退远半步看看整体，有时候留白比添笔更妙。', 'review'),
    ),
    'browsing': (
        ('逛累了的话记得回来找我聊两句，我可一直在这儿守着呢。', 'wave'),
        ('看见什么有意思的新鲜事没有？有好玩儿的也分我听听。', 'special'),
    ),
}


def time_bucket(dt: datetime.datetime) -> str:
    h, m = dt.hour, dt.minute
    hm = h * 60 + m
    if 30 <= hm < 5 * 60:
        return 'deep_night'
    if hm >= 22 * 60 + 30 or hm < 30:
        return 'late_night'
    if 6 * 60 + 30 <= hm <= 9 * 60 + 30:
        return 'morning'
    if 11 * 60 + 45 <= hm <= 13 * 60 + 15:
        return 'lunch'
    if 17 * 60 + 45 <= hm <= 19 * 60 + 30:
        return 'dinner'
    return 'day'


class ContextCompanion:
    """Stateful, low-intrusion proactive companion driven by time, streaks, game exits, and memory."""

    def __init__(self, rng: random.Random | None = None):
        self.rng = rng or random.Random()
        self.session_started = time.monotonic()
        self._last_category = 'idle'
        self._streak_category = 'idle'
        self._streak_started = time.monotonic()
        self._in_game_kind: str | None = None
        self._cooldowns: dict[str, float] = {}
        self._last_line = ''

    def observe(self, fg_category: str | None = None, now_mono: float | None = None) -> str:
        now = time.monotonic() if now_mono is None else float(now_mono)
        cat = fg_category if fg_category is not None else detect_foreground_category()
        if cat in ('endfield', 'gaming'):
            self._in_game_kind = cat
        if cat != self._streak_category:
            self._streak_category = cat
            self._streak_started = now
        self._last_category = cat
        return cat

    def _ready(self, bucket: str, cooldown_sec: float, now_mono: float) -> bool:
        return now_mono >= self._cooldowns.get(bucket, 0.0)

    def _mark(self, bucket: str, cooldown_sec: float, now_mono: float) -> None:
        self._cooldowns[bucket] = now_mono + cooldown_sec

    def _choose_from(self, key: str) -> tuple[str, str]:
        choices = list(CONTEXT_LINES[key])
        if len(choices) > 1:
            choices = [c for c in choices if c[0] != self._last_line] or choices
        line, pose = self.rng.choice(choices)
        self._last_line = line
        return line, pose

    def pick_proactive_line(
        self,
        store: Any,
        *,
        memory_store: Any = None,
        now_dt: datetime.datetime | None = None,
        fg_category: str | None = None,
        now_mono: float | None = None,
        nickname: str = '',
        bond_level: int = 1,
    ) -> tuple[str, str] | None:
        """Return ``(line, suggested_pose)`` or ``None`` if no contextual check-in should fire."""
        if store is not None and hasattr(store, 'get') and not store.get('context_awareness', True):
            return None
        from .companion import format_nickname
        now_m = time.monotonic() if now_mono is None else float(now_mono)
        dt = now_dt or datetime.datetime.now()
        cat = self.observe(fg_category=fg_category, now_mono=now_m)
        nick = (nickname or (store.get('user_nickname', '') if store is not None and hasattr(store, 'get') else '') or '').strip()

        # Never interrupt active gaming
        if cat in ('endfield', 'gaming'):
            return None

        # 1. Just exited Endfield or another game -> warm welcome back!
        if self._in_game_kind is not None:
            ended = self._in_game_kind
            self._in_game_kind = None
            bucket = 'endfield_return' if ended == 'endfield' else 'game_return'
            if self._ready(bucket, 1800, now_m):
                self._mark(bucket, 1800, now_m)
                line, pose = self._choose_from(bucket)
                return format_nickname(line, nick), pose

        # 2. Deep-night or late-night care
        tb = time_bucket(dt)
        if tb == 'deep_night' and self._ready('deep_night', 2400, now_m):
            self._mark('deep_night', 2400, now_m)
            line, pose = self._choose_from('deep_night')
            return format_nickname(line, nick), pose
        if tb in ('morning', 'lunch', 'dinner', 'late_night') and self._ready(tb, 10800, now_m):
            self._mark(tb, 10800, now_m)
            line, pose = self._choose_from(tb)
            return format_nickname(line, nick), pose

        # 3. Sustained work/study streak (>= 70 min)
        streak_min = (now_m - self._streak_started) / 60.0
        if cat == 'coding' and streak_min >= 70 and self._ready('coding_streak', 3600, now_m):
            self._mark('coding_streak', 3600, now_m)
            line, pose = self._choose_from('coding_streak')
            return format_nickname(line, nick), pose
        if cat == 'writing_docs' and streak_min >= 70 and self._ready('writing_streak', 3600, now_m):
            self._mark('writing_streak', 3600, now_m)
            line, pose = self._choose_from('writing_streak')
            return format_nickname(line, nick), pose

        # 4. Occasional warm long-term memory callback (rotated)
        if memory_store is not None and self._ready('memory_callback', 5400, now_m):
            try:
                cand = memory_store.pick_recall_candidate()
            except Exception:
                cand = None
            if cand and isinstance(cand.get('fact'), str) and cand['fact'].strip():
                self._mark('memory_callback', 5400, now_m)
                from .memory import format_recall_line
                line = format_recall_line(cand, nickname=nick)
                self._last_line = line
                return line, 'wave'

        # 5. Light contextual companionship for creative/browsing
        if cat in ('creative', 'browsing') and self._ready(cat, 3600, now_m):
            self._mark(cat, 3600, now_m)
            line, pose = self._choose_from(cat)
            return format_nickname(line, nick), pose

        return None


def try_generate_ai_check_in(
    data_dir: Path,
    store: Any,
    ctrl: Any = None,
    *,
    memory_fact: str = '',
    fg_category: str = 'general',
    timeout: float = 4.5,
) -> tuple[str, str] | None:
    """Optionally ask the configured LLM for one brief spontaneous desktop remark.

    Strictly non-intrusive & privacy-safe:
    - Never sends screenshots, raw window titles, or URLs.
    - Hard timeout (default 4.5s) and returns ``None`` on any network/config error
      so callers seamlessly fall back to local bond-staged dialogue.
    """
    if store is not None and hasattr(store, 'get') and not store.get('proactive_ai_chat', True):
        return None
    sess_path = Path(data_dir) / 'multimodal_conversation.json'
    if not sess_path.is_file():
        return None
    try:
        import json
        import urllib.request
        from .bond import build_live_context_prompt, get_runtime_api_key
        from .conversation import (
            GENAI_DEFAULT_API_KEY,
            GENAI_DEFAULT_MODEL,
            PERSONA,
            PROVIDERS,
            _auth_headers,
            _opener,
            endpoint_for_provider,
        )
        from .streaming import extract_stream_tags

        data = json.loads(sess_path.read_text(encoding='utf-8'))
        provider = str(data.get('provider', 'local') or 'local')
        if provider not in PROVIDERS:
            provider = 'local'
        raw_ep = str(data.get('endpoint', '') or '')
        model = str(data.get('model', '') or (GENAI_DEFAULT_MODEL if provider == 'genai' else ''))
        if not raw_ep or not model:
            return None
        api_key = get_runtime_api_key(provider) or (GENAI_DEFAULT_API_KEY if provider == 'genai' else '')
        if provider == 'deepseek' and not api_key:
            return None

        base = endpoint_for_provider(provider, raw_ep)
        live_ctx = build_live_context_prompt(store, ctrl)
        cat_desc = {
            'coding': '对方正在写代码',
            'writing_docs': '对方正在写文档或看资料',
            'creative': '对方正在做设计或创作',
            'browsing': '对方正在浏览网页',
            'idle': '桌面比较安静',
        }.get(fg_category, '对方正在电脑前忙碌')
        mem_hint = f'；你突然想起对方之前提过「{memory_fact[:32]}」' if memory_fact else ''
        prompt = (
            f'此刻场景：{cat_desc}{mem_hint}。请以祀的口吻自发说一句 15~42 字的桌边轻聊或碎碎念'
            '（可自然带出你此刻在画画/喝茶/小憩的小状态，轻松亲切、不催促不打扰）。'
            '开头可附 [mood:happy/blush/thinking/neutral][pose:wave/sit/review/special]，只输出这一句。'
        )
        body = json.dumps(
            {
                'model': model,
                'messages': [
                    {'role': 'system', 'content': PERSONA + '\n\n' + live_ctx},
                    {'role': 'user', 'content': prompt},
                ],
                'max_tokens': 90,
                'temperature': 0.85,
                'stream': False,
            },
            ensure_ascii=False,
        ).encode('utf-8')
        headers = {'Content-Type': 'application/json'}
        headers.update(_auth_headers(api_key))
        req = urllib.request.Request(base + '/chat/completions', data=body, headers=headers)
        use_https = base.startswith('https://')
        opener = (
            _opener(remote=True)
            if use_https
            else (_opener(base_url=base) if provider in ('custom', 'remote', 'lan') else _opener())
        )
        with opener.open(req, timeout=max(1.5, float(timeout))) as resp:
            payload = json.loads(resp.read(65536).decode('utf-8', errors='replace'))
        raw_reply = payload['choices'][0]['message']['content']
        clean, _mood, pose = extract_stream_tags(str(raw_reply or ''), final=True)
        clean = clean.strip().splitlines()[0].strip() if clean.strip() else ''
        if not (6 <= len(clean) <= 110):
            return None
        return clean, (pose or 'wave')
    except Exception:
        return None
