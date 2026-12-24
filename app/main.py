"""MDW-EF · 多维研判台 API + 静态网页。"""
from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from fastapi import Body, Depends, FastAPI, HTTPException, Query
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .config import (
    APP_NAME, BACKTEST_DIMS, BENCHMARK, DATA_SOURCES, DIMENSIONS, DIMENSION_BY_ID, HORIZON_DAYS,
    HORIZONS, MODEL_VERSION, PRIOR_WEIGHTS, UNIVERSE,
)
from .data.providers import now_iso
from .db import get_conn, meta_get
from .engine.indicators import add_indicators
from .jobs import get_job, start_job, active_job
from .universe import ensure_universe
from .watchlist import normalize_stock_code, search_candidates

BASE_DIR = Path(__file__).resolve().parent.parent
WEB_DIR = BASE_DIR / "web"
app = FastAPI(title=APP_NAME, version=MODEL_VERSION, docs_url="/api/docs")

if WEB_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(WEB_DIR)), name="static")


@app.middleware("http")
async def no_store_local_assets(request, call_next):
    """本地研究终端没有 CDN 或构建指纹；禁止缓存，避免浏览器继续执行旧版 JS。"""
    response = await call_next(request)
    path = request.url.path
    if path.startswith(("/static/", "/api/")) or path in ("/", "/favicon.svg"):
        response.headers["Cache-Control"] = "no-store"
    return response


def _conn():
    conn = get_conn()
    try:
        yield conn
    finally:
        conn.close()


def _loads(s):
    if s is None:
        return None
    try:
        return json.loads(s)
    except Exception:  # noqa: BLE001
        return None


def _clean(x):
    if isinstance(x, float) and not math.isfinite(x):
        return None
    return x


def _clean_list(series) -> list:
    out = []
    for v in series:
        if v is None:
            out.append(None)
        else:
            try:
                fv = float(v)
                out.append(round(fv, 3) if math.isfinite(fv) else None)
            except (TypeError, ValueError):
                out.append(None)
    return out


def _brief_prediction(row) -> dict:
    d = dict(row)
    payload = _loads(d.get("payload")) or {}
    return {
        "id": d.get("id"), "code": d.get("code"), "name": d.get("name") or payload.get("name"),
        "industry": d.get("industry") or payload.get("industry"),
        "as_of": d.get("as_of"), "horizon": d.get("horizon"),
        "composite": d.get("composite"), "label": d.get("label"),
        "probability": d.get("probability"), "confidence": d.get("confidence"),
        "confidence_label": d.get("confidence_label"), "status": d.get("status"),
        "source": d.get("source"), "review_at": d.get("review_at"),
        "summary": payload.get("summary"),
        "outcome": None if d.get("outcome_id") is None and d.get("excess_return") is None else {
            "realized_return": d.get("realized_return"), "benchmark_return": d.get("benchmark_return"),
            "excess_return": d.get("excess_return"), "hit": d.get("hit"), "brier": d.get("brier"),
            "end_date": d.get("outcome_end_date"),
        },
    }


def _outcome_payload(row):
    if row is None:
        return None
    d = dict(row)
    return {
        "end_date": d.get("end_date"), "realized_return": d.get("realized_return"),
        "benchmark_return": d.get("benchmark_return"), "excess_return": d.get("excess_return"),
        "hit": d.get("hit"), "brier": d.get("brier"), "evaluated_at": d.get("evaluated_at"),
    }


# ---------------------------------------------------------------------------
# meta / health
# ---------------------------------------------------------------------------
@app.get("/api/health")
def health():
    p = BASE_DIR / "data" / "equity.db"
    return {"status": "ok" if p.exists() else "missing_db", "db": str(p)}


