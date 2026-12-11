"""問題4: 路線ごとの時刻表と、電気バスの 1 台ずつの電池の計算・充電計画。

■ 時間帯ごとの台数（平方根の法則を時間にも使う）
  ピークと同じ λ を使うと、時間帯 b の台数 n_b = n_peak × √(d_b C_b / (d_peak C_peak))。
  運行間隔を max_headway 分以下にする台数を下限、路線のバスの数（ピークの台数）を上限にする。
  客の少ない昼は台数が減り、休むバスが充電にまわる（前の版は昼の本数がピークより多くなっていた）。

■ 配車と電池（1 台ずつ、1 日を時間帯ごとに計算する）
  - 各時間帯の始まりに、電池の残りが多いバスから n_b 台を走らせ、残りは駅の端で休んで充電する
    （満充電まで IDLE_TOPUP_KM 以上減っているバスだけ）
  - 走るバスは 1 周ごとに cycle_km を使い、駅の端の折り返しで station_charge_min 分充電する
  - 充電器 CHARGER_KW（1 分で CHARGER_KW / 60 km 分）。満充電（RANGE_KM）を超えては貯まらない
  - どれかのバスの残りが 0 を下回るなら、需要の少ない時間帯から 1 台ずつ減らして休ませる（間隔の上限まで）。
    それでも足りなければ ok = False
  - 充電器の数 = 各時間帯で、折り返しで充電中のバス（n_b × station_charge_min / C_b）と、休むバスの充電の分数の
    合計 ÷ 時間帯の長さ（順番に使う）の和の最大
  - 充電器の数に上限 max_chargers があるとき（駅の端の充電器を路線どうしで分ける。tsh.p4_plan）:
    折り返しの充電は max_chargers 基を順番に使う（1 便あたりの充電の分数が減る）。休むバスは残りの充電器の
    分数を、電池の少ないバスから使う。電池が足りなければ上と同じく台数を減らす
  - 車庫との回送（depot_km、1 日の合計。朝と夜で半分ずつ）: 朝は車庫で満充電して駅の端まで回送してから
    走り始め、夜は最後の便のあと駅の端から車庫へ回送できるだけ残す。min_km_left はこの回送も含めた残りの最小
  - 発車のずらし（offset_min）: どの時間帯も、最初の便を時間帯の始まりから offset_min 分あとに出す（運行間隔は
    変わらない）。同じ駅の端の路線どうしで折り返しの充電が重ならないようにずらす（tsh.p4_plan。カバー最大化の版で、
    1 駅の路線の本数に上限が無く、駅の端の充電器を路線どうしで順番に使うため）
  - 駅の端の充電器を路線どうしで分ける（shared_busy, shared_cap。カバー最大化の版）: shared_busy は同じ駅の端で
    先に決めた路線の充電の時間 (始まり, 終わり)。折り返しの充電は、出発の前の station_charge_min 分のうち、
    同時に充電しているバスが shared_cap 台未満のあいだ続く最も長い末尾（0.5 分きざみ）だけ、休むバスの充電は
    始まりから続く最も長い時間だけ行う（空きが無ければその回は充電しない）。どの時刻も駅の端で同時に充電する
    バスは shared_cap 台以下になる
"""
from __future__ import annotations

import math
from dataclasses import dataclass, replace

from .p4_fleet import CHARGER_KW, CONSUMPTION_KWH_PER_KM, MAX_HEADWAY, RANGE_KM

# 休むバスは、満充電まで IDLE_TOPUP_KM 以上減っているときだけ充電器につなぐ（5 分ぶん。数 km の継ぎ足しのために
# 充電器を 1 基ふやさない。朝、車庫からの回送で少し減っただけのバスなど）
IDLE_TOPUP_KM = 10.0


@dataclass(frozen=True)
class Band:
    name: str
    start_min: float
    end_min: float
    buses: int
    cycle_min: float


