"""声なしの動画に、ElevenLabs の音声（beat ごとの wav）を重ねる。ElevenLabs Flows のサンドボックス（ffmpeg あり、ネットなし）で動かす。

python mux_elevenlabs.py <silent.mp4> <offsets.json> <clips_dir> <out.mp4>
- offsets.json: build_silent.py が書いたもの（clips = 音声の名前の並び、offsets = 各 beat の始まりの秒）
- clips_dir: <名前>.wav（48 kHz モノラル、前後の無音を -45 dB で切ったもの）
各音声を「beat の始まり + 0.15 秒」に置き、全体を -16 LUFS にそろえる（ffmpeg の adelay / amix / loudnorm）。映像は作り直さない。
"""
import json
import subprocess
import sys

silent, offsets_json, clips_dir, out = sys.argv[1:5]
spec = json.load(open(offsets_json))
inputs, filt = [], []
for i, (key, off) in enumerate(zip(spec["clips"], spec["offsets"], strict=True)):
    inputs += ["-i", f"{clips_dir}/{key}.wav"]
    ms = int(round((off + 0.15) * 1000))
    filt.append(f"[{i + 1}:a]adelay={ms}|{ms}[a{i}]")
mix = "".join(f"[a{i}]" for i in range(len(spec["clips"])))
filt.append(f"{mix}amix=inputs={len(spec['clips'])}:normalize=0,loudnorm=I=-16:TP=-1.5:LRA=11,aresample=48000,apad[aout]")
subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", silent, *inputs, "-filter_complex", ";".join(filt),
                "-map", "0:v", "-map", "[aout]", "-shortest", "-c:v", "copy", "-c:a", "aac", "-b:a", "160k", "-ac", "2",
                "-movflags", "+faststart", out], check=True)
dur = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", out],
                     capture_output=True, text=True).stdout.strip()
print(out, dur, "s")