@app.get("/api/meta")
def meta(conn=Depends(_conn)):
    ensure_universe(conn)
    keys = ["as_of", "last_sync_at", "sync_log", "last_build_at", "last_refresh"]
    meta_data = {k: meta_get(conn, k) for k in keys}
    n_stock = conn.execute("SELECT COUNT(*) FROM stocks").fetchone()[0]
    n_pred = conn.execute("SELECT COUNT(*) FROM predictions").fetchone()[0]
    universe = [dict(r) for r in conn.execute(
        "SELECT code,name,industry,peer_group FROM stocks ORDER BY code"
    ).fetchall()]
    dims = [{
        "id": d["id"], "name": d["name"], "short": d["short"], "color": d["color"],
        "frequency": d["frequency"], "freq_code": d["freq_code"], "kind": d["kind"],
        "question": d["question"], "description": d["description"],
        "horizon_focus": d["horizon_focus"], "backtest": d["id"] in BACKTEST_DIMS,
    } for d in DIMENSIONS]
    return {
        "app_name": APP_NAME, "model_version": MODEL_VERSION, "as_of": meta_data.get("as_of"),
        "last_sync_at": meta_data.get("last_sync_at"), "last_build_at": meta_data.get("last_build_at"),
        "last_refresh": meta_data.get("last_refresh"),
        "sync_log": meta_data.get("sync_log"), "stocks": n_stock, "predictions": n_pred,
        "universe": universe,
        "active_job": active_job(),
        "dimensions": dims, "horizons": HORIZONS, "benchmark": BENCHMARK,
        "data_sources": DATA_SOURCES, "prior_weights": PRIOR_WEIGHTS,
        "disclaimer": "研究框架输出，不构成投资建议；不自动交易。回测不代表未来表现。",
    }


