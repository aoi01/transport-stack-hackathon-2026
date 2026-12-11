"""決勝の動画（Round 1: 3 分、Round 2: 5 分）を、台本（docs/p4_pitch.md）どおりに作る。

python scripts/p4_video/build.py r1   → docs/video/finale_r1_en.mp4
python scripts/p4_video/build.py r2   → docs/video/finale_r2_en.mp4

- 画面: Playwright（Chromium）でスライド（slides.html）とデモ（docs/p4/）を録る。ネットは止める（オフラインのデモ）
- 声: RHVoice（apt の rhvoice + rhvoice-english、ネット不要）。TTS を変えるときは tts() だけ直す
- 字幕: 各 beat の cap を焼き込む
要るもの: ffmpeg, node + playwright, RHVoice-test。リポジトリの根で `python -m http.server 8790` を動かしておく。

2026-12-10: 下の R1 / R2 は ElevenLabs 版の台本（挨拶と追加の場面つき。R1 2 分 55 秒、R2 4 分 55 秒）に替えた。
ElevenLabs 版を作るのは build_silent.py（声なしの動画）+ mux_elevenlabs.py（声を重ねる）。台本の解説は docs/p4_video_guide_ja.md。
注意: この build.py をそのまま動かすと、長くなった台本を RHVoice で読む（ElevenLabs より 2 割ほど遅い）ので持ち時間を超え、
12/8 に作った docs/video/finale_r{1,2}_en.mp4 を上書きする。
"""
from __future__ import annotations

import json
import subprocess
import sys
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
BASE = "http://127.0.0.1:8790"
W, H = 1600, 900
VOICE, RATE = "slt", 75           # RHVoice の声と速さ（%）
PAD = 0.35                        # beat と beat の間（秒）

# (画面の動き, 読み上げる文, 字幕)。読み上げる文は ElevenLabs に送った文そのまま（durations_elevenlabs.json の text と同じ）。
# 古い行は数を言葉で書いてあり（RHVoice 用）、2026-12-10 に足した行は数字のまま。
# 画面の動き: slide:<id>[&n=<番号>][:<囲む要素の id>] / hl:<要素の id> / record.mjs の ACTIONS の名前 / hold（そのまま）
R1 = [
    ("slide:title", "Hello, we are Team Promon, from Doshisha University in Japan. We took on Problem 4: a feeder bus network for Delhi's metro stations, with 500 electric buses.",
     "Hello, we are Team Promon, from Doshisha University in Japan. Problem 4: a feeder bus network for Delhi's metro stations, with 500 electric buses."),
    ("hold", "Delhi's metro is fast, once you reach it. Five point eight six million people in Delhi live more than four hundred metres from any bus stop.",
     "Delhi's metro is fast, once you reach it. 5.86 million people in Delhi live more than 400 m from any bus stop."),
    ("hold", "With five hundred electric buses, we connect one million, sixty-two thousand of them to a metro station.",
     "With 500 electric buses, we connect 1,062,764 of them to a metro station."),
    ("hold", "And every route keeps every rule in the brief: seven kilometres, roads wide enough for a twelve-metre bus, real traffic, and batteries that last the day. That is within a quarter of one percent of the proven maximum.",
     "Every route keeps every rule in the brief: 7 km, roads wide enough for a 12 m bus, real traffic, batteries that last the day. Within 0.25% of the proven maximum."),
    ("overview", "This runs on this laptop, offline. Two hundred and five routes at one hundred and six stations. Every route passes all ten constraint checks. The badge is computed from the plan, not typed.",
     "Running offline on this laptop: 205 routes at 106 stations. All 10 constraint checks pass; the badge is computed from the plan."),
    ("kpis", "The key numbers are computed from the plan itself: an average wait under 12 minutes, and 206 chargers at the station ends, never more than 4 at one station.",
     "Key numbers, computed from the plan: average wait under 12 minutes; 206 chargers at the station ends, never more than 4 at one station."),
    ("zoom_rithala", "Let us zoom into Rithala. Each route has a stop every four hundred metres, and a bus every twenty to thirty minutes, from six in the morning to ten at night.",
     "Rithala: a stop every 400 m, a bus every 20–30 minutes, 6 am to 10 pm."),
    ("open_route", "Trip times come from real October twenty twenty-six bus GPS on these exact roads, by hour. So the evening peak is planned at evening speed.",
     "Trip times: October 2026 bus GPS on these exact roads, by hour. The evening peak is planned at evening speed."),
    ("battery", "This chart is one bus's whole day: fifteen five-minute top-ups at the station end, never below sixty-five kilometres of its hundred.",
     "One bus's whole day: 15 five-minute top-ups at the station end, never below 65 km of its 100."),
    ("warning", "And here our own satellite check flags a narrow spot. We show it, because road width is our biggest uncertainty.",
     "Our own satellite check flags a narrow spot. Road width is our biggest uncertainty."),
    ("heat_reason", "The map also shows who is still left out, and why. Grey is people whose only roads are too narrow for any 12-metre bus.",
     "Who is still left out, and why. Grey: people whose only roads are too narrow for any 12 m bus."),
    ("plans", "There is a trade-off. A 20-minute floor reaches 789,000 people; 30 minutes reaches over 1 million. Coverage is the judging criterion, so we chose 30.",
     "A trade-off, same 500 buses: 20-minute floor 789,037 people; 30-minute floor 1,062,764. Coverage is judged, so we chose 30."),
    ("slide:compare", "How we choose: an integer programme over eight thousand nine hundred and fifty-one candidate routes, which proves the best coverage the rules allow.",
     "An integer programme over 8,951 candidate routes proves the best coverage the rules allow."),
    ("hold", "With the same five hundred buses, radial routes reach forty-one percent fewer people. Picking busy stations first reaches up to twenty-eight percent fewer, and their buses run out of battery.",
     "Same 500 buses: radial routes reach 41% fewer. Busy stations first: up to 28% fewer, and buses run out of battery."),
    ("hold", "What it cannot do yet: nineteen routes pass a spot that looked narrow on satellite images, and need a site check. One command reruns everything for any list of stations.",
     "Not yet: 19 routes pass a narrow-looking spot and need a site check. One command reruns everything for any station list."),
    ("slide:title", "500 electric buses, over 1 million more people within reach of the metro, and every rule in the brief kept. Thank you.",
     "500 electric buses, 1,062,764 more people within reach of the metro, every rule in the brief kept. Thank you."),
]

