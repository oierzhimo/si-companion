"""Zero-MCP, strictly whitelisted 4-target Slave Agent bridge for Si (Master).

Allowed Slave targets (hardcoded security boundary):
    - ``agy``       : Antigravity (background via local ConversationService HTTP+JSON or CLI)
    - ``workbuddy`` : WorkBuddy desktop client (built-in Windows UIA bridge)
    - ``gemini``    : Google Gemini desktop client (built-in Windows UIA bridge)
    - ``gpt``       : ChatGPT desktop client (built-in Windows UIA bridge)

No external MCP server is required. Any target outside this 4-item whitelist is
strictly refused.
"""
from __future__ import annotations

import base64
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .agent_tools import ToolContext, ToolRegistry, ToolSpec

ALLOWED_SLAVE_AGENTS: tuple[str, ...] = ('agy', 'workbuddy', 'gemini', 'gpt')

_TARGET_META: dict[str, dict[str, Any]] = {
    'agy': {
        'label': 'Antigravity (agy)',
        'mode': 'background',
        'window_hints': ('Antigravity',),
        'process_hints': ('Antigravity',),
    },
    'workbuddy': {
        'label': 'WorkBuddy 桌面端',
        'mode': 'desktop_uia',
        'window_hints': ('WorkBuddy',),
        'process_hints': ('WorkBuddy',),
    },
    'gemini': {
        'label': 'Gemini 桌面端',
        'mode': 'desktop_uia',
        'window_hints': ('Gemini',),
        'process_hints': ('Gemini',),
    },
    'gpt': {
        'label': 'ChatGPT 桌面端',
        'mode': 'desktop_uia',
        'window_hints': ('ChatGPT',),
        'process_hints': ('ChatGPT', 'OpenAI'),
    },
}


@dataclass
class SlaveTargetInfo:
    target: str
    label: str
    mode: str
    launch_path: str
    available: bool
    detail: str

    def to_dict(self) -> dict[str, Any]:
        return {
            'target': self.target,
            'label': self.label,
            'mode': self.mode,
            'launch_path': self.launch_path,
            'available': self.available,
            'detail': self.detail,
        }


def _candidate_paths_for(target: str) -> list[Path]:
    home = Path.home()
    local_app = Path(os.environ.get('LOCALAPPDATA', str(home / 'AppData' / 'Local')))
    roaming = Path(os.environ.get('APPDATA', str(home / 'AppData' / 'Roaming')))
    prog_data = Path(os.environ.get('ProgramData', r'C:\ProgramData'))
    desktop = home / 'Desktop'
    start_user = roaming / 'Microsoft' / 'Windows' / 'Start Menu' / 'Programs'
    start_all = prog_data / 'Microsoft' / 'Windows' / 'Start Menu' / 'Programs'

    if target == 'agy':
        return [
            local_app / 'Programs' / 'antigravity' / 'Antigravity.exe',
            desktop / 'Antigravity.lnk',
            start_user / 'Antigravity.lnk',
        ]
    if target == 'workbuddy':
        return [
            Path(r'E:\WorkBuddy\WorkBuddy.exe'),
            local_app / 'Programs' / 'WorkBuddy' / 'WorkBuddy.exe',
            start_all / 'WorkBuddy.lnk',
            start_user / 'WorkBuddy.lnk',
            desktop / 'WorkBuddy.lnk',
        ]
    if target == 'gemini':
        return [
            local_app / 'Google' / 'Gemini' / 'Gemini.exe',
            desktop / 'Gemini.lnk',
            start_user / 'Gemini.lnk',
        ]
    if target == 'gpt':
        return [
            desktop / 'ChatGPT.lnk',
            start_user / 'ChatGPT.lnk',
            start_all / 'ChatGPT.lnk',
            local_app / 'Programs' / 'ChatGPT' / 'ChatGPT.exe',
        ]
    return []


