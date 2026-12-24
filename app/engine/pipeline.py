"""构建流程：最新维度分数 → 回测 → 动态权重 → 综合预测 → 台账 → 技能卡。"""
from __future__ import annotations

import json
import math
import os
import sqlite3
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd

from ..config import (
    ALL_DIMS, BACKTEST_DIMS, BENCHMARK, CODES, DIMENSION_BY_ID, DIMENSIONS, DIRECTION_DIMS,
    HORIZON_DAYS, HORIZONS, MODEL_VERSION, PRIOR_WEIGHTS, UNIVERSE,
)
from ..data.providers import now_iso
from ..db import get_conn, meta_set
from . import dimensions as D
from .backtest import run_backtest
from .context import load_context
from .fusion import (
    combine, compute_weights, confidence_label, detect_regime, expected_return_band,
    fit_logistic, label_from_score, performance_factor, predict_probability, scenario_probabilities,
)

PROJECT_ROOT = Path(__file__).resolve().parents[2]
SKILL_CARD_DIR = Path(os.environ.get("MERIDIAN_SKILL_CARD_DIR") or (PROJECT_ROOT / "docs" / "skill_cards")).expanduser()


def _jd(o):
    if isinstance(o, (np.floating, np.integer)):
        return o.item()
    if isinstance(o, (pd.Timestamp,)):
        return str(o)
    return str(o)


def _js(o) -> str:
    return json.dumps(o, ensure_ascii=False, default=_jd)


def _add_bdays(date_str: str, n: int) -> str:
    try:
        return (pd.Timestamp(date_str) + pd.offsets.BDay(n)).strftime("%Y-%m-%d")
    except Exception:  # noqa: BLE001
        return date_str


def _safe_call(dim: str, fn):
    try:
        return fn()
    except Exception as exc:  # noqa: BLE001
        return D.dim_result_neutral(dim, f"评估计算失败：{type(exc).__name__}: {exc}")


# ---------------------------------------------------------------------------
# 最新维度评估
# ---------------------------------------------------------------------------
def compute_latest_dimensions(ctx: dict) -> dict[str, dict[str, dict]]:
    codes = [s["code"] for s in ctx["stocks"]]
    as_of = ctx["as_of"]
    try:
        d8_all = D.score_d8_all(ctx["quotes"], ctx["forecasts"], ctx["stocks"])
    except Exception as exc:  # noqa: BLE001
        d8_all = {}
        print(f"[pipeline] D8 error: {exc}")
    try:
        d10_all = D.score_d10_all(ctx["feats"], ctx["benchmark"])
    except Exception as exc:  # noqa: BLE001
        d10_all = {}
        print(f"[pipeline] D10 error: {exc}")

    out = {}
    for stock in ctx["stocks"]:
        code = stock["code"]
        f = ctx["feats"][code]
        d = {}
        d["D1"] = _safe_call("D1", lambda: D.score_d1(f))
        g = ctx["groups"].get(stock["peer_group"])
        d["D2"] = _safe_call("D2", lambda: D.score_d2(g.loc[:as_of] if g is not None else None,
                                                      stock["peer_group"], stock))
        d["D3"] = _safe_call("D3", lambda: D.score_d3(ctx["financials"].get(code, []),
                                                       ctx["forecasts"].get(code), stock.get("price")))
        d["D4"] = _safe_call("D4", lambda: D.score_d4(ctx["macro_ctx"], stock))
        d["D5"] = _safe_call("D5", lambda: D.score_d5(ctx["policy_events"], ctx["macro_ctx"],
                                                       stock["industry"], as_of))
        flow = ctx["flows"].get(code)
        flow_sub = flow[flow["date"] <= as_of] if flow is not None else None
        ret5 = None
        try:
            ret5 = float(f["ret5"].iloc[-1] * 100.0)
        except Exception:  # noqa: BLE001
            pass
        d["D6"] = _safe_call("D6", lambda: D.score_d6(flow_sub, ret5))
        d["D7"] = _safe_call("D7", lambda: D.score_d7(f))
        if code in d8_all:
            d["D8"] = d8_all[code]
        else:
            d["D8"] = D.dim_result_neutral("D8", "估值截面数据不足")
        anns = [a for a in ctx["announcements"].get(code, []) if str(a.get("date", ""))[:10] <= as_of]
        d["D9"] = _safe_call("D9", lambda: D.score_d9(anns, as_of))
        if code in d10_all:
            d["D10"] = d10_all[code]
        else:
            d["D10"] = D.dim_result_neutral("D10", "风险数据不足")
        out[code] = d
    return out


