"""Foundational L1-L3 Agent tools, whitelist sandbox, and reminder scheduler for Si.

Safety design:
- L1 (pet_control, reminders_manage, notes_manage, system_info, clipboard_*):
  Zero-risk local actions; auto-executed.
- L2 (open_url, list_files, search_files, read_document):
  Strictly scoped to user-configured whitelist directories (or http/https URLs).
- L2.5 (web_search, fetch_webpage):
  Read-only lightweight web retrieval with SSRF protection against private/loopback IPs.
- L3 (write_file, move_or_rename_file, run_shell_command):
  Always flagged ``requires_confirmation=True`` so the UI shows an explicit Endfield
  confirmation modal before execution; destructive shell patterns are hard-blocked.
"""
from __future__ import annotations

import ctypes
import datetime
import html
import ipaddress
import json
import os
import platform
import re
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import webbrowser
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable


MAX_DOC_CHARS = 8000
MAX_WEB_CHARS = 6000
MAX_SHELL_OUTPUT = 6000
DEFAULT_MAX_STEPS = 8

TEXT_FILE_EXTS = frozenset((
    '.txt', '.md', '.markdown', '.py', '.json', '.csv', '.tsv',
    '.yaml', '.yml', '.toml', '.ini', '.cfg', '.log', '.xml',
    '.html', '.htm', '.js', '.ts', '.css', '.sql', '.sh', '.ps1',
))

# Hard-blocked destructive shell patterns (rejected even before user confirmation).
_DANGEROUS_SHELL_PATTERNS = (
    re.compile(r'\bformat\s+[a-z]:', re.IGNORECASE),
    re.compile(r'\bdiskpart\b', re.IGNORECASE),
    re.compile(r'\bbcdedit\b', re.IGNORECASE),
    re.compile(r'\breg\s+delete\b', re.IGNORECASE),
    re.compile(r'\bshutdown\b', re.IGNORECASE),
    re.compile(r'\brestart-computer\b', re.IGNORECASE),
    re.compile(r'\bstop-computer\b', re.IGNORECASE),
    re.compile(r'\bcipher\s+/w', re.IGNORECASE),
    re.compile(r'\brm\s+-[a-z]*r[a-z]*f[a-z]*\s+/(?:\s|$|\*)', re.IGNORECASE),
    re.compile(r'\b(?:del|erase|rd|rmdir)\s+/[sqf\s]+(?:[a-z]:\\(?:\s|$|\*)|windows|system32)', re.IGNORECASE),
    re.compile(r'\bremove-item\b.*-recurse.*(?:c:\\windows|c:\\$|\s/\s)', re.IGNORECASE),
)

_PRIVATE_NETS = (
    ipaddress.ip_network('127.0.0.0/8'),
    ipaddress.ip_network('10.0.0.0/8'),
    ipaddress.ip_network('172.16.0.0/12'),
    ipaddress.ip_network('192.168.0.0/16'),
    ipaddress.ip_network('169.254.0.0/16'),
    ipaddress.ip_network('::1/128'),
    ipaddress.ip_network('fc00::/7'),
    ipaddress.ip_network('fe80::/10'),
)


def default_whitelist_dirs(data_dir: Path) -> list[str]:
    """Return sensible default whitelisted directories (data/, Desktop, Documents)."""
    candidates = [
        Path(data_dir),
        Path.home() / 'Desktop',
        Path.home() / 'Documents',
    ]
    result: list[str] = []
    seen: set[str] = set()
    for p in candidates:
        try:
            resolved = str(p.resolve())
        except OSError:
            resolved = str(p)
        key = resolved.lower() if os.name == 'nt' else resolved
        if key not in seen:
            seen.add(key)
            result.append(resolved)
    return result


@dataclass
class AgentConfig:
    """Persistent agent workspace settings stored alongside conversation files."""
    whitelist_dirs: list[str] = field(default_factory=list)
    slave_paths: dict[str, str] = field(default_factory=dict)
    max_steps: int = DEFAULT_MAX_STEPS

    def to_dict(self) -> dict[str, Any]:
        return {
            'whitelist_dirs': list(self.whitelist_dirs),
            'slave_paths': dict(self.slave_paths),
            'max_steps': int(self.max_steps),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any], data_dir: Path) -> 'AgentConfig':
        raw_dirs = data.get('whitelist_dirs')
        if isinstance(raw_dirs, list) and any(isinstance(x, str) and x.strip() for x in raw_dirs):
            dirs = [str(x).strip() for x in raw_dirs if isinstance(x, str) and x.strip()]
        else:
            dirs = default_whitelist_dirs(data_dir)
        raw_slaves = data.get('slave_paths')
        slaves: dict[str, str] = {}
        if isinstance(raw_slaves, dict):
            for k, v in raw_slaves.items():
                if isinstance(k, str) and isinstance(v, str) and v.strip():
                    slaves[k.strip().lower()] = v.strip()
        try:
            steps = max(1, min(16, int(data.get('max_steps', DEFAULT_MAX_STEPS))))
        except (TypeError, ValueError):
            steps = DEFAULT_MAX_STEPS
        return cls(whitelist_dirs=dirs, slave_paths=slaves, max_steps=steps)


def load_agent_config(data_dir: Path) -> AgentConfig:
    path = Path(data_dir) / 'agent_config.json'
    if path.exists():
        try:
            raw = json.loads(path.read_text(encoding='utf-8'))
            if isinstance(raw, dict):
                return AgentConfig.from_dict(raw, data_dir)
        except (OSError, ValueError):
            pass
    return AgentConfig(whitelist_dirs=default_whitelist_dirs(data_dir))


def save_agent_config(data_dir: Path, config: AgentConfig) -> None:
    path = Path(data_dir) / 'agent_config.json'
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(config.to_dict(), ensure_ascii=False, indent=2), encoding='utf-8')
    os.replace(tmp, path)


