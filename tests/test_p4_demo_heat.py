import pandas as pd
import pytest

from tsh import p4_demo as D
from tsh import p4_uncovered as U


def test_heat_grid_sums_people_and_picks_largest_layer():
    x0, y0 = 700_000.0, 3_170_000.0          # デリー付近（UTM 43N）
    cells = pd.DataFrame({
        "layer": [U.LAYERS[0], U.LAYERS[4], U.LAYERS[4], U.LAYERS[1], U.LAYERS[5]],
        "pop": [100.0, 80.0, 50.0, 10.0, 0.0],
        "x": [x0 + 50, x0 + 150, x0 + 250, x0 + 600, x0 + 50],
        "y": [y0 + 50, y0 + 50, y0 + 350, y0 + 50, y0 + 50],
    })
    h = D.heat_grid(cells, size_m=500)
    assert h["size_m"] == 500 and len(h["layers"]) == len(U.LAYERS)
    rows = sorted(h["cells"], key=lambda r: r[1])          # 経度の順 = 西のマスが先
    assert [r[2] for r in rows] == [230, 10]              # 人のいないマスの行（pop 0）は数えない
    assert rows[0][3] == 4 and rows[1][3] == 1            # 130 人の段 ⑤ が 100 人の ① より多い
    assert 28 < rows[0][0] < 29 and 77 < rows[0][1] < 78


def test_heat_grid_rejects_bad_size():
    with pytest.raises(ValueError):
        D.heat_grid(pd.DataFrame(columns=["layer", "pop", "x", "y"]), size_m=0)
