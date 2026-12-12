"""日本版（横浜市）: 交通空白の駅フィーダー EV バスの採算の試算。

results/jp の 50 台案（v3。base|50|300|flat）の運行の結果と、出典つきの単価の表 PARAMS から、
1 年の費用・収入・収支率を出し、採算を良くする手を一つずつ重ねて比べる。

  収支率 = 収入 ÷ 費用（営業係数 = 費用 ÷ 収入 × 100。収支率 50% は営業係数 200）
  横浜市の新しい地域交通の補助（地域公共交通導入支援補助金）は、収支率 25%（1 年目）・35%（2 年目）・50%（3 年目）を
  続けるための条件にしている。市営バス全体の営業係数は 119.9（収支率 83%）。

■ 固定の路線バス（EV）の費用 = 1 年の走行 km × 1 km あたりの原価 × EV の倍率
  - 1 km あたりの原価: 京浜の民営バスの実車 1 km あたりの運送原価（821.18 円、令和 6 年度、国交省）。
    低い方は国の「標準経常費用」の京浜ブロック（716.31 円、令和 8 年度）、高い方は横浜市営バス（R7 決算の営業費用 ÷ 1 日の運転キロ × 365 ≒ 911 円）。
  - EV の倍率: BOLDLY がデジタル庁の会議に出した 10 年間の総費用（手動の EV バス 2 億 1,380 万円 / 手動のバス 1 億 8,580 万円
    = 1.15 倍）。国の補助（ふつうの車との差額の 2/3）を入れると 1.06 倍。
■ 予約型の乗合（DRT）の費用 = 台数 × 1 日の運行時間 × 365 日 × 1 時間あたりの費用
  - タクシー会社に頼む場合: 京浜のタクシーの時間制運賃（1 時間 約 5,700〜6,600 円）から 6,000 円/h。
  - 地域が運営する場合（公共ライドシェアなど）: 3,000 円/h（仮定）。
■ タクシーの運賃補助 = 乗客 × 日数 × 1 回の運賃（1,200 円、仮定）。乗る人は 300 円を払う。
■ 収入 = 1 日の乗客 × 平日換算の日数（316 日）× 1 人あたりの運賃収入 × (1 + 運賃以外の収入の割合)
  - 1 人あたりの運賃収入: 市営バスの R7 決算（乗車料収入 181.63 億円 ÷ 1 日 317,165 人 × 365 日 ≒ 157 円。敬老パスの負担金を含む）
■ 運転士 = Σ バスの 1 日の拘束（始発〜終発 + 車庫の行き帰り + 点検・点呼 0.5 時間）× 365 × 1.25 ÷ 1 人の年間の労働時間（2,364 時間）

出力: results/jp/finance_params.csv, finance_routes.csv, finance_scenarios.csv, finance_needed.csv,
      finance_sensitivity.csv, finance_summary.json
"""
from __future__ import annotations

import json
import math
from dataclasses import asdict, dataclass

import numpy as np
import pandas as pd

from . import jp_data as D
from . import jp_demand as DM

OUT = D.ROOT / "results" / "jp"
DEMO = D.ROOT / "docs" / "jp" / "data.js"
PLAN = "base|50|300|flat"
FLEET = 50
THRESHOLDS = {"おでかけシャトル 1 年目": 0.25, "おでかけシャトル 2 年目": 0.35, "おでかけシャトル 3 年目": 0.50,
              "市営バス全体": 100 / 119.9}


@dataclass(frozen=True)
class Param:
    key: str
    value: float
    low: float
    high: float
    unit: str
    label: str
    kind: str          # 公表値 / 公表値から計算 / 仮定
    source: str        # 出典の URL（仮定は空）
    note: str = ""


U_MLIT_STD = "https://wwwtb.mlit.go.jp/chubu/tsukuro/shien/pdf/hyojyunkejyohiyofi-da-R8.pdf"
U_KESSAN = ("https://www.city.yokohama.lg.jp/city-info/koho-kocho/press/koutuu/2026/"
            "0717_R7kessan.files/0717_R7Kessan.pdf")
U_UNEI = "https://www.city.yokohama.lg.jp/city-info/yokohamashi/org/kotsu/unei/r8_uneihoshin.files/0006_20260602.pdf"
U_SHINGI = "https://www.city.yokohama.lg.jp/kotsu/kigyo/gaiyou/keieishingi.files/0045_20261002.pdf"
U_ROSEN = "https://www.city.yokohama.lg.jp/kotsu/kigyo/zaimu/rosensyuushi.files/0030_20260828.pdf"
U_BOLDLY = "https://jidounten-lab.com/u_52586"
U_ENV = "https://www.env.go.jp/content/000357444.pdf"
U_TAXI = "https://wwwtb.mlit.go.jp/kanto/content/000367434.pdf"
U_DRIVER = "https://www.mlit.go.jp/report/press/content/001751801.pdf"
U_FEEDER = "https://wwwtb.mlit.go.jp/kanto/content/000365176.pdf"
U_CITY = ("https://www.city.yokohama.lg.jp/kurashi/machizukuri-kankyo/kotsu/chiikikokyo/huyasu/odekake/"
          "aratanaseido.files/0058_20260724.pdf")
