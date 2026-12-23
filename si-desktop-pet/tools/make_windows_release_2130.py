"""Package the 2.13.0 portable Windows x64 release — Lifelikeness, Agent L1-L4, Memory, SSE Streaming & Qwen3.5-9B Tuned."""
from pathlib import Path
import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import zipfile

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR / 'src') not in sys.path:
    sys.path.insert(0, str(ROOT_DIR / 'src'))

from si_pet import __version__
from make_release import ROOT, RELEASE
from make_windows_release_2a9 import assert_tree_safe, digest, safe_member_name

VERSION = '2.13.0'
NAME = f'SiDesktopPet-{VERSION}-Windows-x64'
BUILT = ROOT / 'dist' / 'SiDesktopPet'

USER_GUIDE_TEXT = """祀桌宠（SiDesktopPet）2.13.0 · 活人感陪伴进化 + Agent/记忆/流式语音 + Qwen3.5-9B 统一精调版 · 快速使用说明

【一、解压与启动（绿色免安装）】
1. 请将 SiDesktopPet-2.13.0-Windows-x64.zip 完整解压到普通文件夹（例如 D:\\SiDesktopPet），
   切勿直接在压缩包预览窗口内双击运行。
2. 双击运行主程序：Si-DesktopPet.exe。
3. v2.13.0 核心升级：
   - Agent L1–L4 任务模式 + 零 MCP 四目标桥接（Chat / Task 双工作区，高危操作弹窗确认）；
   - SSE 流式打字机 + 分句低延迟 TTS 队列 + QuickAskBar 悬浮快问条（Alt+S 或中键）；
   - 离线 SQLite 长期记忆库 + 轮换情景记忆 + 陪伴编年史 UI + 5 阶羁绊与活力节律 + 5 种零食与水墨微动效；
   - 部位触摸反应（龙角/头顶/脸颊/双翼/尾巴）+ 悬停抚摸 + 久别重逢 + 主动关怀 + Flow Veo 动作与脚底锚定无级缩放；
   - 统一多模态本机模型默认切换为 si-qwen35-9b-tuned（纯正第一人称“我”直聊 + reasoning_effort="none" 自动关闭隐藏思考加速，同时兼容回滚 3B 双模型）。
4. 若弹出“Windows 已保护你的电脑”提示，点击“更多信息” -> “仍要运行”即可。

【二、主要模型连接方式（打开“和祀聊聊”切换）】
1. 本机模型（Ollama http://127.0.0.1:11434/v1，默认 si-qwen35-9b-tuned；或兼容 LM Studio）
2. DeepSeek 官方 API（https://api.deepseek.com/v1，纯文字，Key 仅留内存不写盘）
3. 自定义 / 局域网 / 远程 OpenAI 兼容网关（支持学校 API 或自建云端服务）

【三、日常存档与找回】
- 找回桌宠：托盘右键选择“找回祀”，或按快捷键 Ctrl+Alt+S。
- 所有本地对话、记忆库与陪伴记录保存在同目录 data/ 下；升级覆盖前请先退出旧版并备份 data/ 目录。
"""

