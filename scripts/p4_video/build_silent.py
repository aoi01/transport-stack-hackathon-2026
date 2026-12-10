"""ElevenLabs の声で作り直すための、声なしの動画（字幕つき）を作る。

python scripts/p4_video/build_silent.py r1 r2
  → docs/video/silent/finale_{r1,r2}_silent.mp4 と finale_{r1,r2}_offsets.json
声の長さは durations_elevenlabs.json（ElevenLabs で作った各 beat の音声の長さ）から読む。
声は ElevenLabs 側（Flows のサンドボックス）で、offsets の時刻に合わせて重ねる。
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


def build_silent(name: str) -> Path:
    beats = {"r1": build.R1, "r2": build.R2}[name]
    durs = json.loads((HERE / "durations_elevenlabs.json").read_text())[name]
    assert len(durs) == len(beats)
    work = Path(f"/tmp/p4_video_el/{name}")
    work.mkdir(parents=True, exist_ok=True)
    plan = {"base": build.BASE, "out_dir": str(work), "width": build.W, "height": build.H,
            "beats": [{"action": a, "dur": d + build.PAD} for (a, _, _), d in zip(beats, durs, strict=True)]}
    (work / "plan.json").write_text(json.dumps(plan), encoding="utf-8")
    subprocess.run(["node", str(HERE / "record.mjs"), str(work / "plan.json")], check=True, cwd="/tmp")
    rec = json.loads((work / "offsets.json").read_text())
    offsets, end = rec["offsets"], rec["end"]
    build.subtitles(beats, offsets, durs, work / "subs.ass")
    outdir = build.ROOT / "docs" / "video" / "silent"
    outdir.mkdir(parents=True, exist_ok=True)
    out = outdir / f"finale_{name}_silent.mp4"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(work / "screen.webm"),
                    "-vf", f"fps=30,subtitles={work / 'subs.ass'}", "-t", f"{end + 0.5:.2f}",
                    "-c:v", "libx264", "-preset", "slow", "-crf", "24", "-pix_fmt", "yuv420p",
                    "-an", "-movflags", "+faststart", str(out)], check=True)
    (outdir / f"finale_{name}_offsets.json").write_text(json.dumps({"offsets": offsets, "end": end}), encoding="utf-8")
    print(out, f"{end + 0.5:.1f} s")
    return out


if __name__ == "__main__":
    for n in sys.argv[1:] or ["r1", "r2"]:
        build_silent(n)