def _extract_latest_assistant_from_transcript(conv_id: str) -> str:
    """Read the last assistant text message from Antigravity's local transcript.jsonl."""
    base = Path.home() / '.gemini' / 'antigravity' / 'brain' / conv_id / '.system_generated' / 'logs' / 'transcript.jsonl'
    if not base.exists():
        return ''
    last_text = ''
    try:
        for line in base.read_text(encoding='utf-8', errors='replace').splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except ValueError:
                continue
            if not isinstance(obj, dict):
                continue
            role = str(obj.get('role', obj.get('author', ''))).lower()
            if role in ('assistant', 'model'):
                content = obj.get('text') or obj.get('content') or ''
                if isinstance(content, list):
                    parts = [str(p.get('text', '')) for p in content if isinstance(p, dict)]
                    content = '\n'.join(p for p in parts if p)
                if isinstance(content, str) and content.strip():
                    last_text = content.strip()
    except OSError:
        return ''
    return last_text


class AgyBackgroundSlave:
    """Background Antigravity bridge via local ConversationService HTTP+JSON or ``agy`` CLI."""

    def __init__(self, ls_address: str = '', csrf_token: str = ''):
        self.ls_address = (ls_address or os.environ.get('ANTIGRAVITY_LS_ADDRESS', '')).strip()
        self.csrf_token = (csrf_token or os.environ.get('ANTIGRAVITY_CSRF_TOKEN', '')).strip()

    def has_service_api(self) -> bool:
        return bool(self.ls_address and self.csrf_token)

    def has_cli(self) -> bool:
        return bool(shutil.which('agy'))

    def _call_service(self, method: str, payload: dict[str, Any], timeout: int = 20) -> dict[str, Any]:
        url = f'http://{self.ls_address}/product.v1.ConversationService/{method}'
        body = json.dumps(payload, ensure_ascii=False).encode('utf-8')
        req = urllib.request.Request(
            url,
            data=body,
            headers={
                'Content-Type': 'application/json',
                'Connect-Protocol-Version': '1',
                'x-antigravity-csrf-token': self.csrf_token,
            },
            method='POST',
        )
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(req, timeout=timeout) as resp:
            raw = resp.read(2 * 1024 * 1024)
        return json.loads(raw.decode('utf-8'))

    def run(self, prompt: str, timeout_seconds: int = 60, cancel_check=None) -> dict[str, Any]:
        if self.has_service_api():
            try:
                created = self._call_service(
                    'CreateConversation',
                    {
                        'title': f'Si Task: {prompt[:28]}',
                        'model': 'flash',
                        'tags': ['si-master'],
                        'prompt': [{'text': prompt}],
                    },
                    timeout=20,
                )
                conv = created.get('conversation') if isinstance(created, dict) else None
                conv_id = str(conv.get('id', '')) if isinstance(conv, dict) else ''
                if not conv_id:
                    return {'ok': False, 'target': 'agy', 'error': 'Antigravity 本地接口未返回 conversationId。'}

                deadline = time.monotonic() + max(10, timeout_seconds)
                summary = ''
                run_state = 'RUN_STATE_RUNNING'
                while time.monotonic() < deadline:
                    if cancel_check and cancel_check():
                        return {'ok': False, 'target': 'agy', 'error': '任务已由管理员取消。'}
                    time.sleep(1.5)
                    info = self._call_service('GetConversation', {'conversationId': conv_id}, timeout=15)
                    state = info.get('state', {}) if isinstance(info, dict) else {}
                    run_state = str(state.get('runState', ''))
                    summary = str(state.get('summary', '')).strip()
                    if run_state == 'RUN_STATE_IDLE':
                        break

                reply = _extract_latest_assistant_from_transcript(conv_id) or summary
                return {
                    'ok': True,
                    'target': 'agy',
                    'channel': 'conversation_service',
                    'conversation_id': conv_id,
                    'run_state': run_state,
                    'reply': reply or 'Antigravity 后台任务已提交，请在 Antigravity 中查看完整结果。',
                }
            except (urllib.error.URLError, urllib.error.HTTPError, OSError, ValueError) as exc:
                return {'ok': False, 'target': 'agy', 'error': f'Antigravity 后台服务调用失败：{exc}'}

        cli_path = shutil.which('agy')
        if cli_path:
            try:
                cp = subprocess.run(
                    [cli_path, '-p', prompt],
                    capture_output=True,
                    text=True,
                    timeout=max(10, timeout_seconds),
                )
                out = (cp.stdout or '').strip()
                err = (cp.stderr or '').strip()
                if cp.returncode == 0 and out:
                    return {
                        'ok': True,
                        'target': 'agy',
                        'channel': 'agy_cli',
                        'reply': out[:6000],
                    }
                return {
                    'ok': False,
                    'target': 'agy',
                    'error': err or out or f'agy CLI 返回非零退出码（{cp.returncode}）。',
                }
            except subprocess.TimeoutExpired:
                return {'ok': False, 'target': 'agy', 'error': f'agy 后台执行超时（>{timeout_seconds} 秒）。'}
            except OSError as exc:
                return {'ok': False, 'target': 'agy', 'error': f'无法启动 agy CLI：{exc}'}

        return {
            'ok': False,
            'target': 'agy',
            'error': (
                '未检测到 Antigravity 后台接口（ANTIGRAVITY_LS_ADDRESS / agy CLI）。'
                '请安装 agy CLI 或在 Antigravity 环境下运行，也可在设置中配置 agy 路径。'
            ),
        }


