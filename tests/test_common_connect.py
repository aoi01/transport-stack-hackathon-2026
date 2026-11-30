"""tsh.common.connect の資源の設定（Colab のような小さい環境で絞れること）。"""
from __future__ import annotations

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


@pytest.mark.parametrize("threads, memory", [("0", "8GB"), ("abc", "8GB"), ("2", "lots"), ("2", "8GB; DROP")])
def test_connect_rejects_bad_values(monkeypatch, threads, memory):
    monkeypatch.setenv("TSH_DUCKDB_THREADS", threads)
    monkeypatch.setenv("TSH_DUCKDB_MEMORY", memory)
    with pytest.raises(ValueError):
        C.duckdb_resources()
