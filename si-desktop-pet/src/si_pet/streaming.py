"""SSE streaming chat client, emotion/pose tag parser, and sentence chunker for Si.

Keeps ``conversation.request_reply`` untouched (non-streaming) for legacy callers
and tests, while enabling live typewriter rendering and low-latency sentence-by-
sentence voice synthesis in ``MultimodalDialog`` and ``QuickAskBar``.
"""
from __future__ import annotations

import json
import re
import urllib.error
import urllib.request
from typing import Any, Callable

from .conversation import (
    ConversationError,
    LIMIT,
    PROVIDERS,
    _auth_headers,
    _http_status_message,
    _opener,
    endpoint_for_provider,
)

VALID_MOODS = frozenset(('neutral', 'happy', 'blush', 'thinking', 'sleepy', 'troubled'))
VALID_POSES = frozenset(('idle', 'wave', 'sit', 'sleep', 'review', 'special', 'jump'))

EMOTION_POSE_GUIDE = (
    '【表情与姿态表达】你可以在回复最开头可选地附带一个简短标签来配合桌宠的表情和动作，例如 '
    '[mood:happy] 或 [mood:blush][pose:wave]（mood 可选 neutral/happy/blush/thinking/sleepy/troubled；'
    'pose 可选 idle/wave/sit/sleep/review/special/jump）。标签会被界面自动隐藏并驱动你的立绘动作，'
    '切勿在正文中解释或提及这些标签。'
)

_TAG_RE = re.compile(r'\[\s*(mood|pose)\s*:\s*([a-zA-Z_]+)\s*\]', re.IGNORECASE)
_INCOMPLETE_TAG_TAIL_RE = re.compile(r'\[\s*(?:m(?:o(?:o(?:d(?::[a-zA-Z_]*)?)?)?)?|p(?:o(?:s(?:e(?::[a-zA-Z_]*)?)?)?)?)?$', re.IGNORECASE)