@dataclass(frozen=True)
class ChargeEvent:
    """1 回の充電（駅の端の充電器）。時刻は 0 時からの分、電池は残りの km。"""
    bus: int
    start_min: float
    end_min: float
    km_added: float
    km_before: float
    km_after: float
    kind: str                                     # layover: 折り返しの充電、idle: 休むバスの充電


@dataclass(frozen=True)
class RoutePlan:
    ok: bool
    bands: tuple[Band, ...]
    departures: tuple[tuple[int, float], ...]     # (バスの番号, 駅を出る時刻・0 時からの分)
    min_km_left: float
    km_per_bus: tuple[float, ...]
    chargers: int
    chargers_by_band: tuple[int, ...] = ()       # 時間帯ごとの充電器の数（駅の端で路線を合わせるのに使う）
    depot_km: float = 0.0                        # 1 台・1 日の車庫との回送（朝 + 夜）
    max_chargers: int | None = None              # この路線が使ってよい充電器の数（None なら上限なし）
    charge_events: tuple[ChargeEvent, ...] = ()  # バスごとの充電（いつ・どれだけ）
    bus_min_km_left: tuple[float, ...] = ()      # バスごとの 1 日の電池の残りの最小（車庫への回送を含む）
    bus_end_km: tuple[float, ...] = ()           # バスごとの、夜に車庫に着いたときの残り
    offset_min: float = 0.0                      # 発車のずらし（各時間帯の最初の便が始まりから何分あとか）


def band_buses(n_peak: int, d_peak: float, c_peak: float, d_band: float, c_band: float,
               max_headway: float = MAX_HEADWAY) -> int:
    lo = math.ceil(c_band / max_headway)
    ratio = math.sqrt(max(d_band, 0.0) * c_band / max(d_peak * c_peak, 1e-9))
    return int(min(max(round(n_peak * ratio), lo), max(n_peak, lo)))


def _idle_slots(idle: list[int], soc: list[float], free_at: list[float], b: Band, k: int, rate: float,
                range_km: float) -> tuple[list[tuple[int, float, float]], bool]:
    """休むバスの充電を k 基の充電器に順番に割り当てる（駅に戻った順、同じなら電池の少ない順）。
    返り値: (バス, 始まり, 分) の並びと、時間帯の終わりまでに充電しきれなかったバスがあるか。"""
    free = [b.start_min] * k
    out, short = [], False
    for bus in sorted(idle, key=lambda i: (max(free_at[i], b.start_min), soc[i])):
        need = (range_km - soc[bus]) / rate
        if range_km - soc[bus] < IDLE_TOPUP_KM:
            continue
        if not free:
            short = True
            continue
        c = min(range(k), key=lambda j: free[j])
        start = max(free[c], free_at[bus], b.start_min)
        m = min(need, b.end_min - start)
        if m < need - 1e-9:
            short = True
        if m <= 1e-9:
            continue
        out.append((bus, start, m))
        free[c] = start + m
    return out, short


def _room(busy: list[tuple[float, float]], a: float, b: float, cap: int) -> bool:
    """[a, b) のどの時刻も、busy の充電の重なりが cap 未満か。"""
    hit = [(s, e) for s, e in busy if s < b - 1e-9 and e > a + 1e-9]
    if len(hit) < cap:
        return True
    pts = sorted({a} | {s for s, _ in hit if s > a})
    return all(sum(s <= p + 1e-9 and e > p + 1e-9 for s, e in hit) < cap for p in pts)


def _fit(busy: list[tuple[float, float]] | None, cap: int | None, start: float, end: float,
         suffix: bool) -> float:
    """駅の端の充電器を路線どうしで分けるとき、[start, end] のうち充電できる分数（suffix: 末尾、そうでなければ
    先頭の続いた時間。0.5 分きざみで短くする）。分けないとき（busy が None）は end − start。"""
    m = end - start
    if busy is None or m <= 0:
        return max(m, 0.0)
    while m > 1e-9:
        a, b = (end - m, end) if suffix else (start, start + m)
        if _room(busy, a, b, cap):
            return m
        m = math.floor((m - 1e-9) * 2) / 2
    return 0.0