# Built-in Windows UIA PowerShell helper (zero external MCP server, zero pip deps).
_WINDOWS_UIA_BRIDGE_PS = r'''
param(
    [string]$LaunchPath,
    [string]$HintsJson,
    [string]$PromptB64,
    [int]$TimeoutSec = 45
)
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes
Add-Type -AssemblyName System.Windows.Forms

Add-Type @"
using System;
using System.Runtime.InteropServices;
public static class SiWin32 {
    [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr hWnd);
    [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr hWnd, int nCmdShow);
}
"@

$hints = @((ConvertFrom-Json $HintsJson))
$prompt = [System.Text.Encoding]::UTF8.GetString([System.Convert]::FromBase64String($PromptB64))

function Find-TargetWindow {
    $root = [System.Windows.Automation.AutomationElement]::RootElement
    $cond = New-Object System.Windows.Automation.PropertyCondition(
        [System.Windows.Automation.AutomationElement]::ControlTypeProperty,
        [System.Windows.Automation.ControlType]::Window
    )
    $wins = $root.FindAll([System.Windows.Automation.TreeScope]::Children, $cond)
    foreach ($w in $wins) {
        try {
            $name = [string]$w.Current.Name
            foreach ($h in $hints) {
                if ($h -and $name -and ($name.IndexOf($h, [System.StringComparison]::OrdinalIgnoreCase) -ge 0)) {
                    return $w
                }
            }
        } catch {}
    }
    return $null
}

function Collect-Texts($win) {
    $list = New-Object System.Collections.Generic.List[string]
    try {
        $textCond = New-Object System.Windows.Automation.PropertyCondition(
            [System.Windows.Automation.AutomationElement]::ControlTypeProperty,
            [System.Windows.Automation.ControlType]::Text
        )
        $nodes = $win.FindAll([System.Windows.Automation.TreeScope]::Descendants, $textCond)
        foreach ($n in $nodes) {
            try {
                $t = ([string]$n.Current.Name).Trim()
                if ($t.Length -ge 2) { $list.Add($t) }
            } catch {}
        }
    } catch {}
    return $list
}

function Find-InputControl($win) {
    $editCond = New-Object System.Windows.Automation.PropertyCondition(
        [System.Windows.Automation.AutomationElement]::ControlTypeProperty,
        [System.Windows.Automation.ControlType]::Edit
    )
    $docCond = New-Object System.Windows.Automation.PropertyCondition(
        [System.Windows.Automation.AutomationElement]::ControlTypeProperty,
        [System.Windows.Automation.ControlType]::Document
    )
    $orCond = New-Object System.Windows.Automation.OrCondition($editCond, $docCond)
    $nodes = $win.FindAll([System.Windows.Automation.TreeScope]::Descendants, $orCond)
    $best = $null
    $bestBottom = -1.0
    foreach ($n in $nodes) {
        try {
            if (-not $n.Current.IsEnabled -or $n.Current.IsOffscreen) { continue }
            $rect = $n.Current.BoundingRectangle
            if ($rect.Width -lt 40 -or $rect.Height -lt 16) { continue }
            if ($rect.Bottom -gt $bestBottom) {
                $bestBottom = $rect.Bottom
                $best = $n
            }
        } catch {}
    }
    return $best
}

$win = Find-TargetWindow
if (-not $win -and $LaunchPath -and (Test-Path $LaunchPath)) {
    Start-Process -FilePath $LaunchPath | Out-Null
    $waitUntil = (Get-Date).AddSeconds(14)
    while (-not $win -and (Get-Date) -lt $waitUntil) {
        Start-Sleep -Milliseconds 700
        $win = Find-TargetWindow
    }
}

if (-not $win) {
    @{ ok = $false; error = "未找到目标客户端窗口，请先确认客户端已安装并登录。" } | ConvertTo-Json -Compress
    exit 0
}

$hwnd = [IntPtr]$win.Current.NativeWindowHandle
if ($hwnd -ne [IntPtr]::Zero) {
    [SiWin32]::ShowWindow($hwnd, 9) | Out-Null
    [SiWin32]::SetForegroundWindow($hwnd) | Out-Null
    Start-Sleep -Milliseconds 350
}

$before = New-Object 'System.Collections.Generic.HashSet[string]'
foreach ($t in (Collect-Texts $win)) { [void]$before.Add($t) }

$inputEl = Find-InputControl $win
if (-not $inputEl) {
    @{ ok = $false; error = "已打开目标客户端，但未能定位到输入框控件。" } | ConvertTo-Json -Compress
    exit 0
}

$inputEl.SetFocus()
Start-Sleep -Milliseconds 200
[System.Windows.Forms.Clipboard]::SetText($prompt)
Start-Sleep -Milliseconds 120
[System.Windows.Forms.SendKeys]::SendWait("^v")
Start-Sleep -Milliseconds 180
[System.Windows.Forms.SendKeys]::SendWait("{ENTER}")

$deadline = (Get-Date).AddSeconds([Math]::Max(8, $TimeoutSec))
$lastJoined = ""
$stableCount = 0
while ((Get-Date) -lt $deadline) {
    Start-Sleep -Milliseconds 1200
    $nowTexts = Collect-Texts $win
    $fresh = New-Object System.Collections.Generic.List[string]
    foreach ($t in $nowTexts) {
        if (-not $before.Contains($t) -and $t -ne $prompt) {
            $fresh.Add($t)
        }
    }
    $joined = ($fresh -join "`n").Trim()
    if ($joined.Length -gt 0) {
        if ($joined -eq $lastJoined) {
            $stableCount++
            if ($stableCount -ge 2) { break }
        } else {
            $lastJoined = $joined
            $stableCount = 0
        }
    }
}

if ($lastJoined.Length -gt 6000) {
    $lastJoined = $lastJoined.Substring(0, 6000)
}
@{
    ok = $true
    window = [string]$win.Current.Name
    reply = if ($lastJoined) { $lastJoined } else { "已成功输入并发送给客户端，但未在超时内读取到新增文本回复，请在客户端窗口查看。" }
} | ConvertTo-Json -Compress
'''


