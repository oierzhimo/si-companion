"""Living companion engine for Si: 5-stage Endfield bond progression, inner vitality rhythm,
5-snack interactive catalog, in-memory runtime API key bridge, and live LLM state context.

Strictly privacy-safe: never reads raw window titles, URLs, or unrequested screenshots.
"""
from __future__ import annotations

from dataclasses import dataclass
import datetime
import random
import threading
import time
from typing import Any


@dataclass(frozen=True)
class BondStage:
    level: int
    name: str
    min_affinity: int
    next_affinity: int | None
    tone_hint: str


BOND_STAGES: tuple[BondStage, ...] = (
    BondStage(
        level=1,
        name='初识同行',
        min_affinity=0,
        next_affinity=30,
        tone_hint='初识阶段：保留一点淡然与轻微嘴硬，礼貌而真诚',
    ),
    BondStage(
        level=2,
        name='桌边熟客',
        min_affinity=30,
        next_affinity=100,
        tone_hint='熟客阶段：松弛自然，会偶尔轻快打趣并顺手提醒喝水歇眼',
    ),
    BondStage(
        level=3,
        name='墨韵知交',
        min_affinity=100,
        next_affinity=250,
        tone_hint='知交阶段：卸下架子，乐于分享画境与生活小事，细致护短',
    ),
    BondStage(
        level=4,
        name='帝江挚友',
        min_affinity=250,
        next_affinity=500,
        tone_hint='挚友阶段：亲昵默契，嘴硬心软与细腻共情并存，主动记挂对方的近况',
    ),
    BondStage(
        level=5,
        name='丹青共渡',
        min_affinity=500,
        next_affinity=None,
        tone_hint='共渡阶段：心照不宣的深厚信赖，一举一动温暖松弛，如多年挚友相伴',
    ),
)

_MILESTONE_LINES: dict[int, str] = {
    2: '不知不觉在桌边待熟了呀，{name}。以后累了不用客气，直接喊我就行。',
    3: '能和{name}处成墨韵知交，比调出最合心意的青灰墨还难得。桌角我替你一直留着。',
    4: '咳……{name}，你现在可是我在帝江号最信得过的挚友了。不许笑，我是认真的。',
    5: '丹青共渡，一路同行。{name}，不管画境内外，只要你抬头，我都在这儿。',
}


def bond_stage_for(affinity: float | int) -> BondStage:
    val = max(0.0, float(affinity or 0.0))
    chosen = BOND_STAGES[0]
    for stage in BOND_STAGES:
        if val >= stage.min_affinity:
            chosen = stage
    return chosen


def bond_progress(affinity: float | int) -> tuple[BondStage, float, str]:
    val = max(0, int(float(affinity or 0.0)))
    stage = bond_stage_for(val)
    if stage.next_affinity is None:
        return stage, 1.0, f'Lv.{stage.level} {stage.name} · MAX ({val})'
    span = max(1, stage.next_affinity - stage.min_affinity)
    ratio = max(0.0, min(1.0, (val - stage.min_affinity) / span))
    return stage, ratio, f'Lv.{stage.level} {stage.name} · {val}/{stage.next_affinity}'


def milestone_line(level: int, nickname: str = '') -> str:
    name = (nickname or '').strip() or '管理员'
    template = _MILESTONE_LINES.get(int(level))
    if not template:
        stage = BOND_STAGES[max(0, min(len(BOND_STAGES) - 1, int(level) - 1))]
        return f'和{name}的羁绊迈入「{stage.name}」了。往后也请多指教。'
    return template.format(name=name)


