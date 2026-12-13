"""Package and verify the self-contained v2.3.0 macOS source bundle (with 138 2D HD RIFE frames + tests/)."""
from __future__ import annotations

import hashlib
import json
import os
import stat
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RELEASE = ROOT / 'release'
VERSION = '2.3.0'
PREFIX = f'SiDesktopPet-{VERSION}-macOS'
MAC_ZIP = RELEASE / f'SiDesktopPet-{VERSION}-macOS-Source.zip'

MAC_GUIDE = """祀桌宠（SiDesktopPet）v2.3.0 终末地实机 UI 重塑 + Banana 3 2K 头像版 · Mac mini / macOS 使用说明
===================================================================
1. 解压后，进入 SiDesktopPet-2.3.0-macOS 文件夹。
2. 直接双击 start_macos.command 即可自动创建 .venv 并启动（支持 Apple Silicon M1–M4 与 Intel Mac mini）。
3. v2.3.0 升级：全套 14 组动画 · 138 帧 1536x1664 旗舰 2D 手绘素材（含 GPU RIFE v4.6 补帧）、
   Ping-Pong 回摆招手、vy 物理绑定跳跃、16 帧丝滑走/跑与 6 张全新 2D 情绪头像。
4. 如需打包成独立拖放安装的 SiDesktopPet.app 与 .dmg：
   在终端运行：bash tools/build_macos.sh
   （本包已内置完整 tests/ 测试集，打包前会自动跑通无头单元测试与冒烟测试。）
5. 存档位置：~/Library/Application Support/SiDesktopPet/data/
6. 若独立打包版首次打开被系统拦截：系统设置 -> 隐私与安全性 -> 仍要打开，
   或终端执行：xattr -cr /Applications/SiDesktopPet.app
"""

SKIP_TEST_FILES = {
    'test_v13_motion_player.py',
    'test_v13_motion_preview.py',
}


def write_zip_file(zf: zipfile.ZipFile, src_path: Path, arc_name: str, *, executable: bool = False) -> None:
    data = src_path.read_bytes()
    if executable:
        data = data.replace(b'\r\n', b'\n')
    info = zipfile.ZipInfo(arc_name)
    info.date_time = (2026, 12, 13, 23, 15, 0)
    info.compress_type = zipfile.ZIP_DEFLATED
    mode = 0o755 if executable else 0o644
    info.external_attr = (stat.S_IFREG | mode) << 16
    zf.writestr(info, data)


def build_macos_source_zip() -> dict:
    RELEASE.mkdir(parents=True, exist_ok=True)
    tmp_zip = RELEASE / f'.tmp-{MAC_ZIP.name}'
    if tmp_zip.exists():
        tmp_zip.unlink()

    with zipfile.ZipFile(tmp_zip, 'w', zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for fname in (
            'main.py',
            'requirements.txt',
            'requirements-build.txt',
            'SiDesktopPet-macOS.spec',
            'start_macos.command',
            'LICENSE',
            'THIRD_PARTY_NOTICES.md',
        ):
            p = ROOT / fname
            if p.is_file():
                write_zip_file(zf, p, f'{PREFIX}/{fname}', executable=(fname == 'start_macos.command'))

        for sub in ('src', 'assets', 'licenses'):
            for item in sorted((ROOT / sub).rglob('*')):
                if item.is_dir() or '__pycache__' in item.parts or item.suffix.lower() in ('.pyc', '.icns'):
                    continue
                if '3d-backup' in str(item):
                    continue
                write_zip_file(zf, item, f'{PREFIX}/{item.relative_to(ROOT).as_posix()}')

        for item in sorted((ROOT / 'tests').rglob('*')):
            if item.is_dir() or '__pycache__' in item.parts or item.suffix.lower() == '.pyc':
                continue
            if item.name in SKIP_TEST_FILES:
                continue
            write_zip_file(zf, item, f'{PREFIX}/{item.relative_to(ROOT).as_posix()}')

        for rel in (
            'mobile/android/app/src/main/assets/lines.json',
            'mobile/harmony/entry/src/main/resources/rawfile/lines.json',
        ):
            p = ROOT / rel
            if p.is_file():
                write_zip_file(zf, p, f'{PREFIX}/{rel}')

        build_sh = ROOT / 'tools' / 'build_macos.sh'
        write_zip_file(zf, build_sh, f'{PREFIX}/tools/build_macos.sh', executable=True)
        zf.writestr(f'{PREFIX}/macOS使用说明.txt', MAC_GUIDE.encode('utf-8'))

    with zipfile.ZipFile(tmp_zip) as zf:
        bad = zf.testzip()
        if bad:
            raise SystemExit(f'Corrupt entry in macOS source ZIP: {bad}')
        names = set(zf.namelist())
        for required in (
            f'{PREFIX}/start_macos.command',
            f'{PREFIX}/tools/build_macos.sh',
            f'{PREFIX}/SiDesktopPet-macOS.spec',
            f'{PREFIX}/tests/test_phase6_playback_upgrades.py',
            f'{PREFIX}/tests/test_macos_and_ios_compat.py',
            f'{PREFIX}/tests/test_screen_edge_and_frequency.py',
            f'{PREFIX}/tests/test_physics.py',
            f'{PREFIX}/tests/fixtures/shared_preferences_vectors.json',
        ):
            if required not in names:
                raise SystemExit(f'Missing required entry in macOS source ZIP: {required}')
        for exec_entry in (f'{PREFIX}/start_macos.command', f'{PREFIX}/tools/build_macos.sh'):
            mode = (zf.getinfo(exec_entry).external_attr >> 16) & 0o777
            if mode != 0o755:
                raise SystemExit(f'Expected 0o755 on {exec_entry}, got {oct(mode)}')
        entry_count = len(names)

    with tempfile.TemporaryDirectory(prefix='si-macos-zip-check-') as tmpdir:
        with zipfile.ZipFile(tmp_zip) as zf:
            zf.extractall(tmpdir)
        extracted_root = Path(tmpdir) / PREFIX
        env = os.environ.copy()
        env['QT_QPA_PLATFORM'] = 'offscreen'
        env['PYTHONPATH'] = str(extracted_root / 'src')
        proc = subprocess.run(
            [sys.executable, '-m', 'unittest', 'discover', '-s', str(extracted_root / 'tests'), '-p', 'test_*.py'],
            cwd=extracted_root,
            env=env,
            text=True,
            encoding='utf-8',
            errors='replace',
            capture_output=True,
            timeout=180,
        )
        if proc.returncode != 0:
            raise SystemExit(
                f'Extracted macOS source ZIP unittest failed (exit {proc.returncode}):\n'
                f'{proc.stdout}\n{proc.stderr}'
            )
        test_summary = (proc.stderr or proc.stdout).strip().splitlines()[-3:]

    os.replace(tmp_zip, MAC_ZIP)
    sha256 = hashlib.sha256(MAC_ZIP.read_bytes()).hexdigest()
    return {
        'archive': str(MAC_ZIP),
        'entries': entry_count,
        'bytes': MAC_ZIP.stat().st_size,
        'sha256': sha256,
        'extracted_test_ok': True,
        'extracted_test_tail': test_summary,
    }


if __name__ == '__main__':
    print(json.dumps(build_macos_source_zip(), ensure_ascii=False, indent=2))