class DesktopAgentUiaSlave:
    """Zero-MCP Windows native UIA bridge for whitelisted desktop AI clients."""

    def run(
        self,
        target: str,
        launch_path: str,
        prompt: str,
        timeout_seconds: int = 45,
    ) -> dict[str, Any]:
        if target not in ALLOWED_SLAVE_AGENTS or target == 'agy':
            return {'ok': False, 'target': target, 'error': f'安全拦截：目标 "{target}" 不在允许的桌面客户端白名单内。'}
        if sys.platform != 'win32':
            return {'ok': False, 'target': target, 'error': '内置 UIA 桌面客户端桥接目前仅支持 Windows。'}

        meta = _TARGET_META[target]
        hints_json = json.dumps(list(meta['window_hints']), ensure_ascii=False)
        prompt_b64 = base64.b64encode(prompt.encode('utf-8')).decode('ascii')

        import tempfile
        tmp_ps1 = None
        try:
            with tempfile.NamedTemporaryFile('w', suffix='.ps1', encoding='utf-8', delete=False) as f:
                f.write(_WINDOWS_UIA_BRIDGE_PS)
                tmp_ps1 = Path(f.name)
            cp = subprocess.run(
                [
                    'powershell', '-NoProfile', '-STA', '-ExecutionPolicy', 'Bypass',
                    '-File', str(tmp_ps1),
                    '-LaunchPath', launch_path or '',
                    '-HintsJson', hints_json,
                    '-PromptB64', prompt_b64,
                    '-TimeoutSec', str(max(8, min(120, int(timeout_seconds)))),
                ],
                capture_output=True,
                text=True,
                encoding='utf-8',
                errors='replace',
                timeout=max(20, int(timeout_seconds) + 20),
            )
            stdout = (cp.stdout or '').strip()
            for line in reversed(stdout.splitlines()):
                line = line.strip()
                if line.startswith('{') and line.endswith('}'):
                    data = json.loads(line)
                    if isinstance(data, dict):
                        data.setdefault('target', target)
                        data.setdefault('channel', 'windows_uia')
                        return data
            return {
                'ok': False,
                'target': target,
                'error': (cp.stderr or stdout or '桌面客户端桥接未返回有效结果。')[:500],
            }
        except subprocess.TimeoutExpired:
            return {'ok': False, 'target': target, 'error': f'等待 {target} 回复超时（>{timeout_seconds} 秒）。'}
        except Exception as exc:
            return {'ok': False, 'target': target, 'error': f'调用 {target} 桌面客户端失败：{exc}'}
        finally:
            if tmp_ps1 is not None:
                try:
                    tmp_ps1.unlink(missing_ok=True)
                except OSError:
                    pass