SNACKS: tuple[dict[str, Any], ...] = (
    {
        'id': 'osmanthus_cake',
        'name': '桂花糕',
        'mood': 8,
        'energy': 8,
        'affinity': 3,
        'pose': 'special',
        'mood_icon': 'blush',
        'lines': (
            '桂花香刚掀开纸包就散出来了——{name}，这块甜得恰到好处，分你一半。',
            '软糯不腻，正好配我手边这盏茶。谢啦，{name}。',
        ),
    },
    {
        'id': 'oolong_tea',
        'name': '热乌龙茶',
        'mood': 7,
        'energy': 12,
        'affinity': 3,
        'pose': 'sit',
        'mood_icon': 'happy',
        'lines': (
            '温度刚好不烫嘴。喝完这口热乌龙，连画线条都稳了三分，{name}你也来一杯？',
            '茶汤清亮，回甘挺长。{name}挑茶的眼光越来越合我心意了。',
        ),
    },
    {
        'id': 'bitter_hotpot',
        'name': '青柠苦瓜锅（怪味挑战）',
        'mood': 12,
        'energy': 10,
        'affinity': 4,
        'pose': 'wave',
        'mood_icon': 'happy',
        'lines': (
            '哟？！居然真是青柠苦瓜锅！酸苦冲鼻之后反而越吃越上头——{name}，敢不敢陪我涮两筷子？',
            '哈哈哈这口怪味正合我胃口！别光看着我吃呀{name}，来一口，真没骗你！',
        ),
    },
    {
        'id': 'candied_plum',
        'name': '糖渍梅子',
        'mood': 8,
        'energy': 6,
        'affinity': 3,
        'pose': 'special',
        'mood_icon': 'blush',
        'lines': (
            '酸酸甜甜的，含一颗正好提神。{name}怎么知道我画长卷时最爱嘴里含点梅子？',
            '这颗糖渍梅子真不错，剩下的我先收在袖袋里，留着晚点慢慢尝。',
        ),
    },
    {
        'id': 'plum_drink',
        'name': '冰镇酸梅汤',
        'mood': 9,
        'energy': 10,
        'affinity': 3,
        'pose': 'wave',
        'mood_icon': 'happy',
        'lines': (
            '一口下去整个人都清爽了！{name}，这杯冰镇酸梅汤救大命，精神一下子回来了。',
            '冰凉解腻，喝完连墨翼都轻快了不少——谢啦{name}！',
        ),
    },
)

SNACKS_BY_ID: dict[str, dict[str, Any]] = {item['id']: item for item in SNACKS}


def pick_snack_reaction(
    snack_id: str | None,
    nickname: str = '',
    rng: random.Random | None = None,
) -> tuple[dict[str, Any], str]:
    r = rng or random
    snack = SNACKS_BY_ID.get(str(snack_id or '').strip()) or SNACKS[0]
    name = (nickname or '').strip() or '管理员'
    line = r.choice(snack['lines']).format(name=name)
    return snack, line


def current_inner_activity(
    dt: datetime.datetime | None = None,
    energy: float = 85.0,
    mood: float = 85.0,
    state: str = 'idle',
) -> str:
    now = dt or datetime.datetime.now()
    hour = now.hour
    e = float(energy)
    m = float(mood)
    if state == 'sleeping':
        return '借着桌角安静打盹'
    if state == 'sitting':
        if e < 45:
            return '靠在桌边歇气养神'
        return '安静坐着陪你处理手头的事'
    if state in ('walk-right', 'walk-left', 'running-right', 'running-left'):
        return '沿桌沿散步舒展筋骨'
    if state == 'review':
        return '端详手头刚勾出的墨线'
    if state == 'waving':
        return '正笑眯眯向你打招呼'
    if e < 40 or (0 <= hour < 5):
        return '有点犯困，尾巴慢悠悠晃着'
    if m >= 90:
        return '心情不错，墨笔轻点节拍'
    if 6 <= hour < 11:
        return '在舷窗边洗砚试新墨'
    if 11 <= hour < 14:
        return '捧着温乌龙茶看云海'
    if 14 <= hour < 18:
        return '在画卷角落补几笔远山'
    if 18 <= hour < 22:
        return '守着桌边一盏暖灯闲坐'
    return '夜色静了，轻理着衣袖陪你'


