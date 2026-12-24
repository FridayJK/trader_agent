"""融合层：动态权重、综合得分、概率校准、市场状态与情景。"""
from __future__ import annotations

import math
from statistics import NormalDist

import numpy as np
import pandas as pd

from ..config import DIMENSIONS, DIRECTION_DIMS, DIMENSION_BY_ID, HORIZON_DAYS, PRIOR_WEIGHTS, REGIME_FACTORS


def sigmoid(z: float) -> float:
    try:
        if z >= 0:
            return 1.0 / (1.0 + math.exp(-z))
        e = math.exp(z)
        return e / (1.0 + e)
    except OverflowError:
        return 0.0 if z < 0 else 1.0


# ---------------------------------------------------------------------------
# 概率校准：logistic（小样本用 Newton 法 + 轻微岭正则）
# ---------------------------------------------------------------------------
def fit_logistic(scores, outcomes, max_iter: int = 60, ridge: float = 1e-4) -> dict:
    x = np.asarray(scores, dtype=float)
    y = np.asarray(outcomes, dtype=float)
    if len(x) < 8 or len(np.unique(y)) < 2:
        return {"intercept": 0.0, "slope": 0.0, "n": int(len(x)), "base_rate": float(y.mean()) if len(y) else 0.5}
    pbar = float(np.clip(y.mean(), 0.02, 0.98))
    beta = np.array([math.log(pbar / (1 - pbar)), 0.0], dtype=float)
    X = np.column_stack([np.ones(len(x)), x])
    for _ in range(max_iter):
        p = np.array([sigmoid(float(z)) for z in (X @ beta)], dtype=float)
        w = np.clip(p * (1 - p), 1e-6, 0.25)
        grad = X.T @ (y - p) - ridge * beta
        hess = X.T @ (X * w[:, None]) + ridge * np.eye(2)
        try:
            step = np.linalg.solve(hess, grad)
        except np.linalg.LinAlgError:
            break
        beta = beta + step
        beta[1] = float(np.clip(beta[1], 0.0, 3.0))  # 方向单调约束：分数越高概率不应更低
        beta[0] = float(np.clip(beta[0], -6.0, 4.0))
        if float(np.max(np.abs(step))) < 1e-8:
            break
    return {"intercept": round(float(beta[0]), 5), "slope": round(float(beta[1]), 5),
            "n": int(len(x)), "base_rate": round(float(y.mean()), 4)}


def predict_probability(score: float, params: dict | None) -> float:
    if not params:
        return 0.5
    a = float(params.get("intercept", 0.0))
    b = float(params.get("slope", 0.0))
    return round(sigmoid(a + b * score), 4)


def fit_expected_return(scores, excess_percent) -> dict:
    """scores -> 未来 H 日相对基准超额收益（%）。用线性回归给中心估计与 25–75% 残差区间。"""
    x = np.asarray(scores, dtype=float)
    y = np.asarray(excess_percent, dtype=float)
    if len(x) < 10:
        return {"intercept": 0.0, "slope": 0.0, "resid_q25": -2.0, "resid_q75": 2.0, "resid_std": 1.0, "n": int(len(x))}
    slope = float(np.cov(x, y, ddof=1)[0, 1] / np.var(x, ddof=1)) if np.var(x, ddof=1) > 0 else 0.0
    slope = max(0.0, min(slope, 80.0))  # 方向一致；避免极端外推
    intercept = float(np.mean(y) - slope * np.mean(x))
    resid = y - (intercept + slope * x)
    q25, q75 = np.quantile(resid, [0.25, 0.75])
    return {
        "intercept": round(intercept, 4), "slope": round(slope, 4),
        "resid_q25": round(float(q25), 4), "resid_q75": round(float(q75), 4),
        "resid_std": round(float(np.std(resid, ddof=1)), 4), "n": int(len(x)),
    }


def expected_return_band(score: float, model: dict) -> tuple[float, float, float]:
    mu = model["intercept"] + model["slope"] * score
    return mu, mu + model["resid_q25"], mu + model["resid_q75"]


def scenario_probabilities(mu: float, sigma: float, threshold_pct: float) -> list[dict]:
    """用正态近似把中心估计拆成 乐观/基准/悲观 三情景；阈值是相对基准的超额收益（%）。"""
    nd = NormalDist(mu=mu, sigma=max(sigma, 0.1))
    p_bull = 1.0 - nd.cdf(threshold_pct)
    p_bear = nd.cdf(-threshold_pct)
    p_base = max(0.0, 1.0 - p_bull - p_bear)
    vals = [p_bull, p_base, p_bear]
    # 四舍五入到 3 位并调整到和为 1
    vals = [round(v, 3) for v in vals]
    diff = round(1.0 - sum(vals), 3)
    vals[1] = round(vals[1] + diff, 3)
    kinds = ["bull", "base", "bear"]
    return [{"kind": k, "probability": v} for k, v in zip(kinds, vals)]


