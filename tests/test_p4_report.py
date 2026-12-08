import pandas as pd

from tsh import p4_report as R


def _feat(station: str, buses: int, new: float) -> dict:
    return {"properties": {"station": station, "buses_peak": buses, "new_people": new}}


def test_stations_table_counts_routes_and_keeps_stations_without_routes():
    st = pd.DataFrame({"stop_id": ["1", "2", "3"], "stop_name": ["A", "B", "C"], "stop_lat": [0.0] * 3,
                       "stop_lon": [0.0] * 3, "demand": [100.0, 300.0, 50.0], "bus_departures": [1, 2, 3]})
    feats = [_feat("A", 2, 10.4), _feat("A", 3, 5.0), _feat("B", 1, 7.0)]
    out = R.stations_table(st, feats, [{"station": "C", "reason": "no road"}])
    assert len(out) == 3
    a = out.set_index("stop_name")
    assert a.loc["A", "routes"] == 2 and a.loc["A", "buses"] == 5 and a.loc["A", "new_people_sum_of_routes"] == 15
    assert a.loc["C", "routes"] == 0 and a.loc["C", "buses"] == 0 and a.loc["C", "reason_no_route"] == "no road"
    assert pd.isna(a.loc["B", "reason_no_route"])
    assert out.stop_name.tolist() == ["A", "B", "C"]          # 路線の多い順、同じなら需要の多い順


def test_stations_table_with_no_routes_at_all():
    st = pd.DataFrame({"stop_id": ["1"], "stop_name": ["A"], "stop_lat": [0.0], "stop_lon": [0.0],
                       "demand": [1.0], "bus_departures": [0]})
    out = R.stations_table(st, [], [{"station": "A", "reason": "x"}])
    assert out.routes.tolist() == [0] and out.reason_no_route.tolist() == ["x"]


def test_hhmm_never_shows_60_minutes():
    from tsh.p4_report import _hhmm
    assert _hhmm(8 * 60 + 59.6) == "09:00"
    assert _hhmm(21 * 60 + 59.5) == "22:00"
    assert _hhmm(6 * 60 + 15.6) == "06:16"
    assert _hhmm(360) == "06:00"
