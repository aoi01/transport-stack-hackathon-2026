"""東京都と横浜市・川崎市を同じ物差しでふるい分ける（駅フィーダーを置く効果の大きい所を探す）。

横浜市の詳しい計算（tsh.jp_plan、道のり・坂・路線・運行）を東京都全体でそのまま回すのは重いので、
まず同じ式を「直線距離・250 m メッシュの中心」で当て、市区町村と駅の順位を出す（スクリーニング）。

1. 人口: 2020 年国勢調査 250 m メッシュ（年齢別）。島しょ部は除く。
2. バスが遠い: メッシュの中心から既存のバス停（P11-22。東京・神奈川・埼玉。デマンドだけの停留所は除く）まで直線で 300 m 超。
   横浜市では、直線 300 m 超の人は道のり 300 m 超の人の約 0.39 倍だった（483,113 / 1,235,696）。順位づけには直線のまま使う。
3. 駅: S12（2024 年度の乗降客数）。各メッシュは直線でいちばん近い駅（5 km 以内）へ向かうとする。
4. 需要（tsh.jp_demand と同じ式）: 発生 G = Σ 年齢別人口 × 外出率 × トリップ数。駅ごとに ρ_s = 0.5 × 乗降客数 / Σ G
   （市区町村をまたいで 1 つの係数。全体の平均の 3 倍で頭打ち）。横浜市の当てはめで距離の減衰はとても弱かったので、
   ここでは減衰なし（λ = ∞）とする。
5. フィーダーの利用の見込み（人/日）= Σ（バスが遠いメッシュ）ρ_s × G × b(d)。b(d) は駅までの距離ごとのバスの割合
   （大都市交通センサス、首都圏）。

出力: results/jp/screen_municipality.csv、results/jp/screen_station.csv、results/jp/screen_summary.json
"""
from __future__ import annotations

import json
import zipfile
from pathlib import Path

import numpy as np
import pandas as pd

from . import jp_data as D
from . import jp_demand as DM

TOKYO = D.JP / "tokyo"
OUT = D.ROOT / "results" / "jp"
MESH_CODES = ("5339", "5239", "5439", "5338")
P11_FILES = ("P11-22_13_GML.zip", "P11-22_14_GML.zip", "P11-22_11_GML.zip")
FAR_M = 300.0
STRAIGHT_TO_ROAD = 1_235_696 / 483_113     # 横浜市で、道のり 300 m 超の人 / 直線 300 m 超の人


def _unzip(p: Path) -> Path:
    d = p.with_suffix("")
    if not d.exists():
        zipfile.ZipFile(p).extractall(d)
    return d


def _raw(fn: str) -> Path:
    for base in (TOKYO, D.RAW):
        if (base / fn).exists():
            return base / fn
    raise FileNotFoundError(fn)


def areas():
    """対象の市区町村（東京都の島しょ部を除く全域、横浜市の区、川崎市の区）。行: pref, city, name, geometry。"""
    import geopandas as gpd
    rows = []
    for fn, pref in (("N03-20260101_13_GML.zip", "東京都"), ("N03-20260101_14_GML.zip", "神奈川県")):
        g = gpd.read_file(next(_unzip(_raw(fn)).rglob("*.geojson")))
        if pref == "東京都":
            g = g[g["N03_003"].fillna("") != "島嶼部"].copy()      # 郡の列に「島嶼部」と入る（大島支庁など）
            g = g[~g["N03_004"].isin(["大島町", "利島村", "新島村", "神津島村", "三宅村", "御蔵島村",
                                      "八丈町", "青ヶ島村", "小笠原村"])]
            g["name"] = g["N03_004"]
        else:
            g = g[g["N03_004"].isin(["横浜市", "川崎市"])].copy()
            g["name"] = g["N03_004"] + g["N03_005"]
        g["pref"], g["city"] = pref, g["N03_004"]
        rows.append(g.dissolve("name").reset_index()[["pref", "city", "name", "geometry"]])
    a = pd.concat(rows, ignore_index=True)
    return gpd.GeoDataFrame(a, geometry="geometry", crs=D.CRS_LL)


