import numpy as np
import pandas as pd
import pytest

from tsh import p4_uncovered as U


def test_assign_layers_first_match_wins_and_rest_is_last():
    un = np.array([True, True, True, False, True])
    t = np.array([True, False, False, True, False])
    f = np.zeros(5, bool)
    masks = [t, np.array([True, True, False, False, False]), f, f, np.array([False, False, True, False, False])]
    out = U.assign_layers(un, masks)
    assert list(out) == ["1_chosen", "2_candidate_not_chosen", "5_only_narrow_roads", "", "6_no_road_in_data"]


def test_assign_layers_rejects_wrong_number_of_masks():
    with pytest.raises(ValueError):
        U.assign_layers(np.ones(2, bool), [np.ones(2, bool)])


def test_summarize_shares_add_up():
    df = pd.DataFrame({"layer": ["1_chosen", "5_only_narrow_roads", "5_only_narrow_roads"],
                       "pop": [100.0, 200.0, 100.0], "metro_km": [1.0, 3.0, 8.0],
                       "road_reason": [None, "osm_minor", "osm_minor"],
                       "road_highway": [None, "residential", "tertiary"]})
    s = U.summarize(df)
    assert s["unserved_in_delhi"] == 400
    assert s["layers"]["1_chosen"]["share_%"] == 25.0
    assert s["layers"]["5_only_narrow_roads"]["people"] == 300
    assert sum(v["share_%"] for v in s["layers"].values()) == pytest.approx(100)
    assert s["narrow_by_reason"] == {"osm_minor": 300}
    assert s["layers"]["2_candidate_not_chosen"]["cells"] == 0
