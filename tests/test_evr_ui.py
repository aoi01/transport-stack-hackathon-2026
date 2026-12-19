"""docs/evr のアプリをヘッドレスのブラウザで開く試験（Node と Playwright があるときだけ動く）。"""
import json
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

NODE = shutil.which("node")
HERE = Path(__file__).resolve().parent
APP = HERE.parent / "docs" / "evr"


def _has_playwright() -> bool:
    if NODE is None:
        return False
    return subprocess.run([NODE, "-e", "require('playwright')"], capture_output=True, cwd=HERE).returncode == 0


pytestmark = pytest.mark.skipif(not _has_playwright(), reason="node か playwright がない")


@pytest.fixture(scope="module")
def ui(tmp_path_factory):
    # 作りものの町だけを載せた写しを作って開く（横浜のデータの有無に左右されないように）
    site = tmp_path_factory.mktemp("site")
    for name in ("index.html", "app.js", "app.css", "charts.js", "sim.js"):
        shutil.copy(APP / name, site / name)
    shutil.copytree(APP / "vendor", site / "vendor")
    (site / "data").mkdir()
    shutil.copy(APP / "data" / "sample.js", site / "data" / "sample.js")
    (site / "cities.js").write_text('window.EVR_CITIES = [{ key: "sample", name: "sample", file: "data/sample.js" }];', encoding="utf-8")
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = subprocess.Popen([sys.executable, "-m", "http.server", str(port), "--bind", "127.0.0.1"], cwd=site,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        time.sleep(0.8)
        out = subprocess.run([NODE, str(HERE / "evr_ui_check.js"), f"http://127.0.0.1:{port}/index.html"],
                             capture_output=True, text=True, timeout=180, cwd=HERE)
        assert out.stdout, out.stderr[-2000:]
        return json.loads(out.stdout)
    finally:
        server.terminate()


def test_page_opens_without_errors(ui):
    assert "fatal" not in ui, ui.get("fatal")
    assert ui["errors"] == []
    assert ui["missing"] == []
    assert "試験市交通局" in ui["city"]
    assert ui["tiles"] == 8 and ui["routeRows"] == 3 and ui["mapLines"] >= 1


def test_changing_conditions_changes_the_numbers(ui):
    assert ui["changed"]
    assert ui["lead"] != ui["leadBigBattery"]            # 電池を 500 kWh にすると置き換えられる車が増える
    assert ui["hash"] == "#overview"


def test_route_screen_shows_charts_and_search(ui):
    assert ui["noHit"] == 0
    assert ui["routeCharts"] == 2 and ui["blockRows"] >= 1
    assert ui["socTableRows"] > 5 and ui["tip"]


def test_depot_screen_shows_load_and_terminal_candidates(ui):
    assert ui["depotRows"] == 1 and ui["loadChart"] == 1
    assert ui["sites"] >= 1 and ui["terminalChosen"] == 1


def test_fields_are_filled_and_narrow_screens_do_not_overflow(ui):
    assert ui["fields"] >= 25
    assert ui["narrow"][0] <= ui["narrow"][1]
