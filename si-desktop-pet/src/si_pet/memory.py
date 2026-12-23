"""Offline SQLite long-term memory store, heuristic fact extractor, and Endfield manager UI.

Breaks the 12-turn sliding window ceiling cleanly without any external vector DB:
- Stores compact facts in ``data/memory.db`` (SQLite WAL mode).
- Automatically extracts explicit personal preferences, ongoing goals, life notes,
  and shared promises from conversations with zero extra token cost.
- Ranks relevant memories by pinned status, CJK bigram + token overlap, salience,
  and recency for concise prompt injection.
- Exposes ``MemoryManagerDialog`` so the user can view, add, pin, edit, or delete
  every single memory transparently.
"""
from __future__ import annotations

from contextlib import contextmanager
import datetime
import re
import sqlite3
from pathlib import Path
from typing import Any

CATEGORY_LABELS: dict[str, str] = {
    'preference': '偏好习惯',
    'goal': '近期目标',
    'life': '日常点滴',
    'shared': '共同约定',
    'episode': '情绪/近况',
}

_VALID_CATEGORIES = frozenset(CATEGORY_LABELS.keys())

_NICKNAME_RE = re.compile(r'(?:以后|平时|你可以)?(?:叫我|喊我|称呼我)(?:做|为)?[：:\s「“"\']*([^\n，。！？!?」”"\'\s]{1,16})')

_EXTRACT_RULES: tuple[tuple[re.Pattern, str, float], ...] = (
    (re.compile(r'(?:以后|平时|你可以)?(?:叫我|喊我|称呼我)(?:做|为)?([^\n，。！？!?]{1,24})'), 'preference', 1.9),
    (re.compile(r'(?:记住|别忘了|帮我记着)[：:，,\s]*([^\n。！？!?]{3,70})'), 'shared', 2.0),
    (re.compile(r'我的生日是([^\n。！？!?]{2,30})'), 'life', 2.0),
    (re.compile(r'我(?:很|超|最|比较)?(?:喜欢|爱吃|爱喝|爱看|爱玩)([^\n。！？!?]{2,50})'), 'preference', 1.5),
    (re.compile(r'我(?:不吃|讨厌|不喜欢|过敏|怕|受不了)([^\n。！？!?]{2,50})'), 'preference', 1.6),
    (re.compile(r'我(?:习惯|一般|通常|每天都会)([^\n。！？!?]{3,55})'), 'preference', 1.3),
    (re.compile(r'(?:我)?(?:最近|这周|这段时间)(?:在忙|在学|在写|在准备|在复习|在做)([^\n。！？!?]{2,60})'), 'goal', 1.6),
    (re.compile(r'(?:我)?(?:在做一个叫|正在写)([^\n。！？!?]{2,55})'), 'goal', 1.6),
    (re.compile(r'(?:我)?(?:明天|后天|下周|月底|这周末)(?:要|打算|准备|得去|考)([^\n。！？!?]{2,55})'), 'goal', 1.5),
    (re.compile(r'(?:我)?(?:今天|昨晚|最近)(?:好累|很累|很开心|超开心|压力好大|感冒|发烧|失眠|头疼|通过了|考完了|拿了offer|被骂|搞定了)([^\n。！？!?]{0,45})'), 'episode', 1.5),
    (re.compile(r'我(?:养了一只|养了|家里有)([^\n。！？!?]{2,45})'), 'life', 1.4),
    (re.compile(r'我在([^\n。！？!?]{2,40})(?:上学|读书|工作|上班|实习)'), 'life', 1.3),
)


def extract_nickname_from_text(user_text: str) -> str | None:
    if not isinstance(user_text, str) or not user_text.strip():
        return None
    m = _NICKNAME_RE.search(user_text.strip())
    if not m:
        return None
    cand = m.group(1).strip(' ，,。；;：:吧呀啊哦喔呢')
    if not cand or len(cand) > 16 or cand in ('什么', '啥', '谁', '名字'):
        return None
    return cand


