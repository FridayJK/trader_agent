"""从 SQLite 读入一次评估所需的全部点时数据，并构造特征缓存。"""
from __future__ import annotations

import json
import sqlite3

import pandas as pd

from .dimensions import build_industry_features, build_macro_context
from .indicators import add_indicators
from ..universe import peer_group_map


def _load_bars(conn: sqlite3.Connection, table: str, key_col: str) -> dict[str, pd.DataFrame]:
    df = pd.read_sql_query(f"SELECT * FROM {table}", conn)
    out = {}
    for k, g in df.groupby(key_col):
        g = g.sort_values("date").reset_index(drop=True)
        out[str(k)] = g
    return out


def load_context(conn: sqlite3.Connection) -> dict:
    stocks = [dict(r) for r in conn.execute("SELECT * FROM stocks ORDER BY code").fetchall()]
    bars = _load_bars(conn, "bars", "code")
    feats = {c: add_indicators(b) for c, b in bars.items()}
    flows = _load_bars(conn, "fund_flows", "code")
    benchmark = pd.read_sql_query("SELECT * FROM benchmark_bars ORDER BY date", conn)
    benchmark["date"] = benchmark["date"].astype(str).str[:10]
    calendar = sorted(benchmark["date"].unique().tolist())
    benchmark = benchmark.sort_values("date").reset_index(drop=True)

    groups = build_industry_features(feats, benchmark, peer_group_map(stocks))

    forecasts, financials, announcements = {}, {}, {}
    for r in conn.execute("SELECT code, payload FROM forecasts").fetchall():
        try:
            forecasts[r["code"]] = json.loads(r["payload"])
        except Exception:  # noqa: BLE001
            forecasts[r["code"]] = None
    for r in conn.execute("SELECT * FROM financials ORDER BY code, report_date DESC").fetchall():
        d = dict(r)
        try:
            d["payload"] = json.loads(d["payload"])
        except Exception:  # noqa: BLE001
            d["payload"] = {}
        financials.setdefault(d["code"], []).append(d)
    for r in conn.execute("SELECT * FROM announcements ORDER BY date DESC").fetchall():
        announcements.setdefault(r["code"], []).append(dict(r))

    macro_obs = [dict(r) for r in conn.execute("SELECT series, date, value, extra FROM macro_observations").fetchall()]
    macro_ctx = build_macro_context(macro_obs)
    policy_events = []
    for r in conn.execute("SELECT * FROM policy_events ORDER BY date DESC").fetchall():
        d = dict(r)
        try:
            d["industries"] = json.loads(d["industries"]) if isinstance(d["industries"], str) else d["industries"]
        except Exception:  # noqa: BLE001
            d["industries"] = ["*"]
        policy_events.append(d)

    quotes = {s["code"]: {"price": s.get("price"), "pe_ttm": s.get("pe_ttm"), "pb": s.get("pb")} for s in stocks}
    as_of = calendar[-1] if calendar else ""

    return {
        "stocks": stocks, "stock_by_code": {s["code"]: s for s in stocks},
        "bars": bars, "feats": feats, "flows": flows, "benchmark": benchmark, "calendar": calendar,
        "groups": groups, "macro_ctx": macro_ctx, "policy_events": policy_events,
        "forecasts": forecasts, "financials": financials, "announcements": announcements,
        "quotes": quotes, "as_of": as_of,
        "positions": {c: {d: i for i, d in enumerate(f["date"].astype(str).tolist())} for c, f in feats.items()},
    }