R2 = [
    ("slide:title", "Hello, we are Team Promon, from Doshisha University in Japan. We took on Problem 4: a feeder bus network for Delhi's metro stations, with 500 electric buses.",
     "Hello, we are Team Promon, from Doshisha University in Japan. Problem 4: a feeder bus network for Delhi's metro stations, with 500 electric buses."),
    ("slide:goal", "Our objective is people, not buses: with 500 electric buses, reach as many residents with no bus stop nearby as the operating rules allow.",
     "Our objective is people, not buses: with 500 electric buses, reach as many residents with no bus stop nearby as the operating rules allow."),
    ("slide:result", "They bring one million, sixty-two thousand people who today have no bus stop within four hundred metres to within four hundred metres of a feeder stop linked to a metro station: eighteen percent of everyone in Delhi without a bus stop nearby.",
     "1,062,764 people with no bus stop within 400 m today get a feeder stop linked to the metro: 18% of everyone in Delhi without one."),
    ("slide:roads:m-roads", "We started from the rules. A road counts only if a twelve-metre bus fits: more than six metres for each direction. We use measured widths first, then roads where buses run today, the PWD register, and OpenStreetMap. That leaves four thousand five hundred and twenty-four kilometres.",
     "A road counts only if a 12 m bus fits: more than 6 m per direction. Measured widths first, then bus roads, PWD, OSM: 4,524 km."),
    ("hl:cands", "Around all one hundred and eighty-three stations with metro demand we built eight thousand nine hundred and fifty-one candidate routes up to seven kilometres, legal on one-way streets, aimed at people with no bus stop.",
     "8,951 candidate routes up to 7 km around 183 stations, legal on one-way streets, aimed at people with no bus stop."),
    ("slide:data", "On the data: metro entry and exit counts pick the candidate stations and drive the rider estimate. Bus GPS gives each road's speed by hour and direction. Roads without a bus today use the area average, and a buffer lets the timetable hold on 85% of weekdays.",
     "Data: metro entry and exit counts pick the candidate stations and drive the rider estimate. Bus GPS: each road's speed by hour and direction. No bus today: the area average. A buffer holds the timetable on 85% of weekdays."),
    ("slide:ilp:m-ilp", "Then one integer programme chooses across the whole city: the most people covered, each counted once, where each route costs the buses it needs to run every thirty minutes even in its slowest hour.",
     "One integer programme chooses across the city: most people covered, each counted once; each route costs the buses for 30-minute service in its slowest hour."),
    ("hl:proof", "The solver proves the maximum, one million, sixty-five thousand. We keep ninety-nine point seven five percent of it and pick the routes more people will ride.",
     "Proven maximum 1,065,426. We keep 99.75% of it and pick the routes more people ride."),
    ("slide:compare", "With the same five hundred buses, radial routes reach forty-one percent fewer people. Picking busy stations first reaches up to twenty-eight percent fewer, and their buses run out of battery.",
     "Same 500 buses: radial routes reach 41% fewer. Busy stations first: up to 28% fewer, and buses run out of battery."),
    ("overview", "Here is the plan, running offline. Two hundred and five routes at one hundred and six stations, and every route passes all ten constraint checks.",
     "Running offline: 205 routes at 106 stations; all 10 constraint checks pass."),
    ("zoom_rithala", "Let us zoom into Rithala. Each route has a stop every four hundred metres, and a bus every twenty to thirty minutes, from six in the morning to ten at night.",
     "Rithala: a stop every 400 m, a bus every 20–30 minutes, 6 am to 10 pm."),
    ("open_route", "We also checked capacity against metro ridership, hour by hour: at the busiest hour, the fullest bus is 81% full.",
     "Capacity checked against metro ridership, hour by hour: at the busiest hour, the fullest bus is 81% full."),
    ("battery", "This chart is one bus's whole day: fifteen five-minute top-ups at the station end, never below sixty-five kilometres of its hundred.",
     "One bus's whole day: 15 five-minute top-ups at the station end, never below 65 km of its 100."),
    ("heat_reason", "The map also shows who is still left out, and why. Grey is people whose only roads are too narrow for any 12-metre bus.",
     "Who is still left out, and why. Grey: people whose only roads are too narrow for any 12 m bus: more than half of the 5.86 million."),
    ("plans", "The brief asks us to balance reach against frequency. Same five hundred buses: a twenty-minute floor reaches seven hundred and eighty-nine thousand people with a six-minute wait. A thirty-minute floor reaches one million, sixty-three thousand, with twelve. The judging criterion is coverage, so we chose thirty. It is one parameter.",
     "Reach against frequency, same 500 buses: 20-min floor 789,037 people, 5.7 min wait; 30-min floor 1,062,764, 11.9 min. Coverage is judged, so 30. One parameter."),
    ("slide:checks:chk-a", "How we checked it. Ten constraint checks on every route, all pass. We did not trust the plan: we counted gaps and chargers from the timetable itself. No gap over thirty minutes, and never more than four buses charging at a station end.",
     "10 constraint checks, all pass. Counted from the timetable itself: no gap over 30 min, never more than 4 buses charging at a station end."),
    ("hl:chk-b", "We simulated all five hundred buses through the day, depot runs included: the lowest any bus reaches is twenty-four kilometres of a hundred. Coverage is proven optimal. And on satellite images, thirty-eight judged points lie on our final routes, and eight look narrower than ten metres.",
     "All 500 buses simulated: lowest battery 24 km of 100. Coverage proven optimal. Satellite check: 38 points on the final routes, 8 look narrower than 10 m."),
    ("slide:limits:lim-a", "What it cannot do yet. Road width is inferred, not measured: nineteen of our two hundred and five routes pass a spot that looked narrow. They carry fourteen percent of the people we reach, and need a site check before service.",
     "Road width is inferred: 19 of 205 routes pass a narrow-looking spot, 14% of the people reached. Site check needed."),
    ("hl:lim-b", "A thirty-minute bus is not attractive: we estimate seventeen thousand three hundred riders a day, thirty-five per bus. Our sensitivity runs were made on the previous plan. Battery and charger figures are assumptions the mentors called fair.",
     "About 17,300 riders a day, 35 per bus. Sensitivity runs are on the previous plan. Battery and charger figures are assumptions called fair."),
    ("slide:next", "Station list in: routes, timetable, charging plan and constraint check out, with one command. Next: a fresh width sample on the final routes, and minibuses or e-rickshaws for the people who live on narrow lanes.",
     "One command: station list in; routes, timetable, charging and checks out. Next: a fresh width sample, and minibuses for narrow lanes."),
    ("slide:close", "To sum up: over 1 million more people connected to the metro, every operating rule kept, and one command to rerun it. Thank you. We look forward to your questions.",
     "Over 1 million more people connected to the metro, every operating rule kept, one command to rerun. Thank you."),
]