def classify_user_emotion(user_text: str) -> str:
    """Lightweight offline emotion cue for warm desktop resonance."""
    if not isinstance(user_text, str) or not user_text.strip():
        return 'neutral'
    t = user_text.lower()
    tired_sad = ('好累', '太累', '累死', '头疼', '感冒', '发烧', '失眠', '烦死', '崩溃', '难过', '委屈', '压力好大', '被骂', '考砸', '熬不住')
    happy_proud = ('开心', '太棒', '搞定', '通过了', '考完了', '拿了offer', '成功了', '赢了', '好耶', '爽', '顺利')
    if any(k in t for k in tired_sad):
        return 'tired_sad'
    if any(k in t for k in happy_proud):
        return 'happy_proud'
    return 'neutral'


def _tokenize(text: str) -> set[str]:
    """Extract lowercase Latin/digit words and CJK bigrams for fast offline overlap scoring."""
    if not isinstance(text, str) or not text.strip():
        return set()
    cleaned = text.strip().lower()
    tokens: set[str] = set(re.findall(r'[a-z0-9_]{2,}', cleaned))
    cjk_runs = re.findall(r'[\u4e00-\u9fff]+', cleaned)
    for run in cjk_runs:
        if len(run) == 1:
            tokens.add(run)
        else:
            for i in range(len(run) - 1):
                tokens.add(run[i:i + 2])
    return tokens


def extract_memories_from_turn(user_text: str, assistant_text: str = '') -> list[tuple[str, str, float]]:
    """Extract concise ``(fact, category, salience)`` tuples from one user utterance."""
    if not isinstance(user_text, str):
        return []
    raw = user_text.strip()
    if len(raw) < 4 or len(raw) > 350:
        return []
    # Skip pure questions unless explicitly asking Si to remember
    if raw.endswith(('？', '?')) and not raw.startswith(('记住', '别忘了', '帮我记')):
        return []

    found: list[tuple[str, str, float]] = []
    seen: set[str] = set()
    for pattern, category, salience in _EXTRACT_RULES:
        for m in pattern.finditer(raw):
            snippet = m.group(0).strip(' ，,。；;：:')
            if len(snippet) < 4 or len(snippet) > 96:
                continue
            key = snippet.lower()
            if key not in seen:
                seen.add(key)
                found.append((snippet, category, salience))
            if len(found) >= 3:
                return found
    return found