# ---------------------------------------------------------------------------
# 相关性折扣
# ---------------------------------------------------------------------------
def correlation_factors(dim_results: dict[str, dict[str, dict]]) -> tuple[dict[str, float], dict]:
    codes = list(dim_results)
    mat = pd.DataFrame({d: [dim_results[c].get(d, {}).get("score", 0.0) for c in codes] for d in DIRECTION_DIMS})
    corr = mat.corr()
    factors, detail = {}, {}
    for d in DIRECTION_DIMS:
        if d in corr.columns:
            others = corr.loc[d].drop(labels=[d], errors="ignore").abs()
            mx = float(others.max()) if len(others) else 0.0
            factors[d] = 0.95 if mx > 0.80 else 1.0
            detail[d] = {"max_abs_corr": round(mx, 3), "most_correlated": str(others.idxmax()) if len(others) else None}
        else:
            factors[d] = 1.0
            detail[d] = {"max_abs_corr": 0.0, "most_correlated": None}
    return factors, detail


def _feedback_counts(conn: sqlite3.Connection) -> dict[str, int]:
    counts: dict[str, int] = {}
    rows = conn.execute("SELECT dimension, target_type, target_id FROM feedback WHERE status='adopted'").fetchall()
    for r in rows:
        dim = r["dimension"]
        if not dim and r["target_type"] == "dimension" and r["target_id"] in DIMENSION_BY_ID:
            dim = r["target_id"]
        if dim in DIMENSION_BY_ID:
            counts[dim] = counts.get(dim, 0) + 1
    return counts


# ---------------------------------------------------------------------------
# 预测输出辅助
# ---------------------------------------------------------------------------
def _build_drivers(ctx: dict, stock: dict, horizon: str, dim_results: dict, review_at: str) -> list[dict]:
    d1 = dim_results["D1"].get("metrics", {})
    d2 = dim_results["D2"].get("metrics", {})
    d3 = dim_results["D3"].get("metrics", {})
    d6 = dim_results["D6"].get("metrics", {})
    d7 = dim_results["D7"].get("metrics", {})
    close = float(d1.get("close") or stock.get("price") or 0)
    resistance = float(d1.get("resistance") or close * 1.02)
    support = float(d1.get("support") or close * 0.98)
    rr = float(d7.get("vol_ratio20") or 1.0)
    flow5 = float(d6.get("main_net_5_pct") or 0.0)
    rel20 = float(d2.get("rel20_pct") or 0.0)
    np_yoy = d3.get("net_profit_yoy_pct")
    rev_yoy = d3.get("revenue_yoy_pct")
    drivers = {}
    drivers["price_breakout"] = {
        "key": "price_breakout", "name": "突破压力位", "dimension": "D1",
        "definition": f"收盘价站上最近压力位（{d1.get('resistance_label', '压力位')}）",
        "threshold_text": f"收盘 ≥ {resistance:.2f} 元",
        "current_text": f"{close:.2f} 元",
        "status": "triggered" if close >= resistance else "pending",
        "direction": "positive",
        "if_triggered": "D1 价格结构得分上调；若同时放量，趋势确认度更高",
        "verify_by": review_at,
        "value": round(close, 2), "threshold_value": round(resistance, 2),
    }
    drivers["volume_expand"] = {
        "key": "volume_expand", "name": "成交量放大", "dimension": "D7",
        "definition": "当日成交量 ÷ 20 日均量",
        "threshold_text": "≥ 1.5×",
        "current_text": f"{rr:.2f}×",
        "status": "triggered" if rr >= 1.5 else "pending",
        "direction": "positive",
        "if_triggered": "D7 量能热度上调；量价同向时强化趋势",
        "verify_by": review_at,
        "value": round(rr, 2), "threshold_value": 1.5,
    }
    drivers["fund_inflow"] = {
        "key": "fund_inflow", "name": "主力持续流入", "dimension": "D6",
        "definition": "近 5 日（超大单 + 大单）净流入 ÷ 近 5 日总成交额",
        "threshold_text": "≥ +1.0%",
        "current_text": f"{flow5:+.2f}%",
        "status": "triggered" if flow5 >= 1.0 else "pending",
        "direction": "positive",
        "if_triggered": "D6 资金流向上调；持续多日更有效",
        "verify_by": review_at,
        "value": round(flow5, 2), "threshold_value": 1.0,
    }
    drivers["industry_rs"] = {
        "key": "industry_rs", "name": "行业相对强度转正", "dimension": "D2",
        "definition": "同业等权代理指数 20 日收益 − 沪深300 同期收益",
        "threshold_text": "> 0%",
        "current_text": f"{rel20:+.2f}%",
        "status": "triggered" if rel20 > 0 else "pending",
        "direction": "positive",
        "if_triggered": "D2 行业走向上调，行业 β 顺风",
        "verify_by": review_at,
        "value": round(rel20, 2), "threshold_value": 0.0,
    }
    drivers["financial"] = {
        "key": "financial", "name": "业绩维持正增长", "dimension": "D3",
        "definition": "下一报告期归母净利润同比 ≥ 0%（当前最新累计同比口径）",
        "threshold_text": "≥ 0%",
        "current_text": f"{np_yoy if np_yoy is not None else 0:+.1f}%",
        "status": "triggered" if (np_yoy is not None and np_yoy >= 0) else "pending",
        "direction": "positive",
        "if_triggered": "D3 财务预期上调；若同时超一致预期，权重更高",
        "verify_by": review_at,
        "value": round(np_yoy, 2) if np_yoy is not None else None, "threshold_value": 0.0,
    }
    drivers["policy"] = {
        "key": "policy", "name": "宽松政策落地", "dimension": "D5",
        "definition": "出现新的降准、LPR 下调或同等级产业支持政策（以官方公告为准）",
        "threshold_text": "降准或 LPR 下调 ≥ 10bp（或同等级政策文件）",
        "current_text": "2026-12-10 中央经济工作会议：综合运用降准降息等多种工具",
        "status": "pending",
        "direction": "positive",
        "if_triggered": "D5 金融政策上调；已被定价的部分需另行判断",
        "verify_by": review_at,
        "value": None, "threshold_value": None,
    }
    if horizon == "5D":
        keys = ["price_breakout", "volume_expand", "fund_inflow", "industry_rs"]
    elif horizon == "20D":
        keys = ["price_breakout", "volume_expand", "fund_inflow", "industry_rs", "financial"]
    else:
        keys = ["price_breakout", "industry_rs", "financial", "policy", "fund_inflow"]
    return [drivers[k] for k in keys]