def mesh(area) -> pd.DataFrame:
    from shapely import points
    rows = []
    for c in MESH_CODES:
        z = _unzip(_raw(f"estat_T001142_{c}.zip"))
        f = next(z.glob("*.txt"))
        d = pd.read_csv(f, encoding="cp932", skiprows=[1], dtype=str)
        rows.append(d[["KEY_CODE", "T001142001", *D.AGE_COLS]])
    d = pd.concat(rows).drop_duplicates("KEY_CODE")
    d["pop"] = pd.to_numeric(d["T001142001"], errors="coerce").fillna(0.0)
    for col, name in D.AGE_COLS.items():
        d[name] = pd.to_numeric(d[col], errors="coerce").fillna(0.0)
    d = d[d["pop"] > 0]
    b = np.array([D.mesh250_bounds(k) for k in d["KEY_CODE"]])
    d["lon"], d["lat"] = (b[:, 0] + b[:, 2]) / 2, (b[:, 1] + b[:, 3]) / 2
    inside = area.contains(points(d["lon"].to_numpy(), d["lat"].to_numpy()))
    return d[inside].rename(columns={"KEY_CODE": "mesh"}).reset_index(drop=True)


def bus_stops(area) -> pd.DataFrame:
    from shapely import points
    out = []
    for fn in P11_FILES:
        xml = next(_unzip(_raw(fn)).rglob("P11-22_*.xml"))
        pts, _, feats, tail = D._ksj_xml(xml)
        for e in feats:
            if tail(e) != "BusStop":
                continue
            lon = lat = np.nan
            cls = []
            for ch in e:
                t = tail(ch)
                if t == "loc":
                    lon, lat = pts.get(D._href(ch), (np.nan, np.nan))
                elif t == "bri":
                    cls += [int(x.text) for x in ch if tail(x) == "brt" and x.text]
            if not (cls and set(cls) <= {4}):
                out.append((lon, lat))
    d = pd.DataFrame(out, columns=["lon", "lat"]).dropna()
    keep = area.buffer(0.02).contains(points(d["lon"].to_numpy(), d["lat"].to_numpy()))
    return d[keep].reset_index(drop=True)


def _xy(lon, lat):
    from pyproj import Transformer
    t = Transformer.from_crs(D.CRS_LL, D.CRS_M, always_xy=True)
    return np.column_stack(t.transform(np.asarray(lon), np.asarray(lat)))