class SlaveManager:
    """Strictly whitelisted Master -> Slave dispatcher for {agy, workbuddy, gemini, gpt}."""

    def __init__(
        self,
        custom_paths: dict[str, str] | None = None,
        agy_slave: AgyBackgroundSlave | None = None,
        uia_slave: DesktopAgentUiaSlave | None = None,
    ):
        self.custom_paths = {
            k.strip().lower(): v.strip()
            for k, v in (custom_paths or {}).items()
            if isinstance(k, str) and isinstance(v, str) and v.strip()
        }
        self.agy_slave = agy_slave or AgyBackgroundSlave()
        self.uia_slave = uia_slave or DesktopAgentUiaSlave()

    def resolve_launch_path(self, target: str) -> str:
        target = target.strip().lower()
        if target not in ALLOWED_SLAVE_AGENTS:
            return ''
        override = self.custom_paths.get(target, '')
        if override and Path(override).expanduser().exists():
            return str(Path(override).expanduser())
        for cand in _candidate_paths_for(target):
            if cand.exists():
                return str(cand)
        return override

    def discover(self) -> list[SlaveTargetInfo]:
        infos: list[SlaveTargetInfo] = []
        for target in ALLOWED_SLAVE_AGENTS:
            meta = _TARGET_META[target]
            launch = self.resolve_launch_path(target)
            if target == 'agy':
                if self.agy_slave.has_service_api():
                    avail, detail = True, '后台本地 ConversationService 就绪'
                elif self.agy_slave.has_cli():
                    avail, detail = True, '后台 agy CLI 就绪'
                elif launch:
                    avail, detail = False, f'已检测到客户端（{launch}），后台接口需 agy CLI 或本地会话环境变量'
                else:
                    avail, detail = False, '未检测到 agy 后台接口'
            else:
                avail = bool(launch and Path(launch).exists())
                detail = f'桌面客户端就绪（{launch}）' if avail else '未自动探测到路径，可在设置抽屉手动指定 .exe / .lnk'
            infos.append(SlaveTargetInfo(
                target=target,
                label=meta['label'],
                mode=meta['mode'],
                launch_path=launch,
                available=avail,
                detail=detail,
            ))
        return infos

    def ask(
        self,
        target: str,
        prompt: str,
        timeout_seconds: int = 45,
        cancel_check=None,
    ) -> dict[str, Any]:
        norm = str(target or '').strip().lower()
        if norm not in ALLOWED_SLAVE_AGENTS:
            return {
                'ok': False,
                'error': (
                    f'安全拦截：不允许调用未授权目标 "{target}"。'
                    f'仅允许白名单 Agent：{", ".join(ALLOWED_SLAVE_AGENTS)}。'
                ),
            }
        clean_prompt = str(prompt or '').strip()
        if not clean_prompt:
            return {'ok': False, 'target': norm, 'error': '发送给 Slave Agent 的指令 prompt 不能为空。'}

        if norm == 'agy':
            return self.agy_slave.run(clean_prompt, timeout_seconds=timeout_seconds, cancel_check=cancel_check)

        launch = self.resolve_launch_path(norm)
        return self.uia_slave.run(norm, launch, clean_prompt, timeout_seconds=timeout_seconds)