def resolve_whitelisted_path(path_str: str, allowed_dirs: list[str], data_dir: Path | None = None) -> Path:
    """Resolve ``path_str`` and verify it lives strictly inside ``allowed_dirs``."""
    if not isinstance(path_str, str) or not path_str.strip():
        raise PermissionError('路径不能为空。')
    raw = Path(path_str.strip()).expanduser()
    if not raw.is_absolute():
        base = Path(data_dir) if data_dir is not None else (Path(allowed_dirs[0]) if allowed_dirs else Path.cwd())
        raw = base / raw
    resolved = raw.resolve()
    for root_str in allowed_dirs:
        if not root_str or not str(root_str).strip():
            continue
        try:
            root = Path(root_str).expanduser().resolve()
            if resolved.is_relative_to(root):
                return resolved
        except (OSError, ValueError):
            continue
    allowed_preview = '、'.join(allowed_dirs[:4]) if allowed_dirs else '（未配置）'
    raise PermissionError(
        f'安全拦截：路径 "{resolved}" 不在允许的白名单目录内（当前白名单：{allowed_preview}）。'
    )


def _is_dangerous_shell_command(command: str) -> bool:
    for pattern in _DANGEROUS_SHELL_PATTERNS:
        if pattern.search(command):
            return True
    return False


def _validate_public_http_url(url: str) -> str:
    """Validate an http(s) URL and block loopback/private targets (anti-SSRF)."""
    if not isinstance(url, str) or not url.strip():
        raise ValueError('网址不能为空。')
    cleaned = url.strip()
    parsed = urllib.parse.urlsplit(cleaned)
    if parsed.scheme not in ('http', 'https') or not parsed.hostname:
        raise ValueError('仅支持 http:// 或 https:// 网址。')
    host = parsed.hostname.lower()
    if host in ('localhost', '127.0.0.1', '::1') or host.endswith('.local'):
        raise PermissionError('安全拦截：不允许通过网页抓取工具访问本机或内网地址。')
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        try:
            infos = socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme == 'https' else 80))
            for info in infos:
                addr = ipaddress.ip_address(info[4][0])
                if any(addr in net for net in _PRIVATE_NETS):
                    raise PermissionError('安全拦截：目标域名解析到内网地址，已拒绝抓取。')
        except socket.gaierror:
            pass
    else:
        if any(ip in net for net in _PRIVATE_NETS):
            raise PermissionError('安全拦截：不允许抓取内网 IP 地址。')
    return cleaned


@dataclass
class ToolContext:
    """Runtime services passed to tool handlers."""
    data_dir: Path
    config: AgentConfig
    ctrl: Any = None
    slave_manager: Any = None
    clipboard_reader: Callable[[], str] | None = None
    clipboard_writer: Callable[[str], None] | None = None


@dataclass
class ToolSpec:
    name: str
    description: str
    parameters: dict[str, Any]
    risk_level: str
    requires_confirmation: bool
    handler: Callable[[dict[str, Any], ToolContext], dict[str, Any]]

    def to_openai_schema(self) -> dict[str, Any]:
        return {
            'type': 'function',
            'function': {
                'name': self.name,
                'description': self.description,
                'parameters': self.parameters,
            },
        }


class ReminderStore:
    """Persistent reminder list in ``data/reminders.json``."""

    def __init__(self, path: Path):
        self.path = Path(path)

    def load(self) -> list[dict[str, Any]]:
        if not self.path.exists():
            return []
        try:
            data = json.loads(self.path.read_text(encoding='utf-8'))
            return [x for x in data if isinstance(x, dict)] if isinstance(data, list) else []
        except (OSError, ValueError):
            return []

    def save(self, items: list[dict[str, Any]]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix('.tmp')
        tmp.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding='utf-8')
        os.replace(tmp, self.path)

    def add(self, message: str, due_ts: float) -> dict[str, Any]:
        items = self.load()
        entry = {
            'id': uuid.uuid4().hex[:8],
            'message': message.strip(),
            'due_ts': float(due_ts),
            'due_text': datetime.datetime.fromtimestamp(due_ts).strftime('%Y-%m-%d %H:%M:%S'),
            'done': False,
        }
        items.append(entry)
        self.save(items)
        return entry

    def cancel(self, reminder_id: str) -> bool:
        items = self.load()
        new_items = [x for x in items if str(x.get('id', '')) != str(reminder_id)]
        if len(new_items) == len(items):
            return False
        self.save(new_items)
        return True

    def pop_due(self, now_ts: float | None = None) -> list[dict[str, Any]]:
        now = time.time() if now_ts is None else float(now_ts)
        items = self.load()
        due: list[dict[str, Any]] = []
        changed = False
        for item in items:
            if not item.get('done') and float(item.get('due_ts', 0)) <= now:
                item['done'] = True
                due.append(item)
                changed = True
        if changed:
            self.save(items)
        return due


def tick_reminders(data_dir: Path, ctrl: Any = None, now_ts: float | None = None) -> list[dict[str, Any]]:
    """Check due reminders and announce them via ``ctrl.say`` if available."""
    store = ReminderStore(Path(data_dir) / 'reminders.json')
    due = store.pop_due(now_ts=now_ts)
    if due and ctrl is not None and hasattr(ctrl, 'say'):
        for item in due:
            msg = str(item.get('message', '')).strip()
            if msg:
                try:
                    ctrl.say(f'时间到了，别忘了：{msg}', True)
                except Exception:
                    pass
    return due


# ------------------------------------------------------------------ L1 tools