def run() -> dict:
    from scipy.spatial import cKDTree
    from shapely import points
    A = areas()
    area = A.union_all()
    m = mesh(area)
    stops = bus_stops(area)
    st = D.stations(area.buffer(0.03))
    st = st[st["riders"] > 0].reset_index(drop=True)
    pm = _xy(m["lon"], m["lat"])
    d_bus = cKDTree(_xy(stops["lon"], stops["lat"])).query(pm)[0]
    d_st, k_st = cKDTree(_xy(st["lon"], st["lat"])).query(pm)
    # 市区町村
    which = np.full(len(m), -1)
    pts = points(m["lon"].to_numpy(), m["lat"].to_numpy())
    for i, geom in enumerate(A.geometry):
        which[geom.contains(pts)] = i
    m = m.assign(area=which, d_bus=d_bus, d_st=d_st, st=k_st)
    m = m[m["area"] >= 0].reset_index(drop=True)
    m["G"] = DM.gen_rate_by_mesh(m)
    ok = m["d_st"] <= DM.MAX_STATION_M
    sumG = np.bincount(m.loc[ok, "st"], weights=m.loc[ok, "G"], minlength=len(st))
    rho = np.where(sumG > 0, DM.HOME_SHARE * st["riders"].to_numpy() / np.maximum(sumG, 1e-9), 0.0)
    mean = DM.HOME_SHARE * st["riders"].sum() / max(sumG.sum(), 1e-9)
    rho_c = np.minimum(rho, DM.RATE_CAP * mean)
    m["U"] = np.where(ok, rho_c[m["st"]] * m["G"], 0.0)
    m["b"] = DM.bus_share(m["d_st"].to_numpy())
    far = m["d_bus"] > FAR_M
    m["far"] = far
    m["pot"] = np.where(far & ok, m["U"] * m["b"], 0.0)
    m["far_1500"] = far & (m["d_st"] > 1500)

    g = m.groupby("area")
    t = pd.DataFrame({
        "pop": g["pop"].sum(),
        "far300_straight": g.apply(lambda x: x.loc[x["far"], "pop"].sum()),
        "far300_and_station_1500m+": g.apply(lambda x: x.loc[x["far_1500"], "pop"].sum()),
        "elderly65_far": g.apply(lambda x: x.loc[x["far"], "age65p"].sum()),
        "feeder_potential_per_day": g["pot"].sum(),
        "area_km2": g.size() * 0.0625,
    })
    t["far_share"] = t["far300_straight"] / t["pop"]
    t["far300_road_est"] = t["far300_straight"] * STRAIGHT_TO_ROAD
    t["potential_per_10k_far"] = t["feeder_potential_per_day"] / np.maximum(t["far300_straight"], 1) * 1e4
    t.insert(0, "name", A["name"].to_numpy()[t.index])
    t.insert(0, "pref", A["pref"].to_numpy()[t.index])
    t = t.sort_values("feeder_potential_per_day", ascending=False).reset_index(drop=True)

    s = m[far & ok].groupby("st").agg(far_pop=("pop", "sum"), potential=("pot", "sum"),
                                     far_1500=("far_1500", lambda x: m.loc[x.index, "pop"][x].sum()),
                                     d_med=("d_st", "median"))
    s["station"] = st["name"].to_numpy()[s.index]
    s["lines"] = st["lines"].to_numpy()[s.index]
    s["riders_s12"] = st["riders"].to_numpy()[s.index]
    s["lon"], s["lat"] = st["lon"].to_numpy()[s.index], st["lat"].to_numpy()[s.index]
    # 駅のある市区町村（最も遠い人が多いメッシュの市区町村）
    s["area_name"] = m[far & ok].groupby("st").apply(lambda x: A["name"].iloc[int(x["area"].mode().iloc[0])])
    s = s.sort_values("potential", ascending=False).reset_index(drop=True)

    OUT.mkdir(parents=True, exist_ok=True)
    t.round(4).to_csv(OUT / "screen_municipality.csv", index=False)
    s.round(4).to_csv(OUT / "screen_station.csv", index=False)
    tok = t[t["pref"] == "東京都"]
    yok = t[t["name"].str.startswith("横浜市")]
    kaw = t[t["name"].str.startswith("川崎市")]
    summ = {"method": __doc__.split("\n\n")[1].strip(),
            "n_mesh": int(len(m)), "n_bus_stops": int(len(stops)), "n_stations": int(len(st)),
            "straight_to_road": round(STRAIGHT_TO_ROAD, 3),
            "groups": {k: {"pop": float(v["pop"].sum()), "far300_straight": float(v["far300_straight"].sum()),
                           "far_share": float(v["far300_straight"].sum() / v["pop"].sum()),
                           "potential_per_day": float(v["feeder_potential_per_day"].sum()),
                           "potential_per_10k_far": float(v["feeder_potential_per_day"].sum()
                                                          / max(v["far300_straight"].sum(), 1) * 1e4)}
                       for k, v in (("東京都（区部）", tok[tok["name"].str.endswith("区")]),
                                    ("東京都（多摩）", tok[~tok["name"].str.endswith("区")]),
                                    ("横浜市", yok), ("川崎市", kaw))}}
    (OUT / "screen_summary.json").write_text(json.dumps(summ, ensure_ascii=False, indent=1))
    return {"summary": summ, "municipality": t, "station": s, "mesh": m}


if __name__ == "__main__" and "road" not in __import__("sys").argv:
    r = run()
    print(json.dumps(r["summary"]["groups"], ensure_ascii=False, indent=1))
    pd.set_option("display.width", 220)
    print(r["municipality"].head(25).to_string())
    print(r["station"].head(30)[["station", "area_name", "lines", "riders_s12", "far_pop", "far_1500", "potential", "d_med"]].to_string())


# ---------------------------------------------------------------- 道のり版（横浜市 v2 と同じ式）

N13_FILES = ("N13-24_5339_GEOJSON.zip", "N13-24_5239_GEOJSON.zip", "N13-24_5338_GEOJSON.zip")


def n13(area):
    import geopandas as gpd
    parts = []
    for fn in N13_FILES:
        try:
            z = _unzip(_raw(fn))
        except FileNotFoundError:
            continue
        g = gpd.read_file(next(z.rglob("*.geojson")), bbox=tuple(area.buffer(0.01).bounds))
        if len(g):
            parts.append(g.to_crs(D.CRS_LL))
    g = pd.concat(parts, ignore_index=True)
    g = gpd.GeoDataFrame(g, geometry="geometry", crs=D.CRS_LL)
    g = g[g.intersects(area.buffer(0.01))]
    return g[["N13_004", "geometry"]].explode(index_parts=False).reset_index(drop=True)