USER_GUIDE_MD = """# 祀桌宠（SiDesktopPet）v2.13.0 · 安装与使用指南

本软件为 **Windows 10 / 11（64 位）绿色便携版**，解压即用。**v2.13.0** 在旗舰 2D 手绘与跨端同步基础上，全面进化为集成 **Agent 工作台、流式语音、离线长期记忆、活人感羁绊编年史** 与 **Qwen3.5-9B 统一多模态精调** 的桌面伙伴。

---

## 一、v2.13.0 核心升级亮点
- **Agent L1–L4 与双工作区**：内置 Chat（图文对话）/ Task（Agent 任务）双模式与零 MCP 四目标桥接，白名单目录与高危操作二次弹窗确认。
- **SSE 流式对话与 QuickAsk**：打字机实时流式渲染、分句低延迟 TTS 与语音打断、`[mood:...]/[pose:...]` 自动联动立绘动作、全局 `Alt+S` / 中键悬浮快问条（QuickAskBar）。
- **记忆、羁绊与陪伴编年史**：离线 SQLite 长期记忆库与记忆管理器、轮换情景记忆、5 阶羁绊进度条、活力节律、5 种零食投喂、端水墨微动效、悬停抚摸、久别重逢与主动关怀。
- **部位交互与物理细节**：龙角/头顶/脸颊/双翼/尾巴多部位触摸反馈、Flow Veo 动作片段与脚底锚定无级平滑缩放（修复 Windows 遮罩裁剪）。
- **Qwen3.5-9B 统一多模态精调（`si-qwen35-9b-tuned`）**：本地默认切换为图文合一单模型，纯正第一人称“我”直聊，OpenAI 兼容请求自动附带 `reasoning_effort="none"` 关闭隐藏思考，兼顾响应速度与显卡温和负载；仍保留旧版 3B 双模型路由以便回滚。

## 二、安装与启动
1. 将 `SiDesktopPet-2.13.0-Windows-x64.zip` 完整解压到普通目录（如 `D:\\SiDesktopPet`）。
2. 双击 **`Si-DesktopPet.exe`** 启动；如遇 SmartScreen 提示，点击 **“更多信息” → “仍要运行”**。
3. 快捷键 `Ctrl + Alt + S` 随时找回桌宠；`Alt + S` 呼出快捷提问条；本地存档位于同目录 `data/`。
"""


def write_clean_data_dir(data_dir: Path) -> None:
    data_dir.mkdir(parents=True, exist_ok=True)
    (data_dir / 'README.txt').write_text(
        '用户存档、对话记录与记忆库保存在本目录。更换电脑时复制整个程序文件夹即可；\n'
        '升级前请先完全退出旧版并备份本目录。\n',
        encoding='utf-8',
    )
    default_cfg = {
        'turns': [],
        'profile': '',
        'endpoint': 'http://127.0.0.1:11434/v1',
        'model': 'si-qwen35-9b-tuned',
        'provider': 'local',
    }
    for fname in ('conversation.json', 'multimodal_conversation.json'):
        (data_dir / fname).write_text(json.dumps(default_cfg, ensure_ascii=False, indent=2), encoding='utf-8')