# ---------------------------------------------------------------------------
# overview
# ---------------------------------------------------------------------------
@app.get("/api/overview")
def overview(horizon: str = Query("20D"), conn=Depends(_conn)):
    if horizon not in HORIZON_DAYS:
        raise HTTPException(400, "无效的预测期")
    as_of = meta_get(conn, "as_of")
    if not as_of:
        raise HTTPException(503, "数据库尚未构建，请先运行数据同步与模型构建")
    q = """
        SELECT p.*, s.name AS stock_name, s.industry, s.price, s.change_pct, s.pe_ttm, s.pb,
               s.market_cap, s.turnover_pct, s.amount
        FROM predictions p JOIN stocks s ON s.code = p.code
        WHERE p.as_of=? AND p.horizon=? AND p.source='live'
        ORDER BY p.composite DESC
    """
    rows = [dict(r) for r in conn.execute(q, (as_of, horizon)).fetchall()]
    stocks = []
    for i, r in enumerate(rows, 1):
        p = _loads(r["payload"]) or {}
        top = sorted([(x["dimension"], x.get("short"), x.get("contribution", 0)) for x in p.get("dimensions", [])
                      if x.get("kind") == "direction"], key=lambda x: -x[2])[:2]
        stocks.append({
            "rank": i, "code": r["code"], "name": r.get("stock_name"), "industry": r.get("industry"),
            "price": r.get("price"), "change_pct": r.get("change_pct"), "pe_ttm": r.get("pe_ttm"),
            "pb": r.get("pb"), "market_cap": r.get("market_cap"), "turnover_pct": r.get("turnover_pct"),
            "composite": r.get("composite"), "label": r.get("label"), "probability": r.get("probability"),
            "confidence": r.get("confidence"), "confidence_label": r.get("confidence_label"),
            "prediction_id": r.get("id"), "expected_low": r.get("expected_low"), "expected_high": r.get("expected_high"),
            "top_contributors": top, "summary": p.get("summary"),
            "risk_budget": (p.get("risk") or {}).get("risk_budget"),
            "risk_level": (p.get("risk") or {}).get("risk_level"),
        })
    # stats
    label_counts = {}
    for s in stocks:
        label_counts[s["label"]] = label_counts.get(s["label"], 0) + 1
    avg_conf = round(float(np.mean([s["confidence"] for s in stocks if s["confidence"] is not None])), 3) if stocks else None
    probs = [s["probability"] for s in stocks if s["probability"] is not None]
    stats = {
        "n_stocks": len(stocks),
        "bullish": sum(1 for s in stocks if s["label"] in ("强多", "偏多")),
        "neutral": label_counts.get("中性", 0),
        "bearish": sum(1 for s in stocks if s["label"] in ("强空", "偏空")),
        "avg_confidence": avg_conf,
        "median_probability": round(float(np.median(probs)), 4) if probs else None,
        "label_counts": label_counts,
        "open_predictions": conn.execute("SELECT COUNT(*) FROM predictions WHERE source='live' AND status='open'").fetchone()[0],
        "closed_predictions": conn.execute("SELECT COUNT(*) FROM predictions WHERE status='closed'").fetchone()[0],
    }
    # dimension summary from live predictions
    wrow = conn.execute("SELECT payload FROM weight_snapshots WHERE as_of=? AND horizon=?", (as_of, horizon)).fetchone()
    ws = _loads(wrow["payload"]) if wrow else {}
    wmap = {r["dimension"]: r for r in (ws.get("rows") or [])}
    agg: dict[str, dict] = {}
    for r in rows:
        p = _loads(r["payload"]) or {}
        for x in p.get("dimensions", []):
            if x.get("kind") != "direction":
                continue
            d = x["dimension"]
            a = agg.setdefault(d, {"scores": [], "confs": [], "contrib": [], "weights": []})
            a["scores"].append(float(x.get("score") or 0))
            a["confs"].append(float(x.get("confidence") or 0))
            a["contrib"].append(float(x.get("contribution") or 0))
            a["weights"].append(float(x.get("weight") or 0))
    dim_summary = []
    for d in DIMENSIONS:
        if d["kind"] != "direction":
            continue
        a = agg.get(d["id"])
        if not a:
            continue
        dim_summary.append({
            "id": d["id"], "name": d["name"], "short": d["short"], "color": d["color"],
            "score_mean": round(float(np.mean(a["scores"])), 3),
            "confidence_mean": round(float(np.mean(a["confs"])), 3),
            "contribution_mean": round(float(np.mean(a["contrib"])), 4),
            "weight_mean": round(float(np.mean(a["weights"])), 4),
            "backtested": d["id"] in BACKTEST_DIMS,
        })
    dim_summary.sort(key=lambda x: -abs(x["contribution_mean"]))

    # market snapshot
    b = pd.read_sql_query("SELECT date, close FROM benchmark_bars ORDER BY date", conn)
    b["close"] = pd.to_numeric(b["close"], errors="coerce")
    market = {}
    if len(b) >= 2:
        market = {
            "name": BENCHMARK["name"], "code": BENCHMARK["code"],
            "date": str(b["date"].iloc[-1]),
            "close": round(float(b["close"].iloc[-1]), 2),
            "change_pct": round(float((b["close"].iloc[-1] / b["close"].iloc[-2] - 1) * 100), 2),
            "ret20_pct": round(float((b["close"].iloc[-1] / b["close"].iloc[-21] - 1) * 100), 2) if len(b) > 20 else None,
            "ret60_pct": round(float((b["close"].iloc[-1] / b["close"].iloc[-61] - 1) * 100), 2) if len(b) > 60 else None,
        }
    regime = ws.get("regime") or {}
    # recent ledger: latest live + latest closed replay
    rec = []
    for r in conn.execute("""
        SELECT p.*, s.name, s.industry, s.price, o.realized_return, o.benchmark_return, o.excess_return,
               o.hit, o.brier, o.end_date AS outcome_end_date, o.end_date AS outcome_id
        FROM predictions p JOIN stocks s ON s.code=p.code LEFT JOIN outcomes o ON o.prediction_id=p.id
        WHERE p.as_of=? AND p.horizon=? AND p.source='live'
        ORDER BY ABS(p.composite) DESC LIMIT 4
    """, (as_of, horizon)).fetchall():
        rec.append(_brief_prediction(r))
    for r in conn.execute("""
        SELECT p.*, s.name, s.industry, s.price, o.realized_return, o.benchmark_return, o.excess_return,
               o.hit, o.brier, o.end_date AS outcome_end_date, o.end_date AS outcome_id
        FROM predictions p JOIN stocks s ON s.code=p.code LEFT JOIN outcomes o ON o.prediction_id=p.id
        WHERE p.horizon=? AND p.source='replay'
        ORDER BY p.as_of DESC, ABS(p.composite) DESC LIMIT 6
    """, (horizon,)).fetchall():
        rec.append(_brief_prediction(r))
    return {
        "as_of": as_of, "horizon": horizon, "stats": stats, "stocks": stocks,
        "dimension_summary": dim_summary, "market": market, "regime": regime,
        "recent": rec, "weight_snapshot": {"regime": regime, "d10_summary": ws.get("d10_summary"),
                                              "partial": True},
    }


