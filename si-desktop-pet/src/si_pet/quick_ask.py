"""Endfield-styled floating Quick Ask Bar anchored beside Si on the desktop.

Lets the user fire off a quick question or casual line without opening the full
chat window. Shares ``multimodal_conversation.json`` and long-term memory with
``MultimodalDialog``, streams replies directly into Si's desktop ``Bubble``,
syncs mood/pose tags, and streams sentence-chunked voice audio when enabled.
"""
from __future__ import annotations

import threading
import time
from pathlib import Path

from PySide6.QtCore import Qt, QRectF, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from . import chat_backend, native
from .bond import build_live_context_prompt, get_runtime_api_key
from .chat_backend import ChatError, ChatSession
from .chat_ui import DEFAULT_OLLAMA_ENDPOINT, DEFAULT_OLLAMA_MODEL, resolve_local_chat_model
from .conversation import (
    ConversationError,
    GENAI_DEFAULT_API_KEY,
    GENAI_DEFAULT_MODEL,
    PROVIDERS,
    endpoint_for_provider,
    validate_model_for_send,
)
from .streaming import stream_chat_reply
from .theme import theme_colors
from .voice import SentenceVoiceStreamer


class QuickAskBar(QWidget):
    """Compact translucent Endfield HUD capsule floating beside Si."""

    stream_delta = Signal(int, str, str)   # (gen, clean_partial_text, mood)
    stream_pose = Signal(int, str)         # (gen, pose)
    stream_done = Signal(int, str, str)    # (gen, final_reply, error)
    level_changed = Signal(float)
    asr_ready = Signal(str, str)           # (text, error)

    def __init__(self, pet, ctrl, data_dir: Path, open_full_chat=None, voice=None):
        super().__init__(None)
        self.pet = pet
        self.ctrl = ctrl
        self.data_dir = Path(data_dir)
        self.open_full_chat = open_full_chat
        self.voice = voice
        self.session_path = self.data_dir / 'multimodal_conversation.json'

        self._busy = False
        self._gen = 0
        self._cancel = threading.Event()
        self._active_streamer: SentenceVoiceStreamer | None = None
        self._pending_user_text = ''
        self._pending_image: bytes | None = None
        self._current_mood: str | None = None
        self._recorder = None

        flags = (
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowStaysOnTopHint
        )
        self.setWindowFlags(flags)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        if native.MACOS:
            self.setAttribute(Qt.WidgetAttribute.WA_MacAlwaysShowToolWindow, True)

        self.setFixedWidth(452)
        root = QVBoxLayout(self)
        root.setContentsMargins(12, 10, 12, 10)
        root.setSpacing(6)

        row = QHBoxLayout()
        row.setSpacing(6)

        self.input = QLineEdit()
        self.input.setObjectName('quickAskInput')
        self.input.setPlaceholderText('和祀快聊一句…（回车发送 · Esc 收起）')
        self.input.setStyleSheet(
            'QLineEdit#quickAskInput{background:#1b1e23;color:#f2f4f8;'
            'border:1px solid #484d56;border-radius:14px;padding:6px 12px;'
            'font:12.5px "Microsoft YaHei UI","PingFang SC";}'
            'QLineEdit#quickAskInput:focus{border:1px solid #ffde00;}'
        )
        self.input.returnPressed.connect(self.submit)
        row.addWidget(self.input, 1)

        btn_css = (
            'QPushButton{background:#343840;color:#eceff4;border:1px solid #525761;'
            'border-radius:13px;padding:4px 9px;font:12px "Microsoft YaHei UI";font-weight:600;}'
            'QPushButton:hover{background:#434852;border-color:#ffde00;}'
            'QPushButton:checked{background:#ffde00;color:#191919;border-color:#ffde00;}'
        )

        self.screen_btn = QPushButton('📷')
        self.screen_btn.setToolTip('附上当前屏幕截图（仅本次发送使用，绝不后台偷拍）')
        self.screen_btn.setFixedSize(32, 28)
        self.screen_btn.setStyleSheet(btn_css)
        self.screen_btn.clicked.connect(self.capture_screen_glance)
        row.addWidget(self.screen_btn)

        self.mic_btn = QPushButton('🎙')
        self.mic_btn.setToolTip('按住说话（松开自动转写 · 自动打断祀当前播报）')
        self.mic_btn.setFixedSize(32, 28)
        self.mic_btn.setStyleSheet(btn_css)
        self.mic_btn.pressed.connect(self._on_mic_pressed)
        self.mic_btn.released.connect(self._on_mic_released)
        row.addWidget(self.mic_btn)

        self.expand_btn = QPushButton('↗')
        self.expand_btn.setToolTip('展开完整 Chat / Task 工作台')
        self.expand_btn.setFixedSize(30, 28)
        self.expand_btn.setStyleSheet(btn_css)
        self.expand_btn.clicked.connect(self._open_full_dialog)
        row.addWidget(self.expand_btn)

        self.send_btn = QPushButton('发送')
        self.send_btn.setFixedHeight(28)
        self.send_btn.setStyleSheet(
            'QPushButton{background:#ffde00;color:#191919;border:none;border-radius:13px;'
            'padding:4px 12px;font:12px "Microsoft YaHei UI";font-weight:700;}'
            'QPushButton:hover{background:#ffe84d;}'
        )
        self.send_btn.clicked.connect(self._on_send_or_stop)
        row.addWidget(self.send_btn)
        root.addLayout(row)

        self.status_lbl = QLabel('Alt+S 或中键点祀呼出 · 支持流式秒回')
        self.status_lbl.setStyleSheet('color:#a4aab4;font:11px "Microsoft YaHei UI";')
        root.addWidget(self.status_lbl)

        self.stream_delta.connect(self._on_stream_delta, Qt.ConnectionType.QueuedConnection)
        self.stream_pose.connect(self._on_stream_pose, Qt.ConnectionType.QueuedConnection)
        self.stream_done.connect(self._on_stream_done, Qt.ConnectionType.QueuedConnection)
        self.level_changed.connect(self._apply_speaking_level, Qt.ConnectionType.QueuedConnection)
        self.asr_ready.connect(self._on_asr_ready, Qt.ConnectionType.QueuedConnection)

    def paintEvent(self, _event):
        c = theme_colors()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = float(self.width()), float(self.height())
        p.setPen(QPen(QColor(255, 255, 255, 60), 1.0))
        p.setBrush(QColor(30, 33, 38, 242))
        p.drawRoundedRect(QRectF(1.0, 1.0, w - 2.0, h - 2.0), 8.0, 8.0)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(c['gold_accent']))
        p.drawRect(QRectF(2.0, 10.0, 3.0, h - 20.0))

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.hide()
            return
        super().keyPressEvent(event)

    def position_near_pet(self):
        screen = QApplication.screenAt(self.pet.geometry().center()) or QApplication.primaryScreen()
        g = screen.availableGeometry()
        self.adjustSize()
        x = max(g.left() + 10, min(g.right() - self.width() - 10, self.pet.x() + (self.pet.width() - self.width()) // 2))
        y = self.pet.y() + self.pet.height() + 6
        if y + self.height() > g.bottom() - 8:
            y = max(g.top() + 10, self.pet.y() - self.height() - 8)
        self.move(x, y)

    def toggle(self):
        if self.isVisible():
            self.hide()
        else:
            last_p = str(getattr(self.ctrl, 'last_proactive_utterance', '') or '').strip()
            last_at = float(getattr(self.ctrl, 'last_proactive_at', 0.0) or 0.0)
            if last_p and last_at > 0 and (time.monotonic() - last_at) <= 300.0 and not self._busy:
                snippet = last_p[:24] + ('…' if len(last_p) > 24 else '')
                self.status_lbl.setText(f'接祀刚才的话：「{snippet}」· 回车直接聊')
            self.position_near_pet()
            self.show()
            self.raise_()
            self.activateWindow()
            self.input.setFocus(Qt.FocusReason.ActiveWindowFocusReason)

    def _open_full_dialog(self):
        self.hide()
        if callable(self.open_full_chat):
            self.open_full_chat()

    def _apply_speaking_level(self, level: float):
        if hasattr(self.ctrl, 'speaking_level'):
            self.ctrl.speaking_level = level
        if hasattr(self.pet, 'bubble') and hasattr(self.pet.bubble, 'set_speaking_level'):
            self.pet.bubble.set_speaking_level(level)

    def capture_screen_glance(self):
        """Explicit user-triggered screen capture attached to the next quick message."""
        try:
            from .screen_capture import capture_screen_bytes
            raw = capture_screen_bytes(target='primary', hide_widgets=(self,))
            self._pending_image = raw
            self.status_lbl.setText('📷 已附上当前屏幕截图（仅本次发送，绝不后台截屏）')
            self.input.setFocus()
        except Exception as exc:
            self.status_lbl.setText(f'截屏未就绪：{exc}')

    def _on_mic_pressed(self):
        if self.voice is not None and hasattr(self.voice, 'interrupt'):
            self.voice.interrupt()
        if self._active_streamer is not None:
            self._active_streamer.interrupt()
        try:
            from .asr_input import WinMMRecorder
            self._recorder = WinMMRecorder()
            self._recorder.start()
            self.status_lbl.setText('🎙 正在聆听…松开即可转写（已暂停播报）')
        except Exception as exc:
            self._recorder = None
            self.status_lbl.setText(f'麦克风暂不可用：{exc}')

    def _on_mic_released(self):
        rec = self._recorder
        self._recorder = None
        if rec is None:
            return
        self.status_lbl.setText('🎙 正在通过本机 VoiceStudio 转写语音…')

        def _transcribe():
            try:
                wav_bytes = rec.stop()
                if not wav_bytes:
                    self.asr_ready.emit('', '录音太短，请按住说话稍久一点。')
                    return
                from .asr_input import transcribe_wav_via_voicestudio
                text = transcribe_wav_via_voicestudio(wav_bytes)
                self.asr_ready.emit(text, '')
            except Exception as exc:
                self.asr_ready.emit('', str(exc))

        threading.Thread(target=_transcribe, daemon=True, name='si-quick-asr').start()

    def _on_asr_ready(self, text: str, error: str):
        if error:
            self.status_lbl.setText(error)
            return
        clean = (text or '').strip()
        if not clean:
            self.status_lbl.setText('未识别到清晰语音，请重试。')
            return
        existing = self.input.text().strip()
        self.input.setText((existing + ' ' + clean).strip() if existing else clean)
        self.status_lbl.setText('已转写完成，按回车发送或继续编辑。')
        self.input.setFocus()

    def _on_send_or_stop(self):
        if self._busy:
            self.cancel()
        else:
            self.submit()

    def cancel(self):
        self._cancel.set()
        if self._active_streamer is not None:
            self._active_streamer.interrupt()
            self._active_streamer = None
        self._busy = False
        if hasattr(self.ctrl, 'is_thinking'):
            self.ctrl.is_thinking = False
        self.send_btn.setText('发送')
        self.status_lbl.setText('已停止本次回复。')

    def _load_session(self) -> ChatSession:
        had_file = self.session_path.exists()
        session = ChatSession(self.session_path)
        if not had_file:
            session.provider = 'local'
            session.endpoint = DEFAULT_OLLAMA_ENDPOINT
            session.model = DEFAULT_OLLAMA_MODEL
        return session

    def submit(self):
        if self._busy:
            return
        text = self.input.text().strip()
        img_snap = self._pending_image
        if not text and not img_snap:
            self.status_lbl.setText('先输入一句话或点击 📷 附带当前屏幕。')
            return
        try:
            session = self._load_session()
            provider = session.provider if session.provider in PROVIDERS else 'local'
            endpoint = endpoint_for_provider(provider, session.endpoint or DEFAULT_OLLAMA_ENDPOINT)
            model = validate_model_for_send(provider, session.model or (GENAI_DEFAULT_MODEL if provider == 'genai' else DEFAULT_OLLAMA_MODEL))
            api_key = get_runtime_api_key(provider) or (GENAI_DEFAULT_API_KEY if provider == 'genai' else '')
            if provider == 'deepseek' and not api_key:
                raise ConversationError('DeepSeek API Key 仅留内存，请先点 ↗ 在大窗里填一次 Key。')
            if provider == 'deepseek' and img_snap:
                raise ConversationError('DeepSeek 官方 API 仅支持纯文字，请清除截屏或切本机视觉模型。')
        except (ConversationError, ChatError) as exc:
            self.status_lbl.setText(str(exc))
            return

        effective_text = text or '帮我看看这张屏幕截图'
        self._gen += 1
        gen = self._gen
        self._busy = True
        if hasattr(self.ctrl, 'is_thinking'):
            self.ctrl.is_thinking = True
        self._cancel.clear()
        self._pending_user_text = effective_text
        self._pending_image = None
        self._current_mood = None
        self.send_btn.setText('停止')
        self.input.clear()
        self.status_lbl.setText('祀正在组织回复…')

        if self.voice is not None and hasattr(self.voice, 'interrupt'):
            self.voice.interrupt()

        store = getattr(self.ctrl, 'store', None)
        voice_allowed = False
        if store is not None:
            try:
                voice_allowed, _ = native.voice_output_allowed(store)
            except Exception:
                voice_allowed = False

        streamer = None
        if voice_allowed:
            profile_id = '06332768'
            try:
                val = store['voice_profile_id']
                if isinstance(val, str) and val.strip():
                    profile_id = val.strip()
            except Exception:
                pass
            streamer = SentenceVoiceStreamer(
                synthesize_fn=chat_backend.synthesize_voice,
                volume_fn=lambda: int(float(store['voice_volume'])) if store is not None else 65,
                allowed_fn=lambda: native.voice_output_allowed(store)[0] if store is not None else False,
                on_level=lambda lvl: self.level_changed.emit(lvl),
                profile_id=profile_id,
            )
            self._active_streamer = streamer
            if self.voice is not None and hasattr(self.voice, 'register_streamer'):
                self.voice.register_streamer(streamer)

        def work():
            image_urls = []
            if img_snap:
                try:
                    image_urls.append(chat_backend.prepare_image_attachment(img_snap))
                except Exception as exc:
                    self.stream_done.emit(gen, '', f'截屏处理失败：{exc}')
                    return
            try:
                live_ctx = build_live_context_prompt(getattr(self.ctrl, 'store', None), self.ctrl)
                messages = session.messages(effective_text, image_urls, live_context=live_ctx)
                req_model = resolve_local_chat_model(provider, endpoint, model, bool(image_urls))
                reply = stream_chat_reply(
                    endpoint,
                    req_model,
                    messages,
                    api_key=api_key,
                    provider=provider,
                    on_delta=lambda partial: self.stream_delta.emit(gen, partial, self._current_mood or ''),
                    on_sentence=lambda sent: streamer.push(sent) if streamer is not None else None,
                    on_tag=lambda mood, pose: self._handle_worker_tag(gen, mood, pose),
                    cancel_check=self._cancel.is_set,
                )
                if streamer is not None:
                    streamer.finish()
                session.commit(effective_text, reply)
                try:
                    from .memory import auto_remember_turn
                    auto_remember_turn(self.data_dir, effective_text, reply)
                except Exception:
                    pass
                self.stream_done.emit(gen, reply, '')
            except ConversationError as exc:
                if streamer is not None:
                    streamer.interrupt()
                self.stream_done.emit(gen, '', str(exc))
            except Exception:
                if streamer is not None:
                    streamer.interrupt()
                self.stream_done.emit(gen, '', '快聊暂时未能完成，请重试。')

        threading.Thread(target=work, daemon=True, name='si-quick-ask').start()

    def _handle_worker_tag(self, gen: int, mood: str | None, pose: str | None):
        if mood:
            self._current_mood = mood
        if pose:
            self.stream_pose.emit(gen, pose)

    def _on_stream_delta(self, gen: int, partial: str, mood: str):
        if gen != self._gen or not partial:
            return
        if hasattr(self.ctrl, 'is_thinking'):
            self.ctrl.is_thinking = False
        self.pet.bubble.speak(partial, self.pet, mood_override=mood or None, hold_ms=10000)

    def _on_stream_pose(self, gen: int, pose: str):
        if gen != self._gen or not pose:
            return
        if hasattr(self.ctrl, 'perform') and not getattr(self.ctrl, 'focus_end', None):
            try:
                self.ctrl.perform(pose, announce=False)
            except Exception:
                pass

    def _on_stream_done(self, gen: int, reply: str, error: str):
        if gen != self._gen:
            return
        self._busy = False
        if hasattr(self.ctrl, 'is_thinking'):
            self.ctrl.is_thinking = False
        self.send_btn.setText('发送')
        if error:
            self.status_lbl.setText(error)
            if hasattr(self.ctrl, 'perform'):
                try:
                    self.ctrl.perform('failed', announce=False)
                except Exception:
                    pass
            return
        if hasattr(self.ctrl, 'on_chat_turn_completed'):
            try:
                self.ctrl.on_chat_turn_completed(self._pending_user_text, reply, self._current_mood)
            except Exception:
                pass
        hold = max(5600, min(14000, 2800 + len(reply) * 140))
        self.pet.bubble.speak(reply, self.pet, mood_override=self._current_mood, hold_ms=hold)
        self.status_lbl.setText('已同步写入对话记录（Alt+S 收起 / 继续聊）')
