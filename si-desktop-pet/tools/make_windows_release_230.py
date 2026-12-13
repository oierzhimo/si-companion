"""Package the 2.3.0 portable Windows x64 release — Flagship 2D Hand-Inked Si + GPU RIFE v4.6 + Playback Upgrades."""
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

VERSION = '2.3.0'
NAME = f'SiDesktopPet-{VERSION}-Windows-x64'
BUILT = ROOT / 'dist' / 'SiDesktopPet'

USER_GUIDE_TEXT = """祀桌宠（SiDesktopPet）2.3.0 Windows 终末地实机 UI 重塑 + Banana 3 2K 头像版 · 快速使用说明

【一、解压与启动（绿色免安装）】
1. 请将 SiDesktopPet-2.3.0-Windows-x64.zip 完整解压到普通文件夹（例如 D:\\SiDesktopPet），
   切勿直接在压缩包预览窗口内双击运行。
2. 双击运行主程序：Si-DesktopPet.exe。
3. v2.3.0 核心大版本升级：
   - 全新旗舰 2D 手绘风格重置（14 组动作 · 138 帧 1536×1664 RGBA 精抠立绘）：
     精准还原祀（Si）双袖青玉小印与黄飘带、耳后两丝墨缕、齐胸至肋骨枯笔墨翼、
     16 向随鼠标视线追踪与左右原生非对称走/跑动画，以及 6 张全新 512×512 2D 情绪头像；
   - GPU RIFE v4.6 高清补帧 + 播放逻辑全面重构：
     行走/奔跑升级至 16 帧丝滑步态（配脚步起伏微动与惯性微倾）、招手改为 Ping-Pong 往复回摆、
     跳跃实时绑定物理垂直速度 vy（上升/滞空/下落/落地弹性挤压）、高速移动自动切换奔跑态；
   - 延续 v2.1.2 全部能力：Soul Engine V1.2 人格模型、智能耳机/游戏避让 TTS + 动作拟声、
     屏幕边缘防卡死阻断与 4 档移动频率（静止 / 低频 / 中频 / 高频）防遮挡。
4. 若弹出“Windows 已保护你的电脑”提示，点击“更多信息” -> “仍要运行”即可。

【二、三种主要模型连接方式（打开“自由聊聊”或“多模态聊聊”切换）】
1. 自定义模型接口（支持学校 API / 第三方 OpenAI 兼容网关 / 自建 Cloud Run 祀微调模型）
2. DeepSeek 官方 API（https://api.deepseek.com/v1，默认模型 deepseek-chat，Key 仅留内存）
3. 本机模型（Ollama http://127.0.0.1:11434/v1 或 LM Studio，离线零费用）

【三、日常存档与找回】
- 找回桌宠：托盘右键选择“找回祀”，或按快捷键 Ctrl+Alt+S。
- 所有本地对话与陪伴记录保存在同目录 data/ 下；升级覆盖前请先退出旧版并备份 data/ 目录。
"""

USER_GUIDE_MD = """# 祀桌宠（SiDesktopPet）v2.3.0 终末地实机 UI 重塑 + Banana 3 2K 头像版 · 安装与使用指南

本软件为 **Windows 10 / 11（64 位）绿色便携版**，解压即用。**v2.3.0** 彻底告别旧版三渲二素材，全面升级为 **14 组动画 · 138 帧 `1536×1664` 旗舰 2D 手绘风格（含 GPU RIFE v4.6 补帧）** 与重构后的物理/回摆播放引擎。

---

## 一、v2.3.0 核心升级亮点
- **旗舰 2D 手绘全面重置**：完整 97 帧手绘原画 + 41 帧 RIFE v4.6 反预乘高清补帧（合计 138 帧），双袖青玉小印、耳后墨缕、枯笔墨翼、16 向随鼠视线与左右原生非对称走/跑全齐，配套 6 张 512×512 2D 圆形情绪头像与全新托盘图标。
- **丝滑播放引擎升级**：
  - `walk-right` / `walk-left` / `running-right` / `running-left` 全面升至 **16 帧**，叠加脚步轻微起伏与前倾微动；
  - `waving` 升级为 **Ping-Pong 往复回摆**，彻底消除硬跳回第一帧；
  - `jumping` 绑定真实物理垂直速度 `vy`（上升/滞空/下落/触地缓冲），不再提前定格落地帧；
  - 高速移动/拖拽落地自动触发 16 帧奔跑态。
- **保留全部实用特性**：Soul Engine V1.2、耳机/游戏感知智能语音、屏幕四角防卡死、4 档移动频率防遮挡、深浅主题自适应、跨端同步账本。

## 二、安装与启动
1. 将 `SiDesktopPet-2.3.0-Windows-x64.zip` 完整解压到普通目录（如 `D:\\SiDesktopPet`）。
2. 双击 **`Si-DesktopPet.exe`** 启动；如遇 SmartScreen 提示，点击 **“更多信息” → “仍要运行”**。
3. 快捷键 `Ctrl + Alt + S` 可随时找回桌宠；本地存档位于同目录 `data/`。
"""


def write_clean_data_dir(data_dir: Path) -> None:
    data_dir.mkdir(parents=True, exist_ok=True)
    (data_dir / 'README.txt').write_text(
        '用户存档与对话记录保存在本目录。更换电脑时复制整个程序文件夹即可；\n'
        '升级前请先完全退出旧版并备份本目录。\n',
        encoding='utf-8',
    )
    default_cfg = {
        'turns': [],
        'profile': '',
        'endpoint': 'http://127.0.0.1:11434/v1',
        'model': 'si-qwen2.5-3b-lang-lora:latest',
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
    with zipfile.ZipFile(zip_path) as zf:
        zf.extractall(target)
    if os.name == 'nt':
        subprocess.run(['icacls', str(target), '/setintegritylevel', '(OI)(CI)M', '/T', '/Q'], check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    folder = target / NAME
    exe = folder / 'Si-DesktopPet.exe'
    report_path = ROOT / 'qa' / f'portable-smoke-{NAME}.json'
    if report_path.exists():
        report_path.unlink()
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

    with tempfile.TemporaryDirectory(dir=RELEASE, prefix='.stage-230-') as tmpdir:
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
            subprocess.run(['icacls', str(portable_dir), '/setintegritylevel', '(OI)(CI)M', '/T', '/Q'], check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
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