def _tool_pet_control(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    action = str(args.get('action', '')).strip().lower()
    ctrl = ctx.ctrl
    if ctrl is None:
        return {'ok': False, 'error': '桌宠控制器当前未连接。'}
    if action in ('walk', 'sit', 'sleep', 'wave', 'jump', 'review', 'special', 'idle'):
        ctrl.perform(action, announce=False)
        return {'ok': True, 'message': f'已让祀执行动作：{action}'}
    if action == 'dock':
        ctrl.dock()
        return {'ok': True, 'message': '已让祀靠边坐好。'}
    if action == 'recover':
        ctrl.recover()
        return {'ok': True, 'message': '已将祀唤回到桌面可见位置。'}
    if action == 'focus_start':
        minutes = args.get('minutes')
        if minutes is not None and getattr(ctrl, 'store', None) is not None:
            try:
                m = max(1, min(120, int(minutes)))
                ctrl.store['focus_minutes'] = m
                ctrl.store.save()
            except Exception:
                pass
        if not getattr(ctrl, 'focus_end', None):
            ctrl.focus()
        return {'ok': True, 'message': '已开启专注陪伴计时。'}
    if action == 'focus_stop':
        if getattr(ctrl, 'focus_end', None):
            ctrl.focus()
        return {'ok': True, 'message': '已结束当前专注计时。'}
    if action == 'quiet_on':
        ctrl.set_quiet_mode(True)
        return {'ok': True, 'message': '已开启安静陪伴模式。'}
    if action == 'quiet_off':
        ctrl.set_quiet_mode(False)
        return {'ok': True, 'message': '已关闭安静陪伴模式。'}
    if action in ('move_off', 'move_low', 'move_normal', 'move_high'):
        freq = action.split('_', 1)[1]
        ctrl.set_move_frequency(freq)
        return {'ok': True, 'message': f'已将移动频率调整为：{freq}'}
    return {'ok': False, 'error': f'不支持的桌宠动作：{action}'}


def _parse_reminder_due(delay_minutes: Any, at_time: Any) -> float:
    now = datetime.datetime.now()
    if delay_minutes is not None and str(delay_minutes).strip() != '':
        mins = float(delay_minutes)
        if mins <= 0 or mins > 60 * 24 * 30:
            raise ValueError('delay_minutes 必须在 0 到 43200 分钟之间。')
        return time.time() + mins * 60.0
    if isinstance(at_time, str) and at_time.strip():
        raw = at_time.strip()
        for fmt in ('%Y-%m-%d %H:%M', '%Y-%m-%d %H:%M:%S'):
            try:
                dt = datetime.datetime.strptime(raw, fmt)
                return dt.timestamp()
            except ValueError:
                pass
        m = re.fullmatch(r'(\d{1,2}):(\d{2})', raw)
        if m:
            hh, mm = int(m.group(1)), int(m.group(2))
            dt = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
            if dt <= now:
                dt += datetime.timedelta(days=1)
            return dt.timestamp()
    raise ValueError('请提供 delay_minutes（如 15）或 at_time（如 "18:30" 或 "2026-12-14 20:00"）。')


def _tool_reminders_manage(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    action = str(args.get('action', 'list')).strip().lower()
    store = ReminderStore(ctx.data_dir / 'reminders.json')
    if action == 'add':
        msg = str(args.get('message', '')).strip()
        if not msg:
            return {'ok': False, 'error': '提醒内容 message 不能为空。'}
        try:
            due_ts = _parse_reminder_due(args.get('delay_minutes'), args.get('at_time'))
        except (ValueError, TypeError) as exc:
            return {'ok': False, 'error': str(exc)}
        entry = store.add(msg, due_ts)
        return {'ok': True, 'reminder': entry, 'message': f'已设定提醒（{entry["due_text"]}）：{msg}'}
    if action == 'cancel':
        rid = str(args.get('id', '')).strip()
        if not rid:
            return {'ok': False, 'error': '取消提醒需要提供 id。'}
        removed = store.cancel(rid)
        return {'ok': removed, 'message': '已取消提醒。' if removed else f'未找到提醒 ID：{rid}'}
    pending = [x for x in store.load() if not x.get('done')]
    return {'ok': True, 'reminders': pending, 'count': len(pending)}


def _tool_memory_manage(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    from .memory import MemoryStore
    action = str(args.get('action', 'list')).strip().lower()
    store = MemoryStore(ctx.data_dir / 'memory.db')
    if action == 'remember':
        fact = str(args.get('fact', '')).strip()
        if not fact:
            return {'ok': False, 'error': '记忆内容 fact 不能为空。'}
        cat = str(args.get('category', 'life')).strip().lower()
        pinned = bool(args.get('pinned', False))
        item = store.add_or_touch(fact, category=cat, salience=1.8, pinned=pinned)
        return {'ok': True, 'memory': item, 'message': f'已记住：{item["fact"]}'}
    if action == 'recall':
        query = str(args.get('query', '')).strip()
        items = store.retrieve(query, limit=6)
        return {'ok': True, 'memories': items, 'count': len(items)}
    if action == 'forget':
        try:
            mid = int(args.get('id', 0))
        except (TypeError, ValueError):
            mid = 0
        if mid <= 0:
            return {'ok': False, 'error': '遗忘记忆需要提供有效的 id。'}
        removed = store.delete(mid)
        return {'ok': removed, 'message': '已从记忆库移除。' if removed else f'未找到记忆 ID：{mid}'}
    items = store.list_all(limit=30)
    return {'ok': True, 'memories': items, 'count': len(items)}


def _tool_notes_manage(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    action = str(args.get('action', 'list')).strip().lower()
    notes_path = ctx.data_dir / 'notes.md'
    notes_path.parent.mkdir(parents=True, exist_ok=True)
    existing = notes_path.read_text(encoding='utf-8') if notes_path.exists() else ''

    if action == 'add':
        content = str(args.get('content', '')).strip()
        if not content:
            return {'ok': False, 'error': '备忘内容 content 不能为空。'}
        stamp = datetime.datetime.now().strftime('%Y-%m-%d %H:%M')
        line = f'- [{stamp}] {content}\n'
        with notes_path.open('a', encoding='utf-8') as f:
            f.write(line)
        return {'ok': True, 'path': str(notes_path), 'added': line.strip()}

    if action == 'search':
        query = str(args.get('query', '')).strip().lower()
        lines = [ln for ln in existing.splitlines() if ln.strip()]
        matches = [ln for ln in lines if query in ln.lower()] if query else lines[-20:]
        return {'ok': True, 'matches': matches[-30:], 'count': len(matches)}

    lines = [ln for ln in existing.splitlines() if ln.strip()]
    return {'ok': True, 'notes': lines[-30:], 'count': len(lines), 'path': str(notes_path)}


def _windows_battery_and_mem() -> dict[str, Any]:
    info: dict[str, Any] = {}
    if sys.platform != 'win32':
        return info
    try:
        class SYSTEM_POWER_STATUS(ctypes.Structure):
            _fields_ = [
                ('ACLineStatus', ctypes.c_byte),
                ('BatteryFlag', ctypes.c_byte),
                ('BatteryLifePercent', ctypes.c_byte),
                ('SystemStatusFlag', ctypes.c_byte),
                ('BatteryLifeTime', ctypes.c_ulong),
                ('BatteryFullLifeTime', ctypes.c_ulong),
            ]
        sps = SYSTEM_POWER_STATUS()
        if ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(sps)):
            pct = int(sps.BatteryLifePercent)
            if 0 <= pct <= 100:
                info['battery_percent'] = pct
            info['on_ac_power'] = bool(sps.ACLineStatus == 1)
    except Exception:
        pass
    try:
        class MEMORYSTATUSEX(ctypes.Structure):
            _fields_ = [
                ('dwLength', ctypes.c_ulong),
                ('dwMemoryLoad', ctypes.c_ulong),
                ('ullTotalPhys', ctypes.c_ulonglong),
                ('ullAvailPhys', ctypes.c_ulonglong),
                ('ullTotalPageFile', ctypes.c_ulonglong),
                ('ullAvailPageFile', ctypes.c_ulonglong),
                ('ullTotalVirtual', ctypes.c_ulonglong),
                ('ullAvailVirtual', ctypes.c_ulonglong),
                ('ullAvailExtendedVirtual', ctypes.c_ulonglong),
            ]
        mem = MEMORYSTATUSEX()
        mem.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(mem)):
            info['memory_percent'] = int(mem.dwMemoryLoad)
            info['memory_total_gb'] = round(mem.ullTotalPhys / (1024 ** 3), 1)
            info['memory_avail_gb'] = round(mem.ullAvailPhys / (1024 ** 3), 1)
    except Exception:
        pass
    return info


def _tool_system_info(_args: dict[str, Any], _ctx: ToolContext) -> dict[str, Any]:
    now = datetime.datetime.now()
    weekdays = ('周一', '周二', '周三', '周四', '周五', '周六', '周日')
    data: dict[str, Any] = {
        'ok': True,
        'local_time': now.strftime('%Y-%m-%d %H:%M:%S'),
        'weekday': weekdays[now.weekday()],
        'os': f'{platform.system()} {platform.release()}',
        'cpu_count': os.cpu_count() or 1,
    }
    data.update(_windows_battery_and_mem())
    return data


def _read_clipboard_fallback() -> str:
    if sys.platform == 'win32':
        cp = subprocess.run(
            ['powershell', '-NoProfile', '-Command', 'Get-Clipboard -Raw'],
            capture_output=True, text=True, timeout=5,
        )
        return cp.stdout or ''
    return ''


def _write_clipboard_fallback(text: str) -> None:
    if sys.platform == 'win32':
        subprocess.run(
            ['powershell', '-NoProfile', '-Command', '$input | Set-Clipboard'],
            input=text, text=True, capture_output=True, timeout=5, check=False,
        )


def _tool_clipboard_read(_args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    try:
        text = ctx.clipboard_reader() if ctx.clipboard_reader else _read_clipboard_fallback()
        return {'ok': True, 'text': (text or '')[:4000]}
    except Exception as exc:
        return {'ok': False, 'error': f'读取剪贴板失败：{exc}'}


def _tool_clipboard_write(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    text = str(args.get('text', ''))
    if len(text) > 12000:
        return {'ok': False, 'error': '写入剪贴板的文本过长（上限 12000 字）。'}
    try:
        if ctx.clipboard_writer:
            ctx.clipboard_writer(text)
        else:
            _write_clipboard_fallback(text)
        return {'ok': True, 'length': len(text)}
    except Exception as exc:
        return {'ok': False, 'error': f'写入剪贴板失败：{exc}'}


# ------------------------------------------------------------------ L2 tools


def _tool_open_url(args: dict[str, Any], _ctx: ToolContext) -> dict[str, Any]:
    url = str(args.get('url', '')).strip()
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme not in ('http', 'https') or not parsed.netloc:
        return {'ok': False, 'error': '仅允许打开 http:// 或 https:// 网页链接。'}
    opened = webbrowser.open(url)
    return {'ok': bool(opened), 'url': url}


def _tool_list_files(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    raw_dir = str(args.get('directory', '')).strip() or (
        ctx.config.whitelist_dirs[0] if ctx.config.whitelist_dirs else str(ctx.data_dir)
    )
    try:
        target = resolve_whitelisted_path(raw_dir, ctx.config.whitelist_dirs, ctx.data_dir)
    except PermissionError as exc:
        return {'ok': False, 'error': str(exc)}
    if not target.exists() or not target.is_dir():
        return {'ok': False, 'error': f'目录不存在：{target}'}
    entries = []
    for entry in sorted(target.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))[:100]:
        try:
            size = entry.stat().st_size if entry.is_file() else None
        except OSError:
            size = None
        entries.append({
            'name': entry.name,
            'type': 'dir' if entry.is_dir() else 'file',
            'size': size,
            'path': str(entry),
        })
    return {'ok': True, 'directory': str(target), 'entries': entries, 'count': len(entries)}


def _tool_search_files(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    query = str(args.get('query', '')).strip().lower()
    if not query:
        return {'ok': False, 'error': '搜索关键词 query 不能为空。'}
    raw_dir = str(args.get('directory', '')).strip()
    roots: list[Path] = []
    if raw_dir:
        try:
            roots = [resolve_whitelisted_path(raw_dir, ctx.config.whitelist_dirs, ctx.data_dir)]
        except PermissionError as exc:
            return {'ok': False, 'error': str(exc)}
    else:
        for d in ctx.config.whitelist_dirs:
            p = Path(d).expanduser()
            if p.exists() and p.is_dir():
                roots.append(p.resolve())

    search_content = bool(args.get('search_content', False))
    matches: list[dict[str, Any]] = []
    scanned = 0
    for root in roots:
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if not d.startswith('.') and d not in ('node_modules', '__pycache__', '.venv')]
            for fn in filenames:
                scanned += 1
                if scanned > 2000 or len(matches) >= 40:
                    break
                full = Path(dirpath) / fn
                if query in fn.lower():
                    matches.append({'path': str(full), 'match': 'filename'})
                    continue
                if search_content and full.suffix.lower() in TEXT_FILE_EXTS:
                    try:
                        if full.stat().st_size <= 512 * 1024:
                            text = full.read_text(encoding='utf-8', errors='ignore')
                            idx = text.lower().find(query)
                            if idx >= 0:
                                snippet = text[max(0, idx - 40):idx + 120].replace('\n', ' ')
                                matches.append({'path': str(full), 'match': 'content', 'snippet': snippet})
                    except OSError:
                        pass
            if scanned > 2000 or len(matches) >= 40:
                break
    return {'ok': True, 'query': query, 'matches': matches, 'count': len(matches)}


def _read_pdf_text(path: Path) -> str:
    try:
        from pypdf import PdfReader  # type: ignore
        reader = PdfReader(str(path))
        chunks = [page.extract_text() or '' for page in reader.pages[:20]]
        return '\n'.join(chunks)
    except ImportError:
        pass
    try:
        import fitz  # type: ignore
        doc = fitz.open(str(path))
        chunks = [doc[i].get_text() for i in range(min(20, len(doc)))]
        doc.close()
        return '\n'.join(chunks)
    except ImportError:
        raise RuntimeError('当前环境未安装 pypdf/PyMuPDF，暂无法直接解析 PDF 文本。')


def _tool_read_document(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    raw_path = str(args.get('path', '')).strip()
    try:
        target = resolve_whitelisted_path(raw_path, ctx.config.whitelist_dirs, ctx.data_dir)
    except PermissionError as exc:
        return {'ok': False, 'error': str(exc)}
    if not target.exists() or not target.is_file():
        return {'ok': False, 'error': f'文件不存在：{target}'}
    ext = target.suffix.lower()
    try:
        if ext == '.pdf':
            content = _read_pdf_text(target)
        elif ext in TEXT_FILE_EXTS or target.stat().st_size <= 256 * 1024:
            content = target.read_text(encoding='utf-8', errors='replace')
        else:
            return {'ok': False, 'error': f'不支持直接读取二进制文件类型：{ext}'}
    except Exception as exc:
        return {'ok': False, 'error': str(exc)}
    truncated = len(content) > MAX_DOC_CHARS
    return {
        'ok': True,
        'path': str(target),
        'content': content[:MAX_DOC_CHARS],
        'truncated': truncated,
    }


# ------------------------------------------------------------------ L2.5 tools


def _tool_web_search(args: dict[str, Any], _ctx: ToolContext) -> dict[str, Any]:
    query = str(args.get('query', '')).strip()
    if not query:
        return {'ok': False, 'error': '搜索关键词不能为空。'}
    max_results = max(1, min(8, int(args.get('max_results', 5) or 5)))
    url = 'https://www.bing.com/search?format=rss&q=' + urllib.parse.quote_plus(query)
    req = urllib.request.Request(
        url,
        headers={'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) SiDesktopPet/2.4'},
    )
    try:
        with urllib.request.urlopen(req, timeout=12) as resp:
            raw = resp.read(512 * 1024)
        root = ET.fromstring(raw)
        results = []
        for item in root.findall('.//item')[:max_results]:
            title = (item.findtext('title') or '').strip()
            link = (item.findtext('link') or '').strip()
            desc = (item.findtext('description') or '').strip()
            if title or link:
                results.append({'title': title, 'url': link, 'snippet': desc[:300]})
        return {'ok': True, 'query': query, 'results': results, 'count': len(results)}
    except Exception as exc:
        return {'ok': False, 'error': f'联网搜索失败：{exc}'}


def _strip_html(raw_html: str) -> tuple[str, str]:
    title_match = re.search(r'<title[^>]*>(.*?)</title>', raw_html, re.IGNORECASE | re.DOTALL)
    title = html.unescape(re.sub(r'\s+', ' ', title_match.group(1))).strip() if title_match else ''
    cleaned = re.sub(r'<(script|style|noscript)[^>]*>.*?</\1>', ' ', raw_html, flags=re.IGNORECASE | re.DOTALL)
    cleaned = re.sub(r'<[^>]+>', ' ', cleaned)
    cleaned = html.unescape(cleaned)
    cleaned = re.sub(r'\s+', ' ', cleaned).strip()
    return title, cleaned


def _tool_fetch_webpage(args: dict[str, Any], _ctx: ToolContext) -> dict[str, Any]:
    raw_url = str(args.get('url', '')).strip()
    try:
        url = _validate_public_http_url(raw_url)
    except (ValueError, PermissionError) as exc:
        return {'ok': False, 'error': str(exc)}
    req = urllib.request.Request(
        url,
        headers={'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) SiDesktopPet/2.4'},
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            raw = resp.read(1024 * 1024)
        text = raw.decode('utf-8', errors='replace')
        title, body = _strip_html(text)
        return {
            'ok': True,
            'url': url,
            'title': title,
            'content': body[:MAX_WEB_CHARS],
            'truncated': len(body) > MAX_WEB_CHARS,
        }
    except Exception as exc:
        return {'ok': False, 'error': f'抓取网页失败：{exc}'}


# ------------------------------------------------------------------ L3 tools


def _tool_capture_screen(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    target = str(args.get('target', 'primary')).strip().lower()
    if target not in ('primary', 'active_window'):
        target = 'primary'
    try:
        from .screen_capture import capture_screen_bytes
        raw = capture_screen_bytes(target=target)
        out_dir = ctx.data_dir / 'captures'
        out_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.datetime.now().strftime('%Y%m%d_%H%M%S')
        out_path = out_dir / f'screen_{stamp}.png'
        out_path.write_bytes(raw)
        return {'ok': True, 'path': str(out_path), 'bytes': len(raw), 'message': f'已截取当前画面并保存到 {out_path.name}'}
    except Exception as exc:
        return {'ok': False, 'error': f'截屏失败：{exc}'}


def _tool_write_file(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    raw_path = str(args.get('path', '')).strip()
    content = str(args.get('content', ''))
    mode = str(args.get('mode', 'overwrite')).strip().lower()
    try:
        target = resolve_whitelisted_path(raw_path, ctx.config.whitelist_dirs, ctx.data_dir)
    except PermissionError as exc:
        return {'ok': False, 'error': str(exc)}
    target.parent.mkdir(parents=True, exist_ok=True)
    if mode == 'append':
        with target.open('a', encoding='utf-8') as f:
            f.write(content)
    else:
        target.write_text(content, encoding='utf-8')
    return {'ok': True, 'path': str(target), 'mode': mode, 'bytes': len(content.encode('utf-8'))}


def _tool_move_or_rename_file(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    raw_src = str(args.get('source', '')).strip()
    raw_dst = str(args.get('destination', '')).strip()
    try:
        src = resolve_whitelisted_path(raw_src, ctx.config.whitelist_dirs, ctx.data_dir)
        dst = resolve_whitelisted_path(raw_dst, ctx.config.whitelist_dirs, ctx.data_dir)
    except PermissionError as exc:
        return {'ok': False, 'error': str(exc)}
    if not src.exists():
        return {'ok': False, 'error': f'源文件不存在：{src}'}
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(src), str(dst))
    return {'ok': True, 'source': str(src), 'destination': str(dst)}


def _tool_run_shell_command(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    command = str(args.get('command', '')).strip()
    if not command:
        return {'ok': False, 'error': '命令不能为空。'}
    if _is_dangerous_shell_command(command):
        return {'ok': False, 'error': '安全拦截：该命令命中高危系统破坏规则，已禁止执行。'}
    cwd_str = str(args.get('cwd', '')).strip()
    cwd: str | None = None
    if cwd_str:
        try:
            cwd = str(resolve_whitelisted_path(cwd_str, ctx.config.whitelist_dirs, ctx.data_dir))
        except PermissionError as exc:
            return {'ok': False, 'error': str(exc)}
    try:
        timeout = max(1, min(60, int(args.get('timeout_seconds', 20) or 20)))
    except (TypeError, ValueError):
        timeout = 20
    try:
        shell_cmd = (
            ['powershell', '-NoProfile', '-Command', command]
            if sys.platform == 'win32'
            else ['/bin/sh', '-c', command]
        )
        cp = subprocess.run(
            shell_cmd,
            cwd=cwd,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        return {
            'ok': cp.returncode == 0,
            'returncode': cp.returncode,
            'stdout': (cp.stdout or '')[:MAX_SHELL_OUTPUT],
            'stderr': (cp.stderr or '')[:MAX_SHELL_OUTPUT],
        }
    except subprocess.TimeoutExpired:
        return {'ok': False, 'error': f'命令执行超时（>{timeout} 秒）。'}
    except Exception as exc:
        return {'ok': False, 'error': f'命令执行失败：{exc}'}


# ------------------------------------------------------------------ Registry


class ToolRegistry:
    """Central registry of Si Agent tools (L1-L4)."""

    def __init__(self):
        self._tools: dict[str, ToolSpec] = {}

    def register(self, spec: ToolSpec) -> None:
        self._tools[spec.name] = spec

    def get(self, name: str) -> ToolSpec | None:
        return self._tools.get(name)

    def names(self) -> list[str]:
        return list(self._tools.keys())

    def to_openai_tools(self) -> list[dict[str, Any]]:
        return [spec.to_openai_schema() for spec in self._tools.values()]

    def preflight_check(self, name: str, args: dict[str, Any]) -> str | None:
        """Return an error string if the call is hard-blocked before even asking the user."""
        if name == 'run_shell_command':
            cmd = str(args.get('command', '')).strip()
            if _is_dangerous_shell_command(cmd):
                return '安全拦截：该命令命中高危系统破坏规则，已直接禁止执行。'
        if name == 'capture_screen':
            return (
                '确认截取当前屏幕画面（L3）',
                f'操作：仅截取本次画面保存到 data/captures/\n范围：{args.get("target", "primary")}\n（绝不后台持续录屏）',
            )
        if name == 'ask_slave_agent':
            target = str(args.get('target', '')).strip().lower()
            if target not in ('agy', 'workbuddy', 'gemini', 'gpt'):
                return (
                    f'安全拦截：目标 "{target}" 不在白名单内，已直接拒绝。'
                    '仅允许：agy、workbuddy、gemini、gpt。'
                )
        return None

    def describe_for_confirmation(self, name: str, args: dict[str, Any]) -> tuple[str, str]:
        """Return (title, detailed_body) for the Endfield confirmation modal."""
        if name == 'write_file':
            path = str(args.get('path', ''))
            mode = str(args.get('mode', 'overwrite'))
            preview = str(args.get('content', ''))[:300]
            return (
                '确认写入文件（L3）',
                f'操作：{"追加写入" if mode == "append" else "覆盖写入"}\n目标路径：{path}\n\n内容预览：\n{preview}',
            )
        if name == 'move_or_rename_file':
            return (
                '确认移动 / 重命名文件（L3）',
                f'源路径：{args.get("source", "")}\n目标路径：{args.get("destination", "")}',
            )
        if name == 'run_shell_command':
            return (
                '确认执行本机命令（L3）',
                f'即将执行命令：\n{args.get("command", "")}\n\n工作目录：{args.get("cwd") or "默认"}',
            )
        if name == 'capture_screen':
            return (
                '确认截取当前屏幕画面（L3）',
                f'操作：仅截取本次画面保存到 data/captures/\n范围：{args.get("target", "primary")}\n（绝不后台持续录屏）',
            )
        if name == 'ask_slave_agent':
            target = str(args.get('target', '')).strip().lower()
            prompt = str(args.get('prompt', '')).strip()
            return (
                f'确认向白名单 Agent「{target}」派发任务（L4）',
                f'目标客户端：{target}\n（严格限定白名单：agy / workbuddy / gemini / gpt）\n\n将输入的指令：\n{prompt[:500]}',
            )
        return (
            f'确认执行工具：{name}',
            json.dumps(args, ensure_ascii=False, indent=2)[:600],
        )


def build_default_registry(include_slaves: bool = True) -> ToolRegistry:
    """Create the default L1-L3 (+ optional L4 4-target slave bridge) tool registry."""
    reg = ToolRegistry()

    # L1
    reg.register(ToolSpec(
        name='pet_control',
        description='控制祀桌宠的动作、专注计时、安静模式或移动频率（零风险）。',
        parameters={
            'type': 'object',
            'properties': {
                'action': {
                    'type': 'string',
                    'enum': [
                        'walk', 'sit', 'sleep', 'wave', 'jump', 'review', 'special', 'idle',
                        'dock', 'recover', 'focus_start', 'focus_stop',
                        'quiet_on', 'quiet_off',
                        'move_off', 'move_low', 'move_normal', 'move_high',
                    ],
                },
                'minutes': {'type': 'integer', 'description': '可选：focus_start 时的专注分钟数（1-120）。'},
            },
            'required': ['action'],
        },
        risk_level='L1',
        requires_confirmation=False,
        handler=_tool_pet_control,
    ))

    reg.register(ToolSpec(
        name='reminders_manage',
        description='管理本机定时提醒（新增、列出、取消）。到点后祀会弹出桌宠气泡提醒。',
        parameters={
            'type': 'object',
            'properties': {
                'action': {'type': 'string', 'enum': ['add', 'list', 'cancel']},
                'message': {'type': 'string', 'description': '提醒内容（add 时必填）。'},
                'delay_minutes': {'type': 'number', 'description': '多少分钟后提醒（与 at_time 二选一）。'},
                'at_time': {'type': 'string', 'description': '具体时间，如 "18:30" 或 "2026-12-14 20:00"。'},
                'id': {'type': 'string', 'description': '要取消的提醒 ID（cancel 时必填）。'},
            },
            'required': ['action'],
        },
        risk_level='L1',
        requires_confirmation=False,
        handler=_tool_reminders_manage,
    ))

    reg.register(ToolSpec(
        name='memory_manage',
        description='管理祀的长期记忆库（data/memory.db）：记住管理员的偏好/约定、检索回忆或遗忘某条记忆。',
        parameters={
            'type': 'object',
            'properties': {
                'action': {'type': 'string', 'enum': ['remember', 'recall', 'list', 'forget']},
                'fact': {'type': 'string', 'description': '要记住的事实或偏好（remember 时必填）。'},
                'category': {'type': 'string', 'enum': ['preference', 'goal', 'life', 'shared']},
                'pinned': {'type': 'boolean', 'description': '是否置顶记忆（默认 false）。'},
                'query': {'type': 'string', 'description': '回忆检索关键词（recall 时使用）。'},
                'id': {'type': 'integer', 'description': '要删除的记忆 ID（forget 时必填）。'},
            },
            'required': ['action'],
        },
        risk_level='L1',
        requires_confirmation=False,
        handler=_tool_memory_manage,
    ))

    reg.register(ToolSpec(
        name='notes_manage',
        description='管理祀的本地备忘录与待办（data/notes.md）：新增、查看或关键词检索。',
        parameters={
            'type': 'object',
            'properties': {
                'action': {'type': 'string', 'enum': ['add', 'list', 'search']},
                'content': {'type': 'string', 'description': '新增的备忘内容（add 时必填）。'},
                'query': {'type': 'string', 'description': '检索关键词（search 时必填）。'},
            },
            'required': ['action'],
        },
        risk_level='L1',
        requires_confirmation=False,
        handler=_tool_notes_manage,
    ))

    reg.register(ToolSpec(
        name='system_info',
        description='读取当前本机时间、星期、操作系统、CPU 核心数、内存占用与电池电量（只读）。',
        parameters={'type': 'object', 'properties': {}},
        risk_level='L1',
        requires_confirmation=False,
        handler=_tool_system_info,
    ))

    reg.register(ToolSpec(
        name='clipboard_read',
        description='读取当前系统剪贴板中的纯文本内容。',
        parameters={'type': 'object', 'properties': {}},
        risk_level='L1',
        requires_confirmation=False,
        handler=_tool_clipboard_read,
    ))

    reg.register(ToolSpec(
        name='clipboard_write',
        description='将整理好的文本写入系统剪贴板，方便管理员直接粘贴。',
        parameters={
            'type': 'object',
            'properties': {
                'text': {'type': 'string', 'description': '要复制到剪贴板的文本。'},
            },
            'required': ['text'],
        },
        risk_level='L1',
        requires_confirmation=False,
        handler=_tool_clipboard_write,
    ))

    # L2
    reg.register(ToolSpec(
        name='open_url',
        description='用默认浏览器打开一个 http:// 或 https:// 网页链接。',
        parameters={
            'type': 'object',
            'properties': {
                'url': {'type': 'string', 'description': '以 http:// 或 https:// 开头的网页地址。'},
            },
            'required': ['url'],
        },
        risk_level='L2',
        requires_confirmation=False,
        handler=_tool_open_url,
    ))

    reg.register(ToolSpec(
        name='list_files',
        description='列出白名单目录中的文件与子文件夹（仅限用户白名单内）。',
        parameters={
            'type': 'object',
            'properties': {
                'directory': {'type': 'string', 'description': '白名单内的目录路径；留空则列出默认目录。'},
            },
        },
        risk_level='L2',
        requires_confirmation=False,
        handler=_tool_list_files,
    ))

    reg.register(ToolSpec(
        name='search_files',
        description='在白名单目录内按文件名或文本内容关键词搜索文件。',
        parameters={
            'type': 'object',
            'properties': {
                'query': {'type': 'string', 'description': '搜索关键词。'},
                'directory': {'type': 'string', 'description': '可选：限定在某个白名单子目录内搜索。'},
                'search_content': {'type': 'boolean', 'description': '是否同时检索文本文件内容（默认 false）。'},
            },
            'required': ['query'],
        },
        risk_level='L2',
        requires_confirmation=False,
        handler=_tool_search_files,
    ))

    reg.register(ToolSpec(
        name='read_document',
        description='读取白名单目录内的文档（支持 md/txt/py/json/csv/pdf 等）用于总结或问答。',
        parameters={
            'type': 'object',
            'properties': {
                'path': {'type': 'string', 'description': '白名单内的文件路径。'},
            },
            'required': ['path'],
        },
        risk_level='L2',
        requires_confirmation=False,
        handler=_tool_read_document,
    ))

    # L2.5
    reg.register(ToolSpec(
        name='web_search',
        description='轻量联网搜索（免 API Key），返回相关网页的标题、链接与摘要。',
        parameters={
            'type': 'object',
            'properties': {
                'query': {'type': 'string', 'description': '搜索关键词。'},
                'max_results': {'type': 'integer', 'description': '返回条数（1-8，默认 5）。'},
            },
            'required': ['query'],
        },
        risk_level='L2.5',
        requires_confirmation=False,
        handler=_tool_web_search,
    ))

    reg.register(ToolSpec(
        name='fetch_webpage',
        description='抓取公开网页的正文纯文本内容（自动过滤脚本与标签，防内网 SSRF）。',
        parameters={
            'type': 'object',
            'properties': {
                'url': {'type': 'string', 'description': '要抓取的公开 http/https 网址。'},
            },
            'required': ['url'],
        },
        risk_level='L2.5',
        requires_confirmation=False,
        handler=_tool_fetch_webpage,
    ))

    reg.register(ToolSpec(
        name='capture_screen',
        description='显式截取当前主屏幕或活动窗口画面（仅在管理员确认后执行单次截屏，绝不后台偷拍）。',
        parameters={
            'type': 'object',
            'properties': {
                'target': {'type': 'string', 'enum': ['primary', 'active_window'], 'description': '截取范围（默认 primary）。'},
            },
        },
        risk_level='L3',
        requires_confirmation=True,
        handler=_tool_capture_screen,
    ))

    # L3 (mandatory confirmation)
    reg.register(ToolSpec(
        name='write_file',
        description='在白名单目录内写入或追加文本文件（执行前必须经管理员弹窗确认）。',
        parameters={
            'type': 'object',
            'properties': {
                'path': {'type': 'string', 'description': '白名单内的目标文件路径。'},
                'content': {'type': 'string', 'description': '要写入的文本内容。'},
                'mode': {'type': 'string', 'enum': ['overwrite', 'append'], 'description': '写入模式（默认 overwrite）。'},
            },
            'required': ['path', 'content'],
        },
        risk_level='L3',
        requires_confirmation=True,
        handler=_tool_write_file,
    ))

    reg.register(ToolSpec(
        name='move_or_rename_file',
        description='在白名单目录内移动或重命名文件（源和目标均须在白名单内，执行前必须弹窗确认）。',
        parameters={
            'type': 'object',
            'properties': {
                'source': {'type': 'string', 'description': '源文件路径。'},
                'destination': {'type': 'string', 'description': '目标文件路径。'},
            },
            'required': ['source', 'destination'],
        },
        risk_level='L3',
        requires_confirmation=True,
        handler=_tool_move_or_rename_file,
    ))

    reg.register(ToolSpec(
        name='run_shell_command',
        description='执行受限超时的本机命令行指令（高危破坏指令将被直接拦截，执行前必须弹窗确认）。',
        parameters={
            'type': 'object',
            'properties': {
                'command': {'type': 'string', 'description': '要执行的命令。'},
                'cwd': {'type': 'string', 'description': '可选：白名单内的工作目录。'},
                'timeout_seconds': {'type': 'integer', 'description': '超时秒数（1-60，默认 20）。'},
            },
            'required': ['command'],
        },
        risk_level='L3',
        requires_confirmation=True,
        handler=_tool_run_shell_command,
    ))

    if include_slaves:
        from .agent_slaves import register_slave_tools
        register_slave_tools(reg)

    return reg
