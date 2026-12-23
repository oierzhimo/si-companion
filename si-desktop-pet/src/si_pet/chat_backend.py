"""Generic multimodal chat backend for the desktop pet.

This module is intentionally independent of QQ, OneBot, NapCat, and asyncio.
It provides image preparation, voice synthesis, and session management that
can be called directly from any synchronous desktop UI code.

Public surface:
  ChatError                       — exception type for all backend failures
  prepare_image_attachment(bytes) — resize/encode image → data URL
  attach_images(messages, urls)   — inject image parts into last user message
  check_voice_service(timeout)    — probe VoiceStudio → status string
  synthesize_voice(text, ...)     — call VoiceStudio → WAV bytes
  ChatSession                     — persistent multi-turn session
"""

import base64
import http.client
import io
import json
import os
import urllib.parse
import warnings
from pathlib import Path

from PIL import Image, ImageOps, UnidentifiedImageError

from .conversation import (  # noqa: F401 – re-exported for callers
    local_endpoint,
    ConversationError,
    PERSONA,
    request_reply,
    _auth_headers,
    _opener,
    _http_status_message,
)

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

VOICE_HOST: str = '127.0.0.1'
VOICE_PORT: int = 3900
VOICE_PROFILE_DEFAULT: str = '06332768'

MAX_IMAGE_BYTES: int = 10 * 1024 * 1024   # 10 MiB — input gate
MAX_IMAGE_SIDE: int = 1024                 # longest edge after thumbnail
MAX_IMAGE_OUTPUT_BYTES: int = 4 * 1024 * 1024  # 4 MiB — JPEG output gate

_VOICE_MAX_AUDIO_BYTES: int = 10_000_000
_SUPPORTED_FORMATS = {'JPEG', 'PNG', 'GIF', 'WEBP'}
_ORIG_HTTP_CONNECTION = http.client.HTTPConnection
_AUTO_BACKEND_LOCK = None
_AUTO_BACKEND_PROC = None


# ---------------------------------------------------------------------------
# Exceptions
# ---------------------------------------------------------------------------

class ChatError(Exception):
    """Raised by any public function in this module when an operation fails.

    Callers should catch ``ChatError`` for expected failure paths (bad image
    bytes, voice service unavailable, etc.) and let other exceptions propagate
    as bugs.
    """


# ---------------------------------------------------------------------------
# Image helpers
# ---------------------------------------------------------------------------

def prepare_image_attachment(image_bytes: bytes) -> str:
    """Resize, strip EXIF, flatten transparency, and encode *image_bytes* as a JPEG data URL.

    The image is scaled so that neither side exceeds ``MAX_IMAGE_SIDE`` pixels.
    Transparent pixels are composited on a white background.  EXIF metadata and
    embedded thumbnails are removed by re-encoding.

    Args:
        image_bytes: Raw bytes of a JPEG, PNG, GIF, or WebP image.  Must not
            exceed ``MAX_IMAGE_BYTES``.

    Returns:
        A ``data:image/jpeg;base64,…`` string suitable for use as an
        ``image_url`` part in an OpenAI-compatible multipart message.

    Raises:
        ChatError: If the bytes are empty, too large, in an unsupported format,
            geometrically invalid, or if Pillow cannot decode them.
    """
    if not isinstance(image_bytes, bytes) or not 0 < len(image_bytes) <= MAX_IMAGE_BYTES:
        raise ChatError('图片为空或超出大小限制')
    try:
        with warnings.catch_warnings():
            warnings.simplefilter('error', Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(image_bytes)) as im:
                if im.format not in _SUPPORTED_FORMATS or im.width <= 0 or im.height <= 0:
                    raise ChatError('图片格式或尺寸不支持')
                # For animated images, only process the first frame.
                try:
                    im.seek(0)
                except EOFError:
                    pass
                im = ImageOps.exif_transpose(im)
                im.thumbnail((MAX_IMAGE_SIDE, MAX_IMAGE_SIDE))
                if 'A' in im.getbands() or 'transparency' in im.info:
                    rgba = im.convert('RGBA')
                    background = Image.new('RGB', rgba.size, 'white')
                    background.paste(rgba, mask=rgba.getchannel('A'))
                    im = background
                else:
                    im = im.convert('RGB')
                output = io.BytesIO()
                im.save(output, format='JPEG', quality=85, optimize=True)
                data = output.getvalue()
        if len(data) > MAX_IMAGE_OUTPUT_BYTES:
            raise ChatError('处理后的图片过大')
        return 'data:image/jpeg;base64,' + base64.b64encode(data).decode('ascii')
    except ChatError:
        raise
    except (UnidentifiedImageError, OSError, ValueError,
            Image.DecompressionBombError, Image.DecompressionBombWarning):
        raise ChatError('图片无法读取') from None