# ---------------------------------------------------------------------------
# 市场状态（只用于动态权重的温和调节）
# ---------------------------------------------------------------------------
def detect_regime(benchmark_df: pd.DataFrame) -> dict:
    b = benchmark_df.sort_values("date").reset_index(drop=True).copy()
    close = pd.to_numeric(b["close"], errors="coerce")
    ret = close.pct_change()
    ma20 = close.rolling(20).mean()
    ma60 = close.rolling(60).mean()
    slope60 = ma60 / ma60.shift(20) - 1.0
    vol20 = ret.rolling(20).std() * math.sqrt(252)
    vol_hist = vol20.dropna().tail(250)
    last_close, last_ma20, last_ma60 = float(close.iloc[-1]), float(ma20.iloc[-1]), float(ma60.iloc[-1])
    last_slope, last_vol = float(slope60.iloc[-1]), float(vol20.iloc[-1])
    vol_pct = float((vol_hist <= last_vol).mean()) if len(vol_hist) else 0.5
    if last_close > last_ma20 > last_ma60 and last_slope > 0:
        trend = "上行"
    elif last_close < last_ma20 < last_ma60 and last_slope < 0:
        trend = "下行"
    else:
        trend = "震荡"
    if vol_pct >= 0.7:
        vol_label = "高波动"
    elif vol_pct <= 0.35:
        vol_label = "低波动"
    else:
        vol_label = "中波动"
    ret20 = (close.iloc[-1] / close.iloc[-21] - 1.0) * 100.0 if len(close) > 21 else 0.0
    trend_label = f"{trend} · {vol_label}"
    return {
        "trend": trend, "vol": vol_label, "label": trend_label,
        "benchmark_close": round(last_close, 2),
        "benchmark_change_pct": round(float((close.iloc[-1] / close.iloc[-2] - 1.0) * 100.0), 2) if len(close) > 1 else 0.0,
        "benchmark_ret20_pct": round(float(ret20), 2),
        "ma20": round(last_ma20, 2), "ma60": round(last_ma60, 2),
        "vol20_annual_pct": round(last_vol * 100.0, 1), "vol_percentile": round(vol_pct, 2),
        "ma60_slope_20d_pct": round(last_slope * 100.0, 2),
        "as_of": str(b["date"].iloc[-1])[:10],
        "note": "状态判定只用于温和的权重调节，不单独构成方向信号。",
    }


def regime_factor_map(regime: dict) -> dict:
    out = {d["id"]: 1.0 for d in DIMENSIONS if d["kind"] == "direction"}
    for key in ("trend", "vol"):
        mapping = REGIME_FACTORS.get(key, {}).get(regime.get(key), {})
        for dim, fac in mapping.items():
            out[dim] = round(out.get(dim, 1.0) * float(fac), 3)
    return out


# ---------------------------------------------------------------------------
# 动态权重
# ---------------------------------------------------------------------------
def performance_factor(dim_metric: dict | None) -> float:
    """从样本外维度指标得到温和的表现乘数（0.75–1.25）。

    perf_signal = 0.7 * clip(RankIC/0.05, -1,1) + 0.3 * clip((hit_rate-0.5)/0.10, -1,1)
    factor = 1 + 0.25 * perf_signal
    """
    if not dim_metric:
        return 1.0
    ic = dim_metric.get("rank_ic")
    hit = dim_metric.get("hit_rate")
    parts = []
    if ic is not None:
        parts.append(0.7 * max(-1.0, min(1.0, float(ic) / 0.05)))
    if hit is not None:
        parts.append(0.3 * max(-1.0, min(1.0, (float(hit) - 0.5) / 0.10)))
    if not parts:
        return 1.0
    signal = max(-1.0, min(1.0, sum(parts)))
    return round(1.0 + 0.25 * signal, 3)


