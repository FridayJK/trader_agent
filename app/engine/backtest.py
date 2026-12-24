"""Walk-forward 回测（可回测子集：D1 / D2 / D6 / D7）。

方法：
- 评估日按预测期采样，只用 as-of 当时可得的数据计算维度分数；
- 用真实未来 H 日收益（相对沪深300）作为结果；
- 先验权重 vs 动态权重（动态权重只用当时已经到期、已知结果的历史预测）；
- logistic 概率校准与 Brier 用前 60% 日期训练、后 40% 日期留出；
- Top 3 等权组合为非重叠调仓日的历史回放，未扣交易成本，不当作实盘收益。
"""
from __future__ import annotations

import json
import math
from datetime import datetime

import numpy as np
import pandas as pd

from ..config import BACKTEST_DIMS, HORIZON_DAYS, MODEL_VERSION, PRIOR_WEIGHTS
from .dimensions import score_d1, score_d2, score_d6, score_d7
from .fusion import (
    _bounded_normalize,
    fit_expected_return,
    fit_logistic,
    performance_factor,
    predict_probability,
)

STEP_BY_HORIZON = {"5D": 8, "20D": 12, "60D": 20}
EVAL_START = "2025-07-01"
THRESHOLD_BY_HORIZON = {"5D": 2.0, "20D": 4.0, "60D": 8.0}


def _log(msg, progress):
    if progress:
        progress(msg)


def _ic_series(df: pd.DataFrame, col: str) -> pd.Series:
    vals = {}
    for dt, g in df.groupby("date"):
        if len(g) >= 4 and g[col].nunique() >= 2 and g["excess_pct"].nunique() >= 2:
            ic = g[col].corr(g["excess_pct"], method="spearman")
            if pd.notna(ic):
                vals[dt] = float(ic)
    return pd.Series(vals, dtype=float)


def _metric_summary(df: pd.DataFrame, score_col: str) -> dict:
    if len(df) == 0:
        return {"n_samples": 0, "n_dates": 0, "hit_rate": None, "rank_ic": None, "icir": None}
    s = pd.to_numeric(df[score_col], errors="coerce")
    ex = pd.to_numeric(df["excess_pct"], errors="coerce")
    mask = s.notna() & ex.notna() & (s != 0) & (ex != 0)
    hit = float((np.sign(s[mask]) == np.sign(ex[mask])).mean()) if mask.any() else None
    ics = _ic_series(df, score_col)
    mean_ic = float(ics.mean()) if len(ics) else None
    std_ic = float(ics.std(ddof=1)) if len(ics) > 1 else None
    icir = float(mean_ic / std_ic) if (mean_ic is not None and std_ic and std_ic > 0) else None
    return {
        "n_samples": int(len(df)), "n_dates": int(df["date"].nunique()),
        "hit_rate": round(hit, 4) if hit is not None else None,
        "rank_ic": round(mean_ic, 4) if mean_ic is not None else None,
        "icir": round(icir, 3) if icir is not None else None,
        "ic_positive_ratio": round(float((ics > 0).mean()), 3) if len(ics) else None,
        "mean_excess_pct": round(float(ex.mean()), 3) if len(ex) else None,
    }