def _build_scenarios(score: float, exp_model: dict, threshold: float, support: float | None,
                     resistance: float | None) -> tuple[list[dict], float, float, float]:
    mu = float(exp_model["intercept"] + exp_model["slope"] * score)
    sigma = float(exp_model.get("resid_std") or 1.0)
    ps = scenario_probabilities(mu, sigma, threshold)
    texts = {
        "bull": f"相对沪深300超额 ≥ +{threshold:.0f}%：需要放量突破 {resistance:.2f} 元或出现新的正向催化。"
                if resistance else f"相对沪深300超额 ≥ +{threshold:.0f}%：需要新的正向催化。",
        "base": f"相对沪深300超额在 −{threshold:.0f}% ~ +{threshold:.0f}% 之间震荡，方向性不强。",
        "bear": f"相对沪深300超额 ≤ −{threshold:.0f}%：若收盘跌破 {support:.2f} 元或资金持续流出则确认。"
                if support else f"相对沪深300超额 ≤ −{threshold:.0f}%：出现负向催化或资金持续流出。",
    }
    out = []
    for p in ps:
        out.append({"kind": p["kind"], "probability": p["probability"], "description": texts[p["kind"]]})
    return out, mu, mu + float(exp_model["resid_q25"]), mu + float(exp_model["resid_q75"])