# ---------------------------------------------------------------------------
# stock detail
# ---------------------------------------------------------------------------
class WatchlistAdd(BaseModel):
    code: str


class RefreshIn(BaseModel):
    scope: str
    code: str | None = None


@app.get("/api/watchlist/search")
def watchlist_search(q: str = Query(""), conn=Depends(_conn)):
    q = q.strip()
    if not q:
        return {"items": []}
    try:
        items = search_candidates(q, conn)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(502, f"股票搜索暂时不可用：{exc}")
    return {"items": items}


@app.post("/api/watchlist", status_code=202)
def watchlist_add(body: WatchlistAdd, conn=Depends(_conn)):
    try:
        code = normalize_stock_code(body.code)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    if conn.execute("SELECT 1 FROM stocks WHERE code=?", (code,)).fetchone():
        raise HTTPException(409, f"{code} 已在自选池中")
    from .watchlist import add_stock
    try:
        job_id = start_job("add_stock", lambda progress: add_stock(progress, code), {"code": code})
    except RuntimeError as exc:
        raise HTTPException(409, str(exc))
    return {"job_id": job_id, "status": "running", "code": code}


@app.delete("/api/watchlist/{code}")
def watchlist_remove(code: str, conn=Depends(_conn)):
    try:
        code = normalize_stock_code(code)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    row = conn.execute("SELECT name FROM stocks WHERE code=?", (code,)).fetchone()
    if not row:
        raise HTTPException(404, "该股票不在自选池中")
    total = conn.execute("SELECT COUNT(*) FROM stocks").fetchone()[0]
    if total <= 1:
        raise HTTPException(400, "至少保留一只自选股；请先添加新的股票后再删除最后一只")
    from .watchlist import remove_stock
    try:
        job_id = start_job("remove_stock", lambda progress: remove_stock(progress, code),
                           {"code": code, "name": row["name"]})
    except RuntimeError as exc:
        raise HTTPException(409, str(exc))
    return {"job_id": job_id, "status": "running", "code": code, "name": row["name"]}


@app.post("/api/refresh", status_code=202)
def refresh_start(body: RefreshIn, conn=Depends(_conn)):
    """手动刷新研判：全部股票，或指定一只股票。"""
    scope = (body.scope or "").strip().lower()
    if scope not in ("all", "stock"):
        raise HTTPException(400, "刷新范围只能是“全部标的”或“指定个股”")
    code = None
    name = None
    if scope == "stock":
        if not (body.code or "").strip():
            raise HTTPException(400, "指定个股刷新需要提供 6 位股票代码")
        try:
            code = normalize_stock_code(body.code)
        except ValueError as exc:
            raise HTTPException(400, str(exc))
        row = conn.execute("SELECT name FROM stocks WHERE code=?", (code,)).fetchone()
        if not row:
            raise HTTPException(404, "该股票不在自选池中")
        name = row["name"]
    else:
        if conn.execute("SELECT COUNT(*) FROM stocks").fetchone()[0] <= 0:
            raise HTTPException(400, "自选池为空，请先添加股票")

    from .refresh import refresh_all, refresh_stock
    try:
        if scope == "all":
            job_id = start_job("refresh_all", lambda progress: refresh_all(progress), {"scope": "all"})
        else:
            job_id = start_job("refresh_stock", lambda progress: refresh_stock(progress, code),
                               {"scope": "stock", "code": code, "name": name})
    except RuntimeError as exc:
        raise HTTPException(409, str(exc))
    return {"job_id": job_id, "status": "running", "scope": scope, "code": code, "name": name}


@app.get("/api/jobs/{job_id}")
def job_status(job_id: str):
    job = get_job(job_id)
    if not job:
        raise HTTPException(404, "任务不存在（服务可能已重启）")
    return job