# ------------------------------------------------------------------ Registry hooks


def _tool_list_slave_agents(_args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    mgr = ctx.slave_manager or SlaveManager(ctx.config.slave_paths)
    items = [item.to_dict() for item in mgr.discover()]
    return {'ok': True, 'allowed_targets': list(ALLOWED_SLAVE_AGENTS), 'slaves': items}


def _tool_ask_slave_agent(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    target = str(args.get('target', '')).strip().lower()
    prompt = str(args.get('prompt', '')).strip()
    try:
        timeout = max(10, min(120, int(args.get('timeout_seconds', 45) or 45)))
    except (TypeError, ValueError):
        timeout = 45
    mgr = ctx.slave_manager or SlaveManager(ctx.config.slave_paths)
    return mgr.ask(target, prompt, timeout_seconds=timeout)


def register_slave_tools(registry: ToolRegistry) -> None:
    """Register the strictly whitelisted 4-target Slave Agent tools."""
    registry.register(ToolSpec(
        name='list_slave_agents',
        description='查看 4 个白名单 Slave Agent（agy / workbuddy / gemini / gpt）的本机就绪状态（只读）。',
        parameters={'type': 'object', 'properties': {}},
        risk_level='L2',
        requires_confirmation=False,
        handler=_tool_list_slave_agents,
    ))
    registry.register(ToolSpec(
        name='ask_slave_agent',
        description=(
            '向白名单内的外部 Agent（仅限 agy / workbuddy / gemini / gpt）发送指令并取回其回复。'
            'agy 走后台无打扰模式；workbuddy / gemini / gpt 走桌面客户端自动输入与回读。'
            '执行前必须经管理员弹窗二次确认。'
        ),
        parameters={
            'type': 'object',
            'properties': {
                'target': {
                    'type': 'string',
                    'enum': list(ALLOWED_SLAVE_AGENTS),
                    'description': '目标白名单 Agent：agy、workbuddy、gemini 或 gpt。',
                },
                'prompt': {
                    'type': 'string',
                    'description': '要输入并发送给目标 Agent 的完整提示词或问题。',
                },
                'timeout_seconds': {
                    'type': 'integer',
                    'description': '等待回复的超时秒数（10-120，默认 45）。',
                },
            },
            'required': ['target', 'prompt'],
        },
        risk_level='L4',
        requires_confirmation=True,
        handler=_tool_ask_slave_agent,
    ))