def tts(text: str, out: Path) -> float:
    out.with_suffix(".txt").write_text(text, encoding="utf-8")
    subprocess.run(["RHVoice-test", "-p", VOICE, "-r", str(RATE), "-i", str(out.with_suffix(".txt")), "-o", str(out)],
                   check=True, capture_output=True)
    with wave.open(str(out)) as w:
        return w.getnframes() / w.getframerate()


def ass_time(t: float) -> str:
    h, rem = divmod(max(t, 0.0), 3600)
    m, s = divmod(rem, 60)
    return f"{int(h)}:{int(m):02d}:{s:05.2f}"


def chunks(text: str, max_chars: int = 95) -> list[str]:
    """字幕を 1 枚 2 行ほどに分ける。まず文の切れ目で、長い文だけ語の切れ目で。"""
    import re
    out = []
    for sent in re.split(r"(?<=[.:;!?])\s+", text.strip()):
        cur = ""
        for word in sent.split():
            if cur and len(cur) + 1 + len(word) > max_chars:
                out.append(cur)
                cur = word
            else:
                cur = f"{cur} {word}".strip()
        if cur:
            if out and len(out[-1]) + 1 + len(cur) <= max_chars and not out[-1].endswith((".", "!", "?")):
                out[-1] = f"{out[-1]} {cur}"
            elif out and len(out[-1]) + 1 + len(cur) <= max_chars // 2:
                out[-1] = f"{out[-1]} {cur}"
            else:
                out.append(cur)
    return out