def screen_region(region: str, cities, cbd: str, n_boot: int = 100) -> tuple[pd.DataFrame, pd.DataFrame, dict]:
    """region の歩く網（N13）で、駅ごと・市区町村ごとの「バスが遠い人」と「全員にフィーダーを出したときの利用者」を出す。
    利用者 = Σ（既存のバス停から道のり 300 m 超の節点）U_case × min(1, k_case × b(駅までの道のり))。
    U は tsh.jp_demand.build（年齢別の発生、距離の減衰を乗降客数に合わせる、3 ケース）そのもの。
    低いケースの「歩くより早い人だけ」の絞り込みは路線が決まらないと計算できないので、ここでは入れない（上限の見込み）。"""
    import time
    import geopandas as gpd
    from . import jp_access as A
    from . import jp_plan as JP
    t0 = time.time()
    area = cities.union_all()
    m = mesh(area)
    stops = bus_stops(area)
    st = D.stations(area.buffer(0.03))
    st = st[st["riders"] > 0].reset_index(drop=True)
    walk = A.WalkNet.from_n13(n13(area.buffer(0.01)))
    walk.set_elevation()
    pop, mesh_of = A.allocate_population(walk, m)
    inside = gpd.GeoSeries(gpd.points_from_xy(walk.lon, walk.lat), crs=D.CRS_LL)
    city = gpd.sjoin(gpd.GeoDataFrame(geometry=inside), cities[["name", "geometry"]], how="left",
                     predicate="within")
    city = city[~city.index.duplicated()]["name"].reindex(range(walk.n)).to_numpy()
    pop = np.where(pd.notna(city), pop, 0.0)
    acc = A.access(walk, stops.assign(name="", operator=""))
    mats = JP._mats(walk)
    DM.CBD_NAME = cbd
    dem = DM.build(walk, mats, st, m, pop, mesh_of, n_boot=n_boot)
    age65 = (m["age65p"] / m["pop"].replace(0, np.nan)).fillna(0).to_numpy()
    p65 = pop * np.where(mesh_of >= 0, age65[np.maximum(mesh_of, 0)], 0.0)
    s, dst, dflat = dem.station, dem.d_station, dem.d_station_flat
    ok = s >= 0
    far = {"far300": acc["flat"] > 300, "far400": acc["flat"] > 400,
           "far300_slope": acc["slope"] > 300, "far400_slope": acc["slope"] > 400}
    f = far["far300"] & ok
    rid = {}
    for c in DM.CASES:
        rid[c.name] = np.where(f, dem.U[c.name] * np.minimum(1.0, c.k_bus * DM.bus_share(np.nan_to_num(dst, nan=1e9))), 0.0)
    gr = np.abs(walk.grade())
    n_st = len(st)
    S = pd.DataFrame({"station": st["name"], "lines": st["lines"], "riders_s12": st["riders"],
                      "lon": st["lon"].round(5), "lat": st["lat"].round(5)})
    for k, v in far.items():
        S[k] = np.bincount(s[v & ok], weights=pop[v & ok], minlength=n_st)
    S["far300_share_65p"] = np.bincount(s[f], weights=p65[f], minlength=n_st) / np.maximum(S["far300"], 1e-9)
    S["far300_median_station_m"] = pd.Series(dflat[f]).groupby(s[f]).median().reindex(range(n_st)).to_numpy()
    eu = walk.u
    ef = f[eu]
    S["far300_mean_grade_pct"] = (pd.Series((gr * walk.length)[ef]).groupby(s[eu][ef]).sum()
                                  / pd.Series(walk.length[ef]).groupby(s[eu][ef]).sum()).reindex(range(n_st)).to_numpy() * 100
    for c in DM.CASES:
        S[f"riders_{c.name}"] = np.bincount(s[f], weights=rid[c.name][f], minlength=n_st)
    S["riders_mid_per_1000_far"] = S["riders_mid"] / np.maximum(S["far300"], 1) * 1000
    # いちばん遠い人が多い市区町村
    S["city"] = pd.Series(city[f]).groupby(s[f]).agg(lambda x: x.value_counts().index[0] if x.notna().any() else None
                                                    ).reindex(range(n_st)).to_numpy()
    S = S[S["far300"] > 0].sort_values("riders_mid", ascending=False).reset_index(drop=True)
    C = pd.DataFrame({"pop": pd.Series(pop).groupby(city).sum()})
    for k, v in far.items():
        C[k] = pd.Series(pop[v]).groupby(city[v]).sum()
    C["far300_share"] = C["far300"] / C["pop"]
    C["far300_share_65p"] = pd.Series(p65[f]).groupby(city[f]).sum() / C["far300"]
    for c in DM.CASES:
        C[f"riders_{c.name}"] = pd.Series(rid[c.name][f]).groupby(city[f]).sum()
    C["riders_mid_per_1000_far"] = C["riders_mid"] / C["far300"] * 1000
    C = C.fillna(0).sort_values("riders_mid", ascending=False).reset_index(names="city")
    info = {"region": region, "nodes": int(walk.n), "population": float(pop.sum()), "bus_stops": int(acc["n_stops_used"]),
            "stations": int(n_st), "far300": float(pop[far["far300"]].sum()), "far300_slope": float(pop[far["far300_slope"]].sum()),
            "riders": {c.name: float(rid[c.name].sum()) for c in DM.CASES}, "demand_fit": dem.fit,
            "dem5a_share": walk.dem_stats, "minutes": round((time.time() - t0) / 60, 1)}
    info["riders_mid_per_1000_far"] = info["riders"]["mid"] / max(info["far300"], 1) * 1000
    return S, C, info