def _prediction_summary(comb: dict, dim_results: dict, prob: float, horizon: str, risk_budget: float) -> str:
    c = comb["contributions"]
    pos = sorted([(d, v) for d, v in c.items() if v > 0.005], key=lambda x: -x[1])[:2]
    neg = sorted([(d, v) for d, v in c.items() if v < -0.005], key=lambda x: x[1])[:2]
    def nm(d):
        return DIMENSION_BY_ID[d]["short"]
    txt = (f"{comb['composite_score']:+.2f} · {label_from_score(comb['composite_score'])}；"
           f"{horizon} 跑赢沪深300概率 {prob * 100:.1f}%，{comb['confidence_label']}置信度。")
    if pos:
        txt += "主要贡献：" + "、".join(f"{nm(d)} {v:+.2f}" for d, v in pos) + "。"
    if neg:
        txt += "主要拖累：" + "、".join(f"{nm(d)} {v:+.2f}" for d, v in neg) + "。"
    if comb.get("dispersion", 0.0) > 0.25:
        txt += "维度间分歧较大，判断置信度已下调。"
    txt += f"风险预算 ×{risk_budget:.2f}。"
    return txt


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------
def rebuild_all(progress=print) -> dict:
    conn = get_conn()
    progress("[pipeline] loading context ...")
    ctx = load_context(conn)
    as_of = ctx["as_of"]
    progress(f"[pipeline] as_of={as_of}; running walk-forward backtest ...")
    backtest, samples = run_backtest(ctx, progress=progress, return_samples=True)

    # 先给旧 live 预测补结果（如果存在并且已经到期）
    try:
        _evaluate_open_live(conn, ctx, progress=progress)
    except Exception as exc:  # noqa: BLE001
        progress(f"[pipeline] evaluate open live warning: {exc}")

    # 清理将被重建的 latest 数据
    old_live_ids = [r[0] for r in conn.execute("SELECT id FROM predictions WHERE source='live' AND as_of=?", (as_of,)).fetchall()]
    for pid in old_live_ids:
        conn.execute("DELETE FROM outcomes WHERE prediction_id=?", (pid,))
    conn.execute("DELETE FROM predictions WHERE source='live' AND as_of=?", (as_of,))
    conn.execute("DELETE FROM predictions WHERE source='replay'")
    conn.execute("DELETE FROM dimension_scores")
    conn.execute("DELETE FROM weight_snapshots WHERE as_of=?", (as_of,))

    # 公告情绪回写（用于前端证据展示）
    for r in conn.execute("SELECT id,title FROM announcements").fetchall():
        senti, imp = D.classify_announcement(r["title"] or "")
        conn.execute("UPDATE announcements SET sentiment=?, importance=? WHERE id=?", (senti, imp, r["id"]))

    progress("[pipeline] computing latest dimension scores ...")
    latest_dims = compute_latest_dimensions(ctx)
    for code, dims in latest_dims.items():
        for horizon in [h["id"] for h in HORIZONS]:
            for dim in ALL_DIMS:
                r = dims[dim]
                conn.execute(
                    "INSERT OR REPLACE INTO dimension_scores(code,as_of,horizon,dimension,score,confidence,payload) VALUES(?,?,?,?,?,?,?)",
                    (code, as_of, horizon, dim, r.get("score"), r.get("confidence"), _js(r)),
                )

    regime = detect_regime(ctx["benchmark"])
    # 加入全池宽度
    above = []
    for s in ctx["stocks"]:
        f = ctx["feats"][s["code"]]
        try:
            above.append(float(f["close"].iloc[-1] > f["ma20"].iloc[-1]))
        except Exception:  # noqa: BLE001
            pass
    regime["breadth_above_ma20_pct"] = round(float(np.mean(above) * 100.0), 1) if above else None

    corr_factors, corr_detail = correlation_factors(latest_dims)
    feedback_counts = _feedback_counts(conn)

    # 计算每只股票、每个预测期的权重
    weight_results: dict[str, dict[str, dict]] = {}
    weights_payloads = {}
    for horizon in [h["id"] for h in HORIZONS]:
        dim_metrics = (backtest.get("horizons", {}).get(horizon, {}).get("scores", {})
                       .get("dimension_metrics", {}))
        weight_results[horizon] = {}
        for stock in ctx["stocks"]:
            code = stock["code"]
            wres = compute_weights(latest_dims[code], horizon, dim_metrics, regime, feedback_counts, corr_factors)
            weight_results[horizon][code] = wres
        weights_payloads[horizon] = _build_weight_snapshot(
            horizon, as_of, regime, weight_results[horizon], latest_dims, dim_metrics,
            feedback_counts, corr_factors, corr_detail,
        )
        conn.execute("INSERT OR REPLACE INTO weight_snapshots(as_of,horizon,payload,created_at) VALUES(?,?,?,?)",
                     (as_of, horizon, _js(weights_payloads[horizon]), now_iso()))

    # 生成当日 live 预测
    progress("[pipeline] building live predictions ...")
    for horizon in [h["id"] for h in HORIZONS]:
        bt_h = backtest["horizons"][horizon]
        params = bt_h.get("calibration", {}).get("all_params") or bt_h.get("calibration", {}).get("params")
        exp_model = bt_h.get("expected_return_model") or {}
        threshold = float(bt_h.get("threshold_pct") or 4.0)
        review_at = _add_bdays(as_of, HORIZON_DAYS[horizon])
        for stock in ctx["stocks"]:
            code = stock["code"]
            dims = latest_dims[code]
            wres = weight_results[horizon][code]
            comb = combine(dims, wres["weights"])
            S = comb["composite_score"]
            prob = predict_probability(S, params)
            prob_base = float((params or {}).get("base_rate")) if params and params.get("base_rate") is not None else None
            prob_status = "calibrated" if float((params or {}).get("slope") or 0.0) > 0.001 else "flat"
            validation_grade = bt_h.get("validation_grade")
            label = label_from_score(S)
            d1m = dims["D1"].get("metrics", {})
            d10m = dims["D10"].get("metrics", {})
            risk_budget = float(d10m.get("risk_budget") or 1.0)
            scenarios, mu, low, high = _build_scenarios(
                S, exp_model, threshold, d1m.get("support"), d1m.get("resistance")
            )
            dim_entries = []
            for dim in ALL_DIMS:
                r = dims[dim]
                entry = {
                    "dimension": dim, "name": r.get("name"), "short": r.get("short"),
                    "kind": r.get("kind"), "score": r.get("score"), "confidence": r.get("confidence"),
                    "weight": wres["weights"].get(dim, 0.0),
                    "contribution": comb["contributions"].get(dim, 0.0),
                    "rationale": r.get("rationale"), "subscores": r.get("subscores", []),
                    "metrics": r.get("metrics", {}),
                }
                if dim in wres["factors"]:
                    entry["weight_factors"] = wres["factors"][dim]
                dim_entries.append(entry)
            payload = {
                "prediction_id": f"P-{as_of.replace('-', '')}-{code}-{horizon}",
                "code": code, "name": stock["name"], "industry": stock["industry"],
                "as_of": as_of, "issued_at": f"{as_of}T15:30:00+08:00", "horizon": horizon,
                "benchmark": BENCHMARK["name"], "source": "live", "status": "open",
                "model_version": MODEL_VERSION,
                "composite_score": S, "label": label, "probability": prob,
                "probability_baseline": prob_base, "probability_status": prob_status,
                "validation_grade": validation_grade,
                "confidence": comb["confidence"], "confidence_label": comb["confidence_label"],
                "expected_center_pct": round(mu, 2), "expected_low": round(low, 2), "expected_high": round(high, 2),
                "scenarios": scenarios, "drivers": _build_drivers(ctx, stock, horizon, dims, review_at),
                "invalidation": _invalidation_texts(d1m, dims["D6"].get("metrics", {}), dims["D3"].get("metrics", {}), horizon),
                "dimensions": dim_entries,
                "risk": {"risk_level": d10m.get("risk_level"), "risk_budget": risk_budget,
                         "rationale": dims["D10"].get("rationale"), "metrics": d10m, "subscores": dims["D10"].get("subscores")},
                "levels": {k: d1m.get(k) for k in ["close", "support", "support_label", "resistance", "resistance_label",
                                                    "support_distance_pct", "resistance_distance_pct", "atr", "atr_pct", "risk_reward"]},
                "weight_factors": {d: wres["factors"].get(d) for d in wres["factors"]},
                "regime": regime, "weight_meta": weights_payloads[horizon].get("meta"),
                "review_at": review_at,
            }
            payload["summary"] = _prediction_summary(comb, dims, prob, horizon, risk_budget)
            conn.execute(
                """INSERT OR REPLACE INTO predictions(id,code,as_of,horizon,benchmark,composite,probability,label,
                   confidence,confidence_label,expected_low,expected_high,status,source,review_at,model_version,payload,created_at)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (payload["prediction_id"], code, as_of, horizon, BENCHMARK["name"], S, prob, label,
                 comb["confidence"], comb["confidence_label"], round(low, 2), round(high, 2), "open", "live",
                 review_at, MODEL_VERSION, _js(payload), now_iso()),
            )

    # 生成回放台账（最近 4 个评估日、每个预测期、每只股票）
    progress("[pipeline] building replay ledger ...")
    for horizon, df in samples.items():
        if df is None or len(df) == 0:
            continue
        bt_h = backtest["horizons"][horizon]
        params = bt_h.get("calibration", {}).get("all_params") or {}
        dates = sorted(df["date"].unique())
        for dt in dates:
            sub = df[df["date"] == dt]
            end_date = str(sub["end_date"].iloc[0])
            for row in sub.itertuples(index=False):
                score = float(row.S_dynamic)
                prob = predict_probability(score, params)
                label = label_from_score(score)
                conf = float(np.mean([getattr(row, f"conf_{d}") for d in BACKTEST_DIMS if hasattr(row, f"conf_{d}")]))
                # 用静态先验的归一化权重展示回放维度贡献（仅含回测子集）
                prior = PRIOR_WEIGHTS[horizon]
                active = [d for d in BACKTEST_DIMS if prior.get(d, 0) > 0]
                nsum = sum(prior[d] for d in active) or 1.0
                dims_compact = []
                for d in active:
                    sc = float(getattr(row, f"score_{d}"))
                    confd = float(getattr(row, f"conf_{d}"))
                    w = prior[d] / nsum
                    dims_compact.append({"dimension": d, "name": DIMENSION_BY_ID[d]["name"],
                                         "short": DIMENSION_BY_ID[d]["short"], "kind": "direction",
                                         "score": sc, "confidence": confd, "weight": round(w, 4),
                                         "contribution": round(w * sc, 4),
                                         "rationale": "历史回放：只包含 D1 / D2 / D6 / D7 的可得维度。"})
                pid = f"R-{dt.replace('-', '')}-{row.code}-{horizon}"
                payload = {
                    "prediction_id": pid, "code": row.code,
                    "name": ctx["stock_by_code"][row.code]["name"],
                    "industry": ctx["stock_by_code"][row.code]["industry"],
                    "as_of": dt, "issued_at": f"{dt}T15:30:00+08:00", "horizon": horizon,
                    "benchmark": BENCHMARK["name"], "source": "replay", "status": "closed",
                    "model_version": MODEL_VERSION, "composite_score": round(score, 4), "label": label,
                    "probability": prob, "probability_baseline": (params or {}).get("base_rate"),
                    "probability_status": "calibrated" if float((params or {}).get("slope") or 0.0) > 0.001 else "flat",
                    "validation_grade": bt_h.get("validation_grade"),
                    "confidence": round(conf, 3), "confidence_label": confidence_label(conf),
                    "expected_low": None, "expected_high": None,
                    "dimensions": dims_compact,
                    "summary": f"历史回放：{label}（回测子集综合分 {score:+.2f}）。随后 {HORIZON_DAYS[horizon]} 日实际超额 {row.excess_pct:+.2f}%。",
                    "replay_note": "回放记录仅用于检验框架，不代表当时真实发出的预测；使用简化的动态权重（不含 regime 与人工反馈）。",
                    "scenarios": [], "drivers": [], "invalidation": [],
                }
                conn.execute(
                    """INSERT OR REPLACE INTO predictions(id,code,as_of,horizon,benchmark,composite,probability,label,
                       confidence,confidence_label,expected_low,expected_high,status,source,review_at,model_version,payload,created_at)
                       VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (pid, row.code, dt, horizon, BENCHMARK["name"], score, prob, label, round(conf, 3),
                     confidence_label(conf), None, None, "closed", "replay", end_date, MODEL_VERSION,
                     _js(payload), now_iso()),
                )
                y = 1.0 if row.excess_pct > 0 else 0.0
                brier = (prob - y) ** 2
                conn.execute(
                    """INSERT OR REPLACE INTO outcomes(prediction_id,end_date,realized_return,benchmark_return,excess_return,hit,brier,evaluated_at,payload)
                       VALUES(?,?,?,?,?,?,?,?,?)""",
                    (pid, end_date, round(float(row.realized_pct) / 100.0, 5), round(float(row.benchmark_pct) / 100.0, 5),
                     round(float(row.excess_pct) / 100.0, 5), int(y), round(float(brier), 5), now_iso(),
                     _js({"realized_pct": float(row.realized_pct), "benchmark_pct": float(row.benchmark_pct),
                          "excess_pct": float(row.excess_pct), "hit": int(y)})),
                )

    # 技能卡（数据库 + Markdown 文件）
    progress("[pipeline] writing skill cards ...")
    for meta in DIMENSIONS:
        card = _build_skill_card(meta, backtest, as_of)
        conn.execute("INSERT OR REPLACE INTO skill_cards(dimension,version,payload,updated_at) VALUES(?,?,?,?)",
                     (meta["id"], card["version"], _js(card), as_of))
        _write_skill_card_markdown(card)

    # 保存回测
    conn.execute("INSERT INTO backtest_runs(created_at,model_version,payload) VALUES(?,?,?)",
                 (now_iso(), MODEL_VERSION, _js(backtest)))
    # 只保留最近 5 次回测，避免数据库无限增长
    conn.execute("DELETE FROM backtest_runs WHERE id NOT IN (SELECT id FROM backtest_runs ORDER BY id DESC LIMIT 5)")

    summary = {
        "as_of": as_of, "built_at": now_iso(), "model_version": MODEL_VERSION,
        "n_stocks": len(ctx["stocks"]), "n_live_predictions": len(ctx["stocks"]) * len(HORIZONS),
        "n_replay_predictions": int(conn.execute("SELECT COUNT(*) FROM predictions WHERE source='replay'").fetchone()[0]),
        "regime": regime,
        "backtest_summary": {h: backtest["horizons"][h].get("scores", {}).get("dynamic", {})
                             for h in backtest.get("horizons", {})},
    }
    meta_set(conn, "last_build_at", now_iso())
    meta_set(conn, "build_summary", summary)
    conn.commit()
    conn.close()
    progress(f"[pipeline] done. as_of={as_of}; live={summary['n_live_predictions']}")
    return summary