class MemoryStore:
    """Thread-safe offline SQLite long-term memory database."""

    def __init__(self, db_path: Path):
        self.path = Path(db_path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    @contextmanager
    def _connect(self):
        conn = sqlite3.connect(str(self.path), timeout=5.0)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
        finally:
            conn.close()

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.execute('PRAGMA journal_mode=WAL')
            conn.execute(
                '''
                CREATE TABLE IF NOT EXISTS memories (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    category TEXT NOT NULL DEFAULT 'life',
                    fact TEXT NOT NULL UNIQUE,
                    keywords TEXT NOT NULL DEFAULT '',
                    salience REAL NOT NULL DEFAULT 1.0,
                    pinned INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    last_used_at TEXT NOT NULL,
                    last_recalled_at TEXT NOT NULL DEFAULT ''
                )
                '''
            )
            cols = {row['name'] for row in conn.execute('PRAGMA table_info(memories)').fetchall()}
            if 'last_recalled_at' not in cols:
                conn.execute("ALTER TABLE memories ADD COLUMN last_recalled_at TEXT NOT NULL DEFAULT ''")
            conn.commit()

    def _row_to_dict(self, row: sqlite3.Row) -> dict[str, Any]:
        keys = row.keys()
        return {
            'id': int(row['id']),
            'category': str(row['category']),
            'fact': str(row['fact']),
            'keywords': str(row['keywords']),
            'salience': float(row['salience']),
            'pinned': bool(row['pinned']),
            'created_at': str(row['created_at']),
            'last_used_at': str(row['last_used_at']),
            'last_recalled_at': str(row['last_recalled_at']) if 'last_recalled_at' in keys else '',
        }

    def add_or_touch(
        self,
        fact: str,
        category: str = 'life',
        salience: float = 1.0,
        pinned: bool = False,
    ) -> dict[str, Any]:
        clean = str(fact or '').strip()
        if not clean:
            raise ValueError('记忆内容不能为空。')
        clean = clean[:240]
        cat = category if category in _VALID_CATEGORIES else 'life'
        kw = ' '.join(sorted(_tokenize(clean)))[:500]
        now_iso = datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        with self._connect() as conn:
            existing = conn.execute('SELECT * FROM memories WHERE fact = ?', (clean,)).fetchone()
            if existing is not None:
                new_sal = max(float(existing['salience']), float(salience))
                new_pin = 1 if (pinned or existing['pinned']) else 0
                conn.execute(
                    'UPDATE memories SET category=?, keywords=?, salience=?, pinned=?, last_used_at=? WHERE id=?',
                    (cat, kw, new_sal, new_pin, now_iso, existing['id']),
                )
                conn.commit()
                row = conn.execute('SELECT * FROM memories WHERE id=?', (existing['id'],)).fetchone()
                return self._row_to_dict(row)
            cur = conn.execute(
                'INSERT INTO memories (category, fact, keywords, salience, pinned, created_at, last_used_at) '
                'VALUES (?, ?, ?, ?, ?, ?, ?)',
                (cat, clean, kw, float(salience), 1 if pinned else 0, now_iso, now_iso),
            )
            conn.commit()
            row = conn.execute('SELECT * FROM memories WHERE id=?', (cur.lastrowid,)).fetchone()
            return self._row_to_dict(row)

    def list_all(self, limit: int = 100) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                'SELECT * FROM memories ORDER BY pinned DESC, last_used_at DESC, id DESC LIMIT ?',
                (max(1, int(limit)),),
            ).fetchall()
        return [self._row_to_dict(r) for r in rows]

    def update(
        self,
        mem_id: int,
        *,
        fact: str | None = None,
        category: str | None = None,
        pinned: bool | None = None,
    ) -> bool:
        with self._connect() as conn:
            row = conn.execute('SELECT * FROM memories WHERE id=?', (int(mem_id),)).fetchone()
            if row is None:
                return False
            new_fact = row['fact'] if fact is None else str(fact).strip()[:240]
            if not new_fact:
                return False
            new_cat = row['category'] if (category is None or category not in _VALID_CATEGORIES) else category
            new_pin = row['pinned'] if pinned is None else (1 if pinned else 0)
            new_kw = ' '.join(sorted(_tokenize(new_fact)))[:500]
            now_iso = datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')
            conn.execute(
                'UPDATE memories SET fact=?, category=?, keywords=?, pinned=?, last_used_at=? WHERE id=?',
                (new_fact, new_cat, new_kw, new_pin, now_iso, int(mem_id)),
            )
            conn.commit()
            return True

    def delete(self, mem_id: int) -> bool:
        with self._connect() as conn:
            cur = conn.execute('DELETE FROM memories WHERE id=?', (int(mem_id),))
            conn.commit()
            return cur.rowcount > 0

    def clear(self) -> None:
        with self._connect() as conn:
            conn.execute('DELETE FROM memories')
            conn.commit()

    def retrieve(self, query: str = '', limit: int = 5) -> list[dict[str, Any]]:
        rows = self.list_all(limit=200)
        if not rows:
            return []
        q_tokens = _tokenize(query)
        now = datetime.datetime.now()
        scored: list[tuple[float, dict[str, Any]]] = []
        for item in rows:
            item_tokens = set(item['keywords'].split()) if item['keywords'] else _tokenize(item['fact'])
            overlap = len(q_tokens & item_tokens) if q_tokens else 0
            try:
                dt = datetime.datetime.strptime(item['last_used_at'], '%Y-%m-%d %H:%M:%S')
                age_days = max(0.0, (now - dt).total_seconds() / 86400.0)
            except ValueError:
                age_days = 7.0
            recency = 1.0 / (1.0 + age_days * 0.12)
            score = (3.2 if item['pinned'] else 0.0) + overlap * 2.4 + item['salience'] + recency
            scored.append((score, item))
        scored.sort(key=lambda pair: pair[0], reverse=True)
        chosen = [item for _, item in scored[:max(1, int(limit))]]
        if chosen and q_tokens:
            now_iso = now.strftime('%Y-%m-%d %H:%M:%S')
            try:
                with self._connect() as conn:
                    conn.executemany(
                        'UPDATE memories SET last_used_at=? WHERE id=?',
                        [(now_iso, item['id']) for item in chosen],
                    )
                    conn.commit()
            except sqlite3.Error:
                pass
        return chosen

    def format_for_prompt(self, query: str = '', limit: int = 5) -> str:
        items = self.retrieve(query, limit=limit)
        if not items:
            return ''
        lines = ['【祀记得的关于管理员的事（自然承接，不必刻意背诵）】']
        for item in items:
            cat_label = CATEGORY_LABELS.get(item['category'], '日常')
            star = '★ ' if item['pinned'] else ''
            lines.append(f'- {star}[{cat_label}] {item["fact"]}')
        return '\n'.join(lines)

    def pick_recall_candidate(self, *, mark_recalled: bool = True) -> dict[str, Any] | None:
        with self._connect() as conn:
            rows = conn.execute(
                '''
                SELECT * FROM memories
                WHERE category IN ('goal', 'episode', 'preference', 'shared')
                ORDER BY last_recalled_at ASC, pinned DESC, salience DESC, id DESC
                LIMIT 1
                '''
            ).fetchall()
            if not rows:
                rows = conn.execute(
                    'SELECT * FROM memories ORDER BY last_recalled_at ASC, pinned DESC, salience DESC, id DESC LIMIT 1'
                ).fetchall()
            if not rows:
                return None
            chosen = self._row_to_dict(rows[0])
            if mark_recalled:
                now_iso = datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S.%f')
                conn.execute('UPDATE memories SET last_recalled_at=? WHERE id=?', (now_iso, chosen['id']))
                conn.commit()
                chosen['last_recalled_at'] = now_iso
            return chosen


