"""Push-to-Talk microphone capture (WinMM ctypes) + local VoiceStudio STT client.

Zero extra pip dependencies and zero C-drive installs:
- Records 16 kHz / 16-bit / mono PCM directly via Windows ``winmm.dll`` ``waveIn*`` APIs.
- Transcribes recorded WAV audio through the user's already-installed local VoiceStudio
  OpenAI-compatible endpoint ``POST http://127.0.0.1:3900/v1/audio/transcriptions``.
"""
from __future__ import annotations

import ctypes
import http.client
import io
import json
import sys
import threading
import time
import urllib.parse
import uuid
import wave


class AsrUnavailableError(RuntimeError):
    """Raised when local recording or VoiceStudio transcription is unavailable."""


def build_wav_bytes(pcm_bytes: bytes, sample_rate: int = 16000, channels: int = 1) -> bytes:
    """Wrap raw 16-bit little-endian PCM bytes in a valid RIFF WAV header."""
    if not pcm_bytes:
        return b''
    buf = io.BytesIO()
    with wave.open(buf, 'wb') as w:
        w.setnchannels(channels)
        w.setsampwidth(2)
        w.setframerate(sample_rate)
        w.writeframes(pcm_bytes)
    return buf.getvalue()


if sys.platform == 'win32':
    class _WAVEFORMATEX(ctypes.Structure):
        _fields_ = [
            ('wFormatTag', ctypes.c_ushort),
            ('nChannels', ctypes.c_ushort),
            ('nSamplesPerSec', ctypes.c_uint),
            ('nAvgBytesPerSec', ctypes.c_uint),
            ('nBlockAlign', ctypes.c_ushort),
            ('wBitsPerSample', ctypes.c_ushort),
            ('cbSize', ctypes.c_ushort),
        ]

    class _WAVEHDR(ctypes.Structure):
        _fields_ = [
            ('lpData', ctypes.c_void_p),
            ('dwBufferLength', ctypes.c_uint),
            ('dwBytesRecorded', ctypes.c_uint),
            ('dwUser', ctypes.c_size_t),
            ('dwFlags', ctypes.c_uint),
            ('dwLoops', ctypes.c_uint),
            ('lpNext', ctypes.c_void_p),
            ('reserved', ctypes.c_size_t),
        ]


class WinMMRecorder:
    """Pure-ctypes 16 kHz mono PCM microphone recorder using Windows ``winmm.dll``."""

    _WAVE_FORMAT_PCM = 1
    _WAVE_MAPPER = 0xFFFFFFFF
    _WHDR_DONE = 0x00000001

    def __init__(self, sample_rate: int = 16000, chunk_ms: int = 200, max_seconds: int = 30):
        self.sample_rate = int(sample_rate)
        self.chunk_bytes = int(self.sample_rate * 2 * (chunk_ms / 1000.0))
        self.max_seconds = int(max_seconds)
        self._handle = ctypes.c_void_p(0)
        self._stop_ev = threading.Event()
        self._thread: threading.Thread | None = None
        self._chunks: list[bytes] = []
        self._buffers: list = []
        self._headers: list = []
        self._running = False

    def start(self) -> None:
        if sys.platform != 'win32':
            raise AsrUnavailableError('内置按住说话录音目前仅支持 Windows。')
        if self._running:
            return
        winmm = ctypes.windll.winmm
        if winmm.waveInGetNumDevs() <= 0:
            raise AsrUnavailableError('未检测到可用的麦克风设备。')

        fmt = _WAVEFORMATEX(
            wFormatTag=self._WAVE_FORMAT_PCM,
            nChannels=1,
            nSamplesPerSec=self.sample_rate,
            nAvgBytesPerSec=self.sample_rate * 2,
            nBlockAlign=2,
            wBitsPerSample=16,
            cbSize=0,
        )
        res = winmm.waveInOpen(
            ctypes.byref(self._handle),
            self._WAVE_MAPPER,
            ctypes.byref(fmt),
            0,
            0,
            0,
        )
        if res != 0:
            raise AsrUnavailableError(f'无法打开麦克风（WinMM 错误码 {res}）。')

        self._chunks = []
        self._buffers = []
        self._headers = []
        for _ in range(4):
            buf = ctypes.create_string_buffer(self.chunk_bytes)
            hdr = _WAVEHDR()
            hdr.lpData = ctypes.addressof(buf)
            hdr.dwBufferLength = self.chunk_bytes
            winmm.waveInPrepareHeader(self._handle, ctypes.byref(hdr), ctypes.sizeof(hdr))
            winmm.waveInAddBuffer(self._handle, ctypes.byref(hdr), ctypes.sizeof(hdr))
            self._buffers.append(buf)
            self._headers.append(hdr)

        if winmm.waveInStart(self._handle) != 0:
            self._cleanup_device()
            raise AsrUnavailableError('无法启动麦克风录音。')

        self._stop_ev.clear()
        self._running = True
        self._thread = threading.Thread(target=self._pump_loop, daemon=True, name='si-winmm-rec')
        self._thread.start()

    def _pump_loop(self) -> None:
        winmm = ctypes.windll.winmm
        deadline = time.monotonic() + self.max_seconds
        while not self._stop_ev.is_set() and time.monotonic() < deadline:
            for buf, hdr in zip(self._buffers, self._headers):
                if hdr.dwFlags & self._WHDR_DONE:
                    n = int(hdr.dwBytesRecorded)
                    if n > 0:
                        self._chunks.append(buf.raw[:n])
                    if not self._stop_ev.is_set():
                        hdr.dwBytesRecorded = 0
                        hdr.dwFlags &= ~self._WHDR_DONE
                        winmm.waveInAddBuffer(self._handle, ctypes.byref(hdr), ctypes.sizeof(hdr))
            time.sleep(0.03)

    def _cleanup_device(self) -> None:
        if sys.platform != 'win32' or not self._handle.value:
            return
        winmm = ctypes.windll.winmm
        try:
            winmm.waveInStop(self._handle)
            winmm.waveInReset(self._handle)
            for buf, hdr in zip(self._buffers, self._headers):
                n = int(hdr.dwBytesRecorded)
                if n > 0 and (hdr.dwFlags & self._WHDR_DONE):
                    self._chunks.append(buf.raw[:n])
                winmm.waveInUnprepareHeader(self._handle, ctypes.byref(hdr), ctypes.sizeof(hdr))
            winmm.waveInClose(self._handle)
        finally:
            self._handle = ctypes.c_void_p(0)
            self._buffers = []
            self._headers = []

    def stop(self) -> bytes:
        if not self._running:
            return b''
        self._stop_ev.set()
        if self._thread is not None:
            self._thread.join(timeout=1.5)
            self._thread = None
        self._cleanup_device()
        self._running = False
        pcm = b''.join(self._chunks)
        if len(pcm) < self.sample_rate // 4:  # < 0.125s
            return b''
        return build_wav_bytes(pcm, sample_rate=self.sample_rate, channels=1)