def _simulate(cycle_km: float, bands: tuple[Band, ...], buses: int, station_charge_min: float,
              range_km: float, max_chargers: int | None = None, depot_km: float = 0.0,
              offset_min: float = 0.0, shared_busy: list[tuple[float, float]] | None = None,
              shared_cap: int | None = None, charger_kw: float | None = None) -> RoutePlan:
    busy = None if shared_busy is None else list(shared_busy)
    rate = (CHARGER_KW if charger_kw is None else charger_kw) / CONSUMPTION_KWH_PER_KM / 60.0
    soc = [range_km - depot_km / 2] * buses                       # 朝、車庫から駅の端まで回送した後
    km = [depot_km] * buses
    blow = list(soc)                                              # バスごとの残りの最小
    deps: list[tuple[int, float]] = []
    events: list[ChargeEvent] = []
    by_band: list[int] = []
    free_at = [0.0] * buses                                       # 駅に戻ってくる時刻
    last_t = None                                                 # 前の便の発車時刻
    last_head = 0.0                                               # 前の時間帯の運行間隔
    for b in bands:
        n = min(b.buses, buses)
        # 走らせるバス: 早く駅に戻るバス（時間帯の始まりに駅にいるバスは同じ扱い）から、その中で電池の多い順。
        # 駅にいるバスだけから選ぶと、全部が走っている時間帯の境目で、選んだバスが戻るまで空白ができる
        order = sorted(range(buses), key=lambda i: (max(free_at[i], b.start_min), -soc[i]))
        active, idle = order[:n], order[n:]
        length = b.end_min - b.start_min
        head = b.cycle_min / n if n else length
        # 折り返しの充電: 充電器に上限があれば、max_chargers 基を n 台で順番に使う（1 便あたりの分数が減る）
        charge_min = station_charge_min
        if max_chargers is not None and n:
            charge_min = min(station_charge_min, max_chargers * b.cycle_min / n)
        # 発車時刻を等間隔に決め、その時刻に駅にいる走らせるバスのうち電池の多いものを出す。
        # 時間帯の終わりより前に出る便は出す（1 周が次の時間帯にまたがってもよい）
        # 時間帯の最初の便は、始まり + offset_min と、前の便 + 前後の時間帯の運行間隔の長いほう の早いほう
        # （発車のずらしで、時間帯の境目の便と便の間が運行間隔より空かないように。ずらしが 0 なら前と同じ。
        # カバー最大化の版で足した）
        t = b.start_min + offset_min
        if last_t is not None:
            t = min(t, last_t + max(head, last_head))
        last_head = head
        while n and t < b.end_min - 1e-9:
            ready = [i for i in active if free_at[i] <= t + 1e-9]
            if not ready:                       # 前の時間帯の便から戻っていない → 最初に戻るバスを待つ
                t = min(free_at[i] for i in active)
                continue
            bus = max(ready, key=lambda i: soc[i])
            deps.append((bus, t))
            last_t = t
            soc[bus] -= cycle_km
            km[bus] += cycle_km
            blow[bus] = min(blow[bus], soc[bus])
            # 折り返しの充電は 1 周の最後（駅の端に着いてから次に出るまで）
            before = soc[bus]
            end = t + b.cycle_min
            cm = _fit(busy, shared_cap, end - charge_min, end, suffix=True) if charge_min > 0 else 0.0
            soc[bus] = min(range_km, soc[bus] + cm * rate)
            if cm > 0:
                events.append(ChargeEvent(bus, end - cm, end, soc[bus] - before, before, soc[bus], "layover"))
                if busy is not None:
                    busy.append((end - cm, end))
            free_at[bus] = t + b.cycle_min
            t += head
        # 休むバスは、駅に戻ってから満充電まで充電する。充電器は順番に使う。上限が無ければ、全部のバスが時間帯の
        # うちに満充電できる最小の数（充電の分数の合計 ÷ 時間帯の長さ から増やす）。上限があれば、折り返しで
        # 使う残りの充電器だけを使う
        at_layover = math.ceil(n * charge_min / b.cycle_min - 1e-9) if charge_min > 0 else 0
        if max_chargers is None:
            total = sum((range_km - soc[i]) / rate for i in idle if range_km - soc[i] >= IDLE_TOPUP_KM)
            k = math.ceil(total / length - 1e-9)
            slots, short = _idle_slots(idle, soc, free_at, b, k, rate, range_km)
            while short and k < len(idle):
                k += 1
                slots, short = _idle_slots(idle, soc, free_at, b, k, rate, range_km)
        else:
            k = max(0, max_chargers - at_layover)
            slots, _ = _idle_slots(idle, soc, free_at, b, k, rate, range_km)
        for bus, start, m in slots:
            m = _fit(busy, shared_cap, start, start + m, suffix=False)
            if m <= 0:
                continue
            if busy is not None:
                busy.append((start, start + m))
            before = soc[bus]
            soc[bus] = min(range_km, soc[bus] + m * rate)
            events.append(ChargeEvent(bus, start, start + m, soc[bus] - before, before, soc[bus], "idle"))
        by_band.append(at_layover + min(k, len(slots)))
    # 夜、最後の便のあと駅の端から車庫へ回送する分が残っているか
    end_km = [x - depot_km / 2 for x in soc]
    blow = [min(a, e) for a, e in zip(blow, end_km, strict=True)]
    low = min(blow, default=range_km)
    deps.sort(key=lambda d: d[1])
    events.sort(key=lambda e: (e.start_min, e.bus))
    return RoutePlan(low >= 0, bands, tuple(deps), low, tuple(km), max(by_band, default=0), tuple(by_band),
                     depot_km, max_chargers, tuple(events), tuple(blow), tuple(end_km), offset_min)


