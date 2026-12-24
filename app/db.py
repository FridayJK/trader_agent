"""SQLite 持久层：预测台账、维度分数、反馈、权重快照与回测结果。"""
from __future__ import annotations

import json
import os
import sqlite3
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
DB_PATH = Path(os.environ.get("MERIDIAN_DB_PATH") or (DATA_DIR / "equity.db")).expanduser()

SCHEMA = """
PRAGMA journal_mode=WAL;

CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT
);

CREATE TABLE IF NOT EXISTS stocks (
    code TEXT PRIMARY KEY,
    name TEXT,
    exchange TEXT,
    industry TEXT,
    peer_group TEXT,
    macro_sensitivity REAL,
    price REAL,
    change_pct REAL,
    pe_ttm REAL,
    pb REAL,
    market_cap REAL,
    float_mcap REAL,
    turnover_pct REAL,
    amount REAL,
    quote_payload TEXT,
    updated_at TEXT
);

CREATE TABLE IF NOT EXISTS bars (
    code TEXT NOT NULL,
    date TEXT NOT NULL,
    open REAL, high REAL, low REAL, close REAL,
    volume REAL, amount REAL, turnover REAL,
    PRIMARY KEY (code, date)
);

CREATE TABLE IF NOT EXISTS benchmark_bars (
    symbol TEXT NOT NULL,
    date TEXT NOT NULL,
    open REAL, high REAL, low REAL, close REAL, volume REAL,
    PRIMARY KEY (symbol, date)
);

CREATE TABLE IF NOT EXISTS fund_flows (
    code TEXT NOT NULL,
    date TEXT NOT NULL,
    super_net REAL, large_net REAL, medium_net REAL, small_net REAL,
    main_net REAL, total_amount REAL, main_net_pct REAL,
    PRIMARY KEY (code, date)
);

CREATE TABLE IF NOT EXISTS financials (
    code TEXT NOT NULL,
    report_date TEXT NOT NULL,
    notice_date TEXT,
    report_name TEXT,
    payload TEXT,
    PRIMARY KEY (code, report_date)
);

CREATE TABLE IF NOT EXISTS forecasts (
    code TEXT PRIMARY KEY,
    payload TEXT,
    fetched_at TEXT
);

CREATE TABLE IF NOT EXISTS announcements (
    id TEXT PRIMARY KEY,
    code TEXT NOT NULL,
    date TEXT,
    title TEXT,
    url TEXT,
    category TEXT,
    sentiment REAL,
    importance REAL
);
CREATE INDEX IF NOT EXISTS idx_ann_code_date ON announcements(code, date);

CREATE TABLE IF NOT EXISTS macro_observations (
    series TEXT NOT NULL,
    date TEXT NOT NULL,
    value REAL,
    extra TEXT,
    PRIMARY KEY (series, date)
);

CREATE TABLE IF NOT EXISTS policy_events (
    id TEXT PRIMARY KEY,
    date TEXT,
    title TEXT,
    summary TEXT,
    stance REAL,
    strength REAL,
    industries TEXT,
    source_url TEXT,
    source_name TEXT
);

CREATE TABLE IF NOT EXISTS dimension_scores (
    code TEXT NOT NULL,
    as_of TEXT NOT NULL,
    horizon TEXT NOT NULL,
    dimension TEXT NOT NULL,
    score REAL,
    confidence REAL,
    payload TEXT,
    PRIMARY KEY (code, as_of, horizon, dimension)
);

CREATE TABLE IF NOT EXISTS predictions (
    id TEXT PRIMARY KEY,
    code TEXT NOT NULL,
    as_of TEXT NOT NULL,
    horizon TEXT NOT NULL,
    benchmark TEXT,
    composite REAL,
    probability REAL,
    label TEXT,
    confidence REAL,
    confidence_label TEXT,
    expected_low REAL,
    expected_high REAL,
    status TEXT,
    source TEXT,
    review_at TEXT,
    model_version TEXT,
    payload TEXT,
    created_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_pred_code_h ON predictions(code, horizon);
CREATE INDEX IF NOT EXISTS idx_pred_asof ON predictions(as_of, horizon);

CREATE TABLE IF NOT EXISTS outcomes (
    prediction_id TEXT PRIMARY KEY,
    end_date TEXT,
    realized_return REAL,
    benchmark_return REAL,
    excess_return REAL,
    hit INTEGER,
    brier REAL,
    evaluated_at TEXT,
    payload TEXT
);

CREATE TABLE IF NOT EXISTS weight_snapshots (
    as_of TEXT NOT NULL,
    horizon TEXT NOT NULL,
    payload TEXT,
    created_at TEXT,
    PRIMARY KEY (as_of, horizon)
);

CREATE TABLE IF NOT EXISTS skill_cards (
    dimension TEXT NOT NULL,
    version TEXT NOT NULL,
    payload TEXT,
    updated_at TEXT,
    PRIMARY KEY (dimension, version)
);

CREATE TABLE IF NOT EXISTS feedback (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT,
    reviewer TEXT,
    target_type TEXT,
    target_id TEXT,
    dimension TEXT,
    rating TEXT,
    error_type TEXT,
    comment TEXT,
    suggested_change TEXT,
    status TEXT DEFAULT 'pending',
    resolution TEXT,
    resolved_at TEXT
);

CREATE TABLE IF NOT EXISTS backtest_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT,
    model_version TEXT,
    payload TEXT
);
"""


def get_conn(db_path: str | Path | None = None) -> sqlite3.Connection:
    path = Path(db_path) if db_path else DB_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=30, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)
    conn.commit()


def meta_set(conn: sqlite3.Connection, key: str, value) -> None:
    if not isinstance(value, str):
        value = json.dumps(value, ensure_ascii=False)
    conn.execute(
        "INSERT INTO meta(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (key, value),
    )


def meta_get(conn: sqlite3.Connection, key: str, default=None):
    row = conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
    if row is None:
        return default
    raw = row["value"]
    try:
        return json.loads(raw)
    except (TypeError, ValueError):
        return raw


def rows_to_dicts(rows) -> list[dict]:
    return [dict(r) for r in rows]
