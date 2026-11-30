"""tsh.common.connect の資源の設定（Colab のような小さい環境で絞れること）。"""
from __future__ import annotations

from datetime import date

import pytest

from tsh import common as C


def _setting(con, name: str) -> str:
    return str(con.execute(f"SELECT current_setting('{name}')").fetchone()[0])


def test_connect_defaults_unchanged(monkeypatch):
    monkeypatch.delenv("TSH_DUCKDB_THREADS", raising=False)
    monkeypatch.delenv("TSH_DUCKDB_MEMORY", raising=False)
    assert C.duckdb_resources() == (16, "20GB")


def test_connect_reads_environment(monkeypatch):
    monkeypatch.setenv("TSH_DUCKDB_THREADS", "2")
    monkeypatch.setenv("TSH_DUCKDB_MEMORY", "8GB")
    con = C.connect()
    assert _setting(con, "threads") == "2"
    # DuckDB は 8GB を GiB で表示する（7.4 GiB）
    assert _setting(con, "memory_limit") == "7.4 GiB"


def test_period_defaults(monkeypatch):
    monkeypatch.delenv("TSH_TRAIN", raising=False)
    monkeypatch.delenv("TSH_TEST", raising=False)
    train, test = C.periods()
    assert (train[0], train[-1], len(train)) == (date(2026, 10, 1), date(2026, 10, 24), 24)
    assert (test[0], test[-1], len(test)) == (date(2026, 10, 25), date(2026, 10, 31), 7)


def test_period_from_environment(monkeypatch):
    monkeypatch.setenv("TSH_TRAIN", "2026-10-18:2026-10-24")
    monkeypatch.setenv("TSH_TEST", "2026-10-25:2026-10-31")
    train, test = C.periods()
    assert len(train) == 7 and train[0] == date(2026, 10, 18)
    assert len(test) == 7 and test[-1] == date(2026, 10, 31)


@pytest.mark.parametrize("train, test", [
    ("2026-10-24:2026-10-18", "2026-10-25:2026-10-31"),   # 逆順
    ("2026-10-18:2026-10-25", "2026-10-25:2026-10-31"),   # 学習と検証が重なる
    ("2026-10-18", "2026-10-25:2026-10-31"),              # 形が違う
])
def test_period_rejects_bad_values(monkeypatch, train, test):
    monkeypatch.setenv("TSH_TRAIN", train)
    monkeypatch.setenv("TSH_TEST", test)
    with pytest.raises(ValueError):
        C.periods()


@pytest.mark.parametrize("threads, memory", [("0", "8GB"), ("abc", "8GB"), ("2", "lots"), ("2", "8GB; DROP")])
def test_connect_rejects_bad_values(monkeypatch, threads, memory):
    monkeypatch.setenv("TSH_DUCKDB_THREADS", threads)
    monkeypatch.setenv("TSH_DUCKDB_MEMORY", memory)
    with pytest.raises(ValueError):
        C.duckdb_resources()