U_MLIT_R6 = "https://www.mlit.go.jp/jidosha/content/001970740.pdf"
U_TRL = "https://its.leeds.ac.uk/projects/konsult/private/level2/instruments/instrument042/l2_042b.htm"
U_DRT = ("https://www.city.yokohama.lg.jp/kurashi/machizukuri-kankyo/kotsu/toshikotsu/seisaku/kotsukaigi/"
         "kaigi.files/0234_20260730.pdf")
# 市営バスの路線別収支（R7 決算、140 系統。results/jp/city_bus_routes_r7.csv はこの表を写したもの。
# 収入・支出の合計 18,049,368・21,633,069 千円が総括表と一致することを確かめた）
CITY_ROUTES = D.ROOT / "results" / "jp" / "city_bus_routes_r7.csv"

# 市営バス R7 決算・R8 運営方針の数字（百万円・人・km）
CITY = {"fare_revenue": 18_163, "op_revenue": 18_726, "op_cost": 21_936, "ordinary": -2_201,
        "riders_day": 317_165, "km_day_r8": 66_000, "vehicles": 800, "fare_gain_2027": 1_100}

_EV_NOSUB = 21_380 / 18_580
_EV_DIFF = 4_580 - 2_080                      # 1 年目の初期費用の差（万円/台）
_EV_SUB = (21_380 - 2 / 3 * _EV_DIFF) / 18_580
_HOURS = DM.HOURS
_TRIPS = DM.TRIPS_BY_HOUR
_LATE = float(_TRIPS[(_HOURS < 7) | (_HOURS >= 20)].sum() / _TRIPS.sum())

PARAMS = [
    Param("cost_km", 821.18, 716.31, round(CITY["op_cost"] * 1e6 / (CITY["km_day_r8"] * 365)), "円/km",
          "固定の路線バスの 1 km あたりの原価", "公表値", U_MLIT_R6,
          "京浜の民営バスの実車 1 km あたりの運送原価（令和 6 年度。うち人件費 549.69 円）。低い方は国の標準経常費用"
          "（京浜ブロック、令和 8 年度、" + U_MLIT_STD + "）、高い方は市営バス（R7 決算の営業費用 ÷ (66,000 km × 365)）"),
    Param("ev_factor", round(_EV_SUB, 4), round(_EV_SUB, 4), round(_EV_NOSUB, 4), "倍",
          "EV にしたときの費用の倍率（ふつうのバス = 1）", "公表値から計算", U_BOLDLY,
          "10 年総額 EV 2 億 1,380 万円 / ふつう 1 億 8,580 万円。国の補助（差額の 2/3、環境省）を入れて 1.06、入れないと 1.15"),
    Param("yield", round(CITY["fare_revenue"] * 1e6 / (CITY["riders_day"] * 365), 1), 0, 0, "円/人",
          "1 人 1 回あたりの運賃収入", "公表値から計算", U_KESSAN, "乗車料収入（敬老パスなどの負担金を含む）÷ 乗車人員"),
    Param("fare_2027", round(1 + CITY["fare_gain_2027"] / CITY["fare_revenue"], 4), 0, 0, "倍",
          "2027 年 1 月の運賃改定（大人 220 → 240 円）の増収", "公表値から計算", U_SHINGI, "市の見込みの増収 約 11 億円 ÷ 乗車料収入"),
    Param("nonfare", round((CITY["op_revenue"] - CITY["fare_revenue"]) / CITY["fare_revenue"], 4), 0, 0, "割合",
          "運賃以外の収入（広告など）", "公表値から計算", U_KESSAN, "（営業収益 − 乗車料収入）÷ 乗車料収入"),
    Param("days", 316, 290, 340, "日/年", "1 日の乗客を 1 年にする日数（平日換算）", "仮定", "",
          "平日 243 日 + 土休日 122 日 × 0.6。バスは 365 日走らせる"),
    Param("late_share", round(_LATE, 4), 0, 0, "割合", "6 時台と 20〜21 時台の乗客の割合", "公表値から計算",
          "https://www.tokyo-pt.jp/", "需要の見積もりと同じ東京都市圏 PT 調査 2018 の出発時刻の分布（jp_demand.TRIPS_BY_HOUR）"),
    Param("drt_cost_h", 6_000, 5_000, 6_600, "円/時間", "予約型の乗合をタクシー会社に頼む 1 時間の費用", "公表値", U_TAXI,
          "京浜のタクシーの時間制運賃（2026 年 3 月 16 日から、1 時間 約 5,690〜6,600 円）"),
    Param("drt_cost_h_local", 3_000, 2_500, 4_000, "円/時間", "地域が運営する予約型（公共ライドシェアなど）の 1 時間の費用",
          "仮定", "", "運転の謝礼 1,500 円/h + 車両・予約の仕組み・保険など 1,500 円/h"),
    Param("drt_hours", 13, 13, 13, "時間/日", "予約型の運行時間（7〜20 時）", "仮定", ""),
    Param("drt_cap", 60, 40, 80, "人/台/日", "予約型 1 台が 1 日に運べる人", "仮定", "", "1 時間に 4〜5 人 × 13 時間"),
    Param("drt_yield", 300, 200, 400, "円/人", "予約型の 1 人あたりの運賃収入", "仮定", U_DRT,
          "市の予約型の実証は 400 円（敬老パス 200 円の例も）"),
    Param("taxi_fare", 1_200, 900, 1_500, "円/回", "タクシーで駅まで 1〜2 km の運賃（迎車込み）", "仮定", U_TAXI),
    Param("taxi_pay", 300, 200, 400, "円/回", "タクシーの運賃補助で乗る人が払う額", "仮定", ""),
    Param("min_riders", 20, 10, 30, "人/日", "これより少ない系統はやめる（タクシーの運賃補助に任せる）", "仮定", ""),
    Param("driver_hours", 197 * 12, 0, 0, "時間/年", "バス運転士 1 人の年間の労働時間", "公表値から計算", U_DRIVER,
          "197 時間/月 × 12（令和 5 年）"),
    Param("driver_wage", 453, 0, 0, "万円/年", "バス運転士の年間の所得", "公表値", U_DRIVER, "令和 5 年。全産業は 507 万円"),
    Param("roster", 1.25, 1.15, 1.40, "倍", "運転の時間に対する勤務の時間（点呼・休憩・交代のゆとり）", "仮定", ""),
    Param("prep_h", 0.5, 0.5, 0.5, "時間/台日", "出庫前と入庫後の点検・点呼", "仮定", ""),
    Param("feeder_yen", 90, 0, 0, "円/人", "国の地域内フィーダー系統補助の上限（対象人口 × 90 円 + 200 万円）", "公表値", U_FEEDER,
          "令和 7 年度。政令市の対象人口は交通不便地域（関東運輸局長の指定など）の人口だけ。利便増進実施計画などの認定があれば"
          "上限は補助対象経費の 1/2"),
    Param("city_cap", 600, 0, 0, "万円/年", "おでかけシャトルの本格運行の補助の上限（運行経費の 50% まで、1 地区 1 年）", "公表値", U_CITY,
          "試行運行は収支率 25%・35%・50%（1〜3 年目、支援Ⅰ型とデマンド型）。2 年続けて届かないと補助は終わり。"
          "運行経費の上限は市内のタクシーの時間制運賃の範囲"),
    Param("elasticity", 0.4, 0.4, 0.7, "", "本数を変えたときの乗客の弾力性（短期 0.4、長期 0.7）", "公表値", U_TRL, "TRL（2004）"),
]
P = {p.key: p.value for p in PARAMS}