def inject_emotion_guide(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Return a shallow copy of *messages* with ``EMOTION_POSE_GUIDE`` appended to system prompt."""
    out = [dict(m) for m in messages]
    if out and out[0].get('role') == 'system' and isinstance(out[0].get('content'), str):
        if '表情与姿态表达' not in out[0]['content']:
            out[0]['content'] = out[0]['content'] + '\n\n' + EMOTION_POSE_GUIDE
    else:
        out.insert(0, {'role': 'system', 'content': EMOTION_POSE_GUIDE})
    return out


def extract_stream_tags(raw_text: str, *, final: bool = False) -> tuple[str, str | None, str | None]:
    """Strip ``[mood:...]`` / ``[pose:...]`` tags and return ``(clean_text, mood, pose)``.

    When ``final=False`` (mid-stream), also masks an incomplete trailing tag prefix
    like ``[moo`` so raw brackets never flash in the UI.
    """
    if not isinstance(raw_text, str):
        return '', None, None
    last_mood: str | None = None
    last_pose: str | None = None

    def _repl(match: re.Match) -> str:
        nonlocal last_mood, last_pose
        kind = match.group(1).lower()
        val = match.group(2).lower()
        if kind == 'mood' and val in VALID_MOODS:
            last_mood = val
        elif kind == 'pose' and val in VALID_POSES:
            last_pose = val
        return ''

    cleaned = _TAG_RE.sub(_repl, raw_text)
    if not final:
        cleaned = _INCOMPLETE_TAG_TAIL_RE.sub('', cleaned)
    return cleaned.lstrip(), last_mood, last_pose


class SentenceChunker:
    """Incrementally splits streamed clean text into natural spoken sentences."""

    _HARD_DELIMS = ('。', '！', '？', '!', '?', '\n')
    _SOFT_DELIMS = ('；', ';', '，', ',')

    def __init__(self, min_chars: int = 6, soft_max_chars: int = 55):
        self.min_chars = max(2, int(min_chars))
        self.soft_max_chars = max(20, int(soft_max_chars))
        self._buf = ''

    def feed(self, delta: str) -> list[str]:
        if not delta:
            return []
        self._buf += delta
        emitted: list[str] = []
        while self._buf:
            cut = -1
            for idx, ch in enumerate(self._buf):
                if ch in self._HARD_DELIMS and idx + 1 >= self.min_chars:
                    cut = idx + 1
                    break
            if cut < 0 and len(self._buf) >= self.soft_max_chars:
                for idx, ch in enumerate(self._buf):
                    if ch in self._SOFT_DELIMS and idx + 1 >= self.min_chars:
                        cut = idx + 1
                        break
            if cut < 0:
                break
            chunk = self._buf[:cut].strip()
            self._buf = self._buf[cut:].lstrip()
            if chunk:
                emitted.append(chunk)
        return emitted

    def flush(self) -> list[str]:
        rem = self._buf.strip()
        self._buf = ''
        return [rem] if rem else []


def stream_chat_reply(
    endpoint: str,
    model: str,
    messages: list[dict[str, Any]],
    api_key: str = '',
    provider: str | None = None,
    *,
    on_delta: Callable[[str], None] | None = None,
    on_sentence: Callable[[str], None] | None = None,
    on_tag: Callable[[str | None, str | None], None] | None = None,
    cancel_check: Callable[[], bool] | None = None,
    inject_tags_guide: bool = True,
) -> str:
    """Stream a chat completion over OpenAI-compatible SSE (with plain JSON fallback)."""
    mode = provider if provider in PROVIDERS else 'local'
    remote = mode == 'deepseek'
    base = endpoint_for_provider(mode, endpoint)
    if remote and (not isinstance(api_key, str) or not api_key.strip()):
        raise ConversationError('使用 DeepSeek 官方 API 时，请先填写你的 DeepSeek API Key（sk-...）。')
    if not isinstance(model, str) or not model.strip() or len(model) > 200:
        raise ConversationError('请填写服务中已加载的模型名称。')

    prepared_messages = inject_emotion_guide(messages) if inject_tags_guide else messages
    headers = {
        'Content-Type': 'application/json',
        'Accept': 'text/event-stream, application/json',
    }
    headers.update(_auth_headers(api_key))
    payload_obj: dict[str, Any] = {
        'model': model.strip(),
        'messages': prepared_messages,
        'stream': True,
        'max_tokens': 850,
    }
    if mode in ('local', 'lan', 'remote') and ('qwen35' in model.lower() or 'qwen3.5' in model.lower()):
        payload_obj['reasoning_effort'] = 'none'
    body = json.dumps(payload_obj, ensure_ascii=False).encode('utf-8')
    req = urllib.request.Request(base + '/chat/completions', data=body, headers=headers)
    use_https = base.startswith('https://')
    opener = (
        _opener(remote=True)
        if use_https
        else (_opener(base_url=base) if mode in ('custom', 'remote', 'lan') else _opener())
    )

    raw_accum = ''
    emitted_clean_len = 0
    seen_mood: str | None = None
    seen_pose: str | None = None
    chunker = SentenceChunker()

    def _process_raw_growth(final: bool = False) -> str:
        nonlocal emitted_clean_len, seen_mood, seen_pose
        clean, mood, pose = extract_stream_tags(raw_accum, final=final)
        if (mood and mood != seen_mood) or (pose and pose != seen_pose):
            if mood:
                seen_mood = mood
            if pose:
                seen_pose = pose
            if on_tag:
                try:
                    on_tag(seen_mood, seen_pose)
                except Exception:
                    pass
        if len(clean) > emitted_clean_len:
            delta_clean = clean[emitted_clean_len:]
            emitted_clean_len = len(clean)
            if on_delta:
                try:
                    on_delta(clean)
                except Exception:
                    pass
            if on_sentence:
                for sent in chunker.feed(delta_clean):
                    try:
                        on_sentence(sent)
                    except Exception:
                        pass
        if final and on_sentence:
            for sent in chunker.flush():
                try:
                    on_sentence(sent)
                except Exception:
                    pass
        return clean

    try:
        with opener.open(req, timeout=90) as response:
            ctype = str(response.headers.get('Content-Type', '')).lower()
            if 'application/json' in ctype and 'event-stream' not in ctype:
                raw_bytes = response.read(LIMIT + 1)
                if len(raw_bytes) > LIMIT:
                    raise ConversationError('模型回复过大，请缩短后重试。')
                value = json.loads(raw_bytes.decode('utf-8'))
                reply = value['choices'][0]['message']['content']
                if not isinstance(reply, str) or not reply.strip() or len(reply) > 12000:
                    raise ValueError()
                raw_accum = reply
                final_clean = _process_raw_growth(final=True)
                if not final_clean.strip():
                    raise ValueError()
                return final_clean.strip()

            total_bytes = 0
            plain_lines: list[str] = []
            saw_sse = False
            while True:
                if cancel_check and cancel_check():
                    break
                raw_line = response.readline(65536)
                if not raw_line:
                    break
                total_bytes += len(raw_line)
                if total_bytes > LIMIT:
                    raise ConversationError('模型回复过大，请缩短后重试。')
                line = raw_line.decode('utf-8', errors='replace').strip()
                if not line:
                    continue
                if line.startswith('data:'):
                    saw_sse = True
                    payload = line[5:].strip()
                    if payload == '[DONE]':
                        break
                    try:
                        chunk_obj = json.loads(payload)
                    except ValueError:
                        continue
                    choices = chunk_obj.get('choices') if isinstance(chunk_obj, dict) else None
                    if not isinstance(choices, list) or not choices:
                        continue
                    first = choices[0] if isinstance(choices[0], dict) else {}
                    delta = first.get('delta') if isinstance(first.get('delta'), dict) else {}
                    piece = delta.get('content')
                    if not isinstance(piece, str):
                        msg = first.get('message') if isinstance(first.get('message'), dict) else {}
                        piece = msg.get('content') if isinstance(msg.get('content'), str) else ''
                    if piece:
                        raw_accum += piece
                        if len(raw_accum) > 12000:
                            break
                        _process_raw_growth(final=False)
                elif not saw_sse:
                    plain_lines.append(line)

            if not saw_sse and plain_lines:
                value = json.loads('\n'.join(plain_lines))
                reply = value['choices'][0]['message']['content']
                if isinstance(reply, str):
                    raw_accum = reply

        final_clean = _process_raw_growth(final=True)
        if not final_clean.strip():
            raise ValueError()
        return final_clean.strip()
    except ConversationError:
        raise
    except urllib.error.HTTPError as exc:
        code = exc.code
        exc.close()
        raise ConversationError(_http_status_message(code, mode)) from None
    except (urllib.error.URLError, TimeoutError, OSError):
        if remote:
            raise ConversationError('无法连接 DeepSeek API（api.deepseek.com）或等待超时，请检查网络后重试。') from None
        if mode == 'custom':
            raise ConversationError('无法连接自定义模型接口，请检查接口地址、校园网/代理环境或等待超时后重试。') from None
        if mode == 'remote':
            raise ConversationError('无法连接远程显卡主机，请检查穿透隧道/异地组网地址、接口端口及网络后重试。') from None
        if mode == 'lan':
            raise ConversationError('无法连接局域网模型主机，请确认显卡主机 Ollama 已开启局域网监听且防火墙已放行端口。') from None
        raise ConversationError('本机模型未连接或等待超时。请确认服务已启动，再重试。') from None
    except (ValueError, KeyError, IndexError, TypeError, UnicodeError):
        raise ConversationError('模型接口没有返回可显示的文字回复。') from None