def _invalidation_texts(d1m: dict, d6m: dict, d3m: dict, horizon: str) -> list[str]:
    out = []
    if d1m.get("support"):
        out.append(f"收盘跌破支撑位 {d1m['support']:.2f} 元（D1 结构失效）")
    out.append("近 5 日主力净流入率转负且成交额放大（D6 资金逻辑失效）")
    if horizon != "5D":
        out.append("下一报告期归母净利润同比转负或显著低于一致预期（D3 逻辑失效）")
    if horizon == "60D":
        out.append("政策转向收紧、流动性明显收紧或宏观数据大幅弱于预期（D4/D5 逻辑失效）")
    return out


def _build_weight_snapshot(horizon, as_of, regime, wres_by_code, latest_dims, dim_metrics,
                           feedback_counts, corr_factors, corr_detail) -> dict:
    rows = []
    codes = list(wres_by_code)
    for d in DIRECTION_DIMS:
        ws = [float(wres_by_code[c]["weights"].get(d, 0.0)) for c in codes]
        active = [c for c in codes if wres_by_code[c]["weights"].get(d, 0.0) > 0]
        if active:
            ff = [wres_by_code[c]["factors"].get(d, {}) for c in active]
            def avg(k):
                vals = [float(x.get(k, 1.0)) for x in ff if x]
                return round(float(np.mean(vals)), 3) if vals else None
            row = {
                "dimension": d, "name": DIMENSION_BY_ID[d]["name"], "short": DIMENSION_BY_ID[d]["short"],
                "color": DIMENSION_BY_ID[d]["color"], "active": True,
                "prior": PRIOR_WEIGHTS[horizon].get(d, 0.0),
                "performance_factor": avg("performance_factor"),
                "confidence_factor": avg("confidence_factor"),
                "regime_factor": avg("regime_factor"),
                "feedback_factor": avg("feedback_factor"),
                "correlation_factor": avg("correlation_factor"),
                "weight_mean": round(float(np.mean(ws)), 4),
                "weight_min": round(float(np.min(ws)), 4),
                "weight_max": round(float(np.max(ws)), 4),
                "backtested": d in dim_metrics and dim_metrics[d].get("rank_ic") is not None,
            }
        else:
            row = {
                "dimension": d, "name": DIMENSION_BY_ID[d]["name"], "short": DIMENSION_BY_ID[d]["short"],
                "color": DIMENSION_BY_ID[d]["color"], "active": False,
                "prior": PRIOR_WEIGHTS[horizon].get(d, 0.0), "performance_factor": None,
                "confidence_factor": None, "regime_factor": None, "feedback_factor": None,
                "correlation_factor": None, "weight_mean": 0.0, "weight_min": 0.0, "weight_max": 0.0,
                "backtested": d in dim_metrics,
            }
        row["max_abs_corr"] = corr_detail.get(d, {}).get("max_abs_corr")
        row["most_correlated"] = corr_detail.get(d, {}).get("most_correlated")
        rows.append(row)

    d10_metrics = []
    d10_levels = {}
    for dims in latest_dims.values():
        m = (dims.get("D10") or {}).get("metrics") or {}
        if m.get("risk_budget") is not None:
            d10_metrics.append(m.get("risk_budget"))
        lvl = m.get("risk_level")
        if lvl:
            d10_levels[lvl] = d10_levels.get(lvl, 0) + 1
    return {
        "as_of": as_of, "horizon": horizon, "model_version": MODEL_VERSION,
        "regime": regime,
        "rows": rows,
        "d10_summary": {"avg_risk_budget": round(float(np.mean(d10_metrics)), 2) if d10_metrics else None,
                        "risk_levels": d10_levels},
        "feedback_counts": feedback_counts,
        "formula": "w_i ∝ prior_i × performance_i × confidence_i^0.5 × regime_i × feedback_i × correlation_i；归一化，单维度上限 34%、拟合下限 1%。",
        "smoothing": {"applied": False, "note": "首版权重快照：还没有上一期可比权重，因此未做跨期平滑；后续会按 λ=0.35 平滑。"},
        "meta": {"gamma": 0.5, "weight_cap": 0.34, "weight_floor": 0.01,
                 "confidence_factor_definition": "confidence_i ** 0.5",
                 "performance_factor_definition": "1 + 0.25 × clip(0.7·RankIC/0.05 + 0.3·(hit_rate−0.5)/0.10, −1, 1)",
                 "correlation_rule": "若与任一维度的截面分数 |corr| > 0.80，则相关性折扣 0.95；否则 1.0",
                 "feedback_rule": "已采纳反馈按维度计数，因子 = clip(1 + 0.02×count, 0.92, 1.08)"},
    }