@app.get("/api/stocks/{code}")
def stock_detail(code: str, horizon: str = Query("20D"), conn=Depends(_conn)):
    if horizon not in HORIZON_DAYS:
        raise HTTPException(400, "无效的预测期")
    srow = conn.execute("SELECT * FROM stocks WHERE code=?", (code,)).fetchone()
    if not srow:
        raise HTTPException(404, "未知标的")
    stock = dict(srow)
    as_of = meta_get(conn, "as_of")
    prow = conn.execute(
        "SELECT * FROM predictions WHERE code=? AND horizon=? AND source='live' ORDER BY as_of DESC LIMIT 1",
        (code, horizon),
    ).fetchone()
    if not prow:
        raise HTTPException(404, "该标的暂无预测")
    p = dict(prow)
    payload = _loads(p["payload"]) or {}
    outcome = conn.execute("SELECT * FROM outcomes WHERE prediction_id=?", (p["id"],)).fetchone()

    b = pd.read_sql_query("SELECT * FROM bars WHERE code=? ORDER BY date", conn, params=(code,))
    f = add_indicators(b)
    tailn = 200
    ft = f.tail(tailn).reset_index(drop=True)
    chart = {
        "dates": ft["date"].tolist(),
        "kline": [[_clean(x) for x in row] for row in ft[["open", "close", "low", "high"]].values.tolist()],
        "volume": _clean_list(ft["volume"]),
        "amount": _clean_list(ft["amount"]),
        "turnover": _clean_list(ft["turnover"]),
        "ma5": _clean_list(ft["ma5"]), "ma20": _clean_list(ft["ma20"]), "ma60": _clean_list(ft["ma60"]),
        "dif": _clean_list(ft["macd_dif"]), "dea": _clean_list(ft["macd_dea"]),
        "macd_hist": _clean_list(ft["macd_hist"]),
        "kdj_k": _clean_list(ft["kdj_k"]), "kdj_d": _clean_list(ft["kdj_d"]), "kdj_j": _clean_list(ft["kdj_j"]),
        "rsi": _clean_list(ft["rsi"]),
    }
    # period overview
    periods = []
    for r in conn.execute(
        "SELECT id,horizon,composite,probability,label,confidence,confidence_label,expected_low,expected_high,payload "
        "FROM predictions WHERE code=? AND source='live' ORDER BY horizon", (code,)
    ).fetchall():
        small = _loads(r["payload"]) or {}
        periods.append({"horizon": r["horizon"], "prediction_id": r["id"], "score": r["composite"],
                        "probability": r["probability"], "label": r["label"], "confidence": r["confidence"],
                        "confidence_label": r["confidence_label"], "expected_low": r["expected_low"],
                        "expected_high": r["expected_high"], "summary": small.get("summary")})
    anns = []
    for r in conn.execute(
        "SELECT id,date,title,url,category,sentiment,importance FROM announcements WHERE code=? AND date<=? ORDER BY date DESC LIMIT 12",
        (code, as_of),
    ).fetchall():
        d = dict(r)
        s = d.get("sentiment") or 0
        d["tag"] = "偏多" if s > 0.05 else "偏空" if s < -0.05 else "中性"
        anns.append(d)
    # earnings / forecast from D3 metrics
    d3m = {}
    for x in payload.get("dimensions", []):
        if x.get("dimension") == "D3":
            d3m = x.get("metrics", {})
            break
    data_meta = {
        "as_of": as_of, "last_sync_at": meta_get(conn, "last_sync_at"),
        "model_version": p.get("model_version"),
    }
    return {
        "stock": {k: stock.get(k) for k in ["code", "name", "industry", "peer_group", "exchange", "price",
                                             "change_pct", "pe_ttm", "pb", "market_cap", "turnover_pct", "amount"]},
        "horizon": horizon, "as_of": p["as_of"], "prediction": payload,
        "prediction_row": {"id": p["id"], "status": p["status"], "source": p["source"], "review_at": p["review_at"],
                           "created_at": p["created_at"]},
        "outcome": _outcome_payload(outcome), "chart": chart, "periods": periods,
        "announcements": anns, "financials": d3m, "meta": data_meta,
        "weight_snapshot": _loads((conn.execute("SELECT payload FROM weight_snapshots WHERE as_of=? AND horizon=?", (p["as_of"], horizon)).fetchone() or {})["payload"] if conn.execute("SELECT payload FROM weight_snapshots WHERE as_of=? AND horizon=?", (p["as_of"], horizon)).fetchone() else None),
    }