def schedule_route(cycle_km: float, bands: list[Band], buses: int, station_charge_min: float = 5.0,
                   range_km: float = RANGE_KM, max_headway: float = MAX_HEADWAY,
                   band_demand: list[float] | None = None, max_chargers: int | None = None,
                   depot_km: float = 0.0, offset_min: float = 0.0,
                   shared_busy: list[tuple[float, float]] | None = None, shared_cap: int | None = None,
                   charger_kw: float | None = None) -> RoutePlan:
    """路線の 1 日の時刻表と電池の計算。電池が足りなければ、需要の少ない時間帯から台数を減らす。
    max_chargers: 駅の端でこの路線が使ってよい充電器の数（None なら上限なし）。depot_km: 1 台・1 日の車庫との回送。
    charger_kw: 充電器 1 基の出力（None なら実行時のデリー版 CHARGER_KW。感度分析が書きかえるので実行時に読む。日本版 tsh.jp_ops は 50 kW を渡し、電池を kWh で数える）。"""
    cur = tuple(bands)
    demand = band_demand if band_demand is not None else [b.buses / max(b.cycle_min, 1) for b in bands]
    sh = (shared_busy, shared_cap, charger_kw)
    plan = _simulate(cycle_km, cur, buses, station_charge_min, range_km, max_chargers, depot_km, offset_min, *sh)
    while not plan.ok:
        lo = [math.ceil(b.cycle_min / max_headway) for b in cur]
        can = [i for i, b in enumerate(cur) if b.buses > lo[i]]
        if not can:
            return plan
        i = min(can, key=lambda j: demand[j] / cur[j].buses)     # 1 台あたりの需要が最も小さい時間帯から
        cur = cur[:i] + (replace(cur[i], buses=cur[i].buses - 1),) + cur[i + 1:]
        plan = _simulate(cycle_km, cur, buses, station_charge_min, range_km, max_chargers, depot_km, offset_min, *sh)
    return plan