def prepare_image_thumbnail(image_bytes: bytes, max_side: int = 160) -> str:
    """Create a compact JPEG data URL thumbnail (<= 20,000 chars) for cross-device sync."""
    if not isinstance(image_bytes, bytes) or not 0 < len(image_bytes) <= MAX_IMAGE_BYTES:
        raise ChatError('图片为空或超出大小限制')
    try:
        with warnings.catch_warnings():
            warnings.simplefilter('error', Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(image_bytes)) as im:
                if im.format not in _SUPPORTED_FORMATS or im.width <= 0 or im.height <= 0:
                    raise ChatError('图片格式或尺寸不支持')
                try:
                    im.seek(0)
                except EOFError:
                    pass
                im = ImageOps.exif_transpose(im)
                im.thumbnail((max(32, int(max_side)), max(32, int(max_side))))
                if 'A' in im.getbands() or 'transparency' in im.info:
                    rgba = im.convert('RGBA')
                    bg = Image.new('RGB', rgba.size, 'white')
                    bg.paste(rgba, mask=rgba.getchannel('A'))
                    im = bg
                else:
                    im = im.convert('RGB')
                out = io.BytesIO()
                im.save(out, format='JPEG', quality=65, optimize=True)
                url = 'data:image/jpeg;base64,' + base64.b64encode(out.getvalue()).decode('ascii')
                return url if len(url) <= 20000 else ''
    except ChatError:
        raise
    except Exception:
        raise ChatError('图片无法读取') from None


def attach_images(messages: list, image_data_urls: list) -> list:
    """Return a copy of *messages* with images appended to the last user turn.

    The original list and its dicts are never mutated.  The last message must
    have ``role == 'user'`` and a ``str`` content; it is replaced with a
    multipart list that starts with the original text and is followed by one
    ``image_url`` part per URL.

    Args:
        messages: A non-empty list of ``{'role': ..., 'content': ...}`` dicts.
        image_data_urls: One or more ``data:image/jpeg;base64,…`` strings as
            returned by :func:`prepare_image_attachment`.  Passing an empty
            sequence returns a shallow copy of *messages* unchanged.

    Returns:
        A new list; the caller may modify it without affecting *messages*.

    Raises:
        ChatError: If *messages* is structurally invalid or the last message is
            not a plain-text user message.
    """
    if not isinstance(messages, list) or not messages:
        raise ChatError('messages 列表无效')
    if not image_data_urls:
        return [dict(m) for m in messages]
    last = messages[-1]
    if not isinstance(last, dict) or last.get('role') != 'user' or not isinstance(last.get('content'), str):
        raise ChatError('最后一条消息必须是用户文字消息')
    for url in image_data_urls:
        if not isinstance(url, str) or not url.startswith('data:image/jpeg;base64,'):
            raise ChatError('image_data_url 格式无效')
    copied = [dict(m) for m in messages]
    text = last['content'] or '看看这张图。'
    parts = [{'type': 'text', 'text': text}]
    for url in image_data_urls:
        parts.append({'type': 'image_url', 'image_url': {'url': url}})
    copied[-1] = dict(last)
    copied[-1]['content'] = parts
    return copied