# ---------------------------------------------------------------------------
# predictions ledger
# ---------------------------------------------------------------------------
@app.get("/api/predictions")
def predictions(
    horizon: str | None = Query(None), status: str | None = Query(None), source: str | None = Query(None),
    code: str | None = Query(None), limit: int = Query(300, ge=1, le=1000), offset: int = Query(0, ge=0),
    conn=Depends(_conn),
):
    where, args = [], []
    if horizon:
        if horizon not in HORIZON_DAYS:
            raise HTTPException(400, "无效的预测期")
        where.append("p.horizon=?"); args.append(horizon)
    if status:
        where.append("p.status=?"); args.append(status)
    if source:
        where.append("p.source=?"); args.append(source)
    if code:
        where.append("p.code=?"); args.append(code)
    wsql = ("WHERE " + " AND ".join(where)) if where else ""
    base = f"""
        SELECT p.*, s.name, s.industry, s.price, o.realized_return, o.benchmark_return, o.excess_return,
               o.hit, o.brier, o.end_date AS outcome_end_date, o.end_date AS outcome_id
        FROM predictions p JOIN stocks s ON s.code=p.code LEFT JOIN outcomes o ON o.prediction_id=p.id
        {wsql}
        ORDER BY p.as_of DESC, CASE WHEN p.source='live' THEN 0 ELSE 1 END, ABS(p.composite) DESC
        LIMIT ? OFFSET ?
    """
    rows = conn.execute(base, (*args, limit, offset)).fetchall()
    total = conn.execute(f"SELECT COUNT(*) FROM predictions p {wsql}", args).fetchone()[0]
    items = []
    for r in rows:
        b = _brief_prediction(r)
        b.update({"price": r["price"], "current_price": r["price"]})
        items.append(b)
    closed = [x for x in items if x.get("outcome")]
    return {
        "total": total, "limit": limit, "offset": offset, "items": items,
        "stats": {
            "closed_in_page": len(closed),
            "hit_rate": round(float(np.mean([1 if x["outcome"]["hit"] else 0 for x in closed])), 4) if closed else None,
            "avg_excess_pct": round(float(np.mean([float(x["outcome"]["excess_return"] or 0) * 100 for x in closed])), 2) if closed else None,
        },
    }


@app.get("/api/predictions/{prediction_id}")
def prediction_detail(prediction_id: str, conn=Depends(_conn)):
    r = conn.execute(
        "SELECT p.*, s.name AS stock_name, s.industry, s.price, s.change_pct FROM predictions p JOIN stocks s ON s.code=p.code WHERE p.id=?",
        (prediction_id,),
    ).fetchone()
    if not r:
        raise HTTPException(404, "预测不存在")
    d = dict(r)
    payload = _loads(d.get("payload")) or {}
    outcome = conn.execute("SELECT * FROM outcomes WHERE prediction_id=?", (prediction_id,)).fetchone()
    return {"id": d["id"], "code": d["code"], "name": d.get("stock_name") or payload.get("name"),
            "industry": d.get("industry"), "as_of": d["as_of"], "horizon": d["horizon"],
            "label": d["label"], "composite": d["composite"], "probability": d["probability"],
            "confidence": d["confidence"], "confidence_label": d["confidence_label"], "status": d["status"],
            "source": d["source"], "review_at": d["review_at"], "model_version": d["model_version"],
            "price": d.get("price"), "change_pct": d.get("change_pct"),
            "outcome": _outcome_payload(outcome), "payload": payload}