def subtitles(beats, offsets, durs, path: Path) -> None:
    head = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {W}
PlayResY: {H}

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Cap,Inter,34,&H00FFFFFF,&H00FFFFFF,&H00000000,&H28201B1D,1,0,0,0,100,100,0,0,3,14,0,2,420,120,40,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    lines = []
    for (_, _, cap), start, dur in zip(beats, offsets, durs, strict=True):
        parts = chunks(cap)
        total = sum(len(p) for p in parts)
        t = start
        for p in parts:
            d = dur * len(p) / total
            lines.append(f"Dialogue: 0,{ass_time(t)},{ass_time(t + d)},Cap,,0,0,0,,{p}")
            t += d
    path.write_text(head + "\n".join(lines) + "\n", encoding="utf-8")


def build(name: str) -> Path:
    beats = {"r1": R1, "r2": R2}[name]
    work = Path(f"/tmp/p4_video/{name}")
    work.mkdir(parents=True, exist_ok=True)
    durs = [tts(say, work / f"b{i:02d}.wav") for i, (_, say, _) in enumerate(beats)]
    plan = {"base": BASE, "out_dir": str(work), "width": W, "height": H,
            "beats": [{"action": a, "dur": d + PAD} for (a, _, _), d in zip(beats, durs, strict=True)]}
    (work / "plan.json").write_text(json.dumps(plan), encoding="utf-8")
    subprocess.run(["node", str(HERE / "record.mjs"), str(work / "plan.json")], check=True, cwd="/tmp")
    rec = json.loads((work / "offsets.json").read_text())
    offsets, end = rec["offsets"], rec["end"]
    subtitles(beats, offsets, durs, work / "subs.ass")
    # 声: 各 beat の wav を、録画で beat が始まった時刻に置く
    inputs, filt = [], []
    for i, off in enumerate(offsets):
        inputs += ["-i", str(work / f"b{i:02d}.wav")]
        ms = int(round((off + 0.15) * 1000))
        filt.append(f"[{i + 1}:a]aresample=48000,adelay={ms}|{ms}[a{i}]")
    mix = "".join(f"[a{i}]" for i in range(len(offsets)))
    filt.append(f"{mix}amix=inputs={len(offsets)}:normalize=0,apad[aout]")
    out = ROOT / "docs" / "video" / f"finale_{name}_en.mp4"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(work / "screen.webm"), *inputs,
                    "-filter_complex", f"[0:v]fps=30,subtitles={work / 'subs.ass'}[vout];" + ";".join(filt),
                    "-map", "[vout]", "-map", "[aout]", "-t", f"{end + 0.5:.2f}",
                    "-c:v", "libx264", "-preset", "slow", "-crf", "24", "-pix_fmt", "yuv420p",
                    "-c:a", "aac", "-b:a", "96k", "-ac", "1", "-movflags", "+faststart", str(out)], check=True)
    print(out, f"{end + 0.5:.1f} s")
    return out


if __name__ == "__main__":
    for n in sys.argv[1:] or ["r1", "r2"]:
        build(n)
