"""Anatomical touch-zone classification and playful lift/shake micro-interactions for Si.

Makes Si feel genuinely alive on the desktop:
- Distinguishes dragon horns (sensitive/tsundere!), head crown (warm pat + 3-pat shy combo),
  cheeks/face, ink wings & jade seals, and tail/hem.
- Detects sustained midair lifting and rapid horizontal shaking during drag with gentle cooldowns.
"""
from __future__ import annotations

import random
import time
from collections import deque
from dataclasses import dataclass

TOUCH_ZONES = ('horns', 'head', 'face', 'wings_jade', 'tail_hem')


@dataclass(frozen=True)
class ZoneReaction:
    line: str
    pose: str
    mood: str
    affinity_delta: int = 1
    mood_delta: int = 2


ZONE_LINES: dict[str, tuple[tuple[str, str, str], ...]] = {
    'horns': (
        ('咳、别突然碰龙角啊！……算了，看在你手挺暖和的份上，下不为例。', 'wave', 'blush'),
        ('喂！角可不是随手拿来当把手的——耳根有点烫？那是灯太亮了！', 'special', 'blush'),
        ('碰角干什么，又想占我便宜……轻点倒也不是不行，就一下啊。', 'review', 'blush'),
        ('咳咳！都说过龙角很敏感了，再乱戳我可拿墨笔点你额头了。', 'wave', 'blush'),
    ),
    'head': (
        '嗯……手放轻一点正好，你掌心暖乎乎的。',
        '头发又要被你揉乱了。算了，反正今天就在桌边陪你。',
        '怎么啦，忙完一阵专门来摸摸我？我一直都在呢。',
        '嗯哼，这下顺手多了。再多待两秒也没关系。',
    ),
    'head_combo': (
        ('连着揉三下了……咳、你也太粘人了吧，不过……挺舒服的。', 'special', 'blush'),
        ('好啦好啦，知道你喜欢顺毛——再揉下去我都要打呼噜了，才不是小猫！', 'wave', 'blush'),
        ('被你这么摸着，连画境里那点烦心事都散干净了。', 'sit', 'blush'),
    ),
    'face': (
        ('戳我脸颊做什么？小心刚试完新墨，蹭你指尖一点青灰。', 'review', 'blush'),
        ('喂，脸可不是胖天鼓布偶，别捏来捏去的——哼，真拿你没办法。', 'wave', 'blush'),
        ('嗯？看我半天就为了戳这一下？想聊什么直接说嘛。', 'special', 'happy'),
    ),
    'wings_jade': (
        ('这双墨翼可是我亲手化出来的，别看轻飘飘的，收墨落笔都靠它衬气韵。', 'special', 'happy'),
        ('青玉印两边都有哦——怎么，想让我替你在今天的计划上盖个准章？', 'review', 'happy'),
        ('衣袖和墨翼都刚理好，离近点看也没关系，不沾手的。', 'wave', 'neutral'),
    ),
    'tail_hem': (
        ('尾巴梢刚蘸过新墨，再拽一下就顺手给你画朵小墨花！', 'wave', 'blush'),
        ('别拉裙摆和尾巴呀，走起路来差点绊一跤……咳，我才没慌。', 'special', 'blush'),
        ('尾巴轻摆是因为心情还不错——别乱猜，就是今天桌边挺舒服。', 'sit', 'happy'),
    ),
    'lift_hold': (
        ('拎这么高做什么？……倒也不是怕高，就是换个角度看桌面还挺新鲜。', 'jumping', 'blush'),
        ('喂，要把我搬去哪儿呀？轻点放下来，墨瓶还在袖子里呢。', 'jumping', 'thinking'),
    ),
    'shake_dizzy': (
        ('咳、别晃了别晃了！砚台都要被你摇翻啦——', 'failed', 'troubled'),
        ('停停停！天旋地转的，我可不是摇摇乐呀管理员！', 'failed', 'blush'),
    ),
    'hover_stroke': (
        ('嗯……这样慢慢顺毛还挺舒服的，管理员，手别停呀。', 'sit', 'blush'),
        ('唔……头发被你轻轻拂得暖洋洋的，真拿你没办法。', 'wave', 'blush'),
        ('别光顺着头顶摸呀，小心我真赖在桌边不走了。', 'sit', 'blush'),
    ),
}


def classify_touch_zone(local_x: float, local_y: float, scale: float, mask_rect=None) -> str:
    """Classify a click point inside the pet widget into an anatomical zone."""
    s = max(0.25, float(scale))
    if mask_rect is not None and hasattr(mask_rect, 'width') and mask_rect.width() > 8 and mask_rect.height() > 16:
        left = float(mask_rect.left())
        top = float(mask_rect.top())
        w = float(mask_rect.width())
        h = float(mask_rect.height())
    else:
        left, top, w, h = 0.0, 0.0, 192.0 * s, 208.0 * s

    rx = max(0.0, min(1.0, (float(local_x) - left) / max(1.0, w)))
    ry = max(0.0, min(1.0, (float(local_y) - top) / max(1.0, h)))

    if ry < 0.23 and (rx < 0.36 or rx > 0.64):
        return 'horns'
    if ry < 0.28:
        return 'head'
    if ry < 0.44:
        return 'face'
    if ry < 0.75:
        return 'wings_jade'
    return 'tail_hem'