# ---------------------------------------------------------------------------
# Voice helpers
# ---------------------------------------------------------------------------

def _get_profiles(connection: http.client.HTTPConnection) -> list:
    """Internal: GET /profiles and return the parsed JSON list."""
    connection.request('GET', '/profiles')
    response = connection.getresponse()
    try:
        if response.status != 200:
            raise ChatError('VoiceStudio 声线列表不可用')
        raw = response.read(1_000_001)
    finally:
        response.close()
    if len(raw) > 1_000_000:
        raise ChatError('VoiceStudio 声线列表过大')
    try:
        profiles = json.loads(raw.decode('utf-8'))
    except (ValueError, UnicodeError) as exc:
        raise ChatError('VoiceStudio 声线列表无法解析') from exc
    if not isinstance(profiles, list):
        raise ChatError('VoiceStudio 声线列表格式无效')
    return profiles


def check_voice_service(
    timeout: float = 2.0,
    profile_id: str = VOICE_PROFILE_DEFAULT,
) -> str:
    """Probe the local VoiceStudio and return a status string.

    Performs a single ``GET /profiles`` against ``127.0.0.1:3900``.  No
    text, reply, or private data is ever sent.

    Args:
        timeout: Socket timeout in seconds.
        profile_id: VoiceStudio profile ID to check for.

    Returns:
        ``'available'``       — service up and *profile_id* found.
        ``'profile_missing'`` — service up but *profile_id* absent.
        ``'unavailable'``     — connection failed or response unreadable.
    """
    target_profile = (profile_id or VOICE_PROFILE_DEFAULT).strip() or VOICE_PROFILE_DEFAULT
    try:
        connection = http.client.HTTPConnection(VOICE_HOST, VOICE_PORT, timeout=timeout)
        try:
            connection.request('GET', '/profiles')
            response = connection.getresponse()
            try:
                if response.status != 200:
                    return 'unavailable'
                raw = response.read(1_000_001)
            finally:
                response.close()
        finally:
            connection.close()
    except (OSError, TimeoutError, http.client.HTTPException):
        return 'unavailable'
    if len(raw) > 1_000_000:
        return 'unavailable'
    try:
        profiles = json.loads(raw.decode('utf-8'))
    except (ValueError, UnicodeError):
        return 'unavailable'
    if not isinstance(profiles, list):
        return 'unavailable'
    if not any(
            isinstance(p, dict) and str(p.get('id')) == target_profile
            for p in profiles):
        return 'profile_missing'
    return 'available'