# ---------------------------------------------------------------- 入力

def _minutes(s: str) -> int:
    h, m = s.split(":")
    return int(h) * 60 + int(m)


def demo_routes(path=DEMO) -> dict:
    """デモの data.js（window.JP_DATA = {...};）から路線ごとの値を読む。"""
    s = path.read_text(encoding="utf-8")
    return json.loads(s[s.index("{"): s.rindex("}") + 1])["routes"]


def route_table(out=OUT, demo=DEMO, plan=PLAN, fleet=FLEET) -> pd.DataFrame:
    """案の路線ごとの表: 台数・1 日の km・早朝と夜の便の割合・拘束時間・乗客（low/mid/high）・新しく近くなる人
    （うち市の定義の交通空白・65 歳以上・75 歳以上。results/jp/route_people.csv、Mac で jp_coverage が数えたもの）。

    時刻表があるのは 50 台案（base|50|300|flat）の 27 路線だけ。ほかの案（tradeoff|eps=…）の路線は、
    50 台案のバス 1 台あたりの平均（1 日の km・早朝と夜の便の割合・拘束時間）で埋める。"""
    bus = pd.read_csv(out / "bus_day.csv")
    bus = bus[bus.fleet == fleet]
    tt = pd.read_csv(out / "timetable.csv")
    tt = tt[tt.fleet == fleet].copy()
    tt["dep"] = tt.depart_station.map(_minutes)
    tt["back"] = tt.back_at_station.map(_minutes)
    tt["late"] = (tt.dep < 7 * 60) | (tt.dep >= 20 * 60)
    span = tt.groupby(["route", "bus"]).agg(first=("dep", "min"), last=("back", "max")).reset_index()
    span["span_h"] = (span["last"] - span["first"]) / 60
    ops = (bus.groupby("route").agg(km_day=("km", "sum"), kwh_day=("kwh_used", "sum")).reset_index()
           .merge(tt.groupby("route").agg(trips=("trip", "count"), late_share_trips=("late", "mean")).reset_index(), on="route")
           .merge(span.groupby("route").agg(span_h=("span_h", "mean")).reset_index(), on="route"))
    q = pd.read_csv(out / "route_people.csv")
    q = q[q["plan"] == plan].drop(columns=["plan", "eps", "daily_km"], errors="ignore")
    if q.empty:
        raise ValueError(f"route_people.csv に {plan} がない")
    r = q.rename(columns={"covered_city_blank": "covered_blank", "covered_65p": "covered_65", "covered_75p": "covered_75"})
    r = r.merge(ops, on="route", how="left")
    r["timetable"] = r.km_day.notna()
    per_bus_km = float(bus.km.sum() / len(bus))
    r["km_day"] = r.km_day.fillna(r.buses * per_bus_km)
    r["kwh_day"] = r.kwh_day.fillna(r.km_day * float(bus.kwh_used.sum() / bus.km.sum()))
    r["late_share_trips"] = r.late_share_trips.fillna(float(tt.late.mean()))
    r["span_h"] = r.span_h.fillna(float(span.span_h.mean()))
    R = demo_routes(demo)
    dk = [float(R[x].get("depot_km") or np.nan) if x in R else np.nan for x in r.route]
    r["depot_km"] = pd.Series(dk).fillna(np.nanmean(dk)).to_numpy()
    return r.sort_values("riders_mid", ascending=False).reset_index(drop=True)


