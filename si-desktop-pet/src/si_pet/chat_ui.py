"""Multimodal chat dialog for the Si desktop pet.

Supports dragging/pasting images (up to 4) and an optional voice reply.
All network calls and voice synthesis run in worker threads; the Qt main
thread is never blocked.
"""
import os
import tempfile
import threading
import urllib.parse
from pathlib import Path

from PySide6.QtCore import Signal, Qt, QEvent, QBuffer, QIODevice
from PySide6.QtGui import QFont, QClipboard, QImage, QKeyEvent
from PySide6.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QLabel,
    QLineEdit, QTextEdit, QTextBrowser, QPushButton, QComboBox, QCompleter,
    QFormLayout, QApplication, QWidget, QFrame)

from .agent_runtime import AgentRuntime, AgentStep
from .agent_slaves import SlaveManager
from .agent_tools import (
    AgentConfig,
    ToolContext,
    build_default_registry,
    load_agent_config,
    save_agent_config,
)

from .conversation import (CUSTOM_DEFAULT_ENDPOINT, ConversationError, DEEPSEEK_DEFAULT_ENDPOINT,
    DEEPSEEK_DEFAULT_MODEL, DEFAULT_GENAI_ENDPOINT,
    DEFAULT_LOCAL_ENDPOINT, GENAI_DEFAULT_API_KEY, GENAI_DEFAULT_MODEL,
    GENAI_NO_MATCH_MESSAGE, LAN_DEFAULT_ENDPOINT, MODELS_EMPTY_MESSAGE,
    PROVIDERS, REMOTE_DEFAULT_ENDPOINT,
    endpoint_for_provider, fetch_models as fetch_models_request, filter_genai_models,
    local_endpoint, looks_like_gpt_model, request_reply,
    resolve_genai_model, validate_model_for_send)
_ORIG_REQUEST_REPLY = request_reply
from . import chat_backend, native
from .chat_backend import ChatSession, ChatError
from .streaming import stream_chat_reply
from .theme import bind_theme, dialog_stylesheet
from .chat_widgets import build_config_drawer, render_transcript_html
from .voice import SentenceVoiceStreamer, scaled_wav

try:
    import winsound
except ImportError:
    winsound = None

_MAX_IMAGES = 4
_ALLOWED_IMAGE_EXTS = frozenset(('.jpg', '.jpeg', '.png', '.gif', '.webp'))
DEFAULT_OLLAMA_ENDPOINT = 'http://127.0.0.1:11434/v1'
DEFAULT_OLLAMA_MODEL = 'si-qwen35-9b-tuned'
DEFAULT_OLLAMA_VISION_MODEL = 'si-qwen2.5vl-3b-lora:latest'


def resolve_local_chat_model(provider: str, endpoint: str, model: str, has_images: bool) -> str:
    """Route Ollama image turns (local port 11434, LAN, or remote tunnel) to the vision LoRA."""
    if not has_images or provider not in ('local', 'lan', 'remote'):
        return model
    if provider != 'remote':
        try:
            port = urllib.parse.urlsplit(endpoint).port
        except ValueError:
            return model
        if port != 11434:
            return model
    if model.strip().lower() in ('si-qwen2.5-3b-lang-lora:latest', 'si-qwen2.5-3b-lang-lora'):
        return DEFAULT_OLLAMA_VISION_MODEL
    return model