def _ensure_local_voicestudio_running(profile_id: str, wait_seconds: float = 35.0) -> None:
    """Auto-start local VoiceStudio headless backend when real loopback 3900 is down."""
    global _AUTO_BACKEND_LOCK, _AUTO_BACKEND_PROC
    if http.client.HTTPConnection is not _ORIG_HTTP_CONNECTION:
        # Unit tests mock HTTPConnection; never spawn real processes under mocks.
        return
    if check_voice_service(timeout=1.2, profile_id=profile_id) != 'unavailable':
        return
    import subprocess
    import threading
    import time
    if _AUTO_BACKEND_LOCK is None:
        _AUTO_BACKEND_LOCK = threading.Lock()
    with _AUTO_BACKEND_LOCK:
        if check_voice_service(timeout=1.0, profile_id=profile_id) != 'unavailable':
            return
        if _AUTO_BACKEND_PROC is None or _AUTO_BACKEND_PROC.poll() is not None:
            candidates = [
                Path(os.environ.get('APPDATA', str(Path.home() / 'AppData/Roaming'))) / 'VoiceStudio' / 'runtime-location.json',
                Path.home() / 'Library' / 'Application Support' / 'VoiceStudio' / 'runtime-location.json',
            ]
            runtime = None
            for loc in candidates:
                try:
                    runtime = Path(json.loads(loc.read_text(encoding='utf-8'))['root'])
                    break
                except (OSError, ValueError, KeyError, TypeError):
                    continue
            if runtime is None:
                return
            py = next(
                (p for p in (runtime / 'project' / '.venv' / 'Scripts' / 'python.exe', runtime / 'project' / '.venv' / 'bin' / 'python') if p.is_file()),
                None,
            )
            main_py = runtime / 'project' / 'backend' / 'main.py'
            if py is None or not main_py.is_file():
                return
            env = os.environ.copy()
            env.setdefault('OMNIVOICE_TTS_BACKEND', 'audiocpp')
            env.setdefault('OMNIVOICE_AUDIOCPP_BACKEND', 'cpu')
            env.setdefault('OMNIVOICE_AUDIOCPP_THREADS', '6')
            env.setdefault('OMNIVOICE_PRELOAD_TTS', '0')
            env.setdefault('OMNIVOICE_PRELOAD_CAPTURE_ASR', '0')
            env.setdefault('OMNIVOICE_PRELOAD_WATERMARK', '0')
            env.setdefault('OMP_NUM_THREADS', '4')
            flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
            try:
                _AUTO_BACKEND_PROC = subprocess.Popen(
                    [str(py), '-u', 'main.py'],
                    cwd=str(main_py.parent),
                    env=env,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    stdin=subprocess.DEVNULL,
                    creationflags=flags,
                )
                import atexit

                def _cleanup_proc(p=_AUTO_BACKEND_PROC):
                    if p is not None and p.poll() is None:
                        p.terminate()

                atexit.register(_cleanup_proc)
            except OSError:
                return
    deadline = time.monotonic() + max(2.0, float(wait_seconds))
    while time.monotonic() < deadline:
        if check_voice_service(timeout=1.2, profile_id=profile_id) != 'unavailable':
            return
        if _AUTO_BACKEND_PROC is not None and _AUTO_BACKEND_PROC.poll() is not None:
            return
        time.sleep(0.5)


def synthesize_voice(
    text: str,
    profile_id: str = VOICE_PROFILE_DEFAULT,
    timeout: int = 180,
) -> bytes:
    """Synthesize *text* (including spoken onomatopoeia & stage action sounds) with VoiceStudio.

    The profile is verified to exist on the server before the synthesis
    request is sent, so the server can never silently fall back to a
    different voice.
    """
    if not isinstance(text, str) or not text.strip():
        raise ChatError('合成文字不能为空')
    text = text.strip()
    if not isinstance(profile_id, str) or not profile_id.strip():
        raise ChatError('声线 ID 不能为空')
    profile_id = profile_id.strip()

    from .speech_sfx import assemble_speech_and_sfx, build_speech_plan

    plan = build_speech_plan(text)
    if not plan:
        raise ChatError('合成文字不能为空')

    _ensure_local_voicestudio_running(profile_id)

    # Verify profile exists before any synthesis request.
    connection = http.client.HTTPConnection(VOICE_HOST, VOICE_PORT, timeout=timeout)
    try:
        profiles = _get_profiles(connection)
        if not any(isinstance(p, dict) and str(p.get('id')) == profile_id
                   for p in profiles):
            raise ChatError('所选声线不可用')
    except ChatError:
        raise
    except (OSError, TimeoutError, http.client.HTTPException) as exc:
        raise ChatError('VoiceStudio 未连接或生成超时') from exc
    finally:
        connection.close()

    def _synth_span(span_text: str) -> bytes:
        form = urllib.parse.urlencode({
            'text': span_text,
            'profile_id': profile_id,
            'language': 'Chinese',
            'engine': 'audiocpp',
        }).encode('utf-8')
        conn = http.client.HTTPConnection(VOICE_HOST, VOICE_PORT, timeout=timeout)
        try:
            conn.request(
                'POST', '/generate', body=form,
                headers={'Content-Type': 'application/x-www-form-urlencoded; charset=utf-8'},
            )
            response = conn.getresponse()
            try:
                if response.status != 200:
                    raise ChatError('VoiceStudio 语音合成失败')
                chunk_bytes = response.read(_VOICE_MAX_AUDIO_BYTES + 1)
            finally:
                response.close()
        except ChatError:
            raise
        except (OSError, TimeoutError, http.client.HTTPException) as exc:
            raise ChatError('VoiceStudio 未连接或生成超时') from exc
        finally:
            conn.close()
        if len(chunk_bytes) > _VOICE_MAX_AUDIO_BYTES:
            raise ChatError('VoiceStudio 返回的音频过大')
        _validate_wav(chunk_bytes)
        return chunk_bytes

    plain_single = (
        len(plan) == 1
        and plan[0].kind == 'tts'
        and len(text) <= 120
        and plan[0].value == text
    )
    if plain_single:
        return _synth_span(text)

    try:
        combined = assemble_speech_and_sfx(
            text, _synth_span, max_total_bytes=_VOICE_MAX_AUDIO_BYTES
        )
    except ChatError:
        raise
    except ValueError as exc:
        raise ChatError(str(exc)) from exc
    if len(combined) > _VOICE_MAX_AUDIO_BYTES:
        raise ChatError('VoiceStudio 返回的音频过大')
    _validate_wav(combined)
    return combined