def run_road() -> dict:
    A_ = areas()
    tokyo = A_[A_["pref"] == "東京都"].reset_index(drop=True)
    yoko = A_[A_["name"].str.startswith("横浜市")].reset_index(drop=True)
    out = {}
    for region, cities, cbd, fn in (("横浜市", yoko, "横浜", "yokohama"), ("東京都（島しょ部を除く）", tokyo, "東京", "tokyo")):
        S, C, info = screen_region(region, cities, cbd)
        if fn == "tokyo":
            S.round(4).to_csv(OUT / "tokyo_screen.csv", index=False)
            C.round(4).to_csv(OUT / "tokyo_by_city.csv", index=False)
        else:
            S.round(4).to_csv(OUT / "yokohama_screen.csv", index=False)
            C.round(4).to_csv(OUT / "yokohama_by_ward.csv", index=False)
        out[fn] = info
        print(json.dumps(info, ensure_ascii=False, default=float)[:800], flush=True)
    (OUT / "screen_road_summary.json").write_text(json.dumps(out, ensure_ascii=False, indent=1, default=float))
    return out
if __name__ == "__main__" and "road" in __import__("sys").argv:
    run_road()
    write_demo()


def write_demo() -> None:
    """デモの「東京と比較」タブ用の docs/jp/screen.js（駅と区市町村の集計だけ）。"""
    t = pd.read_csv(OUT / "tokyo_screen.csv").assign(region="東京都")
    y = pd.read_csv(OUT / "yokohama_screen.csv").assign(region="横浜市")
    s = pd.concat([t, y]).sort_values("riders_mid", ascending=False)
    s = s[s["riders_mid"] >= 50]
    st = [{"station": r.station, "region": r.region, "city": None if pd.isna(r.city) else r.city,
           "lon": round(float(r.lon), 5), "lat": round(float(r.lat), 5), "far": round(float(r.far300)),
           "low": round(float(r.riders_low)), "mid": round(float(r.riders_mid)), "high": round(float(r.riders_high)),
           "per1000": round(float(r.riders_mid_per_1000_far), 1)} for r in s.itertuples()]
    tc = pd.read_csv(OUT / "tokyo_by_city.csv")
    cities = [{"city": r.city, "far": round(float(r.far300)), "share": round(float(r.far300_share), 4),
               "mid": round(float(r.riders_mid)), "per1000": round(float(r.riders_mid_per_1000_far), 1)}
              for r in tc.itertuples()]
    yc = pd.read_csv(OUT / "yokohama_by_ward.csv")
    ku = tc["city"].astype(str).str.endswith("区")
    groups = []
    for name, d in (("横浜市", yc), ("東京 23 区", tc[ku]), ("東京 多摩（市町村）", tc[~ku])):
        far, mid = float(d["far300"].sum()), float(d["riders_mid"].sum())
        groups.append({"name": name, "far": round(far), "mid": round(mid), "per1000": round(mid / far * 1000, 1)})
    note = ("計算: 歩く道は国土数値情報 N13 の道のり、既存のバス停は P11（東京・神奈川・埼玉、デマンドだけの停留所は除く）、"
            "人口は 2020 年国勢調査 250 m メッシュ、駅は S12（2024 年度の乗降客数）。需要は横浜市 v2 と同じ式"
            "（年齢別の発生、乗降客数に合わせた駅ごとの係数と距離の減衰、駅までの距離ごとのバスの割合）。"
            "見込みはバスが遠い人の全員に停留所があるときの上限で、路線の形・待ち時間・台数は入っていない。"
            "50 台の横浜の案（25 路線）では、同じ式で 1 日 3,243 人だった。")
    data = {"stations": st, "cities": cities, "groups": groups, "note": note}
    (D.ROOT / "docs" / "jp" / "screen.js").write_text(
        "window.JP_SCREEN = " + json.dumps(data, ensure_ascii=False, separators=(",", ":")) + ";\n", encoding="utf-8")