def format_recall_line(item: dict[str, Any], nickname: str = '') -> str:
    name = (nickname or '').strip() or '管理员'
    fact = str(item.get('fact', '') or '').strip()[:28]
    cat = str(item.get('category', 'life') or 'life')
    if cat == 'goal':
        return f'{name}，上次听你说「{fact}」，最近进展还顺手吗？'
    if cat == 'episode':
        return f'前阵子听你提过「{fact}」，{name}，这两天缓过来些了吗？'
    if cat == 'preference':
        return f'突然想起你提过「{fact}」，今天有空犒劳自己一下吗，{name}？'
    if cat == 'shared':
        return f'我可一直记着「{fact}」呢，{name}，没忘吧？'
    return f'对了，之前听你提过「{fact}」，最近还顺心吗，{name}？'


def auto_remember_turn(data_dir: Path, user_text: str, assistant_text: str = '') -> list[dict[str, Any]]:
    """Extract and persist any memorable user facts from a completed turn."""
    facts = extract_memories_from_turn(user_text, assistant_text)
    if not facts:
        return []
    store = MemoryStore(Path(data_dir) / 'memory.db')
    saved = []
    for fact, cat, sal in facts:
        try:
            auto_pin = (cat == 'shared') or ('生日' in fact)
            saved.append(store.add_or_touch(fact, category=cat, salience=sal, pinned=auto_pin))
        except Exception:
            pass
    return saved


