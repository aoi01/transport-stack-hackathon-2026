"""ElevenLabs の声に合わせた、声なしの動画（字幕つき）を作る。

python scripts/p4_video/build_silent.py r1 r2
  → docs/video/silent/finale_{r1,r2}_silent.mp4 と finale_{r1,r2}_offsets.json

- 台本は build.py の R1 / R2。各 beat の声は durations_elevenlabs.json の clips
  （ElevenLabs で作った音声の長さ・generation_id・読み上げた文）。文が台本と違えば止まる
- beat と beat の間（PAD）は、動画の長さが target_s（R1 175 秒、R2 295 秒）になるように決める
- 声は ElevenLabs の側（Flows のサンドボックス）で mux_elevenlabs.py を使って重ねる
  （このクラウドの作業環境からは ElevenLabs の音声ファイルを取りに行けないため）
リポジトリの根で `python -m http.server 8790` を動かしておく。
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import build  # noqa: E402

HERE = Path(__file__).resolve().parent
TAIL = 0.5   # 最後の beat のあとに足す秒


def build_silent(name: str) -> Path:
    beats = {"r1": build.R1, "r2": build.R2}[name]
    spec = json.loads((HERE / "durations_elevenlabs.json").read_text(encoding="utf-8"))
    keys = spec[name]
    for (_, say, _), k in zip(beats, keys, strict=True):
        if spec["clips"][k]["text"] != say:
            raise SystemExit(f"{name}: clip {k} was generated from a different sentence than the script")
    durs = [spec["clips"][k]["dur"] for k in keys]
    pad = (spec["target_s"][name] - TAIL - sum(durs)) / len(durs)
    if not 0.3 <= pad <= 1.6:
        raise SystemExit(f"{name}: pause between beats would be {pad:.2f} s; change the script or target_s")
    work = Path(f"/tmp/p4_video_el/{name}")
    work.mkdir(parents=True, exist_ok=True)
    plan = {"base": build.BASE, "out_dir": str(work), "width": build.W, "height": build.H,
            "beats": [{"action": a, "dur": d + pad} for (a, _, _), d in zip(beats, durs, strict=True)]}
    (work / "plan.json").write_text(json.dumps(plan), encoding="utf-8")
    subprocess.run(["node", str(HERE / "record.mjs"), str(work / "plan.json")], check=True, cwd="/tmp")
    rec = json.loads((work / "offsets.json").read_text())
    offsets, end = rec["offsets"], rec["end"]
    build.subtitles(beats, offsets, durs, work / "subs.ass")
    outdir = build.ROOT / "docs" / "video" / "silent"
    outdir.mkdir(parents=True, exist_ok=True)
    out = outdir / f"finale_{name}_silent.mp4"
    subprocess.run(["nice", "-n", "5", "ffmpeg", "-y", "-v", "error", "-i", str(work / "screen.webm"),
                    "-vf", f"fps=30,subtitles={work / 'subs.ass'}", "-t", f"{end + TAIL:.2f}",
                    "-c:v", "libx264", "-preset", "medium", "-crf", "24", "-pix_fmt", "yuv420p", "-threads", "2",
                    "-an", "-movflags", "+faststart", str(out)], check=True)
    (outdir / f"finale_{name}_offsets.json").write_text(
        json.dumps({"clips": keys, "offsets": offsets, "durs": durs, "pad": round(pad, 3), "end": end}), encoding="utf-8")
    print(out, f"{end + TAIL:.1f} s, pause between beats {pad:.2f} s")
    return out


if __name__ == "__main__":
    for n in sys.argv[1:] or ["r1", "r2"]:
        build_silent(n)