def zip_portable(folder: Path, destination: Path) -> None:
    with zipfile.ZipFile(destination, 'w', zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
        for path in sorted(folder.rglob('*')):
            if path.is_file():
                rel = path.relative_to(folder).as_posix()
                archive.write(path, f'{NAME}/{rel}')


def verify_zip_entries(zip_path: Path, expected_folder: Path) -> int:
    with zipfile.ZipFile(zip_path) as archive:
        bad = archive.testzip()
        if bad:
            raise SystemExit(f'Corrupt ZIP entry in {zip_path.name}: {bad}')
        expected = {
            f'{NAME}/{p.relative_to(expected_folder).as_posix()}': p.stat().st_size
            for p in sorted(expected_folder.rglob('*'))
            if p.is_file()
        }
        actual = {}
        for info in archive.infolist():
            clean = safe_member_name(info.orig_filename, zip_path.parent)
            safe_member_name(info.filename, zip_path.parent)
            if not clean.startswith(NAME + '/'):
                raise SystemExit(f'Unexpected entry in {zip_path.name}: {info.orig_filename!r}')
            actual[clean] = info.file_size
        if set(expected) != set(actual):
            missing = sorted(set(expected) - set(actual))[:5]
            extra = sorted(set(actual) - set(expected))[:5]
            raise SystemExit(f'ZIP file mismatch missing={missing} extra={extra}')
        return len(actual)


def smoke_verify_relocated(zip_path: Path) -> dict:
    target = ROOT / 'qa' / f'portable-check-{NAME}'
    if target.exists():
        shutil.rmtree(target)
    target.mkdir(parents=True, exist_ok=True)
    report_path = ROOT / 'qa' / f'portable-smoke-{NAME}.json'
    if report_path.exists():
        report_path.unlink()
    try:
        with zipfile.ZipFile(zip_path) as zf:
            zf.extractall(target)
        if os.name == 'nt':
            subprocess.run(
                ['icacls', str(target), '/setintegritylevel', '(OI)(CI)M', '/T', '/Q'],
                check=False,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        folder = target / NAME
        exe = folder / 'Si-DesktopPet.exe'
        env = os.environ.copy()
        sys_root = env.get('SystemRoot', r'C:\Windows')
        env['PATH'] = str(Path(sys_root) / 'System32') + ';' + sys_root
        for key in ('PYTHONPATH', 'PYTHONHOME', 'VIRTUAL_ENV'):
            env.pop(key, None)
        completed = subprocess.run(
            [str(exe), '--quiet', '--smoke-test', str(report_path)],
            cwd=folder,
            env=env,
            timeout=30,
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
        )
        if completed.returncode != 0 or not report_path.exists():
            raise SystemExit(f'Portable smoke-test failed with code {completed.returncode}')
        payload = json.loads(report_path.read_text(encoding='utf-8'))
        if not payload.get('ok'):
            raise SystemExit(f'Portable smoke-test reported ok=False: {payload}')
        return payload
    finally:
        if target.exists():
            shutil.rmtree(target, ignore_errors=True)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument('--built', type=Path, default=BUILT)
    args = parser.parse_args()
    built = args.built.resolve()
    if __version__ != VERSION:
        raise SystemExit(f'Package __version__ ({__version__}) != {VERSION}')
    if not (built / 'Si-DesktopPet.exe').is_file():
        raise SystemExit(f'Missing built executable under {built}')

    RELEASE.mkdir(exist_ok=True)
    portable_dir = RELEASE / NAME
    portable_zip = RELEASE / f'{NAME}.zip'
    sha_file = RELEASE / f'SHA256SUMS-{VERSION}.json'

    if portable_dir.exists():
        shutil.rmtree(portable_dir)

    with tempfile.TemporaryDirectory(dir=RELEASE, prefix='.stage-2130-') as tmpdir:
        stage = Path(tmpdir) / NAME
        shutil.copytree(built, stage, ignore=shutil.ignore_patterns('data', '__pycache__'))
        assert_tree_safe(stage)
        for name in ('README.md', 'LICENSE', 'THIRD_PARTY_NOTICES.md'):
            if (ROOT / name).is_file():
                shutil.copy2(ROOT / name, stage / name)
        if (ROOT / 'docs').is_dir():
            shutil.copytree(ROOT / 'docs', stage / 'docs')
        if (ROOT / 'licenses').is_dir():
            shutil.copytree(ROOT / 'licenses', stage / 'licenses')
        write_clean_data_dir(stage / 'data')
        (stage / 'START_HERE.txt').write_text(USER_GUIDE_TEXT, encoding='utf-8')
        (stage / '使用说明-必读.txt').write_text(USER_GUIDE_TEXT, encoding='utf-8')
        (stage / '使用指南.md').write_text(USER_GUIDE_MD, encoding='utf-8')
        (RELEASE / f'SiDesktopPet-{VERSION}-Guide.md').write_text(USER_GUIDE_MD, encoding='utf-8')
        assert_tree_safe(stage)

        tmp_zip = Path(tmpdir) / f'{NAME}.zip'
        zip_portable(stage, tmp_zip)
        entry_count = verify_zip_entries(tmp_zip, stage)
        shutil.copytree(stage, portable_dir)
        if os.name == 'nt':
            subprocess.run(
                ['icacls', str(portable_dir), '/setintegritylevel', '(OI)(CI)M', '/T', '/Q'],
                check=False,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        os.replace(tmp_zip, portable_zip)

    smoke = smoke_verify_relocated(portable_zip)
    zip_sha = digest(portable_zip)
    sha_data = {
        portable_zip.name: {
            'bytes': portable_zip.stat().st_size,
            'sha256': zip_sha,
            'entries': entry_count,
        }
    }
    sha_file.write_text(json.dumps(sha_data, ensure_ascii=False, indent=2), encoding='utf-8')
    (RELEASE / 'Windows-当前可用版本.txt').write_text(f'{portable_zip.name}\nSHA-256: {zip_sha}\n', encoding='utf-8')
    print(json.dumps({
        'version': VERSION,
        'portable_zip': str(portable_zip),
        'sha_file': str(sha_file),
        'zip_entries': entry_count,
        'zip_bytes': portable_zip.stat().st_size,
        'zip_sha256': zip_sha,
        'smoke_test': smoke,
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