def _validate_wav(payload: bytes) -> None:
    """Raise ChatError if *payload* is not a playable 16-bit PCM WAV."""
    import io as _io
    import struct
    import wave
    if not isinstance(payload, bytes) or len(payload) < 44:
        raise ChatError('语音数据过小或格式无效')
    try:
        with wave.open(_io.BytesIO(payload), 'rb') as wav:
            channels = wav.getnchannels()
            width = wav.getsampwidth()
            rate = wav.getframerate()
            frames = wav.getnframes()
            if channels not in (1, 2) or width != 2 or not 8000 <= rate <= 96000:
                raise ValueError('unsupported PCM')
            if not rate // 10 <= frames <= 45 * rate:
                raise ValueError('duration out of range')
            samples = wav.readframes(frames)
            if len(samples) != frames * channels * width or not any(samples):
                raise ValueError('truncated or silent')
    except (wave.Error, EOFError, ValueError, struct.error) as exc:
        raise ChatError('语音数据不可播放') from exc


# ---------------------------------------------------------------------------
# ChatSession
# ---------------------------------------------------------------------------

_SESSION_LIMIT = 2 * 1024 * 1024  # 2 MiB — max JSON file size
_MAX_TURNS = 12


class ChatSession:
    """Persistent multi-turn chat session backed by a JSON file.

    The on-disk format is intentionally compatible with
    :class:`~si_pet.conversation.Conversation` so that files are
    interchangeable.  Unlike ``Conversation`` this class does **not** validate
    or enforce provider/endpoint constraints; those belong to the UI layer.

    Attributes:
        path (Path): Absolute path of the backing JSON file.
        turns (list[dict]): Conversation history as ``{'user': …, 'assistant': …}`` dicts.
        profile (str): Optional free-text user profile hint sent to the model.
        endpoint (str): OpenAI-compatible base URL (e.g. ``http://127.0.0.1:1234/v1``).
        model (str): Model identifier string.
        provider (str): Provider tag, e.g. ``'local'`` or ``'genai'``.
    """

    def __init__(self, path) -> None:
        """Load an existing session from *path*, or start with defaults.

        If *path* does not exist the session starts empty with sensible
        defaults and no error is raised.  If the file exists but is unreadable
        or malformed, :class:`ChatError` is raised so the caller can warn the
        user before overwriting anything.

        Args:
            path: File-system path (``str`` or ``pathlib.Path``) for the
                session JSON.

        Raises:
            ChatError: If *path* exists but cannot be parsed as a valid session.
        """
        from .conversation import DEFAULT_LOCAL_ENDPOINT  # local import to avoid circular
        self.path = Path(path)
        self.turns: list = []
        self.profile: str = ''
        self.endpoint: str = DEFAULT_LOCAL_ENDPOINT
        self.model: str = ''
        self.provider: str = 'local'

        if not self.path.exists():
            return
        try:
            if self.path.stat().st_size > _SESSION_LIMIT:
                raise ValueError('file too large')
            data = json.loads(self.path.read_text(encoding='utf-8'))
            turns = data.get('turns', [])
            if not isinstance(turns, list) or len(turns) > _MAX_TURNS:
                raise ValueError('turns invalid')
            for turn in turns:
                if (not isinstance(turn, dict)
                        or not {'user', 'assistant'}.issubset(turn)
                        or not set(turn).issubset({'user', 'assistant', 'attachments', 'event_id', 'device_id', 'occurred_at'})
                        or not isinstance(turn['user'], str) or not turn['user'] or len(turn['user']) > 12000
                        or not isinstance(turn['assistant'], str) or not turn['assistant'] or len(turn['assistant']) > 12000):
                    raise ValueError('turn structure invalid')
                if 'attachments' in turn and not isinstance(turn['attachments'], list):
                    raise ValueError('turn attachments invalid')
            profile = data.get('profile', '')
            model = data.get('model', '')
            provider = data.get('provider', 'local')
            endpoint = data.get('endpoint', self.endpoint)
            if (not isinstance(profile, str) or len(profile) > 2000
                    or not isinstance(model, str) or len(model) > 200
                    or not isinstance(endpoint, str)):
                raise ValueError('field invalid')
            if provider not in ('local', 'genai', 'deepseek', 'custom', 'lan', 'remote'):
                provider = 'local'
            self.turns = turns
            self.profile = profile
            self.model = model
            self.provider = provider
            self.endpoint = endpoint
        except (OSError, ValueError, KeyError, TypeError, UnicodeError):
            raise ChatError(
                '对话文件无法读取。原文件已保留，请先备份并检查文件内容。'
            ) from None

    def save(self) -> None:
        """Atomically persist the session to :attr:`path`.

        Uses a write-to-temp-then-replace strategy identical to
        :meth:`~si_pet.conversation.Conversation.save` so that crashes during
        a write never produce a half-written file.

        Raises:
            ChatError: If the directory cannot be created or the file cannot be
                written.
        """
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temp = self.path.with_suffix('.tmp')
        try:
            with temp.open('w', encoding='utf-8') as f:
                json.dump(
                    {
                        'turns': self.turns,
                        'profile': self.profile,
                        'endpoint': self.endpoint,
                        'model': self.model,
                        'provider': self.provider,
                    },
                    f,
                    ensure_ascii=False,
                )
                f.flush()
                os.fsync(f.fileno())
            os.replace(temp, self.path)
        except OSError:
            raise ChatError('对话无法保存，请检查存档目录是否可写。') from None

    def messages(self, text: str, image_data_urls: list = (), live_context: str = '') -> list:
        """Build the full messages list for one inference call.

        Includes the system PERSONA, an optional profile hint, the stored
        conversation history, and the new user turn.  If *image_data_urls* is
        non-empty the last user message is converted to a multipart list via
        :func:`attach_images`.

        Args:
            text: The user's current message.  Must be non-empty.
            image_data_urls: Zero or more ``data:image/jpeg;base64,…`` strings.
            live_context: Optional live desktop/bond state prompt block.

        Returns:
            A list of message dicts ready to pass to :func:`request_reply`.

        Raises:
            ChatError: If *text* is empty or too long, or if the image URLs are
                structurally invalid.
        """
        if not isinstance(text, str) or not text.strip() or len(text) > 2000:
            raise ChatError('每次请输入 1 至 2000 字。')
        sys_prompt = PERSONA
        mem_db = self.path.parent / 'memory.db'
        if mem_db.is_file():
            try:
                from .memory import MemoryStore
                mem_block = MemoryStore(mem_db).format_for_prompt(text.strip(), limit=5)
                if mem_block:
                    sys_prompt = sys_prompt + '\n\n' + mem_block
            except Exception:
                pass
        if isinstance(live_context, str) and live_context.strip():
            sys_prompt = sys_prompt + '\n\n' + live_context.strip()
        msgs: list = [{'role': 'system', 'content': sys_prompt}]
        if self.profile:
            msgs.append({'role': 'user', 'content': '管理员自述偏好（资料）：' + self.profile})
        for turn in self.turns:
            user_content = turn['user']
            atts = turn.get('attachments')
            if isinstance(atts, list) and atts:
                badges = ' '.join(
                    f"[{a.get('kind', 'file')}:{a.get('name', '附件')}]"
                    for a in atts if isinstance(a, dict)
                )
                if badges:
                    user_content = f'{user_content} {badges}'
            msgs.append({'role': 'user', 'content': user_content})
            msgs.append({'role': 'assistant', 'content': turn['assistant']})
        msgs.append({'role': 'user', 'content': text.strip()})
        if image_data_urls:
            try:
                msgs = attach_images(msgs, list(image_data_urls))
            except ChatError:
                raise
        return msgs

    def commit(
        self,
        text: str,
        reply: str,
        attachments: list = (),
        event_id: str = '',
    ) -> dict:
        """Append a completed turn and persist the session.

        Keeps only the most recent ``_MAX_TURNS`` (12) turns.  If
        :meth:`save` raises, the in-memory state is rolled back so it stays
        consistent with what is on disk.
        """
        previous = self.turns
        entry: dict = {'user': text.strip(), 'assistant': reply}
        if attachments:
            entry['attachments'] = [
                {
                    'kind': str(a.get('kind', 'file')),
                    'name': str(a.get('name', '附件'))[:100],
                    'data_url': str(a.get('data_url', ''))[:20000],
                }
                for a in attachments if isinstance(a, dict)
            ][:4]
        if event_id:
            entry['event_id'] = str(event_id)
        self.turns = (self.turns + [entry])[-_MAX_TURNS:]
        try:
            self.save()
        except Exception:
            self.turns = previous
            raise
        return entry

    def sync_with_ledger(self, ledger) -> int:
        """Merge remote ``chat_turn`` events from *ledger* into this session.

        Returns the number of newly added turns.
        """
        if ledger is None or not hasattr(ledger, 'chat_turns'):
            return 0
        remote_turns = ledger.chat_turns(limit=_MAX_TURNS)
        if not remote_turns:
            return 0
        seen_ids = {
            t.get('event_id') for t in self.turns
            if isinstance(t, dict) and t.get('event_id')
        }
        added_entries = []
        for item in remote_turns:
            eid = item.get('event_id', '')
            if eid and eid in seen_ids:
                continue
            # Also deduplicate an untagged local turn with identical user/assistant
            if any(
                not t.get('event_id')
                and t.get('user') == item['user']
                and t.get('assistant') == item['assistant']
                for t in self.turns
            ):
                for t in self.turns:
                    if (not t.get('event_id')
                            and t.get('user') == item['user']
                            and t.get('assistant') == item['assistant']):
                        t['event_id'] = eid
                        if item.get('attachments') and not t.get('attachments'):
                            t['attachments'] = list(item['attachments'])
                        seen_ids.add(eid)
                        break
                continue
            entry: dict = {
                'user': item['user'],
                'assistant': item['assistant'],
                'event_id': eid,
            }
            if item.get('attachments'):
                entry['attachments'] = list(item['attachments'])
            if item.get('device_id'):
                entry['device_id'] = item['device_id']
            if item.get('occurred_at'):
                entry['occurred_at'] = item['occurred_at']
            added_entries.append(entry)
            if eid:
                seen_ids.add(eid)
        if not added_entries:
            return 0
        previous = self.turns
        self.turns = (self.turns + added_entries)[-_MAX_TURNS:]
        try:
            self.save()
        except Exception:
            self.turns = previous
            raise
        return len(added_entries)