# ---------------------------------------------------------------- 計算の部品

def fixed_cost(km_year: float, cost_km: float = P["cost_km"], ev: float = P["ev_factor"]) -> float:
    """固定の路線バスの 1 年の費用（円）。"""
    return km_year * cost_km * ev


def fare_revenue(riders_day: float, yield_: float = P["yield"], days: float = P["days"], nonfare: float = P["nonfare"]) -> float:
    """1 年の収入（円）= 乗客 × 日数 × 1 人あたりの運賃収入 × (1 + 運賃以外)。"""
    return riders_day * days * yield_ * (1 + nonfare)


def drt_vehicles(riders_day: float, cap: float = P["drt_cap"]) -> int:
    return max(1, math.ceil(riders_day / cap)) if riders_day > 0 else 0


def drt_cost(vehicles: int, cost_h: float, hours: float = P["drt_hours"]) -> float:
    return vehicles * hours * 365 * cost_h


def drivers(platform_h_day: float, hours_year: float = P["driver_hours"], roster: float = P["roster"]) -> float:
    """1 日の運転の時間（全車の合計）から、要る運転士の人数。"""
    return platform_h_day * 365 * roster / hours_year


def needed_riders(target_ratio: float, cost_year: float, yield_: float, days: float = P["days"], nonfare: float = 0.0) -> float:
    """収支率 target_ratio に届く 1 日の乗客。"""
    return target_ratio * cost_year / (days * yield_ * (1 + nonfare))


def choose_mode(riders_day: float, fixed: tuple[float, float], drt_cost_h: float, min_riders: float = P["min_riders"],
                drt_yield: float = P["drt_yield"], taxi_fare: float = P["taxi_fare"], taxi_pay: float = P["taxi_pay"],
                days: float = P["days"]) -> dict:
    """1 つの系統で、固定の EV バス・予約型の乗合・タクシーの運賃補助のうち赤字（費用 − 収入）の小さいものを選ぶ。
    fixed = (固定の費用, 固定の収入)。乗客が min_riders 未満なら固定と予約型は使わない（タクシーの運賃補助だけ）。"""
    opts = {}
    if riders_day >= min_riders:
        opts["固定の EV バス"] = fixed
        v = drt_vehicles(riders_day)
        opts["予約型の乗合"] = (drt_cost(v, drt_cost_h), riders_day * days * drt_yield)
    opts["タクシーの運賃補助"] = (riders_day * days * taxi_fare, riders_day * days * taxi_pay)
    mode = min(opts, key=lambda k: opts[k][0] - opts[k][1])
    cost, rev = opts[mode]
    return {"mode": mode, "cost": cost, "revenue": rev, "drt_vehicles": drt_vehicles(riders_day) if mode == "予約型の乗合" else 0}


# ---------------------------------------------------------------- シナリオ

def _row(name: str, step: int, cost: float, rev: float, riders_day: float, cov: dict, drv: float, buses: int,
         drt: int, note: str, days: float = P["days"]) -> dict:
    """cov = {"covered": 固定と予約型で近くなる人, "covered_blank": うち市の定義の交通空白, "covered_taxi": タクシー補助で支える人,
    "blank_all": 乗り物を問わず支える市の定義の交通空白の人, ...}。deficit_per_blank = 赤字 ÷ blank_all（1 人 1 年あたりの公費）"""
    deficit = cost - rev
    rides = riders_day * days
    return {"step": step, "scenario": name, "cost_oku": cost / 1e8, "revenue_oku": rev / 1e8, "ratio": rev / cost if cost else 0.0,
            "operating_coeff": cost / rev * 100 if rev else float("inf"), "deficit_oku": deficit / 1e8,
            "riders_day": riders_day, "cost_per_ride": cost / rides if rides else float("nan"),
            "deficit_per_ride": deficit / rides if rides else float("nan"),
            **cov, "deficit_per_blank": deficit / cov["blank_all"] if cov.get("blank_all") else float("nan"),
            "drivers": drv, "ev_buses": buses, "drt_vehicles": drt, "note": note}