def open_memory_manager_dialog(data_dir: Path, parent=None):
    """Instantiate and return an Endfield-styled ``MemoryManagerDialog``."""
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import (
        QComboBox,
        QDialog,
        QHBoxLayout,
        QInputDialog,
        QLabel,
        QLineEdit,
        QListWidget,
        QListWidgetItem,
        QMessageBox,
        QPushButton,
        QVBoxLayout,
    )

    class MemoryManagerDialog(QDialog):
        def __init__(self, db_dir: Path, dlg_parent=None):
            super().__init__(dlg_parent)
            self.store = MemoryStore(Path(db_dir) / 'memory.db')
            self.setWindowTitle('祀的长期记忆库')
            self.resize(560, 480)
            self.setStyleSheet(
                'QDialog{background:#23262b;color:#f2f4f8;font-family:"Microsoft YaHei UI";}'
                'QLabel#head{background:#ffde00;color:#191919;font-weight:700;font-size:13px;padding:8px 12px;border-radius:3px;}'
                'QListWidget{background:#1b1d22;color:#eef0f4;border:1px solid #484d56;border-radius:5px;padding:6px;font-size:12.5px;}'
                'QListWidget::item{padding:7px 8px;border-bottom:1px solid #2e323a;}'
                'QListWidget::item:selected{background:#353942;color:#ffde00;}'
                'QLineEdit,QComboBox{background:#1b1d22;color:#f2f4f8;border:1px solid #484d56;border-radius:4px;padding:6px 10px;}'
                'QPushButton{background:#343840;color:#f2f4f8;border:1px solid #525761;border-radius:13px;padding:5px 14px;font-weight:600;}'
                'QPushButton:hover{background:#434852;border-color:#ffde00;}'
                'QPushButton#primary{background:#ffde00;color:#191919;border:none;font-weight:700;}'
            )

            lay = QVBoxLayout(self)
            lay.setContentsMargins(16, 14, 16, 14)
            lay.setSpacing(10)

            head = QLabel('▼// 祀的长期记忆库（纯离线保存在本机 data/memory.db，可随时增删置顶）')
            head.setObjectName('head')
            lay.addWidget(head)

            add_row = QHBoxLayout()
            self.cat_combo = QComboBox()
            for k, v in CATEGORY_LABELS.items():
                self.cat_combo.addItem(v, k)
            self.fact_input = QLineEdit()
            self.fact_input.setPlaceholderText('手动添一条想让祀记住的事，例如：我最近在备考线性代数 / 不吃香菜')
            self.add_btn = QPushButton('记住这条')
            self.add_btn.setObjectName('primary')
            self.add_btn.clicked.connect(self._on_add)
            self.fact_input.returnPressed.connect(self._on_add)
            add_row.addWidget(self.cat_combo)
            add_row.addWidget(self.fact_input, 1)
            add_row.addWidget(self.add_btn)
            lay.addLayout(add_row)

            self.list_widget = QListWidget()
            lay.addWidget(self.list_widget, 1)

            btn_row = QHBoxLayout()
            self.pin_btn = QPushButton('置顶 / 取消置顶')
            self.edit_btn = QPushButton('编辑')
            self.del_btn = QPushButton('遗忘选中')
            self.close_btn = QPushButton('关闭')
            self.pin_btn.clicked.connect(self._on_toggle_pin)
            self.edit_btn.clicked.connect(self._on_edit)
            self.del_btn.clicked.connect(self._on_delete)
            self.close_btn.clicked.connect(self.accept)
            btn_row.addWidget(self.pin_btn)
            btn_row.addWidget(self.edit_btn)
            btn_row.addWidget(self.del_btn)
            btn_row.addStretch(1)
            btn_row.addWidget(self.close_btn)
            lay.addLayout(btn_row)

            self.count_lbl = QLabel('')
            self.count_lbl.setStyleSheet('color:#a4aab4;font-size:11px;')
            lay.addWidget(self.count_lbl)
            self.refresh()

        def refresh(self):
            self.list_widget.clear()
            rows = self.store.list_all(limit=200)
            for item in rows:
                cat = CATEGORY_LABELS.get(item['category'], '日常')
                prefix = '★ ' if item['pinned'] else '· '
                text = f'{prefix}[{cat}] {item["fact"]}   ({item["created_at"][:10]})'
                lw = QListWidgetItem(text)
                lw.setData(Qt.ItemDataRole.UserRole, item)
                self.list_widget.addItem(lw)
            self.count_lbl.setText(f'当前共记住 {len(rows)} 条事项 · 每次对话会自动召回最相关的前 5 条。')

        def _selected_item(self):
            cur = self.list_widget.currentItem()
            return cur.data(Qt.ItemDataRole.UserRole) if cur is not None else None

        def _on_add(self):
            text = self.fact_input.text().strip()
            if not text:
                return
            cat = self.cat_combo.currentData() or 'life'
            self.store.add_or_touch(text, category=cat, salience=1.6, pinned=False)
            self.fact_input.clear()
            self.refresh()

        def _on_toggle_pin(self):
            item = self._selected_item()
            if not item:
                return
            self.store.update(item['id'], pinned=not item['pinned'])
            self.refresh()

        def _on_edit(self):
            item = self._selected_item()
            if not item:
                return
            new_text, ok = QInputDialog.getText(self, '编辑记忆', '修改记忆内容：', text=item['fact'])
            if ok and new_text.strip():
                self.store.update(item['id'], fact=new_text.strip())
                self.refresh()

        def _on_delete(self):
            item = self._selected_item()
            if not item:
                return
            self.store.delete(item['id'])
            self.refresh()

    return MemoryManagerDialog(data_dir, parent)