# ---------------------------------------------------------------------------
# dimensions / skill cards / weights
# ---------------------------------------------------------------------------
@app.get("/api/dimensions")
def dimensions(horizon: str = Query("20D"), conn=Depends(_conn)):
    if horizon not in HORIZON_DAYS:
        raise HTTPException(400, "无效的预测期")
    as_of = meta_get(conn, "as_of")
    stats = {}
    for r in conn.execute(
        "SELECT dimension, AVG(score) s, AVG(confidence) c FROM dimension_scores WHERE as_of=? AND horizon=? GROUP BY dimension",
        (as_of, horizon),
    ).fetchall():
        stats[r["dimension"]] = {"avg_score": round(float(r["s"] or 0), 3), "avg_confidence": round(float(r["c"] or 0), 3)}
    wrow = conn.execute("SELECT payload FROM weight_snapshots WHERE as_of=? AND horizon=?", (as_of, horizon)).fetchone()
    ws = _loads(wrow["payload"]) if wrow else {}
    wmap = {r["dimension"]: r for r in (ws.get("rows") or [])}
    cards = {r["dimension"]: _loads(r["payload"]) for r in conn.execute("SELECT dimension,payload FROM skill_cards ORDER BY updated_at DESC").fetchall()}
    out = []
    for d in DIMENSIONS:
        st = stats.get(d["id"], {})
        w = wmap.get(d["id"], {})
        card = cards.get(d["id"]) or {}
        out.append({
            "id": d["id"], "name": d["name"], "short": d["short"], "color": d["color"],
            "frequency": d["frequency"], "freq_code": d["freq_code"], "kind": d["kind"],
            "question": d["question"], "description": d["description"], "horizon_focus": d["horizon_focus"],
            "avg_score": st.get("avg_score"), "avg_confidence": st.get("avg_confidence"),
            "weight_mean": w.get("weight_mean"), "weight_active": w.get("active", False),
            "backtested": d["id"] in BACKTEST_DIMS, "status": card.get("status", "观察期 · 未回测"),
            "version": card.get("version", "v0.1.0"), "sub_signal_count": len(d["sub_signals"]),
        })
    return {"horizon": horizon, "as_of": as_of, "dimensions": out, "regime": ws.get("regime")}


@app.get("/api/dimensions/{dim_id}")
def dimension_detail(dim_id: str, horizon: str = Query("20D"), conn=Depends(_conn)):
    if dim_id not in DIMENSION_BY_ID:
        raise HTTPException(404, "未知维度")
    if horizon not in HORIZON_DAYS:
        raise HTTPException(400, "无效的预测期")
    as_of = meta_get(conn, "as_of")
    row = conn.execute("SELECT payload,updated_at,version FROM skill_cards WHERE dimension=? ORDER BY updated_at DESC LIMIT 1", (dim_id,)).fetchone()
    card = _loads(row["payload"]) if row else None
    st = conn.execute("SELECT AVG(score) s, AVG(confidence) c FROM dimension_scores WHERE dimension=? AND as_of=? AND horizon=?", (dim_id, as_of, horizon)).fetchone()
    wsrow = conn.execute("SELECT payload FROM weight_snapshots WHERE as_of=? AND horizon=?", (as_of, horizon)).fetchone()
    ws = _loads(wsrow["payload"]) if wsrow else {}
    w = next((x for x in (ws.get("rows") or []) if x.get("dimension") == dim_id), None)
    return {"card": card, "meta": DIMENSION_BY_ID[dim_id], "horizon": horizon, "as_of": as_of,
            "current": {"avg_score": round(float(st["s"] or 0), 3) if st else None,
                        "avg_confidence": round(float(st["c"] or 0), 3) if st else None, "weight": w}}


@app.get("/api/weights")
def weights(horizon: str = Query("20D"), conn=Depends(_conn)):
    if horizon not in HORIZON_DAYS:
        raise HTTPException(400, "无效的预测期")
    row = conn.execute("SELECT payload,created_at FROM weight_snapshots WHERE horizon=? ORDER BY as_of DESC LIMIT 1", (horizon,)).fetchone()
    if not row:
        raise HTTPException(404, "暂无权重快照")
    payload = _loads(row["payload"]) or {}
    return payload


# ---------------------------------------------------------------------------
# backtest / feedback
# ---------------------------------------------------------------------------
@app.get("/api/backtest")
def backtest(horizon: str | None = Query(None), conn=Depends(_conn)):
    row = conn.execute("SELECT * FROM backtest_runs ORDER BY id DESC LIMIT 1").fetchone()
    if not row:
        raise HTTPException(404, "暂无回测结果")
    payload = _loads(row["payload"]) or {}
    out = {"created_at": row["created_at"], "model_version": row["model_version"],
           "eval_start": payload.get("eval_start"), "notes": payload.get("notes", [])}
    if horizon:
        if horizon not in HORIZON_DAYS:
            raise HTTPException(400, "无效的预测期")
        out.update(payload.get("horizons", {}).get(horizon, {}))
    else:
        out["horizons"] = payload.get("horizons", {})
    return out