class TouchInteractionTracker:
    """Tracks non-repeating zone lines, 3-pat shy combos, and drag lift/shake gestures."""

    def __init__(self, rng: random.Random | None = None):
        self.rng = rng or random.Random()
        self._last_line: dict[str, str] = {}
        self._head_pats: deque[float] = deque(maxlen=6)
        self._drag_started_at: float | None = None
        self._drag_dir_changes: deque[float] = deque(maxlen=12)
        self._last_dx_sign: int = 0
        self._last_drag_x: float | None = None
        self._cooldowns: dict[str, float] = {}
        self._hover_reversals: deque[float] = deque(maxlen=10)
        self._last_hover_x: float | None = None
        self._last_hover_sign: int = 0
        self._last_hover_at: float = 0.0

    def _pick(self, key: str) -> tuple[str, str, str]:
        pool = ZONE_LINES[key]
        if key == 'head':
            choices = [(ln, 'wave', 'happy') for ln in pool]
        else:
            choices = list(pool)
        last = self._last_line.get(key)
        filtered = [c for c in choices if c[0] != last] or choices
        picked = self.rng.choice(filtered)
        self._last_line[key] = picked[0]
        return picked

    def react_zone(self, zone: str, now_mono: float | None = None) -> ZoneReaction:
        now = time.monotonic() if now_mono is None else float(now_mono)
        z = zone if zone in TOUCH_ZONES else 'head'
        if z == 'head':
            self._head_pats.append(now)
            recent = [t for t in self._head_pats if now - t <= 10.0]
            if len(recent) >= 3:
                self._head_pats.clear()
                line, pose, mood = self._pick('head_combo')
                return ZoneReaction(line=line, pose=pose, mood=mood, affinity_delta=2, mood_delta=5)
            line, pose, mood = self._pick('head')
            return ZoneReaction(line=line, pose=pose, mood=mood, affinity_delta=1, mood_delta=2)

        line, pose, mood = self._pick(z)
        return ZoneReaction(line=line, pose=pose, mood=mood, affinity_delta=1, mood_delta=3 if z != 'horns' else 2)

    def reset_drag(self) -> None:
        self._drag_started_at = None
        self._drag_dir_changes.clear()
        self._last_dx_sign = 0
        self._last_drag_x = None

    def update_drag(self, x: float, now_mono: float | None = None) -> ZoneReaction | None:
        now = time.monotonic() if now_mono is None else float(now_mono)
        if self._drag_started_at is None:
            self._drag_started_at = now
            self._last_drag_x = x
            return None

        if self._last_drag_x is not None:
            dx = float(x) - self._last_drag_x
            if abs(dx) >= 14.0:
                sign = 1 if dx > 0 else -1
                if self._last_dx_sign and sign != self._last_dx_sign:
                    self._drag_dir_changes.append(now)
                self._last_dx_sign = sign
                self._last_drag_x = float(x)

        recent_flips = [t for t in self._drag_dir_changes if now - t <= 0.95]
        if len(recent_flips) >= 4 and now >= self._cooldowns.get('shake_dizzy', 0.0):
            self._cooldowns['shake_dizzy'] = now + 15.0
            self._drag_dir_changes.clear()
            line, pose, mood = self._pick('shake_dizzy')
            return ZoneReaction(line=line, pose=pose, mood=mood, affinity_delta=0, mood_delta=0)

        if now - self._drag_started_at >= 1.8 and now >= self._cooldowns.get('lift_hold', 0.0):
            self._cooldowns['lift_hold'] = now + 22.0
            line, pose, mood = self._pick('lift_hold')
            return ZoneReaction(line=line, pose=pose, mood=mood, affinity_delta=0, mood_delta=1)

        return None

    def update_hover_stroke(
        self,
        local_x: float,
        local_y: float,
        scale: float,
        mask_rect=None,
        now_mono: float | None = None,
    ) -> ZoneReaction | None:
        """Detect gentle back-and-forth head petting strokes without clicking."""
        now = time.monotonic() if now_mono is None else float(now_mono)
        zone = classify_touch_zone(local_x, local_y, scale, mask_rect)
        if zone not in ('head', 'horns'):
            self._last_hover_x = None
            self._last_hover_sign = 0
            return None

        if now - self._last_hover_at > 1.2:
            self._hover_reversals.clear()
            self._last_hover_x = float(local_x)
            self._last_hover_sign = 0
            self._last_hover_at = now
            return None

        self._last_hover_at = now
        min_step = max(6.0, 7.0 * float(scale))
        if self._last_hover_x is not None:
            dx = float(local_x) - self._last_hover_x
            if abs(dx) >= min_step:
                sign = 1 if dx > 0 else -1
                if self._last_hover_sign and sign != self._last_hover_sign:
                    self._hover_reversals.append(now)
                self._last_hover_sign = sign
                self._last_hover_x = float(local_x)

        recent = [t for t in self._hover_reversals if now - t <= 2.2]
        if len(recent) >= 3 and now >= self._cooldowns.get('hover_stroke', 0.0):
            self._cooldowns['hover_stroke'] = now + 14.0
            self._hover_reversals.clear()
            line, pose, mood = self._pick('hover_stroke')
            return ZoneReaction(line=line, pose=pose, mood=mood, affinity_delta=1, mood_delta=3)
        return None
