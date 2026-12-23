"""Prepare v2.13.0 Android companion assets from desktop flagship 2D sprites."""
import json
import shutil
import sys
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[3]
ANDROID = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from si_pet.companion import LINES

MAX_WIDTH = 512
MAX_FRAMES = {'idle': 12, 'waving': 12, 'sitting': 7}

destination = ANDROID / 'app/src/main/assets'
destination.mkdir(parents=True, exist_ok=True)
hd_dest = destination / 'hd'
if hd_dest.exists():
    shutil.rmtree(hd_dest)
hd_dest.mkdir(parents=True, exist_ok=True)

manifest = json.loads((ROOT / 'assets/animations.json').read_text(encoding='utf-8'))
selected = {}
total_frames = 0

for state in ('idle', 'waving', 'sitting'):
    spec = manifest[state]
    src_files = list(spec['files'])
    src_durs = list(spec['durations'])
    n = len(src_files)
    cap = MAX_FRAMES[state]
    if n > cap:
        # Evenly sample `cap` frames across the clip and scale durations to preserve total duration.
        indices = [round(i * (n - 1) / (cap - 1)) for i in range(cap)]
        orig_total = sum(src_durs)
        picked_files = [src_files[i] for i in indices]
        raw_durs = [src_durs[i] for i in indices]
        scale = orig_total / max(1, sum(raw_durs))
        picked_durs = [max(40, int(round(d * scale))) for d in raw_durs]
    else:
        picked_files = src_files
        picked_durs = [int(d) for d in src_durs]

    out_files = []
    out_size = None
    state_dir = hd_dest / state
    state_dir.mkdir(parents=True, exist_ok=True)
    for idx, rel_name in enumerate(picked_files):
        src_path = ROOT / 'assets' / rel_name
        with Image.open(src_path) as im:
            rgba = im.convert('RGBA')
            if rgba.width > MAX_WIDTH:
                new_h = max(1, int(round(rgba.height * (MAX_WIDTH / rgba.width))))
                rgba = rgba.resize((MAX_WIDTH, new_h), Image.Resampling.LANCZOS)
            out_size = [rgba.width, rgba.height]
            out_rel = f'hd/{state}/{idx:02d}.png'
            rgba.save(destination / out_rel, format='PNG', optimize=True)
            out_files.append(out_rel)
            total_frames += 1

    selected[state] = {
        'files': out_files,
        'durations': picked_durs,
        'master_size': out_size or [MAX_WIDTH, MAX_WIDTH],
    }

(destination / 'animations.json').write_text(
    json.dumps(selected, ensure_ascii=False, indent=2), encoding='utf-8'
)
(destination / 'lines.json').write_text(
    json.dumps(LINES, ensure_ascii=False, indent=2), encoding='utf-8'
)
print(f'Prepared {total_frames} crisp RGBA frames (max width {MAX_WIDTH}px) and shared dialogue.')
