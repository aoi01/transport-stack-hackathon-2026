"""5分動画（R2）のデモの場面だけを、公開デモ（実際の地図つき）の静止画に差し替える。

録画の環境から地図タイル（tile.openstreetmap.org）に届かないとき、record.mjs の録画ではデモの背景が
オフラインの灰色の地図になる。公開デモ（GitHub Pages）を地図つきで撮った 1600×900 の画像 5 枚を、
録画（screen.webm）のデモの区間に重ね、字幕を焼き直して無音の mp4 を作る。場面の時刻は変えない
（docs/video/silent/finale_r2_offsets.json のまま。音声はそのまま合わせられる）。

python scripts/p4_video/swap_demo_stills.py <work> <stills_dir> <out.mp4>
  work: build_silent.py r2 の作業フォルダ（screen.webm と subs.ass）
  stills_dir: s1.png〜s5.png（全体 / Rithala / Rithala #1 の吹き出し / 取り残された人 / 2 つの計画）
"""
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OFFS = ROOT / "docs" / "video" / "silent" / "finale_r2_offsets.json"
# 場面（R2 の beat の番号）ごとに使う静止画。open_route と battery は同じ吹き出しの画面
SCENES = [(9, "s1"), (10, "s2"), (11, "s3"), (12, "s3"), (13, "s4"), (14, "s5")]
TAIL = 0.5


def main(work: Path, stills: Path, out: Path) -> None:
    o = json.loads(OFFS.read_text())
    offsets = o["offsets"] if isinstance(o, dict) else o
    end = (o.get("end") if isinstance(o, dict) else None) or 294.696
    names = sorted({s for _, s in SCENES})
    args = ["ffmpeg", "-y", "-v", "error", "-i", str(work / "screen.webm")]
    for n in names:
        args += ["-loop", "1", "-i", str(stills / f"{n}.png")]
    chain, last = [], "[0:v]"
    for k, (beat, n) in enumerate(SCENES):
        a, b = offsets[beat], offsets[beat + 1]
        tag = f"[v{k}]"
        chain.append(f"{last}[{names.index(n) + 1}:v]overlay=0:0:shortest=1:enable='between(t,{a:.3f},{b:.3f})'{tag}")
        last = tag
    chain.append(f"{last}fps=30,subtitles={work / 'subs.ass'}[out]")
    args += ["-filter_complex", ";".join(chain), "-map", "[out]", "-t", f"{end + TAIL:.2f}",
             "-c:v", "libx264", "-preset", "medium", "-crf", "24", "-pix_fmt", "yuv420p", "-an",
             "-movflags", "+faststart", str(out)]
    subprocess.run(args, check=True)


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3]))