def _cov(r: pd.DataFrame, served: pd.Series | None = None) -> dict:
    """近くなる人の合計。served（True の系統だけ）を渡すと、それ以外はタクシーの運賃補助で支える人（*_taxi）として分けて数える。
    blank_all は、乗り物を問わず支える市の定義の交通空白の人（1 人あたりの公費の分母）。"""
    served = pd.Series(True, index=r.index) if served is None else served
    out = {"covered": float(r.covered[served].sum()), "covered_taxi": float(r.covered[~served].sum())}
    for c in ("covered_blank", "covered_65", "covered_75"):
        out[c] = float(r[c][served].sum()) if c in r else float("nan")
    out["covered_blank_taxi"] = float(r["covered_blank"][~served].sum()) if "covered_blank" in r else float("nan")
    out["blank_all"] = float(r["covered_blank"].sum()) if "covered_blank" in r else float("nan")
    return out


def stack(r: pd.DataFrame, cost_km: float = P["cost_km"], ev: float = P["ev_factor"], riders_col: str = "riders_mid",
          days: float = P["days"], drt_cost_h_local: float = P["drt_cost_h_local"], tag: str = "") -> tuple[list, list]:
    """採算を良くする手を順に重ねる（step 0〜4）。tag は案の名前（表の頭につける）。"""
    y0, y1 = P["yield"], P["yield"] * P["fare_2027"]
    nf, late = P["nonfare"], P["late_share"]
    r = r.copy()
    r["plat_h"] = r.buses * (r.span_h + 2 * r.depot_km / 20.0 + P["prep_h"])
    rows = []
    n_routes, n_buses = len(r), int(r.buses.sum())

    km0 = float(r.km_day.sum()) * 365
    c0 = fixed_cost(km0, cost_km, ev)
    rid0 = float(r[riders_col].sum())
    d0 = drivers(float(r.plat_h.sum()))
    rows.append(_row(f"{tag}今のまま（EV バス {n_buses} 台・{n_routes} 系統・6〜22 時）", 0, c0, fare_revenue(rid0, y0, days, nf), rid0,
                     _cov(r), d0, n_buses, 0, "国の EV 補助あり", days))
    rows.append(_row(f"{tag}＋ 運賃 240 円（2027 年 1 月〜）", 1, c0, fare_revenue(rid0, y1, days, nf), rid0, _cov(r), d0, n_buses, 0,
                     "市の見込みの増収率をそのまま当てる", days))
    r["km2"] = r.km_day * (1 - r.late_share_trips) * 365
    r["rid2"] = r[riders_col] * (1 - late)
    r["plat2"] = r.buses * (r.span_h - 3 + 2 * r.depot_km / 20.0 + P["prep_h"])
    c2 = fixed_cost(float(r.km2.sum()), cost_km, ev)
    rid2 = float(r.rid2.sum())
    rows.append(_row(f"{tag}＋ 早朝・夜をやめる（7〜20 時）", 2, c2, fare_revenue(rid2, y1, days, nf), rid2, _cov(r),
                     drivers(float(r.plat2.sum())), n_buses, 0, f"6 時台・20〜21 時台の便をやめる。乗客は {late:.1%} 減る", days))
    per_route = []
    for step, cost_h, label in ((3, P["drt_cost_h"], "＋ 系統ごとに乗り物を選ぶ（固定の EV バス／予約型／タクシー補助）"),
                                (4, drt_cost_h_local, "＋ 予約型を地域の運営に（公共ライドシェアなど）")):
        cost = rev = plat = 0.0
        buses = drt = 0
        served = []
        for x in r.itertuples():
            fixed = (fixed_cost(x.km2, cost_km, ev), fare_revenue(x.rid2, y1, days, nf))
            m = choose_mode(x.rid2, fixed, cost_h, days=days)
            cost += m["cost"]
            rev += m["revenue"]
            served.append(m["mode"] != "タクシーの運賃補助")
            if m["mode"] == "固定の EV バス":
                buses += int(x.buses)
                plat += x.plat2
            elif m["mode"] == "予約型の乗合":
                drt += m["drt_vehicles"]
                if step == 3:          # 地域の運営（step 4）はプロの運転士として数えない
                    plat += m["drt_vehicles"] * (P["drt_hours"] + P["prep_h"])
            per_route.append({"plan_tag": tag, "step": step, "route": x.route, "station": x.station, "riders_day": x.rid2,
                              "mode": m["mode"], "cost_oku": m["cost"] / 1e8, "revenue_oku": m["revenue"] / 1e8,
                              "ratio": m["revenue"] / m["cost"] if m["cost"] else 0.0, "drt_vehicles": m["drt_vehicles"],
                              "fixed_ratio": fixed[1] / fixed[0]})
        note = ("系統ごとに赤字のいちばん小さい乗り物を選ぶ。1 日 20 人未満の系統はタクシーの運賃補助だけ"
                if step == 3 else "予約型の 1 時間の費用を 6,000 円 → 3,000 円（仮定）。運転士はプロの運転士だけ数える")
        rows.append(_row(f"{tag}{label}", step, cost, rev, rid2, _cov(r, pd.Series(served, index=r.index)), drivers(plat),
                         buses, drt, note, days))
    return rows, per_route