def update_daily_presence(store: Any, now_dt: datetime.datetime | None = None) -> tuple[float, bool]:
    """Update first_met_date, last_seen_date, companion_streak_days, today_date.

    Returns ``(absence_hours, is_first_meet)``.
    """
    dt = now_dt or datetime.datetime.now()
    today_str = dt.strftime('%Y-%m-%d')
    now_ts = dt.timestamp()

    prev_ts = float(store.get('last_seen_ts', 0.0) or 0.0)
    prev_date = str(store.get('last_seen_date', '') or '').strip()
    first_met = str(store.get('first_met_date', '') or '').strip()

    is_first_meet = not first_met and prev_ts <= 0.0
    if not first_met:
        store['first_met_date'] = today_str

    absence_hours = max(0.0, (now_ts - prev_ts) / 3600.0) if prev_ts > 0.0 else 0.0

    if not prev_date:
        store['companion_streak_days'] = max(1, int(store.get('companion_streak_days', 1) or 1))
    elif prev_date != today_str:
        try:
            d_prev = datetime.date.fromisoformat(prev_date)
            d_today = datetime.date.fromisoformat(today_str)
            delta_days = (d_today - d_prev).days
            if delta_days == 1:
                store['companion_streak_days'] = int(store.get('companion_streak_days', 1) or 1) + 1
            elif delta_days > 1:
                store['companion_streak_days'] = 1
        except ValueError:
            store['companion_streak_days'] = 1

    if str(store.get('today_date', '') or '') != today_str:
        store['today_date'] = today_str
        store['today_seconds'] = 0.0

    store['last_seen_date'] = today_str
    store['last_seen_ts'] = now_ts
    return absence_hours, is_first_meet


def tick_vitality(
    store: Any,
    dt_sec: float,
    *,
    now_dt: datetime.datetime | None = None,
    last_interaction_sec: float = 0.0,
    state: str = 'idle',
) -> None:
    """Gentle, non-punitive vitality & mood homeostasis."""
    if dt_sec <= 0:
        return
    dt = now_dt or datetime.datetime.now()
    today_str = dt.strftime('%Y-%m-%d')
    if str(store.get('today_date', '') or '') != today_str:
        store['today_date'] = today_str
        store['today_seconds'] = 0.0
    store['today_seconds'] = float(store.get('today_seconds', 0.0) or 0.0) + dt_sec
    store['last_seen_date'] = today_str
    store['last_seen_ts'] = dt.timestamp()

    dt_min = dt_sec / 60.0
    energy = float(store.get('energy', 88.0) or 88.0)
    mood = float(store.get('mood', 85.0) or 85.0)

    if state == 'sleeping':
        energy += 1.8 * dt_min
    elif state == 'sitting':
        energy += 0.4 * dt_min
    elif state in ('walk-right', 'walk-left', 'running-right', 'running-left', 'jumping'):
        energy -= 0.5 * dt_min
    else:
        energy -= 0.08 * dt_min

    # Late night (00:00-05:00) gently eases energy toward drowsy (~35) unless sleeping
    if 0 <= dt.hour < 5 and state != 'sleeping' and energy > 35.0:
        energy -= min(energy - 35.0, 0.45 * dt_min)

    store['energy'] = round(max(10.0, min(100.0, energy)), 2)

    # Mood gently drifts toward a warm baseline (never punitive)
    baseline = 66.0 if last_interaction_sec > 7200.0 else 76.0
    if mood > baseline:
        mood = max(baseline, mood - 0.12 * dt_min)
    elif mood < baseline:
        mood = min(baseline, mood + 0.18 * dt_min)
    store['mood'] = round(max(25.0, min(100.0, mood)), 2)


# ---------------------------------------------------------------------------
# In-memory runtime API key bridge (never persisted to disk)
# ---------------------------------------------------------------------------