def _build_skill_card(meta: dict, backtest: dict, as_of: str) -> dict:
    validation = {}
    if meta["id"] in BACKTEST_DIMS:
        for h in ("5D", "20D", "60D"):
            try:
                validation[h] = backtest["horizons"][h]["scores"]["dimension_metrics"][meta["id"]]
            except Exception:  # noqa: BLE001
                validation[h] = None
    status = "试行 · 已回测" if meta["id"] in BACKTEST_DIMS else ("约束维度 · 已接入" if meta["id"] == "D10" else "观察期 · 未回测")
    return {
        "dimension": meta["id"], "name": meta["name"], "short": meta["short"], "version": "v0.1.0",
        "status": status, "updated_at": as_of, "color": meta["color"],
        "question": meta["question"], "definition": meta["description"],
        "frequency": meta["frequency"], "frequency_code": meta["freq_code"], "horizon_focus": meta["horizon_focus"],
        "data_inputs": meta["data_inputs"], "sub_signals": meta["sub_signals"],
        "failure_modes": meta["failure_modes"], "lessons": meta["lessons"],
        "validation_by_horizon": validation,
        "change_log": [{"version": "v0.1.0", "date": as_of, "note": "规则初版上线；阈值与权重为研究起点，不是已验证的最优值。"}],
        "source_note": "技能卡由引擎配置与回测结果自动生成；后续版本会加入人工反馈、失败案例与阈值调整历史。",
    }