def scenarios(r: pd.DataFrame, r_alt: pd.DataFrame | None = None, cost_km: float = P["cost_km"], ev: float = P["ev_factor"],
              riders_col: str = "riders_mid", days: float = P["days"],
              drt_cost_h_local: float = P["drt_cost_h_local"],
              r_blank: pd.DataFrame | None = None) -> tuple[pd.DataFrame, pd.DataFrame]:
    """50 台案で step 0〜4 を重ねる。別の枝（step 90〜）は「今のまま」に 1 つだけ足した場合と、
    乗客重視の案（r_alt、ε = 0.9）・交通空白重視の案（r_blank、市の定義の交通空白を最大にカバー）で同じ手を全部重ねた場合。"""
    kw = dict(cost_km=cost_km, ev=ev, riders_col=riders_col, days=days, drt_cost_h_local=drt_cost_h_local)
    rows, per_route = stack(r, **kw)
    if r_blank is not None:
        b_rows, b_pr = stack(r_blank, tag="（交通空白重視）", **kw)
        b0, b4 = b_rows[0], b_rows[-1]
        b0["step"], b4["step"] = 95, 99
        blank_rows = [b0, b4]
        per_route_blank = b_pr
    else:
        blank_rows, per_route_blank = [], []
    s0 = rows[0]
    c0, rid0 = s0["cost_oku"] * 1e8, s0["riders_day"]
    d0, nb = s0["drivers"], s0["ev_buses"]
    y0, nf, e = P["yield"], P["nonfare"], P["elasticity"]
    if r_alt is not None:
        alt_rows, alt_pr = stack(r_alt, tag="（乗客重視 ε=0.9）", **kw)
        a0, a4 = alt_rows[0], alt_rows[-1]
        a0["step"], a4["step"] = 90, 94
        rows += [a0, a4]
        per_route += alt_pr
    rows.append(_row("（別案）本数を半分に（1 時間 1〜1.5 本）", 91, c0 / 2, fare_revenue(rid0 * 0.5 ** e, y0, days, nf),
                     rid0 * 0.5 ** e, _cov(r), d0 / 2, nb // 2, 0, f"乗客は 0.5^{e} = {0.5 ** e:.2f} 倍（弾力性 {e}）", days))
    rows.append(_row("（別案）ディーゼルバスなら", 92, c0 / ev, fare_revenue(rid0, y0, days, nf), rid0, _cov(r), d0, nb, 0,
                     "EV の倍率 1.0", days))
    rows.append(_row("（別案）EV で国の補助なし", 93, c0 / ev * _EV_NOSUB, fare_revenue(rid0, y0, days, nf), rid0, _cov(r), d0, nb, 0,
                     f"EV の倍率 {_EV_NOSUB:.2f}", days))
    rows += blank_rows
    per_route += per_route_blank
    return pd.DataFrame(rows), pd.DataFrame(per_route)


def subsidies(sc: pd.DataFrame, per_route: pd.DataFrame, blank_served: float) -> dict:
    """step 4 の赤字のうち、国と市の補助で埋まる分の幅と、市の物差しでの収支率。
    国（地域内フィーダー系統補助）: 対象は運行（固定の EV バスと予約型の乗合）。タクシーの運賃補助は運行ではないので数えない。
      政令市の対象人口は「交通不便地域」（過疎地域などと、関東運輸局長が指定する地域）の人口だけ。
      - 指定がなければ 0 円
      - 指定を受け、地域公共交通計画があれば 上限 = 対象人口 × 90 円 + 200 万円（ここでは支える交通空白の人 blank_served を対象人口とみる）
      - 利便増進実施計画などの認定があれば 上限 = 補助対象経費（運行の赤字）の 1/2。標準経常費用で頭打ちになる分は見ていないので最大の値
    市（おでかけシャトルの本格運行）: 予約型の地区ごとに min(600 万円, 運行経費の 50%)。
    市の物差しの収支率: 導入の手引き（2026 年 7 月）p.19 は「運賃収入、寄付金、協賛金、運賃の割引に係る補助金、
      その他横浜市地域公共交通導入支援補助金以外の補助金から得られた収入等」を収入に数える。国の補助が運行の赤字の 1/2 まで出ると、
      運行の収支率 r は (1 + r) / 2 になる。"""
    s4 = sc[sc.step == 4].iloc[0]
    deficit = float(s4.deficit_oku) * 1e8
    base = per_route[(per_route.step == 4) & (per_route.plan_tag == "")]
    run = base[base["mode"] != "タクシーの運賃補助"]
    run_cost, run_rev = float(run.cost_oku.sum()) * 1e8, float(run.revenue_oku.sum()) * 1e8
    run_deficit = run_cost - run_rev
    drt = base[base["mode"] == "予約型の乗合"]
    city = float(np.minimum(P["city_cap"] * 1e4, drt.cost_oku * 1e8 / 2).sum())
    formula = min(run_deficit / 2, blank_served * P["feeder_yen"] + 2_000_000)
    half = run_deficit / 2
    return {"deficit_oku": deficit / 1e8, "run_deficit_oku": run_deficit / 1e8, "taxi_deficit_oku": (deficit - run_deficit) / 1e8,
            "national_none_oku": 0.0, "national_formula_oku": formula / 1e8, "national_half_oku": half / 1e8,
            "city_odekake_oku": city / 1e8,
            "left_best_oku": max(0.0, deficit - half - city) / 1e8, "left_worst_oku": max(0.0, deficit - city) / 1e8,
            "city_ratio_run": run_rev / run_cost, "city_ratio_run_with_national": (run_rev + half) / run_cost}


def needed_table(cost_km: float = P["cost_km"], ev: float = P["ev_factor"]) -> pd.DataFrame:
    """固定の EV バス 1 台・予約型 1 台が、各しきい値の収支率に届く 1 日の乗客。"""
    rows = []
    for name, hours in (("固定の EV バス（16 時間）", 16), ("固定の EV バス（13 時間）", 13)):
        km_year = 11.4 * hours * 365            # 50 台案のバスは平均 11.4 km/h（折り返し・充電を含む）
        c = fixed_cost(km_year, cost_km, ev)
        rows += [{"vehicle": name, "target": k, "ratio": v,
                  "riders_per_day": needed_riders(v, c, P["yield"] * P["fare_2027"], nonfare=P["nonfare"])} for k, v in THRESHOLDS.items()]
    for name, ch in (("予約型（タクシー会社）", P["drt_cost_h"]), ("予約型（地域の運営）", P["drt_cost_h_local"])):
        c = drt_cost(1, ch)
        rows += [{"vehicle": name, "target": k, "ratio": v, "riders_per_day": needed_riders(v, c, P["drt_yield"])}
                 for k, v in THRESHOLDS.items()]
    return pd.DataFrame(rows)


def sensitivity(r: pd.DataFrame, r_alt: pd.DataFrame | None = None) -> pd.DataFrame:
    """今のまま（step 0）と全部の手を足した形（step 4）の、前提を 1 つずつ動かした幅。"""
    pk = {p.key: p for p in PARAMS}
    cases = [("基準", {}),
             ("乗客 low", {"riders_col": "riders_low"}), ("乗客 high", {"riders_col": "riders_high"}),
             ("1 km の原価 716 円（国の標準）", {"cost_km": pk["cost_km"].low}),
             ("1 km の原価 911 円（市営バス並み）", {"cost_km": pk["cost_km"].high}),
             ("EV で国の補助なし", {"ev": _EV_NOSUB}),
             ("日数 290", {"days": 290}), ("日数 340", {"days": 340}),
             ("地域の運営 2,500 円/h", {"drt_cost_h_local": 2_500}), ("地域の運営 4,000 円/h", {"drt_cost_h_local": 4_000})]
    rows = []
    for name, kw in cases:
        sc, _ = scenarios(r, r_alt, **kw)
        for step in (0, 4):
            s = sc[sc.step == step].iloc[0]
            rows.append({"case": name, "step": step, "ratio": s.ratio, "deficit_oku": s.deficit_oku, "cost_oku": s.cost_oku,
                         "revenue_oku": s.revenue_oku})
    return pd.DataFrame(rows)


def city_routes_benchmark(r: pd.DataFrame, path=CITY_ROUTES, small: float = 1000) -> dict:
    """市営バスの路線別収支（R7 決算）と、案の路線（今のまま = step 0 の費用と乗客）を比べる。
    small 人/日 未満の系統を「乗客の少ない系統」とし、1 日の乗客・1 年の費用・営業係数・1 回あたりの費用の中央値を出す。"""
    c = pd.read_csv(path, dtype={"route_no": str})
    c["cost_per_ride"] = c.cost_kyen * 1000 / (c.riders_day * 365)
    c["yield"] = c.revenue_kyen * 1000 / (c.riders_day * 365)
    lo = c[c.riders_day < small]
    plan_cost = np.array([fixed_cost(k * 365) for k in r.km_day])
    plan_rid = r.riders_mid.to_numpy(float)
    rides = plan_rid * P["days"]
    return {"source": U_ROSEN, "n_routes": int(len(c)), "n_small": int(len(lo)), "small_below": small,
            "revenue_kyen": int(c.revenue_kyen.sum()), "cost_kyen": int(c.cost_kyen.sum()),
            "small_median": {"riders_day": float(lo.riders_day.median()), "cost_oku": float(lo.cost_kyen.median()) / 1e5,
                             "operating_coeff": float(lo.operating_coeff.median()),
                             "cost_per_ride": float(lo.cost_per_ride.median())},
            "small_ratio_range": [float(100 / lo.operating_coeff.max()), float(100 / lo.operating_coeff.min())],
            "yield_median": float(c["yield"].median()),
            "plan_median": {"riders_day": float(np.median(plan_rid)), "cost_oku": float(np.median(plan_cost)) / 1e8,
                            "cost_per_ride": float(plan_cost.sum() / rides.sum()) if rides.sum() else float("nan")},
            "routes": [{"no": str(x.route_no) if pd.notna(x.route_no) else "", "section": x.section,
                        "riders_day": int(x.riders_day), "cost_oku": round(x.cost_kyen / 1e5, 4),
                        "operating_coeff": float(x.operating_coeff)} for x in c.itertuples()]}


def city_compare(r: pd.DataFrame, sc: pd.DataFrame) -> dict:
    """市営バス全体と比べる（車両・km・乗客・赤字）。"""
    s0 = sc[sc.step == 0].iloc[0]
    km_day = float(r.km_day.sum())
    return {"buses_vs_city_vehicles": int(r.buses.sum()) / CITY["vehicles"], "km_vs_city": km_day / CITY["km_day_r8"],
            "riders_vs_city": float(r.riders_mid.sum()) / CITY["riders_day"],
            "riders_per_km_plan": float(r.riders_mid.sum()) / km_day, "riders_per_km_city": CITY["riders_day"] / CITY["km_day_r8"],
            "deficit_vs_city_ordinary": float(s0.deficit_oku) * 100 / -CITY["ordinary"]}


BLANK_PLAN = "blank|50|300|flat"     # tsh.jp_coverage.BLANK_PLAN（市の定義の交通空白を最大にカバーする 50 台の案）


def main() -> dict:
    r = route_table()
    r_alt = route_table(plan="tradeoff|eps=0.9")
    try:
        r_blank = route_table(plan=BLANK_PLAN)
    except ValueError:
        r_blank = None
    sc, per_route = scenarios(r, r_alt, r_blank=r_blank)
    blank = json.loads((OUT / "blank_city.json").read_text(encoding="utf-8"))
    routes_out = r.copy()
    routes_out["cost_oku"] = [fixed_cost(k * 365) / 1e8 for k in r.km_day]
    routes_out["revenue_oku"] = [fare_revenue(x) / 1e8 for x in r.riders_mid]
    routes_out["ratio"] = routes_out.revenue_oku / routes_out.cost_oku
    routes_out["riders_per_bus"] = r.riders_mid / r.buses
    base4 = per_route[(per_route.step == 4) & (per_route.plan_tag == "")]
    routes_out = routes_out.merge(base4[["route", "mode", "drt_vehicles"]], on="route", how="left")
    OUT.mkdir(parents=True, exist_ok=True)
    pd.DataFrame([asdict(p) for p in PARAMS]).to_csv(OUT / "finance_params.csv", index=False)
    routes_out.round(4).to_csv(OUT / "finance_routes.csv", index=False)
    per_route.round(4).to_csv(OUT / "finance_modes.csv", index=False)
    sc.round(4).to_csv(OUT / "finance_scenarios.csv", index=False)
    needed_table().round({"ratio": 3, "riders_per_day": 0}).to_csv(OUT / "finance_needed.csv", index=False)
    sensitivity(r, r_alt).round(4).to_csv(OUT / "finance_sensitivity.csv", index=False)
    out = {"plan": PLAN, "scenarios": sc.round(4).to_dict("records"),
           "subsidies_step4": subsidies(sc, per_route, float(sc[sc.step == 4].iloc[0].blank_all)),
           "city_compare": city_compare(r, sc), "city_routes": city_routes_benchmark(r),
           "thresholds": THRESHOLDS, "blank_city": blank["blank_city"],
           "modes_step4": base4["mode"].value_counts().to_dict(),
           "kwh_per_km_winter": float(r.kwh_day.sum() / r.km_day.sum())}
    (OUT / "finance_summary.json").write_text(json.dumps(out, ensure_ascii=False, indent=1, default=float), encoding="utf-8")
    return out


if __name__ == "__main__":
    o = main()
    for s in o["scenarios"]:
        print(f"{s['step']:>3} {s['scenario']:<40} 費用 {s['cost_oku']:6.2f} 億  収入 {s['revenue_oku']:5.2f} 億  "
              f"収支率 {s['ratio']:6.1%}  赤字 {s['deficit_oku']:6.2f} 億  運転士 {s['drivers']:5.0f} 人")
    print(json.dumps({k: o[k] for k in ("subsidies_step4", "city_compare", "modes_step4", "kwh_per_km_winter")},
                     ensure_ascii=False, indent=1))