_RUNTIME_KEY_LOCK = threading.Lock()
_RUNTIME_API_KEYS: dict[str, str] = {}


def set_runtime_api_key(provider: str, api_key: str) -> None:
    prov = str(provider or '').strip().lower()
    if not prov:
        return
    with _RUNTIME_KEY_LOCK:
        clean = str(api_key or '').strip()
        if clean:
            _RUNTIME_API_KEYS[prov] = clean
        else:
            _RUNTIME_API_KEYS.pop(prov, None)


def get_runtime_api_key(provider: str) -> str:
    prov = str(provider or '').strip().lower()
    if not prov:
        return ''
    with _RUNTIME_KEY_LOCK:
        return _RUNTIME_API_KEYS.get(prov, '')


# ---------------------------------------------------------------------------
# Live context block for LLM system prompt injection
# ---------------------------------------------------------------------------

_WEEKDAYS_ZH = ('周一', '周二', '周三', '周四', '周五', '周六', '周日')


def _period_zh(hour: int) -> str:
    if 0 <= hour < 5:
        return '凌晨'
    if 5 <= hour < 9:
        return '清晨'
    if 9 <= hour < 12:
        return '上午'
    if 12 <= hour < 14:
        return '中午'
    if 14 <= hour < 18:
        return '下午'
    if 18 <= hour < 22:
        return '傍晚'
    return '深夜'


def build_live_context_prompt(
    store: Any = None,
    ctrl: Any = None,
    now_dt: datetime.datetime | None = None,
) -> str:
    """Build a compact, privacy-safe live state snapshot for LLM system prompt injection."""
    dt = now_dt or datetime.datetime.now()
    weekday = _WEEKDAYS_ZH[dt.weekday()]
    period = _period_zh(dt.hour)
    time_line = f'当前时间：{dt.strftime("%Y-%m-%d")} {weekday} {period} {dt.strftime("%H:%M")}'

    if store is None and ctrl is not None:
        store = getattr(ctrl, 'store', None)

    nick = ''
    affinity = 0
    mood = 85
    energy = 88
    streak = 1
    if store is not None:
        nick = str(store.get('user_nickname', '') or '').strip()
        affinity = int(float(store.get('affinity', 0) or 0))
        mood = round(float(store.get('mood', 85) or 85))
        energy = round(float(store.get('energy', 88) or 88))
        streak = max(1, int(float(store.get('companion_streak_days', 1) or 1)))

    state = getattr(ctrl, 'state', 'idle') if ctrl is not None else 'idle'
    stage = bond_stage_for(affinity)
    activity = current_inner_activity(dt, energy=energy, mood=mood, state=state)

    lines = [
        '【此刻桌面实时状态（自然融入语气，切勿机械复述数值）】',
        f'- {time_line}',
        f'- 称呼对方：{nick if nick else "管理员"}' + ('（对方专属称呼，优先自然使用）' if nick else ''),
        f'- 当前羁绊：Lv.{stage.level} {stage.name}（亲密度 {affinity}，连续相伴 {streak} 天）— {stage.tone_hint}',
        f'- 祀此刻状态：心情 {mood}/100、精力 {energy}/100、正在「{activity}」',
    ]

    if ctrl is not None:
        recent_ev = str(getattr(ctrl, 'recent_desktop_event', '') or '').strip()
        if recent_ev:
            lines.append(f'- 最近桌边互动：{recent_ev[:80]}')
        last_proactive = str(getattr(ctrl, 'last_proactive_utterance', '') or '').strip()
        last_proactive_at = float(getattr(ctrl, 'last_proactive_at', 0.0) or 0.0)
        if last_proactive and last_proactive_at > 0 and (time.monotonic() - last_proactive_at) <= 300.0:
            lines.append(f'- 祀刚才主动对对方说过：「{last_proactive[:100]}」（若对方接话请自然承接）')

    return '\n'.join(lines)