def _write_skill_card_markdown(card: dict) -> None:
    SKILL_CARD_DIR.mkdir(parents=True, exist_ok=True)
    lines = [
        f"# {card['dimension']} {card['name']} — 技能卡",
        "",
        f"- 版本：{card['version']}",
        f"- 状态：{card['status']}",
        f"- 更新至：{card['updated_at']}",
        f"- 频率：{card['frequency']}｜主要预测期：{card['horizon_focus']}",
        "",
        "## 定义与问题", "", card["question"], "", card["definition"], "",
        "## 数据输入", "",
    ]
    lines += [f"- {x}" for x in card["data_inputs"]]
    lines += ["", "## 子信号与规则", "", "| 子信号 | 权重 | 规则 |", "| --- | ---: | --- |"]
    for s in card["sub_signals"]:
        lines.append(f"| {s['name']} | {s['weight']:.2f} | {s['rule']} |")
    lines += ["", "## 回测验证（分预测期）", ""]
    if card.get("validation_by_horizon"):
        lines += ["| 预测期 | 样本数 | 命中率 | Rank IC | ICIR |", "| --- | ---: | ---: | ---: | ---: |"]
        for h, m in card["validation_by_horizon"].items():
            if not m:
                continue
            def pct(x): return f"{x*100:.1f}%" if x is not None else "—"
            lines.append(f"| {h} | {m.get('n_samples','—')} | {pct(m.get('hit_rate'))} | {m.get('rank_ic','—')} | {m.get('icir','—')} |")
    else:
        lines.append("本版未纳入回测（观察期）。")
    lines += ["", "## 失效模式", ""] + [f"- {x}" for x in card["failure_modes"]]
    lines += ["", "## 经验与待验证教训", ""] + [f"- {x}" for x in card["lessons"]]
    lines += ["", "## 变更记录", ""]
    for c in card["change_log"]:
        lines.append(f"- {c['date']} {c['version']}：{c['note']}")
    lines += [""]
    (SKILL_CARD_DIR / f"{card['dimension']}.md").write_text("\n".join(lines), encoding="utf-8")


