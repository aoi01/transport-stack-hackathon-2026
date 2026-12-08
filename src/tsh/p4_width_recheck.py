"""問題4: 衛星写真の道幅点検（tsh.p4_width_check、前の計画の路線で 102 点）を、今の本番の路線に当て直す。

新しい写真は取らない。すでに判定した点のうち、本番の路線の線から TOL_M 以内にある点を「本番の路線が通る点」とみなし、
本番の路線ごとに、狭い（< 10 m）と判定された点を通るかどうかを数える。

python -m tsh.p4_width_recheck → results/p4/width_check/production_recheck.csv（点ごと）,
                                 production_routes.csv（路線ごと）, production_summary.json

注意: 点は前の計画の路線の上で選んだもので、本番の路線から無作為に選んだ標本ではない。本番の路線のうち
点の近くを通らない部分は、まだ写真で確かめていない。
"""
from __future__ import annotations

import json
import sys

import numpy as np
import pandas as pd

from . import common as C

RES = C.RESULTS / "p4"
WIDTH = RES / "width_check"
TOL_M = 12.0          # 点と路線の線の距離がこれ以下なら、その路線が点を通るとみなす（道の中心線の誤差と車線の幅）
LAT0 = 28.63          # デリーの緯度（経度 1 度の長さを決める）
M_PER_DEG_LAT = 110_540.0
M_PER_DEG_LON = 111_320.0 * float(np.cos(np.radians(LAT0)))


def to_xy(lon, lat) -> np.ndarray:
    """経度・緯度を、デリー付近で使える平面の m に（点と線の距離だけに使う。12 m の判定には十分な精度）。"""
    return np.column_stack([np.asarray(lon, float) * M_PER_DEG_LON, np.asarray(lat, float) * M_PER_DEG_LAT])


def point_line_distance(points: np.ndarray, line: np.ndarray) -> np.ndarray:
    """平面上の点（n×2）それぞれから折れ線（m×2、m ≥ 2）までの最短距離（m）。"""
    if len(line) < 2:
        raise ValueError("折れ線には 2 点以上が要る")
    a, b = line[:-1], line[1:]
    ab = b - a
    l2 = (ab ** 2).sum(axis=1)
    l2 = np.where(l2 == 0, 1e-12, l2)
    t = np.clip(((points[:, None, :] - a[None]) * ab[None]).sum(axis=2) / l2[None], 0.0, 1.0)
    near = a[None] + t[..., None] * ab[None]
    return np.sqrt(((near - points[:, None, :]) ** 2).sum(axis=2)).min(axis=1)


def recheck(routes: dict, points: pd.DataFrame, tol_m: float = TOL_M) -> tuple[pd.DataFrame, pd.DataFrame, dict]:
    """routes: feeder_routes.geojson（LineString）、points: width_check.csv（id, lat, lon, reason, judgement）。
    戻り値: 点ごとの表（本番の路線が通る点だけ）、路線ごとの表（全路線）、集計。"""
    p_xy = to_xy(points.lon, points.lat)
    names, dist = [], []
    for f in routes["features"]:
        if f["geometry"]["type"] != "LineString":
            raise ValueError(f"LineString 以外の路線: {f['properties'].get('route')}")
        c = np.asarray(f["geometry"]["coordinates"], float)
        names.append(f["properties"]["route"])
        dist.append(point_line_distance(p_xy, to_xy(c[:, 0], c[:, 1])))
    d = np.vstack(dist) if dist else np.zeros((0, len(points)))
    on = d <= tol_m                                   # 路線 × 点

    pts = points.copy()
    pts["production_routes"] = [";".join(n for n, hit in zip(names, on[:, j]) if hit) for j in range(len(points))]
    pts["distance_m"] = d.min(axis=0).round(1) if len(names) else np.nan
    pts = pts[on.any(axis=0)].reset_index(drop=True)

    props = pd.DataFrame([f["properties"] for f in routes["features"]])
    judg = points.judgement.to_numpy()
    per = pd.DataFrame({"route": names})
    for k in ("wide", "borderline", "narrow", "not_visible"):
        per[f"points_{k}"] = (on & (judg == k)[None]).sum(axis=1)
    per["narrow_point_ids"] = [";".join(points.id[on[i] & (judg == "narrow")]) for i in range(len(names))]
    per = per.merge(props[["route", "station", "new_people", "buses_peak", "length_km"]], on="route", how="left")
    per["width_status"] = np.select(
        [per.points_narrow > 0, per.points_borderline > 0, per.points_wide > 0],
        ["narrow spot found", "borderline spot found", "checked points wide"], "not checked")

    visible = pts[pts.judgement != "not_visible"]
    flagged = per[per.points_narrow > 0]
    total_new = int(props.new_people.sum())
    summary = {
        "tolerance_m": tol_m,
        "points_judged": int(len(points)),
        "points_on_production_routes": int(len(pts)),
        "judgement_on_production_routes": {k: int(v) for k, v in pts.judgement.value_counts().items()},
        "visible_share_%": {k: round(100 * float((visible.judgement == k).mean()), 1)
                            for k in ("wide", "borderline", "narrow")} if len(visible) else {},
        "routes": int(len(per)),
        "routes_with_a_checked_point": int((per.width_status != "not checked").sum()),
        "routes_with_narrow_spot": int(len(flagged)),
        "routes_with_narrow_spot_names": flagged.route.tolist(),
        "people_newly_served_total": total_new,
        "people_newly_served_on_flagged_routes": int(flagged.new_people.sum()),
        "people_newly_served_on_flagged_routes_%": round(100 * flagged.new_people.sum() / total_new, 1) if total_new else 0.0,
        "buses_on_flagged_routes": int(flagged.buses_peak.sum()),
        "note": "Points were sampled on an earlier plan's routes, not at random on the production routes. "
                "new_people is each route's own share of the newly served (the routes' values add up to the total), "
                "so dropping the flagged routes without re-planning loses at most this many people; "
                f"re-planning with their {int(flagged.buses_peak.sum())} buses would win some back.",
    }
    return pts, per, summary


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    routes = json.loads((RES / "feeder_routes.geojson").read_text(encoding="utf-8"))
    points = pd.read_csv(WIDTH / "width_check.csv")
    pts, per, summary = recheck(routes, points)
    pts.to_csv(WIDTH / "production_recheck.csv", index=False)
    per.to_csv(WIDTH / "production_routes.csv", index=False)
    (WIDTH / "production_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