class FeedbackIn(BaseModel):
    target_type: str = Field(default="prediction")
    target_id: str = ""
    rating: str = Field(default="agree")
    error_type: str = Field(default="其他")
    comment: str = ""
    suggested_change: str = ""
    reviewer: str = Field(default="研究负责人")
    dimension: str | None = None


class FeedbackResolve(BaseModel):
    status: str
    resolution: str = ""


@app.get("/api/feedback")
def feedback_list(conn=Depends(_conn)):
    rows = [dict(r) for r in conn.execute("SELECT * FROM feedback ORDER BY created_at DESC LIMIT 200").fetchall()]
    return {"items": rows, "total": len(rows)}


@app.post("/api/feedback")
def feedback_create(body: FeedbackIn, conn=Depends(_conn)):
    target_type = body.target_type.strip() or "prediction"
    target_id = body.target_id.strip()
    if target_type not in ("prediction", "dimension", "trigger", "rule", "stock"):
        raise HTTPException(400, "无效的反馈对象类型")
    if not target_id:
        raise HTTPException(400, "请填写反馈对象 ID")
    if not (body.comment.strip() or body.suggested_change.strip()):
        raise HTTPException(400, "请填写说明或建议修改")
    dim = body.dimension or None
    if target_type == "dimension" and target_id in DIMENSION_BY_ID:
        dim = target_id
    if target_type == "prediction":
        r = conn.execute("SELECT payload FROM predictions WHERE id=?", (target_id,)).fetchone()
        if not r:
            raise HTTPException(404, "反馈指向的预测不存在")
        payload = _loads(r["payload"]) or {}
        if not dim and payload.get("dimensions"):
            # leave dimension nullable; the UI can tell in free text
            pass
    rating = body.rating.strip()
    if rating not in ("agree", "partial", "disagree"):
        raise HTTPException(400, "rating 只能是 agree/partial/disagree")
    conn.execute(
        """INSERT INTO feedback(created_at,reviewer,target_type,target_id,dimension,rating,error_type,comment,
           suggested_change,status) VALUES(?,?,?,?,?,?,?,?,?,?)""",
        (now_iso(), body.reviewer.strip() or "研究负责人", target_type, target_id, dim, rating,
         body.error_type.strip() or "其他", body.comment.strip(), body.suggested_change.strip(), "pending"),
    )
    conn.commit()
    rid = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
    row = conn.execute("SELECT * FROM feedback WHERE id=?", (rid,)).fetchone()
    return {"ok": True, "item": dict(row)}


@app.post("/api/feedback/{feedback_id}/resolve")
def feedback_resolve(feedback_id: int, body: FeedbackResolve, conn=Depends(_conn)):
    if body.status not in ("adopted", "rejected", "pending"):
        raise HTTPException(400, "status 只能是 adopted/rejected/pending")
    r = conn.execute("SELECT * FROM feedback WHERE id=?", (feedback_id,)).fetchone()
    if not r:
        raise HTTPException(404, "反馈不存在")
    d = dict(r)
    dim = d.get("dimension")
    if not dim and d.get("target_type") == "dimension" and d.get("target_id") in DIMENSION_BY_ID:
        dim = d["target_id"]
    conn.execute("UPDATE feedback SET status=?, resolution=?, resolved_at=?, dimension=? WHERE id=?",
                 (body.status, body.resolution.strip(), now_iso(), dim, feedback_id))
    conn.commit()
    row = conn.execute("SELECT * FROM feedback WHERE id=?", (feedback_id,)).fetchone()
    return {"ok": True, "item": dict(row)}


# ---------------------------------------------------------------------------
# SPA
# ---------------------------------------------------------------------------
@app.get("/", include_in_schema=False)
def index():
    p = WEB_DIR / "index.html"
    if not p.exists():
        return {"message": "frontend not built"}
    return FileResponse(p)


@app.get("/favicon.svg", include_in_schema=False)
def favicon():
    p = WEB_DIR / "favicon.svg"
    return FileResponse(p) if p.exists() else {"message": "no favicon"}