def _bounded_normalize(raw: dict[str, float], cap: float = 0.34, floor: float = 0.0) -> dict[str, float]:
    keys = list(raw.keys())
    x = np.array([max(0.0, float(raw[k])) for k in keys], dtype=float)
    if x.sum() <= 0:
        x = np.ones(len(x))
    x = x / x.sum()
    for _ in range(80):
        x = np.clip(x, floor, cap)
        s = float(x.sum())
        if abs(s - 1.0) < 1e-8:
            break
        if s < 1.0:
            room = np.maximum(cap - x, 0.0)
            if room.sum() <= 0:
                break
            x = x + room * ((1.0 - s) / float(room.sum()))
        else:
            x = x / s
    if x.sum() > 0:
        x = x / x.sum()
    return {k: float(round(v, 6)) for k, v in zip(keys, x)}


def compute_weights(dim_results: dict[str, dict], horizon: str, dim_metrics: dict[str, dict] | None = None,
                    regime: dict | None = None, feedback_counts: dict[str, int] | None = None,
                    corr_factors: dict[str, float] | None = None) -> dict:
    """返回单只股票、单个预测期的动态权重拆解。

    w_i ∝ prior_i × performance_i × confidence_i^0.5 × regime_i × feedback_i × correlation_i
    """
    prior = PRIOR_WEIGHTS[horizon]
    dim_metrics = dim_metrics or {}
    feedback_counts = feedback_counts or {}
    corr_factors = corr_factors or {}
    regime_factors = regime_factor_map(regime) if regime else {d: 1.0 for d in DIRECTION_DIMS}
    raw, factors = {}, {}
    for dim in DIRECTION_DIMS:
        p = float(prior.get(dim, 0.0))
        if p <= 0:
            continue
        r = dim_results.get(dim) or {}
        conf = float(r.get("confidence") or 0.3)
        perf = performance_factor(dim_metrics.get(dim)) if dim in (dim_metrics or {}) else 1.0
        conf_f = round(conf ** 0.5, 4)
        reg_f = float(regime_factors.get(dim, 1.0))
        fb = int(feedback_counts.get(dim, 0) or 0)
        fb_f = round(float(np.clip(1.0 + 0.02 * fb, 0.92, 1.08)), 3)
        corr_f = float(corr_factors.get(dim, 1.0))
        raw[dim] = p * perf * conf_f * reg_f * fb_f * corr_f
        factors[dim] = {
            "prior": p, "performance_factor": perf, "confidence_factor": conf_f,
            "regime_factor": reg_f, "feedback_factor": fb_f, "correlation_factor": corr_f,
            "raw": round(raw[dim], 6),
        }
    floor = 0.01
    weights = _bounded_normalize(raw, cap=0.34, floor=floor)
    for dim in factors:
        factors[dim]["weight"] = weights.get(dim, 0.0)
    return {"horizon": horizon, "weights": weights, "factors": factors, "regime_factors": regime_factors,
            "sum": round(sum(weights.values()), 6), "prior": prior}


# ---------------------------------------------------------------------------
# 标签与综合置信度
# ---------------------------------------------------------------------------
def label_from_score(score: float) -> str:
    if score >= 0.45:
        return "强多"
    if score >= 0.15:
        return "偏多"
    if score <= -0.45:
        return "强空"
    if score <= -0.15:
        return "偏空"
    return "中性"


def confidence_label(c: float) -> str:
    # 阈值是展示口径；具体数值同时保存，便于后续校准。
    if c >= 0.65:
        return "高"
    if c >= 0.45:
        return "中"
    return "低"


def combine(dim_results: dict[str, dict], weights: dict[str, float]) -> dict:
    """按权重合成，并给出分歧度调整后的整体置信度与贡献拆解。"""
    S = 0.0
    weighted_conf = 0.0
    contributions = {}
    for dim in DIRECTION_DIMS:
        w = float(weights.get(dim, 0.0))
        r = dim_results.get(dim) or {}
        s = float(r.get("score") or 0.0)
        c = float(r.get("confidence") or 0.0)
        S += w * s
        weighted_conf += w * c
        contributions[dim] = round(w * s, 4)
    S = max(-1.0, min(1.0, S))
    dispersion = sum(float(weights.get(d, 0.0)) * abs(float((dim_results.get(d) or {}).get("score") or 0.0) - S)
                     for d in DIRECTION_DIMS)
    # 加权绝对偏差的量级通常在 0–1；分歧越大，置信度折扣越大
    penalty = 1.0 - 0.35 * min(1.0, dispersion / 0.5)
    overall_conf = max(0.05, min(0.95, weighted_conf * penalty))
    return {
        "composite_score": round(S, 4),
        "confidence": round(overall_conf, 3),
        "confidence_label": confidence_label(overall_conf),
        "weighted_confidence": round(weighted_conf, 3),
        "dispersion": round(dispersion, 4),
        "disagreement_penalty": round(penalty, 3),
        "contributions": contributions,
    }
