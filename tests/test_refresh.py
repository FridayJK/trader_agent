"""Backend checks for the manual “refresh judgement” task.

These tests use a temporary SQLite copy and replace network fetching / the
expensive full rebuild with small fakes. They only verify the decisions:
which scope fetches what, and whether the new-trading-day fallback happens.
"""
from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

import app.db as db
import app.refresh as refresh
from app.db import meta_get


ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def isolated_db(tmp_path, monkeypatch):
    target = tmp_path / "equity.db"
    source = sqlite3.connect(ROOT / "data" / "equity.db")
    try:
        dest = sqlite3.connect(target)
        try:
            source.backup(dest)
        finally:
            dest.close()
    finally:
        source.close()
    monkeypatch.setattr(db, "DB_PATH", target)
    conn = db.get_conn()
    try:
        conn.execute("DELETE FROM meta WHERE key='last_refresh'")
        conn.commit()
    finally:
        conn.close()
    return target


def _first_stock():
    conn = db.get_conn()
    try:
        row = conn.execute("SELECT code, name FROM stocks ORDER BY code LIMIT 1").fetchone()
        return row["code"], row["name"]
    finally:
        conn.close()


def test_single_stock_same_day_rewrites_only_that_stock_and_rebuilds(isolated_db, monkeypatch):
    code, name = _first_stock()
    conn = db.get_conn()
    as_of = meta_get(conn, "as_of")
    n = conn.execute("SELECT COUNT(*) FROM stocks").fetchone()[0]
    conn.close()
    seen = {}
    progress = []

    def fake_fetch(stock):
        seen["fetched"] = stock["code"]
        return {"kline": [{"date": as_of}]}

    def fake_write(conn, stock, bundle, fetched_at):
        seen["written"] = stock["code"]
        return as_of

    def fake_rebuild(progress=None):
        if progress:
            progress("[pipeline] loading context ...")
        seen["rebuilt"] = True
        return {"as_of": as_of, "n_stocks": n}

    monkeypatch.setattr(refresh, "fetch_stock_bundle", fake_fetch)
    monkeypatch.setattr(refresh, "write_stock_bundle", fake_write)
    monkeypatch.setattr(refresh.pipeline, "rebuild_all", fake_rebuild)
    monkeypatch.setattr(refresh, "sync_all", lambda **kwargs: pytest.fail("同一天不应同步全部股票"))

    result = refresh.refresh_stock(progress.append, code)

    assert seen["fetched"] == code and seen["written"] == code and seen["rebuilt"] is True
    assert result["scope"] == "stock"
    assert result["auto_expanded"] is False
    assert result["updated_scope"] == "stock"
    assert result["as_of"] == as_of and result["n_stocks"] == n
    assert result["code"] == code and result["name"] == name
    assert any("开始重新计算" in line for line in progress)
    conn = db.get_conn()
    recorded = meta_get(conn, "last_refresh")
    conn.close()
    assert recorded["scope"] == "stock" and recorded["code"] == code and recorded["auto_expanded"] is False


def test_single_stock_new_trading_day_automatically_syncs_all(isolated_db, monkeypatch):
    code, name = _first_stock()
    progress = []
    seen = {"sync": 0, "rebuilt": 0}
    new_as_of = "2099-01-01"

    monkeypatch.setattr(
        refresh, "fetch_stock_bundle",
        lambda stock: {"kline": [{"date": new_as_of}]},
    )

    def fake_sync(log=None, **kwargs):
        seen["sync"] += 1
        if log:
            log("[sync] 拉取腾讯实时快照 ...")
            log(f"[sync] done. as_of={new_as_of}, elapsed=1.2s, macro_errors=0")
        return {"as_of": new_as_of, "elapsed_sec": 1.2, "macro_errors": []}

    def fake_rebuild(progress=None):
        seen["rebuilt"] += 1
        if progress:
            progress("[pipeline] loading context ...")
        return {"as_of": new_as_of, "n_stocks": 16}

    monkeypatch.setattr(refresh, "sync_all", fake_sync)
    monkeypatch.setattr(refresh.pipeline, "rebuild_all", fake_rebuild)
    monkeypatch.setattr(refresh, "write_stock_bundle", lambda *a, **kw: pytest.fail("新交易日不能只写单只股票"))

    result = refresh.refresh_stock(progress.append, code)

    assert seen["sync"] == 1 and seen["rebuilt"] == 1
    assert result["scope"] == "stock"
    assert result["auto_expanded"] is True
    assert result["updated_scope"] == "all"
    assert result["as_of"] == new_as_of
    assert any("自动改为刷新全部股票" in line for line in progress)
    assert "已同步全部" in result["message"]


def test_refresh_all_syncs_everything_then_rebuilds_all(isolated_db, monkeypatch):
    progress = []
    seen = {"sync": 0, "rebuild": 0}

    def fake_sync(log=None, **kwargs):
        seen["sync"] += 1
        if log:
            log("[sync] 拉取腾讯实时快照 ...")
            log("[sync] done. as_of=2099-01-01, elapsed=2.0s, macro_errors=0")
        return {"as_of": "2099-01-01"}

    def fake_rebuild(progress=None):
        seen["rebuild"] += 1
        if progress:
            progress("[pipeline] building live predictions ...")
        return {"as_of": "2099-01-01", "n_stocks": 16}

    monkeypatch.setattr(refresh, "sync_all", fake_sync)
    monkeypatch.setattr(refresh.pipeline, "rebuild_all", fake_rebuild)

    result = refresh.refresh_all(progress.append)

    assert seen == {"sync": 1, "rebuild": 1}
    assert result["scope"] == "all"
    assert result["auto_expanded"] is False
    assert result["as_of"] == "2099-01-01"
    assert "全部 16 只股票" in result["message"]
    assert any("最新资料已取回" in line for line in progress)
    assert any("正在生成三个预测期限的当前预测" in line for line in progress)
    conn = db.get_conn()
    recorded = meta_get(conn, "last_refresh")
    conn.close()
    assert recorded["scope"] == "all" and recorded["auto_expanded"] is False