class AgentConfirmDialog(QDialog):
    """Endfield-styled explicit confirmation modal for L3/L4 Agent actions."""

    def __init__(self, title: str, body: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle(title or '安全确认')
        self.setModal(True)
        self.setMinimumSize(460, 280)
        self.setStyleSheet(
            'QDialog{background:#23262b;color:#f2f4f8;font-family:"Microsoft YaHei UI";}'
            'QLabel#head{background:#ffde00;color:#191919;font-weight:700;font-size:13px;padding:8px 12px;border-radius:3px;}'
            'QTextEdit{background:#191b1f;color:#e6e9ef;border:1px solid #484d56;border-radius:4px;padding:8px;font-size:12px;}'
            'QPushButton{background:#343840;color:#f2f4f8;border:1px solid #525761;border-radius:14px;padding:6px 18px;font-weight:600;}'
            'QPushButton:hover{background:#434852;}'
            'QPushButton#allow{background:#ffde00;color:#191919;border:none;font-weight:700;}'
            'QPushButton#allow:hover{background:#ffe84d;}'
        )
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(10)

        head = QLabel(f'▼// {title}')
        head.setObjectName('head')
        lay.addWidget(head)

        detail = QTextEdit()
        detail.setReadOnly(True)
        detail.setPlainText(body)
        lay.addWidget(detail, 1)

        note = QLabel('仅在你确认目标与内容无误时点击“允许本次执行”；拒绝后祀会立即中止该步。')
        note.setStyleSheet('color:#a4aab4;font-size:11px;')
        note.setWordWrap(True)
        lay.addWidget(note)

        row = QHBoxLayout()
        row.addStretch(1)
        deny_btn = QPushButton('拒绝')
        deny_btn.clicked.connect(self.reject)
        allow_btn = QPushButton('允许本次执行')
        allow_btn.setObjectName('allow')
        allow_btn.clicked.connect(self.accept)
        row.addWidget(deny_btn)
        row.addWidget(allow_btn)
        lay.addLayout(row)


class MultimodalDialog(QDialog):
    """Multimodal chat dialog: text + images + optional voice reply.

    Public API
    ----------
    render() -> None
        Re-render transcript from current session history (plain text only).
    clear_turns() -> None
        Clear conversation history on disk and in memory (slot).
    clear_images() -> None
        Clear any pending attached images (slot).
    fetch_models() -> None
        Query loopback service for available models in background (slot).
    submit() -> None
        Validate inputs and start worker thread for model reply and voice (slot).
    voice_mode -> bool
        Property getting/setting whether voice reply is requested.
    """

    # (generation, reply_text, error_text, voice_bytes_or_None)
    completed = Signal(int, str, str, object)
    # (token, models_list, error_text)
    models_ready = Signal(int, object, str)
    # Agent task mode signals (worker thread -> Qt main thread)
    agent_step_received = Signal(int, object)
    pet_pose_requested = Signal(str)
    confirm_requested = Signal(str, str, str)
    # Streaming chat signals (worker thread -> Qt main thread)
    partial_reply = Signal(int, str, str)  # (generation, clean_partial_text, mood)
    speaking_level_changed = Signal(float)
    asr_ready = Signal(str, str)           # (text, error)

    def __init__(self, ctrl, path, parent=None, initial_mode: str = 'chat'):
        super().__init__(parent)
        self.setFont(QFont('Microsoft YaHei UI', 10))
        self.ctrl = ctrl
        self._data_dir = Path(path).parent
        self.agent_config: AgentConfig = load_agent_config(self._data_dir)
        self._mode = 'task' if str(initial_mode).strip().lower() == 'task' else 'chat'
        self._cancel_event = threading.Event()
        self._pending_confirms: dict[str, tuple[threading.Event, list[bool]]] = {}
        self._task_steps: list[AgentStep] = []
        self._active_streamer: SentenceVoiceStreamer | None = None
        self._stream_mood: str = 'happy'
        self._streamed_voice_used: bool = False
        self._recorder = None

        had_saved_config = Path(path).exists()
        self.session = chat_backend.ChatSession(path)
        if not had_saved_config:
            self.session.provider = 'local'
            self.session.endpoint = DEFAULT_OLLAMA_ENDPOINT
            self.session.model = DEFAULT_OLLAMA_MODEL

        self.provider = (
            self.session.provider if self.session.provider in PROVIDERS else 'local'
        )

        self.migration_notice = ''
        if not had_saved_config and self.provider == 'genai':
            self.session.model = GENAI_DEFAULT_MODEL
        elif self.provider == 'genai':
            try:
                resolve_genai_model(self.session.model)
            except ConversationError:
                self.session.model = GENAI_DEFAULT_MODEL
                self.migration_notice = (
                    '旧保存的 GenAI 模型不在已核验的国内开源型号中，窗口已改用 '
                    'DeepSeek-V4.1-Flash；原文件和历史记录未修改，也不会自动联网。'
                )
            else:
                self.session.model = self.session.model.strip()
        elif looks_like_gpt_model(self.session.model):
            self.session.model = ''
            self.migration_notice = (
                '旧保存的模型带有 GPT/OpenAI 命名，已从窗口清空；请选择国内开源模型，'
                '或填写自己部署的模型名称。原文件未修改。'
            )

        # Generation guard state for chat requests
        self.busy = False
        self.generation = 0
        self.active_generation = None
        self.pending_text = None

        # Model query state
        self.models_generation = 0
        self.model_busy = False
        self.models_request = None
        self.available_models = []

        # Pending image attachments
        self.pending_images: list[bytes] = []

        # Window configuration
        self.setWindowTitle('和祀聊聊 · 多模态聊聊')
        self.resize(680, 790)
        self.setAcceptDrops(True)

        layout = QVBoxLayout(self)

        # Unified Chat / Task mode switcher bar (Endfield dark charcoal + industrial yellow)
        mode_bar = QFrame()
        mode_bar.setObjectName('modeBar')
        mode_bar.setStyleSheet(
            'QFrame#modeBar{background:#2b2e34;border:1px solid #484d56;border-radius:6px;}'
            'QPushButton#modeTab{background:transparent;color:#c2c7d0;border:none;border-radius:4px;padding:6px 14px;font-weight:700;}'
            'QPushButton#modeTab:checked{background:#ffde00;color:#191919;}'
        )
        mbl = QHBoxLayout(mode_bar)
        mbl.setContentsMargins(6, 5, 8, 5)
        mbl.setSpacing(6)
        self.mode_chat_btn = QPushButton('Chat（图文对话）')
        self.mode_chat_btn.setObjectName('modeTab')
        self.mode_chat_btn.setCheckable(True)
        self.mode_chat_btn.setAutoDefault(False)
        self.mode_task_btn = QPushButton('Task（Agent 任务）')
        self.mode_task_btn.setObjectName('modeTab')
        self.mode_task_btn.setCheckable(True)
        self.mode_task_btn.setAutoDefault(False)
        self.mode_badge = QLabel('陪伴对话 · 安全省流')
        self.mode_badge.setStyleSheet('color:#a4aab4;font-size:11px;')
        mbl.addWidget(self.mode_chat_btn)
        mbl.addWidget(self.mode_task_btn)
        mbl.addStretch(1)
        mbl.addWidget(self.mode_badge)
        layout.addWidget(mode_bar)

        self.hint_label = QLabel(
            '支持拖入或粘贴图片（最多 4 张）。支持本机模型（Ollama 可配视觉 LoRA）、DeepSeek 官方 API（纯文字）'
            '及自定义模型接口（如学校 API 网关）；对话记录只保存在本机，API Key 仅留内存不写盘。'
        )
        self.hint_label.setObjectName('muted')
        self.hint_label.setWordWrap(True)
        layout.addWidget(self.hint_label)

        # Service configuration form inside a collapsible drawer so messages dominate
        form = QFormLayout()
        self.service = QComboBox()
        self.service.addItem('本机模型（Ollama / 本地端口）', 'local')
        self.service.addItem('上科大 GenAI 反代', 'genai')
        self.service.addItem('DeepSeek 官方 API', 'deepseek')
        self.service.addItem('自定义模型接口（学校 API / 第三方）', 'custom')
        self.service.addItem('远程显卡主机（跨网 / 穿透 / 组网）', 'remote')
        self.service.setCurrentIndex({'local': 0, 'genai': 1, 'deepseek': 2, 'custom': 3, 'remote': 4, 'lan': 4}.get(self.provider, 0))

        self.endpoint = QLineEdit(self.session.endpoint)

        self.api_key = QLineEdit()
        self.api_key.setEchoMode(QLineEdit.EchoMode.Password)
        self.api_key.setPlaceholderText(
            '请填写 DeepSeek API Key（sk-...）；只保留在内存' if self.provider == 'deepseek'
            else '普通本机可留空；只保留在内存'
        )
        self.api_key.setText(GENAI_DEFAULT_API_KEY if self.provider == 'genai' else '')

        self.model = QLineEdit(self.session.model)
        self.model.setPlaceholderText('模型名称；如 deepseek-chat 或本机已加载模型')
        self.model_completer = QCompleter([], self.model)
        self.model.setCompleter(self.model_completer)

        self.get_models = QPushButton('获取模型')
        model_row = QHBoxLayout()
        model_row.addWidget(self.model, 1)
        model_row.addWidget(self.get_models)

        self.profile = QTextEdit()
        self.profile.setMaximumHeight(85)
        self.profile.setPlaceholderText(
            '可选：希望怎样称呼你、喜欢的话题、希望怎样陪伴。不必填写私人信息。'
        )
        self.profile.setPlainText(self.session.profile)

        self.endpoint_label = QLabel('接口地址')
        self.api_key_label = QLabel('API Key / 口令')
        self.whitelist_edit = QLineEdit('; '.join(self.agent_config.whitelist_dirs))
        self.whitelist_edit.setPlaceholderText('以分号 ; 分隔允许 Agent 访问的白名单目录')
        self.whitelist_edit.editingFinished.connect(self._save_agent_settings)
        self.slave_summary_label = QLabel('白名单 Slave：agy（后台）/ workbuddy / gemini / gpt（零 MCP）')
        self.slave_summary_label.setObjectName('muted')
        self.slave_summary_label.setWordWrap(True)

        form.addRow('连接方式', self.service)
        form.addRow(self.endpoint_label, self.endpoint)
        form.addRow(self.api_key_label, self.api_key)
        form.addRow('模型', model_row)
        form.addRow('管理员偏好', self.profile)
        form.addRow('Agent 白名单目录', self.whitelist_edit)
        form.addRow('Slave 桥接', self.slave_summary_label)
        drawer_box, self._drawer_summary, self._drawer_toggle, self._drawer = build_config_drawer(form, expanded=not had_saved_config)
        layout.addWidget(drawer_box)
        self._update_provider_labels(self.provider)

        # Transcript display area
        self.transcript = QTextBrowser()
        self.transcript.setOpenExternalLinks(False)
        layout.addWidget(self.transcript, 1)

        # Collapsible Agent tool execution trace panel (visible in Task mode)
        self.trace_box = QFrame()
        self.trace_box.setStyleSheet(
            'QFrame{background:#23262b;border:1px solid #444952;border-radius:5px;}'
        )
        tbl = QVBoxLayout(self.trace_box)
        tbl.setContentsMargins(8, 5, 8, 6)
        tbl.setSpacing(4)
        trace_hdr = QHBoxLayout()
        self.trace_title = QLabel('▼// Agent 执行轨迹（0 步）')
        self.trace_title.setStyleSheet('color:#ffde00;font-size:11.5px;font-weight:700;')
        self.trace_toggle = QPushButton('展开')
        self.trace_toggle.setObjectName('chip')
        self.trace_toggle.setAutoDefault(False)
        self.trace_toggle.clicked.connect(self._toggle_trace_body)
        trace_hdr.addWidget(self.trace_title)
        trace_hdr.addStretch(1)
        trace_hdr.addWidget(self.trace_toggle)
        tbl.addLayout(trace_hdr)
        self.trace_browser = QTextBrowser()
        self.trace_browser.setMaximumHeight(130)
        self.trace_browser.setVisible(False)
        self.trace_browser.setOpenExternalLinks(False)
        tbl.addWidget(self.trace_browser)
        self.trace_box.setVisible(self._mode == 'task')
        layout.addWidget(self.trace_box)

        # Quick Task chips row (visible in Task mode for 1-click high-frequency actions)
        self.task_chips_host = QWidget()
        chips_lay = QHBoxLayout(self.task_chips_host)
        chips_lay.setContentsMargins(0, 0, 0, 0)
        chips_lay.setSpacing(6)
        quick_chips = [
            ('📷 看屏解惑', self._chip_screen_help),
            ('📋 总结剪贴板', lambda: self._fill_task_prompt('读取我的剪贴板内容，帮我提炼重点或润色')),
            ('⏰ 25分钟提醒', lambda: self._fill_task_prompt('帮我设一个 25 分钟后的喝水休息提醒')),
            ('🤖 交给 agy 后台', lambda: self._fill_task_prompt('通过 agy 后台帮我分析：', focus_end=True)),
        ]
        for label_txt, fn in quick_chips:
            cb = QPushButton(label_txt)
            cb.setObjectName('chip')
            cb.setAutoDefault(False)
            cb.setDefault(False)
            cb.clicked.connect(fn)
            chips_lay.addWidget(cb)
        chips_lay.addStretch(1)
        self.task_chips_host.setVisible(self._mode == 'task')
        layout.addWidget(self.task_chips_host)

        # Attachment status & thumbnail strip
        attach_row = QHBoxLayout()
        self.attach_label = QLabel('待发图片：0 张')
        self.screen_capture_btn = QPushButton('📷 看当前屏')
        self.screen_capture_btn.setObjectName('chip')
        self.screen_capture_btn.setAutoDefault(False)
        self.screen_capture_btn.setDefault(False)
        self.screen_capture_btn.setToolTip('仅在点击时截取当前屏幕附上，绝不后台自动截屏')
        self.screen_capture_btn.clicked.connect(self.capture_screen_attachment)
        self.clear_images_btn = QPushButton('清除图片')
        self.clear_images_btn.setObjectName('chip')
        self.clear_images_btn.setAutoDefault(False)
        self.clear_images_btn.setDefault(False)
        attach_row.addWidget(self.attach_label)
        attach_row.addStretch()
        attach_row.addWidget(self.screen_capture_btn)
        attach_row.addWidget(self.clear_images_btn)
        layout.addLayout(attach_row)

        self.thumb_strip = QHBoxLayout()
        self.thumb_strip.setSpacing(6)
        self.thumb_host = QWidget()
        self.thumb_host.setLayout(self.thumb_strip)
        self.thumb_host.setVisible(False)
        layout.addWidget(self.thumb_host)

        # Input box
        self.input = QTextEdit()
        self.input.setMaximumHeight(100)
        self.input.setPlaceholderText('想说的话……（Ctrl+V 可粘贴图片）')
        layout.addWidget(self.input)

        # Status row
        self.status = QLabel(
            self.migration_notice
            or '不会自动获取模型或发送对话。口令只留在内存，不会读取其他软件的模型或口令。'
        )
        self.status.setObjectName('muted')
        self.status.setWordWrap(True)
        layout.addWidget(self.status)

        # Action row
        row = QHBoxLayout()
        self.clear_btn = QPushButton('清除对话')
        self.clear_btn.setAutoDefault(False)
        self.clear_btn.setDefault(False)

        self.voice_btn = QPushButton('语音同步')
        self.voice_btn.setCheckable(True)
        self.voice_btn.setChecked(False)
        self.voice_btn.setAutoDefault(False)
        self.voice_btn.setDefault(False)
        self.voice_btn.setToolTip('接入耳机且未运行本地游戏时自动开启语音+文本同步输出；也可手动切换。')
        self._voice_manual_override: bool | None = None
        self.voice_btn.clicked.connect(self._on_voice_btn_clicked)
        self._sync_auto_voice_button()

        self.memory_btn = QPushButton('记忆库')
        self.memory_btn.setObjectName('chip')
        self.memory_btn.setAutoDefault(False)
        self.memory_btn.setDefault(False)
        self.memory_btn.setToolTip('查看、置顶或编辑祀记住的长期事项（纯离线 data/memory.db）')
        self.memory_btn.clicked.connect(self.open_memory_manager)

        self.mic_btn = QPushButton('🎙 按住说话')
        self.mic_btn.setObjectName('chip')
        self.mic_btn.setAutoDefault(False)
        self.mic_btn.setDefault(False)
        self.mic_btn.setToolTip('按住说话、松开经本机 VoiceStudio 转写；按下即自动打断祀当前播报')
        self.mic_btn.pressed.connect(self._on_mic_pressed)
        self.mic_btn.released.connect(self._on_mic_released)

        self.stop_btn = QPushButton('停止任务')
        self.stop_btn.setObjectName('chip')
        self.stop_btn.setAutoDefault(False)
        self.stop_btn.setDefault(False)
        self.stop_btn.setVisible(False)
        self.stop_btn.clicked.connect(self.cancel_task)

        self.send = QPushButton('发送')
        self.send.setObjectName('primary')

        row.addWidget(self.clear_btn)
        row.addWidget(self.voice_btn)
        row.addWidget(self.memory_btn)
        row.addWidget(self.mic_btn)
        row.addStretch()
        row.addWidget(self.stop_btn)
        row.addWidget(self.send)
        layout.addLayout(row)

        self.model.textChanged.connect(self._update_drawer_summary)
        self._update_drawer_summary()
        bind_theme(self, self._apply_theme)

        # Signal connections
        self.completed.connect(self.finished_reply, Qt.ConnectionType.QueuedConnection)
        self.models_ready.connect(self.finished_models, Qt.ConnectionType.QueuedConnection)
        self.agent_step_received.connect(self._on_agent_step, Qt.ConnectionType.QueuedConnection)
        self.pet_pose_requested.connect(self._trigger_pet_pose, Qt.ConnectionType.QueuedConnection)
        self.confirm_requested.connect(self._on_confirm_requested, Qt.ConnectionType.QueuedConnection)
        self.partial_reply.connect(self._on_partial_reply, Qt.ConnectionType.QueuedConnection)
        self.speaking_level_changed.connect(self._on_speaking_level, Qt.ConnectionType.QueuedConnection)
        self.asr_ready.connect(self._on_asr_ready, Qt.ConnectionType.QueuedConnection)

        self.mode_chat_btn.clicked.connect(lambda: self.set_mode('chat'))
        self.mode_task_btn.clicked.connect(lambda: self.set_mode('task'))
        self.service.currentIndexChanged.connect(self.preset_changed)
        self.get_models.clicked.connect(self.fetch_models)
        self.endpoint.textEdited.connect(self.connection_edited)
        self.api_key.textEdited.connect(self.connection_edited)
        self.send.clicked.connect(self.submit)
        self.clear_btn.clicked.connect(self.clear_turns)
        self.clear_images_btn.clicked.connect(self.clear_images)

        # Event filter for Ctrl+V image paste
        self.input.installEventFilter(self)

        changed_sig = getattr(self.ctrl, 'changed', None)
        if changed_sig is not None and hasattr(changed_sig, 'connect'):
            try:
                changed_sig.connect(self.sync_from_ledger)
            except Exception:
                pass
        self.set_mode(self._mode)
        self.sync_from_ledger()
        self.render()

    # ---------------------------------------------------------------- Chat/Task mode

    @property
    def mode(self) -> str:
        return self._mode

    def set_mode(self, mode: str) -> None:
        norm = 'task' if str(mode).strip().lower() == 'task' else 'chat'
        self._mode = norm
        self.mode_chat_btn.blockSignals(True)
        self.mode_task_btn.blockSignals(True)
        self.mode_chat_btn.setChecked(norm == 'chat')
        self.mode_task_btn.setChecked(norm == 'task')
        self.mode_chat_btn.blockSignals(False)
        self.mode_task_btn.blockSignals(False)
        if norm == 'task':
            self.setWindowTitle('和祀协作 · Agent 任务模式')
            self.mode_badge.setText('Master Agent · L1–L4 工具与白名单 Slave')
            self.trace_box.setVisible(True)
            if hasattr(self, 'task_chips_host'):
                self.task_chips_host.setVisible(True)
            self.input.setPlaceholderText('下达任务（如：查备忘、设 15 分钟提醒、总结文档、联网查资料，或让 agy/workbuddy/gemini/gpt 协助）……')
            self.send.setText('执行任务')
        else:
            self.setWindowTitle('和祀聊聊 · 多模态聊聊')
            self.mode_badge.setText('陪伴对话 · 安全省流')
            self.trace_box.setVisible(False)
            if hasattr(self, 'task_chips_host'):
                self.task_chips_host.setVisible(False)
            self.input.setPlaceholderText('想说的话……（Ctrl+V 可粘贴图片）')
            self.send.setText('发送')

    def _toggle_trace_body(self) -> None:
        vis = not self.trace_browser.isVisible()
        self.trace_browser.setVisible(vis)
        self.trace_toggle.setText('收起' if vis else '展开')

    def _save_agent_settings(self) -> None:
        raw = self.whitelist_edit.text().strip()
        dirs = [p.strip() for p in raw.split(';') if p.strip()]
        if dirs:
            self.agent_config.whitelist_dirs = dirs
            try:
                save_agent_config(self._data_dir, self.agent_config)
            except OSError:
                pass

    def _render_trace(self) -> None:
        self.trace_title.setText(f'▼// Agent 执行轨迹（{len(self._task_steps)} 步）')
        if not self._task_steps:
            self.trace_browser.setPlainText('')
            return
        lines = []
        status_map = {'ok': '✓ 完成', 'error': '✕ 失败', 'denied': '⊘ 已拒绝', 'blocked': '⊘ 已拦截'}
        for st in self._task_steps:
            badge = status_map.get(st.status, st.status)
            lines.append(
                f'#{st.step_index} [{st.risk_level}] {st.tool_name} · {badge} ({st.elapsed_ms}ms)\n'
                f'    {st.summary}'
            )
        self.trace_browser.setPlainText('\n'.join(lines))
        self.trace_browser.verticalScrollBar().setValue(self.trace_browser.verticalScrollBar().maximum())

    def _on_agent_step(self, generation: int, step: object) -> None:
        if generation != self.active_generation or not isinstance(step, AgentStep):
            return
        self._task_steps.append(step)
        self._render_trace()
        if not self.trace_browser.isVisible():
            self.trace_browser.setVisible(True)
            self.trace_toggle.setText('收起')
        self.status.setText(f'正在执行任务 · 第 {step.step_index} 步：{step.tool_name}（{step.status}）')

    def _on_confirm_requested(self, req_id: str, title: str, body: str) -> None:
        entry = self._pending_confirms.get(req_id)
        if entry is None:
            return
        ev, box = entry
        try:
            dlg = AgentConfirmDialog(title, body, self)
            approved = dlg.exec() == QDialog.DialogCode.Accepted
        except Exception:
            approved = False
        box.append(approved)
        ev.set()

    def _request_confirmation_sync(self, _name: str, _args: dict, title: str, body: str) -> bool:
        """Called from the Agent worker thread; blocks until user responds in the Qt UI."""
        import uuid
        req_id = uuid.uuid4().hex
        ev = threading.Event()
        box: list[bool] = []
        self._pending_confirms[req_id] = (ev, box)
        try:
            self.confirm_requested.emit(req_id, title, body)
            ev.wait(timeout=180)
            return bool(box and box[0])
        finally:
            self._pending_confirms.pop(req_id, None)

    def open_memory_manager(self) -> None:
        from .memory import open_memory_manager_dialog
        dlg = open_memory_manager_dialog(self._data_dir, self)
        dlg.exec()

    def _fill_task_prompt(self, text: str, focus_end: bool = False) -> None:
        self.input.setPlainText(text)
        self.input.setFocus()
        if focus_end:
            cursor = self.input.textCursor()
            cursor.movePosition(cursor.MoveOperation.End)
            self.input.setTextCursor(cursor)

    def _chip_screen_help(self) -> None:
        self.capture_screen_attachment()
        self._fill_task_prompt('帮我看看当前屏幕上的内容或报错，给点解决建议')

    def capture_screen_attachment(self) -> None:
        """Explicit user-triggered screen capture attached to the next message."""
        try:
            from .screen_capture import capture_screen_bytes
            raw = capture_screen_bytes(target='primary', hide_widgets=(self,))
            if self._add_image_bytes(raw):
                self.status.setText('已附上当前屏幕截图（仅本次发送使用，绝不后台自动截屏）。')
        except Exception as exc:
            self.status.setText(f'截屏未能完成：{exc}')

    def _on_mic_pressed(self) -> None:
        if self._active_streamer is not None:
            self._active_streamer.interrupt()
        try:
            from .asr_input import WinMMRecorder
            self._recorder = WinMMRecorder()
            self._recorder.start()
            self.status.setText('🎙 正在聆听…松开按钮即可经本机 VoiceStudio 转写（已暂停当前播报）')
        except Exception as exc:
            self._recorder = None
            self.status.setText(f'麦克风暂不可用：{exc}')

    def _on_mic_released(self) -> None:
        rec = self._recorder
        self._recorder = None
        if rec is None:
            return
        self.status.setText('🎙 正在转写语音……')

        def _work():
            try:
                wav_bytes = rec.stop()
                if not wav_bytes:
                    self.asr_ready.emit('', '录音太短，请按住按钮说话稍久一点。')
                    return
                from .asr_input import transcribe_wav_via_voicestudio
                text = transcribe_wav_via_voicestudio(wav_bytes)
                self.asr_ready.emit(text, '')
            except Exception as exc:
                self.asr_ready.emit('', str(exc))

        threading.Thread(target=_work, daemon=True, name='si-chat-asr').start()

    def _on_asr_ready(self, text: str, error: str) -> None:
        if error:
            self.status.setText(error)
            return
        clean = (text or '').strip()
        if not clean:
            self.status.setText('未识别到清晰语音，请重试。')
            return
        cur = self.input.toPlainText().strip()
        self.input.setPlainText((cur + ' ' + clean).strip() if cur else clean)
        self.status.setText('语音已转写，可直接发送或修改。')
        self.input.setFocus()

    def cancel_task(self) -> None:
        """Cancel an in-flight Task or streaming Chat execution."""
        self._cancel_event.set()
        if self._active_streamer is not None:
            self._active_streamer.interrupt()
            self._active_streamer = None
        for ev, box in list(self._pending_confirms.values()):
            box.append(False)
            ev.set()
        self.stop_btn.setEnabled(False)
        self.status.setText('正在停止当前回复……')

    # ---------------------------------------------------------------- properties

    @property
    def voice_mode(self) -> bool:
        """Whether the voice synthesis toggle is checked."""
        return self.voice_btn.isChecked()

    @voice_mode.setter
    def voice_mode(self, enabled: bool):
        self._voice_manual_override = bool(enabled)
        self.voice_btn.setChecked(bool(enabled))

    def _on_voice_btn_clicked(self, checked: bool):
        self._voice_manual_override = bool(checked)

    def _sync_auto_voice_button(self) -> None:
        """Sync voice toggle with headphone + local-game policy unless manually overridden."""
        store = getattr(self.ctrl, 'store', None)
        if store is None:
            return
        allowed, reason = native.voice_output_allowed(store)
        self.voice_btn.setToolTip(f'{reason}（点击可手动切换当前窗口语音）')
        if self._voice_manual_override is None:
            self.voice_btn.blockSignals(True)
            self.voice_btn.setChecked(allowed)
            self.voice_btn.blockSignals(False)

    def showEvent(self, event):
        self._sync_auto_voice_button()
        super().showEvent(event)

    def _voice_profile_id(self) -> str:
        """Return configured VoiceStudio profile ID from ctrl.store, or default."""
        store = getattr(self.ctrl, 'store', None)
        if store is not None:
            try:
                val = store['voice_profile_id']
                if isinstance(val, str) and val.strip():
                    return val.strip()
            except Exception:
                pass
        return chat_backend.VOICE_PROFILE_DEFAULT

    # ---------------------------------------------------------------- render

    def _apply_theme(self):
        self.setStyleSheet(dialog_stylesheet())
        if hasattr(self, 'transcript') and hasattr(self, 'session'):
            self.render()

    def _update_drawer_summary(self, _text=''):
        if not hasattr(self, '_drawer_summary'):
            return
        svc = self.service.currentText()
        mdl = self.model.text().strip() or '未填模型'
        self._drawer_summary.setText(f'当前连接：{svc} · {mdl}')

    def render(self, streaming_user: str = '', streaming_reply: str = ''):
        """Re-render transcript as plain-text-safe HTML bubbles with portrait."""
        turns = list(self.session.turns)
        if streaming_user and streaming_reply:
            turns.append({'user': streaming_user, 'assistant': streaming_reply})
        html_doc = render_transcript_html(turns, portrait_mood=self._stream_mood or 'happy')
        if html_doc:
            self.transcript.setHtml(html_doc)
        else:
            self.transcript.setPlainText('')
        self.transcript.verticalScrollBar().setValue(
            self.transcript.verticalScrollBar().maximum()
        )

    def _on_partial_reply(self, generation: int, partial: str, mood: str):
        if generation != self.active_generation or not partial:
            return
        if mood:
            self._stream_mood = mood
        self.render(streaming_user=self.pending_text or '', streaming_reply=partial)
        self.status.setText('祀正在回应…')

    def _on_speaking_level(self, level: float):
        if hasattr(self.ctrl, 'speaking_level'):
            self.ctrl.speaking_level = level

    def sync_from_ledger(self) -> int:
        """Pull any new cross-device chat_turn events from ctrl.store.sync_ledger."""
        store = getattr(self.ctrl, 'store', None)
        ledger = getattr(store, 'sync_ledger', None) if store is not None else None
        if ledger is None:
            return 0
        try:
            added = self.session.sync_with_ledger(ledger)
            if added > 0:
                self.render()
            return added
        except Exception:
            return 0

    # -------------------------------------------------------- image attachments

    def _update_attach_label(self):
        self.attach_label.setText(f'待发图片：{len(self.pending_images)} 张')
        if hasattr(self, 'thumb_strip') and hasattr(self, 'thumb_host'):
            while self.thumb_strip.count():
                item = self.thumb_strip.takeAt(0)
                if item.widget() is not None:
                    item.widget().deleteLater()
            for raw in self.pending_images:
                img = QImage.fromData(raw)
                lbl = QLabel()
                lbl.setFixedSize(48, 48)
                lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
                if not img.isNull():
                    from PySide6.QtGui import QPixmap
                    pix = QPixmap.fromImage(img).scaled(46, 46, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
                    lbl.setPixmap(pix)
                else:
                    lbl.setText('图')
                self.thumb_strip.addWidget(lbl)
            self.thumb_strip.addStretch()
            self.thumb_host.setVisible(bool(self.pending_images))

    def _add_image_bytes(self, data: bytes) -> bool:
        if len(self.pending_images) >= _MAX_IMAGES:
            try:
                self.status.setText(f'最多只能附加 {_MAX_IMAGES} 张图片，请先清除部分图片。')
            except RuntimeError:
                pass
            return False
        self.pending_images.append(data)
        self._update_attach_label()
        return True

    def clear_images(self):
        """Clear all pending images (slot)."""
        self.pending_images.clear()
        self._update_attach_label()
        try:
            self.status.setText('图片已清除。')
        except RuntimeError:
            pass

    def dragEnterEvent(self, event):
        mime = event.mimeData()
        if mime.hasUrls() and any(
            Path(u.toLocalFile()).suffix.lower() in _ALLOWED_IMAGE_EXTS
            for u in mime.urls()
        ):
            event.acceptProposedAction()
            return
        event.ignore()

    def dragMoveEvent(self, event):
        mime = event.mimeData()
        if mime.hasUrls() and any(
            Path(u.toLocalFile()).suffix.lower() in _ALLOWED_IMAGE_EXTS
            for u in mime.urls()
        ):
            event.acceptProposedAction()
            return
        event.ignore()

    def dropEvent(self, event):
        mime = event.mimeData()
        if not mime.hasUrls():
            event.ignore()
            return
        added = 0
        for url in mime.urls():
            path = Path(url.toLocalFile())
            if path.suffix.lower() not in _ALLOWED_IMAGE_EXTS:
                continue
            if len(self.pending_images) >= _MAX_IMAGES:
                try:
                    self.status.setText(
                        f'已达到 {_MAX_IMAGES} 张图片上限，部分图片未添加。'
                    )
                except RuntimeError:
                    pass
                break
            try:
                data = path.read_bytes()
            except OSError:
                try:
                    self.status.setText(f'无法读取文件：{path.name}')
                except RuntimeError:
                    pass
                continue
            if self._add_image_bytes(data):
                added += 1
        if added:
            try:
                self.status.setText(f'已添加 {added} 张图片，共 {len(self.pending_images)} 张待发。')
            except RuntimeError:
                pass
        event.acceptProposedAction()

    def eventFilter(self, obj, event):
        if obj is self.input and event.type() == QEvent.Type.KeyPress:
            if isinstance(event, QKeyEvent):
                if (event.key() == Qt.Key.Key_V
                        and event.modifiers() & Qt.KeyboardModifier.ControlModifier):
                    clipboard = QApplication.clipboard()
                    img = clipboard.image()
                    if not img.isNull():
                        buf = QBuffer()
                        buf.open(QIODevice.OpenMode.WriteOnly)
                        img.save(buf, 'PNG')
                        buf.close()
                        data = bytes(buf.data())
                        if data and self._add_image_bytes(data):
                            try:
                                self.status.setText(
                                    f'已粘贴图片，共 {len(self.pending_images)} 张待发。'
                                )
                            except RuntimeError:
                                pass
                            return True  # Handled; do not insert raw characters
        return super().eventFilter(obj, event)

    # --------------------------------------------------------- provider/models

    def current_provider(self):
        provider = self.service.currentData()
        return provider if provider in PROVIDERS else 'local'

    def clear_model_completer(self):
        old = self.model_completer
        empty = QCompleter([], self.model)
        self.model.setCompleter(empty)
        self.model_completer = empty
        if old is not None:
            try:
                old.deleteLater()
            except RuntimeError:
                pass

    def invalidate_models(self):
        """Abandon any pending model list without touching text."""
        self.models_generation += 1
        self.model_busy = False
        self.models_request = None
        self.available_models = []
        self.get_models.setEnabled(True)
        try:
            self.clear_model_completer()
        except (RuntimeError, TypeError):
            pass

    def _trigger_pet_pose(self, action: str):
        perform = getattr(self.ctrl, 'perform', None)
        if callable(perform) and not getattr(self.ctrl, 'focus_end', None):
            try:
                perform(action, announce=False)
            except Exception:
                pass

    def _update_provider_labels(self, provider):
        self._update_drawer_summary()
        if provider == 'deepseek':
            self.endpoint_label.setText('DeepSeek 接口')
            self.endpoint.setPlaceholderText('https://api.deepseek.com/v1')
            self.api_key_label.setText('DeepSeek API Key')
            self.api_key.setPlaceholderText('必填：DeepSeek API Key（sk-...），仅保留在内存')
        elif provider == 'custom':
            self.endpoint_label.setText('自定义接口地址')
            self.endpoint.setPlaceholderText('填写学校或第三方 OpenAI 兼容地址，如 https://.../v1')
            self.api_key_label.setText('API Key / 访问口令')
            self.api_key.setPlaceholderText('填写学校平台提供的 API Key / 口令（仅留内存；无需可留空）')
        elif provider in ('lan', 'remote'):
            self.endpoint_label.setText('远程主机地址')
            self.endpoint.setPlaceholderText('例如 https://xxx.trycloudflare.com/v1')
            self.api_key_label.setText('访问口令 / Key')
            self.api_key.setPlaceholderText('无鉴权可留空；若挂了反向代理鉴权请填写，仅留内存')
        elif provider == 'genai':
            self.endpoint_label.setText('本机接口')
            self.endpoint.setPlaceholderText('http://127.0.0.1:8000/v1')
            self.api_key_label.setText('反代访问口令')
            self.api_key.setPlaceholderText('默认 sk-shanghaitech-genai；只保留在内存')
        else:
            self.endpoint_label.setText('本机接口')
            self.endpoint.setPlaceholderText('http://127.0.0.1:11434/v1 或 http://127.0.0.1:1234/v1')
            self.api_key_label.setText('访问口令 / Key')
            self.api_key.setPlaceholderText('普通本机可留空；只保留在内存')

    def preset_changed(self, _index):
        provider = self.current_provider()
        self.provider = provider
        self.session.provider = provider
        self.migration_notice = ''
        pending = self.model_busy
        self.invalidate_models()
        self._update_provider_labels(provider)
        if provider == 'genai':
            endpoint = DEFAULT_GENAI_ENDPOINT
        elif provider == 'deepseek':
            endpoint = DEEPSEEK_DEFAULT_ENDPOINT
        elif provider == 'custom':
            endpoint = CUSTOM_DEFAULT_ENDPOINT
        elif provider == 'lan':
            endpoint = LAN_DEFAULT_ENDPOINT
        elif provider == 'remote':
            endpoint = REMOTE_DEFAULT_ENDPOINT
        else:
            endpoint = DEFAULT_OLLAMA_ENDPOINT
        self.endpoint.setText(endpoint)
        self.api_key.setText(GENAI_DEFAULT_API_KEY if provider == 'genai' else '')
        if provider == 'genai':
            self.model.setText(GENAI_DEFAULT_MODEL)
            self.session.model = GENAI_DEFAULT_MODEL
        elif provider == 'deepseek':
            self.model.setText(DEEPSEEK_DEFAULT_MODEL)
            self.session.model = DEEPSEEK_DEFAULT_MODEL
        elif provider == 'custom':
            self.model.clear()
            self.session.model = ''
        else:
            self.model.setText(DEFAULT_OLLAMA_MODEL)
            self.session.model = DEFAULT_OLLAMA_MODEL
        self.session.endpoint = endpoint
        if pending:
            self.status.setText('已切换服务，迟到的模型列表不会更新窗口。需要时请重新获取模型。')
        elif provider == 'genai':
            self.status.setText(
                '已切换到上科大 GenAI 反代，默认模型为 DeepSeek-V4.1-Flash。'
                '需要时点击“获取模型”，查看已配置的国内开源模型。'
            )
        elif provider == 'deepseek':
            self.status.setText(
                '已切换到 DeepSeek 官方 API（deepseek-chat）。请填写你的 DeepSeek API Key；'
                '仅支持纯文字（发图请切回本机或远程显卡模型）。'
            )
        elif provider == 'custom':
            self.status.setText(
                '已切换到自定义模型接口（学校 API / 第三方 OpenAI 兼容网关）。'
                '请填写接口地址、API Key（如有）与模型名；若所填模型支持多模态，可直接发图。'
            )
        elif provider in ('lan', 'remote'):
            self.status.setText(
                '已切换到远程显卡主机（文字 si-qwen2.5-3b-lang-lora，带图自动切视觉 LoRA）。'
                '支持不同局域网穿透 HTTPS 域名、异地组网（100.x.x.x）或跨网段地址。'
            )
        else:
            self.status.setText(
                '已切换到普通本机模型（默认 Ollama 11434 · 文字 si-qwen2.5-3b-lang-lora，'
                '带图自动切换视觉 LoRA）。可直接发送或点击“获取模型”。'
            )

    def connection_edited(self, _text=''):
        if self.model_busy or self.available_models:
            pending = self.model_busy
            self.invalidate_models()
            if pending:
                self.status.setText('连接设置已修改，已忽略上一次模型查询。')

    def fetch_models(self):
        """Start a background query for the configured service's model list."""
        if self.model_busy:
            return
        provider = self.current_provider()
        try:
            endpoint = endpoint_for_provider(provider, self.endpoint.text())
            api_key = self.api_key.text()
            if provider == 'deepseek' and not api_key.strip():
                raise ConversationError('使用 DeepSeek 官方 API 时，请先填写你的 DeepSeek API Key（sk-...）。')
            from .bond import set_runtime_api_key
            set_runtime_api_key(provider, api_key)
        except (ConversationError, ChatError) as exc:
            self.status.setText(str(exc))
            return
        token = self.models_generation + 1
        self.models_generation = token
        self.model_busy = True
        self.provider = provider
        self.models_request = (provider, endpoint)
        self.available_models = []
        try:
            self.clear_model_completer()
        except (RuntimeError, TypeError):
            pass
        self.get_models.setEnabled(False)
        self.status.setText(
            '正在向 DeepSeek 官方接口获取模型列表；不会发送对话。'
            if provider == 'deepseek'
            else ('正在向自定义接口获取模型列表；不会发送对话。'
                  if provider == 'custom'
                  else ('正在向远程显卡主机获取模型列表；不会发送对话。'
                        if provider in ('lan', 'remote') else '正在向本机服务获取模型列表；不会发送对话。'))
        )

        def work():
            try:
                models = (
                    fetch_models_request(endpoint, api_key, provider=provider)
                    if provider in ('deepseek', 'custom', 'lan', 'remote')
                    else fetch_models_request(endpoint, api_key)
                )
                error = ''
                if provider == 'genai':
                    models = filter_genai_models(models)
                    if not models:
                        error = GENAI_NO_MATCH_MESSAGE
            except ConversationError as exc:
                models, error = [], str(exc)
                if provider == 'genai' and error == MODELS_EMPTY_MESSAGE:
                    error = GENAI_NO_MATCH_MESSAGE
            except Exception:
                models, error = [], '获取模型失败，请检查本机服务后重试。'
            try:
                self.models_ready.emit(token, models, error)
            except (RuntimeError, TypeError):
                pass

        try:
            threading.Thread(target=work, daemon=True, name='si-mm-models').start()
        except RuntimeError:
            self.model_busy = False
            self.models_request = None
            self.get_models.setEnabled(True)
            self.status.setText('无法启动模型查询线程，请重试。')

    def finished_models(self, token, models, error):
        try:
            self.apply_models(token, models, error)
        except Exception:
            if token == self.models_generation:
                self.model_busy = False
                self.models_request = None
                try:
                    self.get_models.setEnabled(True)
                except RuntimeError:
                    pass
                try:
                    self.status.setText('获取模型暂时未能完成，请重试。')
                except RuntimeError:
                    pass

    def apply_models(self, token, models, error):
        if token != self.models_generation:
            return
        self.model_busy = False
        self.models_request = None
        self.get_models.setEnabled(True)
        provider = self.current_provider()
        if error:
            self.status.setText(error)
            self._trigger_pet_pose('failed')
            return
        if not isinstance(models, list) or not models:
            self.status.setText(
                GENAI_NO_MATCH_MESSAGE if provider == 'genai'
                else '本机接口没有返回可用的模型名称。'
            )
            return
        if provider == 'genai':
            models = filter_genai_models(models)
            if not models:
                self.available_models = []
                try:
                    self.clear_model_completer()
                except (RuntimeError, TypeError):
                    pass
                self.status.setText(GENAI_NO_MATCH_MESSAGE)
                return
        self.available_models = list(models)
        if provider == 'genai':
            current = self.model.text().strip()
            for name in self.available_models:
                if name.casefold() == current.casefold():
                    if self.model.text() != name:
                        self.model.setText(name)
                    break
        old = self.model_completer
        completer = QCompleter(self.available_models, self.model)
        completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        completer.setFilterMode(Qt.MatchFlag.MatchContains)
        completer.setCompletionMode(QCompleter.CompletionMode.PopupCompletion)
        self.model.setCompleter(completer)
        self.model_completer = completer
        if old is not None:
            try:
                old.deleteLater()
            except RuntimeError:
                pass
        if provider == 'genai':
            self.status.setText(
                f'已获取 {len(self.available_models)} 个已核验的国内开源模型。'
                '请从模型框选择或手动填写；尚未发送对话。'
            )
        else:
            self.status.setText(
                f'已获取 {len(self.available_models)} 个模型。'
                '请从模型框选择或手动填写；尚未发送对话。'
            )
        if self.isVisible():
            self.model.setFocus(Qt.FocusReason.OtherFocusReason)
            completer.complete()

    # --------------------------------------------------------------- submit

    def submit(self):
        """Validate input/attachments and launch the worker thread (slot)."""
        if self.busy:
            return
        try:
            text = self.input.toPlainText()
            images_snapshot = list(self.pending_images)
            if not text.strip() and not images_snapshot:
                self.status.setText('请输入文字或附加图片后再发送。')
                return
            if text.strip() and len(text) > 2000:
                raise ConversationError('每次请输入 1 至 2000 字。')

            provider = self.current_provider()
            endpoint = endpoint_for_provider(provider, self.endpoint.text())
            if provider == 'deepseek' and images_snapshot:
                raise ConversationError(
                    'DeepSeek 官方 API 当前仅支持纯文字对话；请先点击“清除图片”，或切换回“本机模型”识图。'
                )
            model = validate_model_for_send(
                provider, self.model.text(),
                self.available_models if provider == 'genai' else (),
            )
            if self.model.text() != model:
                self.model.setText(model)
            profile_text = self.profile.toPlainText()
            if len(profile_text) > 2000:
                raise ConversationError('管理员偏好最多 2000 字。')
            api_key = self.api_key.text()
            if provider == 'deepseek' and not api_key.strip():
                raise ConversationError('使用 DeepSeek 官方 API 时，请先填写你的 DeepSeek API Key（sk-...）。')
            from .bond import set_runtime_api_key
            set_runtime_api_key(provider, api_key)
            self.provider = provider
            self.session.provider = provider
            self.session.endpoint = endpoint
            self.session.model = model
            self.session.profile = profile_text
            self.session.save()
        except (ConversationError, ChatError) as exc:
            self.status.setText(str(exc))
            return
        except Exception:
            self.status.setText('对话暂时未能完成，请重试。')
            return

        self._sync_auto_voice_button()
        store_ref = getattr(self.ctrl, 'store', None)
        extra_cfg = ''
        if store_ref is not None:
            try:
                extra_cfg = store_ref['voice_blocked_games']
            except Exception:
                extra_cfg = ''
        if store_ref is not None and native.running_blocked_game(extra_names=extra_cfg):
            voice_requested = False
        else:
            voice_requested = self.voice_mode
        voice_profile_id = self._voice_profile_id()
        effective_text = text.strip() if text.strip() else '（图片）'

        self.busy = True
        self.send.setEnabled(False)
        self.active_generation = self.generation
        self.pending_text = effective_text
        self._cancel_event.clear()
        self._streamed_voice_used = False
        if self._active_streamer is not None:
            self._active_streamer.interrupt()
            self._active_streamer = None
        run_as_task = self._mode == 'task'
        if run_as_task:
            self._save_agent_settings()
            self._task_steps = []
            self._render_trace()
            self.stop_btn.setVisible(True)
            self.stop_btn.setEnabled(True)
            self.status.setText('祀正在规划并执行 Agent 任务（随时可点“停止任务”）……')
        else:
            self.stop_btn.setVisible(True)
            self.stop_btn.setEnabled(True)
            self.status.setText('正在等祀回应；你可以继续使用桌宠。')
        generation = self.generation

        streamer: SentenceVoiceStreamer | None = None
        if voice_requested and not run_as_task:
            def _vol_now():
                st = getattr(self.ctrl, 'store', None)
                if st is not None:
                    try:
                        return int(float(st['voice_volume']))
                    except Exception:
                        pass
                return 65

            def _voice_ok():
                st = getattr(self.ctrl, 'store', None)
                if st is None:
                    return True
                try:
                    eg = st['voice_blocked_games']
                except Exception:
                    eg = ''
                return not native.running_blocked_game(extra_names=eg)

            streamer = SentenceVoiceStreamer(
                synthesize_fn=chat_backend.synthesize_voice,
                volume_fn=_vol_now,
                allowed_fn=_voice_ok,
                on_level=lambda lvl: self.speaking_level_changed.emit(lvl),
                profile_id=voice_profile_id,
            )
            self._active_streamer = streamer

        def work():
            # a. Prepare image attachments
            image_urls: list[str] = []
            for img_bytes in images_snapshot:
                try:
                    url = chat_backend.prepare_image_attachment(img_bytes)
                    image_urls.append(url)
                except (ConversationError, ChatError) as exc:
                    err = str(exc) if str(exc) else '图片处理失败，请检查格式后重试。'
                    try:
                        self.completed.emit(generation, '', err, None)
                    except (RuntimeError, TypeError):
                        pass
                    return
                except Exception:
                    try:
                        self.completed.emit(generation, '', '图片处理失败，请检查格式后重试。', None)
                    except (RuntimeError, TypeError):
                        pass
                    return

            # b. Build messages
            try:
                from .bond import build_live_context_prompt
                live_ctx = build_live_context_prompt(getattr(self.ctrl, 'store', None), self.ctrl)
                messages = self.session.messages(effective_text, image_urls, live_context=live_ctx)
            except (ConversationError, ChatError) as exc:
                try:
                    self.completed.emit(generation, '', str(exc), None)
                except (RuntimeError, TypeError):
                    pass
                return
            except Exception:
                try:
                    self.completed.emit(generation, '', '对话暂时未能完成，请重试。', None)
                except (RuntimeError, TypeError):
                    pass
                return

            # c. Request reply (Chat mode SSE streaming vs Task Agent mode)
            request_model = resolve_local_chat_model(
                provider, endpoint, model, bool(image_urls)
            )
            if run_as_task:
                registry = build_default_registry(include_slaves=True)
                ctx = ToolContext(
                    data_dir=self._data_dir,
                    config=self.agent_config,
                    ctrl=self.ctrl,
                    slave_manager=SlaveManager(self.agent_config.slave_paths),
                )
                runtime = AgentRuntime(registry, ctx)

                def _on_step(step: AgentStep):
                    try:
                        self.agent_step_received.emit(generation, step)
                    except (RuntimeError, TypeError):
                        pass

                def _on_pose(action: str):
                    try:
                        self.pet_pose_requested.emit(action)
                    except (RuntimeError, TypeError):
                        pass

                result = runtime.run(
                    endpoint=endpoint,
                    model=request_model,
                    base_messages=messages,
                    api_key=api_key,
                    provider=provider,
                    on_step=_on_step,
                    on_confirm=self._request_confirmation_sync,
                    on_pose=_on_pose,
                    cancel_check=self._cancel_event.is_set,
                )
                reply, error = (result.reply, '') if result.ok else ('', result.error or '任务未能完成。')
            else:
                local_mood = ['']
                active_streamer = streamer

                def _on_tag(mood: str | None, pose: str | None):
                    if mood:
                        local_mood[0] = mood
                    if pose:
                        try:
                            self.pet_pose_requested.emit(pose)
                        except (RuntimeError, TypeError):
                            pass

                def _on_delta(partial: str):
                    try:
                        self.partial_reply.emit(generation, partial, local_mood[0])
                    except (RuntimeError, TypeError):
                        pass

                try:
                    if request_reply is not _ORIG_REQUEST_REPLY:
                        # Respect callers/tests that patch chat_ui.request_reply directly
                        reply = (
                            request_reply(endpoint, request_model, messages, api_key, provider=provider)
                            if provider in ('deepseek', 'custom', 'lan', 'remote')
                            else request_reply(endpoint, request_model, messages, api_key)
                        )
                        if active_streamer is not None:
                            active_streamer.interrupt()
                            active_streamer = None
                    else:
                        reply = stream_chat_reply(
                            endpoint,
                            request_model,
                            messages,
                            api_key=api_key,
                            provider=provider,
                            on_delta=_on_delta,
                            on_sentence=(active_streamer.push if active_streamer is not None else None),
                            on_tag=_on_tag,
                            cancel_check=self._cancel_event.is_set,
                        )
                    error = ''
                except ConversationError as exc:
                    reply, error = '', str(exc)
                except Exception:
                    reply, error = '', '对话暂时未能完成，请重试。'
                finally:
                    if active_streamer is not None:
                        if error:
                            active_streamer.interrupt()
                        else:
                            active_streamer.finish()
                            self._streamed_voice_used = True

            if error:
                try:
                    self.completed.emit(generation, '', error, None)
                except (RuntimeError, TypeError):
                    pass
                return

            # d. Voice synthesis (for Task mode or fallback when streaming TTS wasn't used)
            voice_bytes = None
            if voice_requested and not self._streamed_voice_used:
                try:
                    voice_bytes = chat_backend.synthesize_voice(
                        reply, profile_id=voice_profile_id
                    )
                except Exception:
                    voice_bytes = None

            try:
                self.completed.emit(generation, reply, '', voice_bytes)
            except (RuntimeError, TypeError):
                pass

        try:
            threading.Thread(target=work, daemon=True, name='si-mm-chat').start()
        except RuntimeError:
            self.busy = False
            self.active_generation = None
            self.pending_text = None
            self.send.setEnabled(True)
            self.status.setText('无法启动对话线程，请重试。')

    # --------------------------------------------------------- reply handler

    def finished_reply(self, generation, reply, error, voice_bytes):
        """Queued slot: dispatch worker result to UI."""
        try:
            self.apply_reply(generation, reply, error, voice_bytes)
        except Exception:
            if self.active_generation == generation:
                self.active_generation = None
                self.pending_text = None
                self.busy = False
                try:
                    self.send.setEnabled(True)
                except RuntimeError:
                    pass
            try:
                self.status.setText('对话暂时未能完成，请重试。')
            except RuntimeError:
                pass

    def apply_reply(self, generation, reply, error, voice_bytes):
        """Apply reply adhering strictly to generation guard."""
        if generation != self.active_generation:
            return
        effective_text, self.pending_text = self.pending_text, None
        self.active_generation = None
        self.busy = False
        self.send.setEnabled(True)
        if hasattr(self, 'stop_btn'):
            self.stop_btn.setVisible(False)
            self.stop_btn.setEnabled(True)

        if generation != self.generation:
            return

        if error:
            self.status.setText(error)
            self._trigger_pet_pose('failed')
            return
        if effective_text is None:
            return

        attachments = []
        for idx, img_bytes in enumerate(self.pending_images[:3], start=1):
            try:
                thumb = chat_backend.prepare_image_thumbnail(img_bytes)
            except Exception:
                thumb = ''
            attachments.append({
                'kind': 'image',
                'name': f'image-{idx}.jpg',
                'data_url': thumb,
            })
        if voice_bytes:
            attachments.append({
                'kind': 'voice',
                'name': 'reply.wav',
                'data_url': '',
            })

        event_id = ''
        store = getattr(self.ctrl, 'store', None)
        record_fn = getattr(store, 'record_chat_turn', None) if store is not None else None
        if callable(record_fn):
            try:
                ev = record_fn(effective_text, reply, attachments)
                if isinstance(ev, dict):
                    event_id = str(ev.get('event_id', ''))
            except Exception:
                pass

        try:
            self.session.commit(
                effective_text, reply, attachments=attachments, event_id=event_id
            )
        except (ConversationError, ChatError) as exc:
            self.status.setText(str(exc))
            return

        try:
            from .memory import auto_remember_turn
            auto_remember_turn(self._data_dir, effective_text, reply)
        except Exception:
            pass

        try:
            self.input.clear()
            self.pending_images.clear()
            self._update_attach_label()
        except RuntimeError:
            pass

        self.render()

        # Voice playback or status update (re-check game suppression right before playing)
        store_now = getattr(self.ctrl, 'store', None)
        extra_g = ''
        if store_now is not None:
            try:
                extra_g = store_now['voice_blocked_games']
            except Exception:
                extra_g = ''
        blocked_now = native.running_blocked_game(extra_names=extra_g, force_refresh=True) if store_now is not None else None
        can_play = winsound is not None or native.has_audio_playback()
        if voice_bytes and can_play and not blocked_now:
            try:
                self.status.setText('已保存，语音与文本同步输出中。')
            except RuntimeError:
                pass
            self._play_voice(voice_bytes)
        elif blocked_now and voice_bytes:
            try:
                self.status.setText(f'已保存；检测到游戏（{blocked_now}），已自动静音仅显示文本。')
            except RuntimeError:
                pass
        elif self._streamed_voice_used and not blocked_now:
            try:
                self.status.setText('已保存，分句流式语音与文本同步输出中。')
            except RuntimeError:
                pass
        elif self.voice_mode and not error:
            try:
                self.status.setText('语音合成失败，以文字回复。')
            except RuntimeError:
                pass
        else:
            try:
                self.status.setText('已保存到本机。')
            except RuntimeError:
                pass

    def _play_voice(self, wav_bytes: bytes):
        """Play WAV audio asynchronously without blocking."""
        store = getattr(self.ctrl, 'store', None)
        vol = 65
        if store is not None:
            try:
                vol = int(float(store['voice_volume']))
            except Exception:
                vol = 65
        if vol <= 0 or (winsound is None and not native.has_audio_playback()):
            return

        def _play():
            tmp_path = None
            scaled_path = None
            try:
                with tempfile.NamedTemporaryFile(suffix='.wav', delete=False) as f:
                    f.write(wav_bytes)
                    tmp_path = Path(f.name)
                scaled_path = scaled_wav(tmp_path, vol)
                if winsound is not None:
                    winsound.PlaySound(str(scaled_path), winsound.SND_FILENAME | winsound.SND_NODEFAULT)
                else:
                    native.play_wav_file(scaled_path, async_play=False)
            except Exception:
                pass
            finally:
                for p in (scaled_path, tmp_path):
                    if p is not None:
                        try:
                            Path(p).unlink(missing_ok=True)
                        except OSError:
                            pass

        try:
            threading.Thread(target=_play, daemon=True, name='si-mm-voice').start()
        except RuntimeError:
            pass

    # ------------------------------------------------------- clear turns

    def clear_turns(self):
        """Clear conversation history (slot)."""
        previous = self.session.turns
        self.session.turns = []
        try:
            self.session.save()
        except (ConversationError, ChatError) as exc:
            self.session.turns = previous
            self.status.setText(str(exc))
            return
        except Exception:
            self.session.turns = previous
            self.status.setText('对话暂时未能清除，请重试。')
            return
        self.generation += 1
        self.render()
        self.status.setText('本机对话已清除，管理员偏好保留。')

    # --------------------------------------------------------- close event

    def closeEvent(self, event):
        self.generation += 1
        self._cancel_event.set()
        if self._active_streamer is not None:
            self._active_streamer.interrupt()
            self._active_streamer = None
        for ev, box in list(self._pending_confirms.values()):
            box.append(False)
            ev.set()
        models_pending = self.model_busy
        self.invalidate_models()
        if self.busy:
            self.busy = False
            self.active_generation = None
            self.pending_text = None
            self.send.setEnabled(True)
            if hasattr(self, 'stop_btn'):
                self.stop_btn.setVisible(False)
            self.status.setText('已停止等待这次回复；结果不会写入记录。')
        elif models_pending:
            self.status.setText('已停止等待模型列表；迟到的结果不会更新窗口。')
        super().closeEvent(event)