def _calibration_bins(probs, y, max_bins: int = 5) -> list[dict]:
    probs = np.asarray(probs, dtype=float)
    y = np.asarray(y, dtype=float)
    if len(probs) < 5:
        return []
    try:
        bins = pd.qcut(pd.Series(probs), q=min(max_bins, max(2, len(probs) // 15)), duplicates="drop")
    except Exception:  # noqa: BLE001
        return []
    out = []
    cats = list(bins.cat.categories) if hasattr(bins, "cat") else list(bins.categories)
    for b in cats:
        m = (bins == b).to_numpy()
        if m.sum() == 0:
            continue
        out.append({"bin": str(b), "predicted": round(float(probs[m].mean()), 4),
                    "actual": round(float(y[m].mean()), 4), "count": int(m.sum())})
    return out


def _build_samples(ctx: dict, horizon: str, progress=None) -> tuple[pd.DataFrame, list[int]]:
    H = HORIZON_DAYS[horizon]
    cal = ctx["calendar"]
    bdates = ctx["benchmark"].set_index("date")["close"].astype(float).to_dict()
    last_idx = len(cal) - 1
    first_idx = next(i for i, d in enumerate(cal) if d >= EVAL_START)
    last_ok = last_idx - H
    step = STEP_BY_HORIZON[horizon]
    eval_idx = list(range(first_idx, last_ok + 1, step))
    rows = []
    total = len(eval_idx) * len(ctx["stocks"])
    done = 0
    for i in eval_idx:
        date = cal[i]
        end_date = cal[i + H] if i + H < len(cal) else None
        if not end_date:
            continue
        bm_end = bdates.get(end_date)
        bm_start = bdates.get(date)
        if bm_start is None or bm_end is None:
            continue
        bm_ret = bm_end / bm_start - 1.0
        for stock in ctx["stocks"]:
            code = stock["code"]
            pos = ctx["positions"].get(code, {}).get(date)
            if pos is None:
                continue
            feat = ctx["feats"][code]
            end_pos = ctx["positions"].get(code, {}).get(end_date)
            if end_pos is None:
                continue
            f = feat.iloc[: pos + 1]
            try:
                d1 = score_d1(f)
                d7 = score_d7(f)
                flow = ctx["flows"].get(code)
                flow_sub = flow[flow["date"] <= date] if flow is not None else flow
                ret5 = float(feat["ret5"].iloc[pos] * 100.0) if pd.notna(feat["ret5"].iloc[pos]) else None
                d6 = score_d6(flow_sub, ret5)
                g = ctx["groups"].get(stock.get("peer_group"))
                if g is not None:
                    gs = g.loc[:date]
                    d2 = score_d2(gs, stock.get("peer_group", ""), stock)
                else:
                    d2 = None
            except Exception as exc:  # noqa: BLE001
                raise RuntimeError(f"回测打分失败 {date} {code}: {type(exc).__name__}: {exc}") from exc
            rec = {
                "date": date, "end_date": end_date, "date_idx": i, "code": code,
                "realized_pct": (feat["close"].iloc[end_pos] / feat["close"].iloc[pos] - 1.0) * 100.0,
                "benchmark_pct": bm_ret * 100.0,
                "excess_pct": (feat["close"].iloc[end_pos] / feat["close"].iloc[pos] - 1.0 - bm_ret) * 100.0,
            }
            for dim, res in (("D1", d1), ("D2", d2), ("D6", d6), ("D7", d7)):
                if res is None:
                    rec[f"score_{dim}"] = 0.0
                    rec[f"conf_{dim}"] = 0.2
                else:
                    rec[f"score_{dim}"] = float(res.get("score") or 0.0)
                    rec[f"conf_{dim}"] = float(res.get("confidence") or 0.2)
            rows.append(rec)
            done += 1
            if done % 200 == 0:
                _log(f"[backtest] {horizon} {done}/{total} ...", progress)
    df = pd.DataFrame(rows)
    return df, eval_idx


def _static_score(df: pd.DataFrame, horizon: str) -> pd.Series:
    prior = PRIOR_WEIGHTS[horizon]
    active = [d for d in BACKTEST_DIMS if prior.get(d, 0) > 0]
    total = sum(prior[d] for d in active)
    s = pd.Series(0.0, index=df.index)
    for d in active:
        s = s + df[f"score_{d}"] * (prior[d] / total)
    return s.clip(-1, 1)


def _dynamic_backtest(df: pd.DataFrame, horizon: str) -> tuple[pd.Series, pd.DataFrame]:
    """对每个日期只用当时已经到期、已知结果的历史样本估计维度表现。

    返回 (S_dynamic, 每日权重明细 DataFrame)。
    """
    H = HORIZON_DAYS[horizon]
    prior = PRIOR_WEIGHTS[horizon]
    active = [d for d in BACKTEST_DIMS if prior.get(d, 0) > 0]
    dates = sorted(df["date"].unique())
    date_idx = {d: int(g["date_idx"].iloc[0]) for d, g in df.groupby("date")}
    ic_by_date = {}
    for d in active:
        ic_by_date[d] = _ic_series(df, f"score_{d}")
    out = pd.Series(0.0, index=df.index)
    rows = []
    for dt in dates:
        cur_idx = date_idx[dt]
        eligible = [d for d in dates if date_idx[d] + H <= cur_idx]
        perf = {d: 1.0 for d in active}
        if eligible:
            past = df[df["date"].isin(eligible)]
            for d in active:
                ics = [ic_by_date[d].get(x) for x in eligible if x in ic_by_date[d].index]
                mean_ic = float(np.mean(ics)) if ics else None
                s = pd.to_numeric(past[f"score_{d}"], errors="coerce")
                ex = pd.to_numeric(past["excess_pct"], errors="coerce")
                mask = s.notna() & ex.notna() & (s != 0) & (ex != 0)
                hit = float((np.sign(s[mask]) == np.sign(ex[mask])).mean()) if mask.any() else None
                perf[d] = performance_factor({"rank_ic": mean_ic, "hit_rate": hit})
        idx = df.index[df["date"] == dt]
        for i in idx:
            raw = {}
            for d in active:
                conf = float(df.at[i, f"conf_{d}"]) if f"conf_{d}" in df.columns else 0.5
                raw[d] = float(prior[d]) * float(perf[d]) * (max(conf, 0.05) ** 0.5)
            w = _bounded_normalize(raw, cap=0.5, floor=0.0)
            out.at[i] = sum(w[d] * float(df.at[i, f"score_{d}"]) for d in active)
        rows.append({"date": dt, "perf": perf, "eligible_dates": len(eligible)})
    return out.clip(-1, 1), pd.DataFrame(rows)


def _equity_curve(df: pd.DataFrame, horizon: str) -> list[dict]:
    H = HORIZON_DAYS[horizon]
    dates = sorted(df["date"].unique())
    date_idx = {d: int(g["date_idx"].iloc[0]) for d, g in df.groupby("date")}
    chosen, last_i = [], None
    for d in dates:
        i = date_idx[d]
        if last_i is None or i - last_i >= H:
            chosen.append(d)
            last_i = i
    curve = []
    if not chosen:
        return curve
    first = df[df["date"] == chosen[0]]
    start_date = first["date"].min()
    dyn_eq = stat_eq = bm_eq = 1.0
    curve.append({"date": chosen[0], "label": "起点", "dynamic": 1.0, "static": 1.0, "benchmark": 1.0})
    for d in chosen:
        g = df[df["date"] == d]
        k = min(3, len(g))
        if k == 0:
            continue
        dyn = g.nlargest(k, "S_dynamic")
        sta = g.nlargest(k, "S_static")
        dyn_ret = float(dyn["realized_pct"].mean()) / 100.0
        sta_ret = float(sta["realized_pct"].mean()) / 100.0
        bm_ret = float(g["benchmark_pct"].mean()) / 100.0
        dyn_eq *= (1.0 + dyn_ret)
        stat_eq *= (1.0 + sta_ret)
        bm_eq *= (1.0 + bm_ret)
        curve.append({"date": d, "label": d, "dynamic": round(dyn_eq, 4), "static": round(stat_eq, 4),
                      "benchmark": round(bm_eq, 4)})
    return curve


def run_backtest(ctx: dict, progress=None, return_samples: bool = False):
    samples_out = {}
    out = {"model_version": MODEL_VERSION, "created_at": datetime.now().astimezone().isoformat(timespec="seconds"),
           "eval_start": EVAL_START, "horizons": {}, "notes": [
               "回测只覆盖数据足够长的 D1 / D2 / D6 / D7；D3 / D4 / D5 / D8 / D9 尚未纳入回测。",
               "Top 3 等权组合为非重叠调仓日的历史回放，未扣交易成本与滑点，不代表实盘收益。",
               "动态权重回测只使用当时已到期且已知结果的历史样本，是正式权重的简化版（不含 regime/反馈）。",
           ]}
    for horizon in ("5D", "20D", "60D"):
        _log(f"[backtest] building samples {horizon} ...", progress)
        df, eval_idx = _build_samples(ctx, horizon, progress)
        if len(df) == 0:
            out["horizons"][horizon] = {"error": "没有可评估样本"}
            continue
        df["S_static"] = _static_score(df, horizon)
        df["S_dynamic"], dyn_weights = _dynamic_backtest(df, horizon)
        samples_out[horizon] = df.copy()
        dim_metrics = {}
        for d in BACKTEST_DIMS:
            m = _metric_summary(df, f"score_{d}")
            dim_metrics[d] = m
        metrics_dynamic = _metric_summary(df, "S_dynamic")
        metrics_static = _metric_summary(df, "S_static")
        dates = sorted(df["date"].unique())
        split_pos = max(1, int(len(dates) * 0.6))
        train_dates, test_dates = dates[:split_pos], dates[split_pos:]
        train = df[df["date"].isin(train_dates)]
        test = df[df["date"].isin(test_dates)]
        y_all = (df["excess_pct"] > 0).astype(int).values
        y_test = (test["excess_pct"] > 0).astype(int).values
        params_train = fit_logistic(train["S_dynamic"], (train["excess_pct"] > 0).astype(int))
        params_all = fit_logistic(df["S_dynamic"], y_all)
        test_probs = np.array([predict_probability(float(s), params_train) for s in test["S_dynamic"]], dtype=float)
        brier = float(np.mean((test_probs - y_test) ** 2)) if len(test) else None
        base_rate = float((train["excess_pct"] > 0).mean()) if len(train) else 0.5
        brier_baseline = float(np.mean((base_rate - y_test) ** 2)) if len(test) else None
        brier_skill = (1.0 - brier / brier_baseline) if (brier is not None and brier_baseline) else None
        exp_model = fit_expected_return(df["S_dynamic"], df["excess_pct"])
        curve = _equity_curve(df, horizon)
        if curve:
            eq_summary = {
                "dynamic_final": curve[-1]["dynamic"], "static_final": curve[-1]["static"],
                "benchmark_final": curve[-1]["benchmark"], "points": len(curve),
            }
        else:
            eq_summary = {}
        dyn_ic = metrics_dynamic.get("rank_ic") or 0.0
        grade = ("弱正 · 待积累" if dyn_ic > 0.03 else "微弱正 · 待观察" if dyn_ic > 0.0 else "未通过 · 负 IC")
        out["horizons"][horizon] = {
            "horizon": horizon, "days": HORIZON_DAYS[horizon], "step_days": STEP_BY_HORIZON[horizon],
            "validation_grade": grade,
            "sample": {"n_samples": int(len(df)), "n_dates": int(df["date"].nunique()),
                       "date_start": dates[0], "date_end": dates[-1]},
            "scores": {"dynamic": metrics_dynamic, "static": metrics_static, "dimension_metrics": dim_metrics},
            "oos": {
                "start": test_dates[0] if test_dates else None, "end": test_dates[-1] if test_dates else None,
                "n_samples": int(len(test)), "n_dates": int(len(test_dates)),
                "dynamic": _metric_summary(test, "S_dynamic"), "static": _metric_summary(test, "S_static"),
                "brier": round(brier, 4) if brier is not None else None,
                "brier_baseline": round(brier_baseline, 4) if brier_baseline is not None else None,
                "brier_skill": round(brier_skill, 4) if brier_skill is not None else None,
            },
            "calibration": {"params": params_train, "all_params": params_all,
                            "bins": _calibration_bins(test_probs, y_test)},
            "expected_return_model": exp_model,
            "threshold_pct": THRESHOLD_BY_HORIZON[horizon],
            "equity_curve": curve, "equity_summary": eq_summary,
            "dynamic_weight_dates": int(len(dyn_weights)),
            "test_dates": {"train": [train_dates[0], train_dates[-1]] if train_dates else None,
                           "holdout": [test_dates[0], test_dates[-1]] if test_dates else None},
        }
        _log(f"[backtest] {horizon} done: n={len(df)}, dyn hit={metrics_dynamic.get('hit_rate')}, "
             f"IC={metrics_dynamic.get('rank_ic')}, brier={brier}", progress)
    if return_samples:
        return out, samples_out
    return out