def _encode_multipart(fields: dict[str, str], file_field: str, filename: str, data: bytes, content_type: str) -> tuple[bytes, str]:
    boundary = f'----SiBoundary{uuid.uuid4().hex}'
    parts: list[bytes] = []
    for k, v in fields.items():
        parts.append(
            f'--{boundary}\r\n'
            f'Content-Disposition: form-data; name="{k}"\r\n\r\n'
            f'{v}\r\n'.encode('utf-8')
        )
    parts.append(
        f'--{boundary}\r\n'
        f'Content-Disposition: form-data; name="{file_field}"; filename="{filename}"\r\n'
        f'Content-Type: {content_type}\r\n\r\n'.encode('utf-8')
        + data
        + b'\r\n'
    )
    parts.append(f'--{boundary}--\r\n'.encode('utf-8'))
    return b''.join(parts), f'multipart/form-data; boundary={boundary}'


def transcribe_wav_via_voicestudio(
    wav_bytes: bytes,
    base_url: str = 'http://127.0.0.1:3900',
    *,
    language: str = 'zh',
    timeout: float = 25.0,
) -> str:
    """Send WAV audio to local VoiceStudio ``POST /v1/audio/transcriptions`` (loopback only)."""
    if not wav_bytes:
        raise AsrUnavailableError('没有录到有效音频。')
    parsed = urllib.parse.urlsplit(base_url)
    if parsed.scheme != 'http' or parsed.hostname not in ('127.0.0.1', 'localhost') or parsed.port is None:
        raise AsrUnavailableError('本地语音转写仅允许连接本机 VoiceStudio 回环地址。')

    body, ctype = _encode_multipart(
        {'model': 'whisper-1', 'language': language, 'response_format': 'json'},
        'file',
        'speech.wav',
        wav_bytes,
        'audio/wav',
    )
    conn = http.client.HTTPConnection(parsed.hostname, parsed.port, timeout=timeout)
    try:
        conn.request('POST', '/v1/audio/transcriptions', body=body, headers={'Content-Type': ctype})
        resp = conn.getresponse()
        raw = resp.read(2 * 1024 * 1024)
        status = resp.status
    except (OSError, TimeoutError, ConnectionError) as exc:
        raise AsrUnavailableError(
            '未连接到本机 VoiceStudio（127.0.0.1:3900），请先在设置页点击“连接本机 VoiceStudio 引擎”。'
        ) from exc
    finally:
        conn.close()

    if status == 409:
        raise AsrUnavailableError(
            'VoiceStudio 尚未下载离线听写模型，请先在 VoiceStudio「听写」页下载任意中文模型。'
        )
    if status != 200:
        raise AsrUnavailableError(f'VoiceStudio 语音转写失败（HTTP {status}）。')
    try:
        payload = json.loads(raw.decode('utf-8'))
        text = str(payload.get('text', '')).strip() if isinstance(payload, dict) else ''
        return text
    except (ValueError, UnicodeError) as exc:
        raise AsrUnavailableError('VoiceStudio 返回的转写格式无法识别。') from exc