def _evaluate_open_live(conn: sqlite3.Connection, ctx: dict, progress=print) -> None:
    """新数据到来时：给已到期的 live 预测补上结果。只在有更晚数据时生效。"""
    as_of = ctx["as_of"]
    cal = ctx["calendar"]
    cal_idx = {d: i for i, d in enumerate(cal)}
    open_rows = [dict(r) for r in conn.execute(
        "SELECT * FROM predictions WHERE source='live' AND status='open' AND as_of < ?", (as_of,)
    ).fetchall()]
    for p in open_rows:
        h = HORIZON_DAYS.get(p["horizon"])
        if not h or p["as_of"] not in cal_idx:
            continue
        end_idx = cal_idx[p["as_of"]] + h
        if end_idx >= len(cal):
            continue
        end_date = cal[end_idx]
        code = p["code"]
        pos = ctx["positions"].get(code, {})
        p0, p1 = pos.get(p["as_of"]), pos.get(end_date)
        if p0 is None or p1 is None:
            continue
        f = ctx["feats"][code]
        realized = float(f["close"].iloc[p1] / f["close"].iloc[p0] - 1.0)
        bench = ctx["benchmark"].set_index("date")["close"]
        try:
            bmret = float(bench.loc[end_date] / bench.loc[p["as_of"]] - 1.0)
        except Exception:  # noqa: BLE001
            bmret = 0.0
        excess = realized - bmret
        y = 1 if excess > 0 else 0
        prob = float(p.get("probability") or 0.5)
        conn.execute(
            "INSERT OR REPLACE INTO outcomes(prediction_id,end_date,realized_return,benchmark_return,excess_return,hit,brier,evaluated_at,payload) VALUES(?,?,?,?,?,?,?,?,?)",
            (p["id"], end_date, round(realized, 5), round(bmret, 5), round(excess, 5), y, round((prob - y) ** 2, 5),
             now_iso(), _js({"realized_pct": realized * 100, "benchmark_pct": bmret * 100, "excess_pct": excess * 100, "hit": y})),
        )
        conn.execute("UPDATE predictions SET status='closed' WHERE id=?", (p["id"],))
        progress(f"[pipeline] closed live prediction {p['id']} -> excess {excess*100:+.2f}%")
    conn.commit()


if __name__ == "__main__":
    print(json.dumps(rebuild_all(), ensure_ascii=False, indent=2, default=str))
