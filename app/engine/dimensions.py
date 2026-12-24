"""D1–D10 独立维度评估器。

约定：
- 每个评估器在给定 (标的, as-of, horizon) 时输出 score ∈ [-1, 1]（对预测期超额收益的方向性判断）、
  confidence ∈ [0,1]、subscores、rationale 与 metrics。
- 融合前互不引用其他维度的分数（可在证据里交叉解释，但不进入本维度得分）。
- 所有打分只用 `<= as_of` 的数据；回测时由调用方切片传入。
- D10 为约束型维度：score=0，不参与方向权重，只给 risk_budget。
"""
from __future__ import annotations

import json
import math
from datetime import datetime, date

import numpy as np
import pandas as pd

from ..config import DIM_BASE_RELIABILITY, DIMENSION_BY_ID, UNIVERSE_BY_CODE
from .indicators import find_levels, add_indicators


# ---------------------------------------------------------------------------
# 基础工具
# ---------------------------------------------------------------------------
def _clip(x: float, lo: float = -1.0, hi: float = 1.0) -> float:
    return float(max(lo, min(hi, x)))


def _tanh(x: float, scale: float = 1.0) -> float:
    try:
        return float(np.tanh(float(x) / scale))
    except Exception:  # noqa: BLE001
        return 0.0


def _safe(x, default=0.0) -> float:
    try:
        if x is None:
            return default
        v = float(x)
        if not math.isfinite(v):
            return default
        return v
    except (TypeError, ValueError):
        return default


def _num(row: dict | pd.Series | None, key: str, default=None):
    if row is None:
        return default
    try:
        v = row.get(key)
    except Exception:  # noqa: BLE001
        return default
    if v is None or (isinstance(v, float) and math.isnan(v)):
        return default
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def _r(x, n=3):
    if x is None:
        return None
    try:
        v = float(x)
        if not math.isfinite(v):
            return None
        return round(v, n)
    except (TypeError, ValueError):
        return None


def _fmt_yi(x) -> str:
    if x is None:
        return "—"
    v = float(x)
    if abs(v) >= 1e8:
        return f"{v / 1e8:.2f}亿"
    if abs(v) >= 1e4:
        return f"{v / 1e4:.1f}万"
    return f"{v:.0f}"


def _confidence(dim_id: str, subscores: list[dict], coverage: float = 1.0,
                extra_penalty: float = 1.0) -> tuple[float, dict]:
    """置信度 = 基础可靠度 × 一致性调整 × 数据覆盖 × 额外惩罚。"""
    base = DIM_BASE_RELIABILITY.get(dim_id, 0.55)
    vals = [float(s.get("value", 0.0)) for s in subscores]
    if len(vals) >= 2:
        agreement = float(max(0.0, 1.0 - np.std(vals) / 0.6))
    else:
        agreement = 0.7
    conf = base * (0.85 + 0.30 * agreement) * max(0.25, min(1.0, coverage)) * extra_penalty
    conf = _clip(conf, 0.05, 0.95)
    detail = {"base": base, "agreement": round(agreement, 3), "coverage": round(coverage, 3),
              "extra_penalty": round(extra_penalty, 3)}
    return round(conf, 3), detail


def _sub(name: str, value: float, weight: float, evidence: str) -> dict:
    return {"name": name, "value": _r(_clip(value), 3), "weight": weight, "evidence": evidence}


def _result(dim_id: str, score: float, confidence: float, subscores: list[dict],
            rationale: str, metrics: dict | None = None, coverage: float = 1.0,
            extra: dict | None = None) -> dict:
    meta = DIMENSION_BY_ID[dim_id]
    out = {
        "dimension": dim_id, "id": dim_id, "name": meta["name"], "short": meta["short"],
        "kind": meta.get("kind", "direction"),
        "score": _r(_clip(score), 3) if meta.get("kind", "direction") == "direction" else 0.0,
        "confidence": _r(confidence, 3),
        "subscores": subscores,
        "rationale": rationale,
        "metrics": metrics or {},
        "coverage": _r(coverage, 3),
        "frequency": meta["frequency"],
        "frequency_code": meta["freq_code"],
        "horizon_focus": meta["horizon_focus"],
        "model_version": "v0.1.0",
    }
    if extra:
        out.update(extra)
    return out


# ---------------------------------------------------------------------------
# D1 价格结构与技术面
# ---------------------------------------------------------------------------
def score_d1(f: pd.DataFrame) -> dict:
    """f 为 add_indicators 后截至 as_of 的日线切片（至少 60 行）。"""
    if f is None or len(f) < 25:
        return _result("D1", 0.0, 0.15, [], "K 线数据不足，无法评估价格结构。", {}, coverage=0.2)
    last = f.iloc[-1]
    c = _safe(last.get("close"), 0.0)
    if c <= 0:
        return _result("D1", 0.0, 0.15, [], "价格数据异常。", {}, coverage=0.2)
    ma20 = _safe(last.get("ma20"), c)
    ma60 = _safe(last.get("ma60"), ma20)
    slope20 = _safe(last.get("ma20_slope"), 0.0)
    levels = find_levels(f)
    sup, res = levels["support"], levels["resistance"]

    # 1) 趋势结构
    trend = (0.40 * _tanh(c / ma20 - 1.0, 0.04) + 0.30 * _tanh(ma20 / ma60 - 1.0, 0.025)
             + 0.30 * _tanh(slope20, 0.02))
    trend = _clip(trend)
    if trend > 0.2:
        trend_txt = "均线结构偏多"
    elif trend < -0.2:
        trend_txt = "均线结构偏空"
    else:
        trend_txt = "均线结构中性"
    trend_ev = f"{trend_txt}：收盘 {c:.2f} / MA20 {ma20:.2f} / MA60 {ma60:.2f}，MA20 的 10 日斜率 {slope20 * 100:+.1f}%"

    # 2) 动量
    rsi = _safe(last.get("rsi"), 50.0)
    j = _safe(last.get("kdj_j"), 50.0)
    macd_hist = _safe(last.get("macd_hist"), 0.0)
    rsi_s = _tanh((rsi - 50.0) / 20.0)
    kdj_s = _tanh((j - 50.0) / 40.0)
    macd_s = _tanh(macd_hist / max(c * 0.01, 1e-6))
    momentum = 0.35 * rsi_s + 0.30 * kdj_s + 0.35 * macd_s
    heat_penalty = 0.0
    if rsi >= 82:
        momentum -= 0.12
        heat_penalty += 0.06
    if j >= 110:
        momentum -= 0.08
        heat_penalty += 0.04
    momentum = _clip(momentum)
    mom_ev = f"RSI14 {rsi:.1f}，KDJ-J {j:.1f}，MACD 柱 {macd_hist:+.3f}" + ("（短线偏热，已扣分）" if heat_penalty else "")

    # 3) 点位与风险收益
    up = max(res - c, 1e-6)
    down = max(c - sup, 1e-6)
    rr = up / down
    rr_s = _tanh(math.log(max(rr, 0.05)))
    prev_high20 = _safe(f["high"].iloc[-21:-1].max() if len(f) > 21 else res, res)
    prev_low20 = _safe(f["low"].iloc[-21:-1].min() if len(f) > 21 else sup, sup)
    prev_high60 = _safe(f["high"].iloc[-61:-1].max() if len(f) > 61 else prev_high20, prev_high20)
    prev_low60 = _safe(f["low"].iloc[-61:-1].min() if len(f) > 61 else prev_low20, prev_low20)
    vr = _safe(last.get("vol_ratio20"), 1.0)
    breakout = 0.0
    if c > prev_high60 and vr > 1.15:
        breakout = 0.7
    elif c < prev_low60:
        breakout = -0.7
    elif c > prev_high20:
        breakout = 0.3
    elif c < prev_low20:
        breakout = -0.3
    position = _clip(0.70 * rr_s + 0.30 * breakout)
    pos_ev = f"支撑 {sup:.2f}（{levels['support_label']}）/ 压力 {res:.2f}（{levels['resistance_label']}）；风险收益比 {rr:.2f}"

    # 4) 量价配合
    tail20 = f.tail(20)
    corr = 0.0
    try:
        corr = float(tail20["ret1"].corr(tail20["volume"].pct_change()))
        if not math.isfinite(corr):
            corr = 0.0
    except Exception:  # noqa: BLE001
        corr = 0.0
    v5 = _safe(last.get("vol_ma5"), 0.0)
    v20 = _safe(last.get("vol_ma20"), v5 or 1.0)
    vratio = v5 / v20 if v20 else 1.0
    ret5 = _safe(last.get("ret5"), 0.0)
    volume_price = _clip(0.50 * _clip(corr) + 0.50 * _tanh(ret5, 0.05) * _tanh(vratio - 1.0, 0.5))
    vp_ev = f"20 日收益-成交量变化相关 {corr:+.2f}，5 日量能比 {vratio:.2f}，5 日涨跌 {ret5 * 100:+.1f}%"

    subs = [
        _sub("趋势结构", trend, 0.35, trend_ev),
        _sub("动量指标", momentum, 0.25, mom_ev),
        _sub("点位与赔率", position, 0.20, pos_ev),
        _sub("量价配合", volume_price, 0.20, vp_ev),
    ]
    score = _clip(0.35 * trend + 0.25 * momentum + 0.20 * position + 0.20 * volume_price)
    conf, conf_detail = _confidence("D1", subs, coverage=1.0)
    if heat_penalty:
        conf = round(max(0.05, conf - heat_penalty * 0.5), 3)

    direction_txt = "偏多" if score > 0.15 else "偏空" if score < -0.15 else "中性"
    rationale = (
        f"价格结构{direction_txt}（{score:+.2f}）。{trend_ev}；{mom_ev}；{pos_ev}；{vp_ev}。"
    )
    metrics = {
        "close": _r(c, 2), "ma5": _r(_safe(last.get("ma5")), 2), "ma20": _r(ma20, 2), "ma60": _r(ma60, 2),
        "ma20_slope_10d_pct": _r(slope20 * 100, 2),
        "rsi14": _r(rsi, 1), "kdj_k": _r(_safe(last.get("kdj_k")), 1), "kdj_d": _r(_safe(last.get("kdj_d")), 1),
        "kdj_j": _r(j, 1), "macd_dif": _r(_safe(last.get("macd_dif")), 3),
        "macd_dea": _r(_safe(last.get("macd_dea")), 3), "macd_hist": _r(macd_hist, 3),
        "atr": _r(levels["atr"], 2), "atr_pct": _r(levels["atr_pct"], 2),
        "support": _r(sup, 2), "support_label": levels["support_label"],
        "resistance": _r(res, 2), "resistance_label": levels["resistance_label"],
        "support_distance_pct": _r(levels["support_distance_pct"], 2),
        "resistance_distance_pct": _r(levels["resistance_distance_pct"], 2),
        "range_pos_60": _r(levels["range_pos_60"], 3), "risk_reward": _r(rr, 2),
        "vol_ratio20": _r(vr, 2), "vol_ma5_over_ma20": _r(vratio, 2),
        "ret5_pct": _r(ret5 * 100, 2), "ret20_pct": _r(_safe(last.get("ret20")) * 100, 2),
        "vol_20_annual_pct": _r(_safe(last.get("vol_20")) * 100, 1),
        "confidence_detail": conf_detail,
    }
    return _result("D1", score, conf, subs, rationale, metrics, coverage=1.0)


# ---------------------------------------------------------------------------
# D2 行业走向（自选池同业等权代理）
# ---------------------------------------------------------------------------
def build_industry_features(bars_by_code: dict[str, pd.DataFrame], benchmark_df: pd.DataFrame,
                            groups_map: dict[str, list[str]] | None = None) -> dict[str, pd.DataFrame]:
    """用同组股票等权收益构造行业代理指数并计算相对强弱特征。

    bars_by_code: code -> 日线（至少含 date, close）；benchmark_df: date, close。
    """
    close_map = {}
    for code, b in bars_by_code.items():
        s = b[["date", "close"]].dropna().copy()
        s["date"] = s["date"].astype(str).str[:10]
        close_map[code] = s.drop_duplicates("date").set_index("date")["close"].sort_index()
    closes = pd.DataFrame(close_map).sort_index()
    closes = closes.ffill()
    rets = closes.pct_change(fill_method=None)
    b = benchmark_df[["date", "close"]].dropna().copy()
    b["date"] = b["date"].astype(str).str[:10]
    bench = b.drop_duplicates("date").set_index("date")["close"].sort_index()
    bench = bench.reindex(closes.index).ffill()
    bench_idx = (1.0 + bench.pct_change(fill_method=None).fillna(0.0)).cumprod()

    groups: dict[str, pd.DataFrame] = {}
    if groups_map is None:
        groups_map = _peer_groups()
    for group, members in groups_map.items():
        members = [m for m in members if m in closes.columns]
        if not members:
            continue
        g_ret = rets[members].mean(axis=1).fillna(0.0)
        g_idx = (1.0 + g_ret).cumprod()
        g = pd.DataFrame(index=closes.index)
        g["group_index"] = g_idx
        g["rel20"] = (g_idx / g_idx.shift(20) - 1.0) - (bench_idx / bench_idx.shift(20) - 1.0)
        g["rel60"] = (g_idx / g_idx.shift(60) - 1.0) - (bench_idx / bench_idx.shift(60) - 1.0)
        g["ma20"] = g_idx.rolling(20, min_periods=10).mean()
        above20 = (closes[members] > closes[members].rolling(20, min_periods=10).mean())
        above60 = (closes[members] > closes[members].rolling(60, min_periods=20).mean())
        g["above_ma20_count"] = above20.sum(axis=1)
        g["above_ma20_ratio"] = above20.mean(axis=1)
        g["above_ma60_ratio"] = above60.mean(axis=1)
        g["group_size"] = len(members)
        g["members"] = ",".join(members)
        groups[group] = g
    return groups


def _peer_groups():
    from ..config import PEER_GROUPS
    return PEER_GROUPS


def score_d2(group_df: pd.DataFrame, group_name: str = "", stock: dict | None = None) -> dict:
    """group_df: 截至 as_of 的行业代理特征表（索引为日期）。"""
    if group_df is None or len(group_df) < 21:
        return _result("D2", 0.0, 0.15, [], "行业代理数据不足。", {}, coverage=0.2)
    g = group_df
    last = g.iloc[-1]
    rel20 = _safe(last.get("rel20"), 0.0)
    rel60 = _safe(last.get("rel60"), 0.0)
    gidx = _safe(last.get("group_index"), 1.0)
    ma20 = _safe(last.get("ma20"), gidx)
    breadth = _safe(last.get("above_ma20_ratio"), 0.5)
    size = int(_safe(last.get("group_size"), 0))
    above_cnt = int(_safe(last.get("above_ma20_count"), 0))
    s20 = _tanh(rel20, 0.04)
    s60 = _tanh(rel60, 0.08)
    trend = _tanh(gidx / ma20 - 1.0, 0.03)
    breadth_s = _clip((breadth - 0.5) * 2.0)
    score = _clip(0.30 * s20 + 0.35 * s60 + 0.15 * trend + 0.20 * breadth_s)
    subs = [
        _sub("20日相对强弱", s20, 0.30, f"20 日相对沪深300 超额 {rel20 * 100:+.1f}%"),
        _sub("60日相对强弱", s60, 0.35, f"60 日相对沪深300 超额 {rel60 * 100:+.1f}%"),
        _sub("行业趋势", trend, 0.15, f"代理指数相对 MA20 {((gidx / ma20 - 1) * 100):+.1f}%"),
        _sub("组内广度", breadth_s, 0.20, f"{above_cnt}/{size} 只成分站上 MA20（{breadth * 100:.0f}%）"),
    ]
    coverage = 0.85 if size >= 2 else 0.35
    conf, conf_detail = _confidence("D2", subs, coverage=coverage)
    if size < 2:
        conf = round(min(conf, 0.45), 3)
    direction_txt = "偏强" if score > 0.15 else "偏弱" if score < -0.15 else "中性"
    rationale = (
        f"行业代理（{group_name}，{size} 只等权）{direction_txt}（{score:+.2f}）：20 日相对沪深300 超额 {rel20 * 100:+.1f}%，"
        f"60 日 {rel60 * 100:+.1f}%；{above_cnt}/{size} 只站上 MA20；代理指数相对 MA20 {((gidx / ma20 - 1) * 100):+.1f}%。"
        f"口径为自选池同业等权代理，置信度已下调。"
    )
    metrics = {
        "group": group_name, "group_size": size, "members": last.get("members", ""),
        "rel20_pct": _r(rel20 * 100, 2), "rel60_pct": _r(rel60 * 100, 2),
        "above_ma20_count": above_cnt, "above_ma20_ratio": _r(breadth, 2),
        "group_index_vs_ma20_pct": _r((gidx / ma20 - 1) * 100, 2),
        "confidence_detail": conf_detail,
    }
    extra = {"group": group_name, "proxy": "自选池同业等权代理"}
    if size < 2:
        rationale += " 组内仅 1 只股票，行业代理即自身走势、置信度大幅下调；建议等待同组样本。"
    return _result("D2", score, conf, subs, rationale, metrics, coverage=coverage, extra=extra)


# ---------------------------------------------------------------------------
# 财务预期 helpers
# ---------------------------------------------------------------------------
def forecast_summary(fc: dict | None, price: float | None) -> dict:
    """把东财盈利预测快照行解析成统一结构。"""
    if not fc:
        return {"available": False}
    entries = []
    for i in (1, 2, 3, 4):
        y = fc.get(f"YEAR{i}")
        eps = _num(fc, f"EPS{i}")
        marker = fc.get(f"YEAR_MARK{i}")
        if y is not None and eps is not None:
            entries.append({"year": int(y), "eps": eps, "mark": marker or ""})
    entries.sort(key=lambda x: x["year"])
    out = {"available": bool(entries), "entries": entries}

    actual = [e for e in entries if str(e["mark"]).upper().startswith("A")]
    est = [e for e in entries if str(e["mark"]).upper().startswith("E")]
    cagr = None
    if actual and est:
        a, e = actual[-1], est[-1]
        yrs = e["year"] - a["year"]
        if yrs > 0 and a["eps"] > 0 and e["eps"] > 0:
            cagr = (e["eps"] / a["eps"]) ** (1.0 / yrs) - 1.0
    if cagr is None and len(est) >= 2 and est[0]["eps"] > 0 and est[-1]["eps"] > 0:
        yrs = est[-1]["year"] - est[0]["year"]
        if yrs > 0:
            cagr = (est[-1]["eps"] / est[0]["eps"]) ** (1.0 / yrs) - 1.0
    out["eps_cagr_pct"] = round(cagr * 100.0, 2) if cagr is not None else None
    hi = _num(fc, "DEC_AIMPRICEMAX")
    lo = _num(fc, "DEC_AIMPRICEMIN")
    vals = [v for v in (hi, lo) if v is not None and v > 0]
    target = sum(vals) / len(vals) if vals else None
    out["target_price"] = round(target, 2) if target else None
    out["target_high"] = hi
    out["target_low"] = lo
    out["upside_pct"] = round((target / price - 1.0) * 100.0, 2) if target and price else None
    out["analyst_count"] = int(_num(fc, "RATING_ORG_NUM", 0) or 0)
    out["rating_buy"] = int(_num(fc, "RATING_BUY_NUM", 0) or 0)
    out["rating_add"] = int(_num(fc, "RATING_ADD_NUM", 0) or 0)
    out["rating_neutral"] = int(_num(fc, "RATING_NEUTRAL_NUM", 0) or 0)
    out["rating_reduce"] = int(_num(fc, "RATING_REDUCE_NUM", 0) or 0)
    out["rating_sale"] = int(_num(fc, "RATING_SALE_NUM", 0) or 0)
    total = max(out["analyst_count"], 1)
    out["rating_bias"] = round(_clip(
        (out["rating_buy"] + 0.5 * out["rating_add"] - 0.3 * out["rating_neutral"]
         - out["rating_reduce"] - 1.2 * out["rating_sale"]) / total
    ), 3)
    return out


# ---------------------------------------------------------------------------
# D3 财务与财务预期
# ---------------------------------------------------------------------------
def score_d3(fin_rows: list[dict], forecast: dict | None, price: float | None) -> dict:
    """fin_rows: 最新在前，每条含 payload（东财 F10 主要指标原始行）或直接为原始行。"""
    if not fin_rows:
        return _result("D3", 0.0, 0.15, [], "财务数据缺失。", {}, coverage=0.1)
    def _payload(r):
        if isinstance(r, dict) and "payload" in r:
            p = r.get("payload")
            return json.loads(p) if isinstance(p, str) else p
        return r
    cur = _payload(fin_rows[0]) or {}
    prev = _payload(fin_rows[1]) if len(fin_rows) > 1 else None
    report_date = str(cur.get("REPORT_DATE") or (fin_rows[0].get("report_date") if isinstance(fin_rows[0], dict) else ""))[:10]
    report_name = cur.get("REPORT_DATE_NAME") or cur.get("REPORT_TYPE") or (fin_rows[0].get("report_name") if isinstance(fin_rows[0], dict) else "")
    rev_yoy = _num(cur, "TOTALOPERATEREVETZ", 0.0)
    np_yoy = _num(cur, "PARENTNETPROFITTZ", None)
    if np_yoy is None:
        np_yoy = _num(cur, "KCFJCXSYJLRTZ", 0.0)
    ded_yoy = _num(cur, "KCFJCXSYJLRTZ", np_yoy)
    roe = _num(cur, "ROEJQ", 0.0)
    gm = _num(cur, "XSMLL", 0.0)
    gm_chg = _num(cur, "XSMLL_TB", 0.0)
    net_margin = _num(cur, "XSJLL", None)
    ocf_ratio = _num(cur, "JYXJLYYSR", None)
    eps = _num(cur, "EPSJB", None)
    bps = _num(cur, "BPS", None)
    debt_ratio = _num(cur, "ZCFZL", None)

    rev = _num(cur, "TOTALOPERATEREVE", None)
    profit = _num(cur, "PARENTNETPROFIT", None)

    # 增长
    growth = 0.45 * _tanh(rev_yoy, 25.0) + 0.55 * _tanh(np_yoy, 35.0)
    growth = _clip(growth)

    # 盈利质量
    cash_conv = None
    if ocf_ratio is not None and net_margin not in (None, 0):
        cash_conv = ocf_ratio / (net_margin / 100.0) if net_margin > 0 else None
    cash_conv_s = _tanh((cash_conv - 0.8), 0.5) if cash_conv is not None else 0.0
    quality = _clip(0.40 * _tanh(roe, 12.0) + 0.30 * _tanh(gm_chg, 2.0) + 0.30 * cash_conv_s)

    # 增长加速度：单季同比相对累计同比
    sq_rev = _num(cur, "DJD_TOI_YOY", None)
    sq_np = _num(cur, "DJD_DPNP_YOY", None)
    accel = 0.0
    if sq_rev is not None:
        accel += 0.5 * _tanh(sq_rev - rev_yoy, 15.0)
    if sq_np is not None:
        accel += 0.5 * _tanh(sq_np - np_yoy, 20.0)
    accel = _clip(accel)

    # 一致预期与目标价
    fs = forecast_summary(forecast, price)
    expectation = 0.0
    fs_available = bool(fs.get("available"))
    if fs_available:
        eps_cagr = fs.get("eps_cagr_pct") or 0.0
        upside = fs.get("upside_pct") or 0.0
        bias = fs.get("rating_bias") or 0.0
        coverage_factor = 1.0 if fs.get("analyst_count", 0) >= 5 else 0.6
        expectation = _clip(0.40 * _tanh(eps_cagr, 15.0) + 0.40 * _tanh(upside, 15.0) + 0.20 * bias) * coverage_factor

    weighted = 0.30 * growth + 0.25 * quality + 0.20 * accel + 0.25 * expectation
    score = _clip(weighted)

    subs = [
        _sub("增长", growth, 0.30, f"营收同比 {rev_yoy:+.1f}%，归母净利润同比 {np_yoy:+.1f}%"),
        _sub("盈利质量", quality, 0.25, f"ROE {roe:.1f}%，毛利率 {gm:.1f}%（同比 {gm_chg:+.1f}pp）"
             + (f"，经营现金流/净利润 {cash_conv:.2f}" if cash_conv is not None else "，现金流覆盖缺失")),
        _sub("增长加速度", accel, 0.20, f"单季营收同比 {sq_rev if sq_rev is not None else '—'}%，"
             f"单季净利润同比 {sq_np if sq_np is not None else '—'}%（对比累计口径）"),
        _sub("一致预期", expectation, 0.25,
             (f"一致 EPS 年化增速 {fs.get('eps_cagr_pct')}%，目标价隐含空间 {fs.get('upside_pct')}%，"
              f"覆盖 {fs.get('analyst_count')} 家，评级偏向 {fs.get('rating_bias')}") if fs_available
             else "暂无分析师一致预期数据"),
    ]
    coverage = 1.0 if fs_available else 0.72
    conf, conf_detail = _confidence("D3", subs, coverage=coverage)
    if not fs_available:
        conf = round(conf * 0.82, 3)

    direction_txt = "偏多" if score > 0.15 else "偏空" if score < -0.15 else "中性"
    rationale = (
        f"财务与预期{direction_txt}（{score:+.2f}，{report_name}，{report_date}）。"
        f"营收同比 {rev_yoy:+.1f}%、归母净利润同比 {np_yoy:+.1f}%；ROE {roe:.1f}%、毛利率同比 {gm_chg:+.1f}pp；"
        + (f"一致预期 EPS 年化增速 {fs.get('eps_cagr_pct')}%、目标价空间 {fs.get('upside_pct')}%。" if fs_available
           else "暂无一致预期，预期差部分缺失，置信度下调。")
        + "一致预期为当前快照，无历史修订序列。"
    )
    metrics = {
        "report_date": report_date, "report_name": report_name,
        "revenue": rev, "net_profit": profit, "eps": eps, "bps": bps,
        "revenue_yoy_pct": _r(rev_yoy, 2), "net_profit_yoy_pct": _r(np_yoy, 2), "deducted_yoy_pct": _r(ded_yoy, 2),
        "roe_pct": _r(roe, 2), "gross_margin_pct": _r(gm, 2), "gross_margin_change_pp": _r(gm_chg, 2),
        "net_margin_pct": _r(net_margin, 2), "debt_ratio_pct": _r(debt_ratio, 2),
        "ocf_to_revenue_pct": _r(ocf_ratio * 100 if ocf_ratio is not None else None, 2) if ocf_ratio is not None and abs(ocf_ratio) < 5 else _r(ocf_ratio, 2),
        "cash_conversion": _r(cash_conv, 2),
        "single_quarter_revenue_yoy_pct": _r(sq_rev, 2), "single_quarter_profit_yoy_pct": _r(sq_np, 2),
        "forecast": fs,
        "confidence_detail": conf_detail,
    }
    return _result("D3", score, conf, subs, rationale, metrics, coverage=coverage)


# ---------------------------------------------------------------------------
# D4 宏观经济周期
# ---------------------------------------------------------------------------
def build_macro_context(obs: list[dict]) -> dict:
    """把宏观观测聚合成最新值、变化与综合增长动能分数。"""
    if not obs:
        return {"available": False, "series": {}, "growth_score": 0.0, "cycle_label": "数据不足"}
    df = pd.DataFrame(obs)
    df["date"] = df["date"].astype(str).str[:10]
    df["value"] = pd.to_numeric(df["value"], errors="coerce")
    series = {}
    for name, g in df.dropna(subset=["value"]).groupby("series"):
        g = g.sort_values("date").drop_duplicates("date", keep="last")
        series[name] = g[["date", "value"]].reset_index(drop=True)
    def latest(name):
        s = series.get(name)
        return float(s["value"].iloc[-1]) if s is not None and len(s) else None
    def prev(name):
        s = series.get(name)
        return float(s["value"].iloc[-2]) if s is not None and len(s) > 1 else None
    def val_at_least_days_ago(name, days):
        s = series.get(name)
        if s is None or not len(s):
            return None
        cutoff = (pd.Timestamp(s["date"].iloc[-1]) - pd.Timedelta(days=days)).strftime("%Y-%m-%d")
        sub = s[s["date"] <= cutoff]
        return float(sub["value"].iloc[-1]) if len(sub) else None
    macro = {k: latest(k) for k in series}
    pmi = macro.get("pmi_mfg")
    pmi_non = macro.get("pmi_nonmfg")
    pmi_prev = prev("pmi_mfg")
    if pmi is None:
        return {"available": False, "series": series, "growth_score": 0.0, "cycle_label": "数据不足"}
    pmi_level = 0.6 * _tanh((pmi - 50.0), 1.5) + 0.4 * _tanh(((pmi_non if pmi_non is not None else pmi) - 50.0), 1.5)
    pmi_mom = _tanh((pmi - pmi_prev), 0.8) if pmi_prev is not None else 0.0
    pmi_score = _clip(0.75 * pmi_level + 0.25 * pmi_mom)
    gdp = macro.get("gdp_yoy")
    retail = macro.get("retail_yoy")
    gdp_score = _tanh((gdp - 5.0), 1.0) if gdp is not None else 0.0
    retail_score = _tanh((retail - 4.0), 3.0) if retail is not None else 0.0
    m1 = macro.get("m1_yoy")
    m2 = macro.get("m2_yoy")
    money_score = 0.5 * _tanh((m1 - 3.0), 3.0) + 0.5 * _tanh((m2 - 7.0), 2.0) if m1 is not None and m2 is not None else 0.0
    growth_score = _clip(0.40 * pmi_score + 0.20 * gdp_score + 0.20 * retail_score + 0.20 * money_score)

    lpr_now = macro.get("lpr_1y")
    lpr_old = val_at_least_days_ago("lpr_1y", 60)
    rrr_now = macro.get("rrr_large")
    rrr_prev = prev("rrr_large")
    lpr_change = (lpr_now - lpr_old) if (lpr_now is not None and lpr_old is not None) else 0.0
    rrr_change = (rrr_now - rrr_prev) if (rrr_now is not None and rrr_prev is not None) else 0.0
    monetary_score = _clip(
        0.40 * _tanh(-lpr_change, 0.20) + 0.25 * _tanh(-rrr_change, 0.5)
        + 0.20 * _tanh((m2 or 0.0) - 7.0, 2.0) + 0.15 * _tanh((m1 or 0.0) - 3.0, 3.0)
    )

    if pmi < 50:
        cycle = "收缩边际改善" if (pmi_prev is not None and pmi > pmi_prev) else "收缩"
    else:
        cycle = "扩张" if (pmi_prev is None or pmi >= pmi_prev) else "扩张放缓"
    return {
        "available": True, "series": series, "latest": macro,
        "pmi_change": pmi - pmi_prev if pmi_prev is not None else None,
        "components": {"pmi_score": _r(pmi_score), "gdp_score": _r(gdp_score), "retail_score": _r(retail_score),
                       "money_score": _r(money_score), "growth_score": _r(growth_score),
                       "monetary_score": _r(monetary_score), "lpr_change": _r(lpr_change),
                       "rrr_change": _r(rrr_change)},
        "growth_score": growth_score, "monetary_score": monetary_score,
        "cycle_label": cycle,
    }


def score_d4(macro_ctx: dict, stock: dict) -> dict:
    if not macro_ctx.get("available"):
        return _result("D4", 0.0, 0.12, [], "宏观数据缺失。", {}, coverage=0.1)
    sens = float(stock.get("macro_sensitivity", 1.0))
    growth = float(macro_ctx["growth_score"])
    score = _clip(growth * sens)
    comps = macro_ctx.get("components", {})
    ms = {k: macro_ctx.get("latest", {}).get(k) for k in ("pmi_mfg", "pmi_nonmfg", "gdp_yoy", "retail_yoy", "m1_yoy", "m2_yoy", "cpi_yoy", "ppi_yoy")}
    subs = [
        _sub("PMI 合成", _safe(comps.get("pmi_score")), 0.40,
             f"制造业 PMI {ms['pmi_mfg']}（前值 {macro_ctx.get('pmi_change') and round(ms['pmi_mfg'] - macro_ctx['pmi_change'], 1)}），"
             f"非制造业 {ms['pmi_nonmfg']}；相对 50 荣枯线"),
        _sub("GDP 与消费", _safe(0.5 * (_safe(comps.get("gdp_score")) + _safe(comps.get("retail_score")))), 0.20,
             f"GDP 同比 {ms.get('gdp_yoy')}%，社零同比 {ms.get('retail_yoy')}%"),
        _sub("货币活性", _safe(comps.get("money_score")), 0.20, f"M1 同比 {ms.get('m1_yoy')}%，M2 同比 {ms.get('m2_yoy')}%"),
        _sub("公司敏感度", _clip(sens / 1.2), 0.20, f"行业先验敏感度 {sens:.2f} × 宏观增长动能 {growth:+.2f}"),
    ]
    conf, conf_detail = _confidence("D4", subs, coverage=0.9)
    direction_txt = "顺风" if score > 0.1 else "逆风" if score < -0.1 else "中性"
    rationale = (
        f"宏观周期对该公司{direction_txt}（{score:+.2f}）。周期位置：{macro_ctx.get('cycle_label')}；"
        f"PMI {ms['pmi_mfg']} / {ms['pmi_nonmfg']}，GDP 同比 {ms.get('gdp_yoy')}%，社零 {ms.get('retail_yoy')}%，"
        f"M1 {ms.get('m1_yoy')}% / M2 {ms.get('m2_yoy')}%。增长动能 {growth:+.2f} × 行业敏感度 {sens:.2f}。"
        f"CPI {ms.get('cpi_yoy')}%，PPI {ms.get('ppi_yoy')}%。"
    )
    metrics = {
        "macro": {k: _r(v, 2) for k, v in ms.items()},
        "growth_score": _r(growth), "macro_sensitivity": sens,
        "cycle_label": macro_ctx.get("cycle_label"), "pmi_change": _r(macro_ctx.get("pmi_change"), 2),
        "components": comps, "confidence_detail": conf_detail,
    }
    return _result("D4", score, conf, subs, rationale, metrics, coverage=0.9)


# ---------------------------------------------------------------------------
# D5 金融政策
# ---------------------------------------------------------------------------
def score_d5(events: list[dict], macro_ctx: dict, industry: str, as_of: str) -> dict:
    try:
        today = datetime.strptime(str(as_of)[:10], "%Y-%m-%d").date()
    except ValueError:
        today = date.today()
    matched = []
    total_impact = 0.0
    for ev in events or []:
        try:
            industries = ev.get("industries")
            if isinstance(industries, str):
                industries = json.loads(industries)
            if not isinstance(industries, list):
                industries = ["*"]
            if "*" not in industries and industry not in industries:
                continue
            dt = datetime.strptime(str(ev.get("date"))[:10], "%Y-%m-%d").date()
            age = (today - dt).days
            if age < 0 or age > 365:
                continue
            decay = 0.5 ** (age / 60.0)
            impact = float(ev.get("stance", 0.0)) * float(ev.get("strength", 0.0)) * decay
            total_impact += impact
            matched.append({
                "id": ev.get("id"), "date": str(ev.get("date"))[:10], "title": ev.get("title"),
                "stance": ev.get("stance"), "strength": ev.get("strength"), "age_days": age,
                "decay_weight": round(decay, 3), "impact": round(impact, 3),
                "summary": ev.get("summary"), "source_url": ev.get("source_url"),
                "source_name": ev.get("source_name"),
            })
        except Exception:  # noqa: BLE001
            continue
    matched.sort(key=lambda x: x["impact"], reverse=True)
    event_score = _tanh(total_impact, 1.0 / 1.25) if total_impact else 0.0
    monetary = _safe((macro_ctx or {}).get("monetary_score"), 0.0)
    score = _clip(0.70 * event_score + 0.30 * monetary)
    subs = [
        _sub("政策事件脉冲", event_score, 0.70,
             (f"最近 60 日衰减后累计影响 {total_impact:+.2f}，匹配 {len(matched)} 条事件；"
              + (f"最新：{matched[0]['title']}（{matched[0]['date']}）" if matched else "近期无匹配事件"))),
        _sub("货币条件代理", monetary, 0.30,
             f"LPR / 存准率变化与 M1/M2 的组合分数 {monetary:+.2f}"),
    ]
    conf, conf_detail = _confidence("D5", subs, coverage=0.85 if matched else 0.55)
    if matched:
        latest_age = min(e["age_days"] for e in matched)
        if latest_age <= 30:
            conf = round(min(0.7, conf + 0.05), 3)
    direction_txt = "偏松 / 偏暖" if score > 0.15 else "偏紧 / 偏冷" if score < -0.15 else "中性"
    rationale = (
        f"政策维度{direction_txt}（{score:+.2f}）。"
        + (f"匹配到 {len(matched)} 条政策事件，衰减后影响 {total_impact:+.2f}；最新权重最高：{matched[0]['title']}。"
           if matched else "近期没有匹配到该行业的政策事件。")
        + f" 货币条件代理分数 {monetary:+.2f}。事件表人工维护，且政策是否已被定价需另行判断。"
    )
    metrics = {
        "events": matched[:5], "event_score": _r(event_score), "monetary_score": _r(monetary),
        "total_impact": _r(total_impact), "confidence_detail": conf_detail,
    }
    return _result("D5", score, conf, subs, rationale, metrics, coverage=0.85 if matched else 0.55)


# ---------------------------------------------------------------------------
# D6 资金流向
# ---------------------------------------------------------------------------
def score_d6(flow_df: pd.DataFrame, ret5_pct: float | None = None) -> dict:
    if flow_df is None or len(flow_df) < 5:
        return _result("D6", 0.0, 0.15, [], "资金流数据不足。", {}, coverage=0.2)
    f = flow_df.sort_values("date").copy()
    for c in ("main_net", "total_amount", "super_net", "large_net", "medium_net", "small_net"):
        if c in f.columns:
            f[c] = pd.to_numeric(f[c], errors="coerce")
    def window(n):
        sub = f.tail(n)
        amt = sub["total_amount"].sum()
        net = sub["main_net"].sum()
        ratio = (net / amt * 100.0) if amt and amt > 0 else 0.0
        return net, ratio
    net5, r5 = window(5)
    net10, r10 = window(10)
    net20, r20 = window(20)
    last10 = f.tail(10)
    pos_days = int((last10["main_net"] > 0).sum())
    persist = _clip((pos_days / max(len(last10), 1) - 0.5) * 2.0)
    direction_up = 1.0 if r5 > 0 else -1.0 if r5 < 0 else 0.0
    if ret5_pct is None:
        alignment = 0.0
    else:
        price_up = 1.0 if ret5_pct > 0 else -1.0 if ret5_pct < 0 else 0.0
        alignment = direction_up if (direction_up != 0 and price_up == direction_up) else 0.0
    s5 = _tanh(r5, 4.0)
    s10 = _tanh(r10, 6.0)
    score = _clip(0.30 * s5 + 0.30 * s10 + 0.20 * persist + 0.20 * alignment)
    subs = [
        _sub("5日主力净流入率", s5, 0.30, f"近 5 日主力净流入 {_fmt_yi(net5)}，占成交额 {r5:+.2f}%"),
        _sub("10日主力净流入率", s10, 0.30, f"近 10 日主力净流入 {_fmt_yi(net10)}，占成交额 {r10:+.2f}%"),
        _sub("流入持续性", persist, 0.20, f"近 10 日有 {pos_days} 日主力净流入为正"),
        _sub("量价背离", alignment, 0.20,
             f"5 日股价 {ret5_pct:+.1f}% 与 5 日主力净流入方向{'一致' if alignment else '背离/缺失'}（同向做确认）" if ret5_pct is not None else "缺少 5 日价格变化"),
    ]
    conf, conf_detail = _confidence("D6", subs, coverage=1.0)
    direction_txt = "净流入偏多" if score > 0.15 else "净流出偏空" if score < -0.15 else "中性"
    rationale = (
        f"资金流{direction_txt}（{score:+.2f}）。近 5 日主力净流入 {_fmt_yi(net5)}（占成交额 {r5:+.2f}%），"
        f"10 日 {_fmt_yi(net10)}（{r10:+.2f}%），20 日 {_fmt_yi(net20)}（{r20:+.2f}%）；"
        f"近 10 日 {pos_days}/10 日净流入为正；5 日价格 {ret5_pct if ret5_pct is not None else 0:+.1f}%。"
        f"口径：新浪四档资金流，主力 = 超大单 + 大单。"
    ) if ret5_pct is not None else (
        f"资金流中性（{score:+.2f}）。近 5 日主力净流入 {_fmt_yi(net5)}（{r5:+.2f}%），近 10 日 {_fmt_yi(net10)}（{r10:+.2f}%）。"
    )
    metrics = {
        "main_net_5": _r(net5, 0), "main_net_5_pct": _r(r5, 2),
        "main_net_10": _r(net10, 0), "main_net_10_pct": _r(r10, 2),
        "main_net_20": _r(net20, 0), "main_net_20_pct": _r(r20, 2),
        "positive_days_10": pos_days, "positive_ratio_10": _r(pos_days / max(len(last10), 1), 2),
        "ret5_pct": _r(ret5_pct, 2), "last_flow_date": str(f["date"].iloc[-1]),
        "confidence_detail": conf_detail,
    }
    return _result("D6", score, conf, subs, rationale, metrics, coverage=1.0)


# ---------------------------------------------------------------------------
# D7 资金热度 / 成交量能
# ---------------------------------------------------------------------------
def score_d7(f: pd.DataFrame) -> dict:
    if f is None or len(f) < 25:
        return _result("D7", 0.0, 0.15, [], "量能数据不足。", {}, coverage=0.2)
    last = f.iloc[-1]
    vol = _safe(last.get("volume"), 0.0)
    vol20 = _safe(last.get("vol_ma20"), 0.0)
    vr = vol / vol20 if vol20 else 1.0
    turnover = _safe(last.get("turnover"), None)
    hist = pd.to_numeric(f["turnover"].tail(250), errors="coerce").dropna()
    if turnover is not None and len(hist) >= 20:
        pct = float((hist <= turnover).mean())
    else:
        pct = 0.5
    # 热度：45–80 分位偏正；95 分位以上为拥挤，回落到负分
    if pct <= 0.80:
        activity = (pct - 0.45) / 0.35
    else:
        activity = 1.0 - (pct - 0.80) / 0.20 * 1.2
    activity = _clip(activity)
    v5 = _safe(last.get("vol_ma5"), vol20 or 1.0)
    v20 = vol20 or v5 or 1.0
    vratio = v5 / v20
    vol_trend = _tanh(vratio - 1.0, 0.5)
    ret5 = _safe(last.get("ret5"), 0.0)
    price_volume = _clip(_tanh(ret5, 0.05) * _tanh(vratio - 1.0, 0.4))
    score = _clip(0.35 * activity + 0.35 * vol_trend + 0.30 * price_volume)
    subs = [
        _sub("换手热度", activity, 0.35,
             f"换手率 {turnover:.2f}% 处于 250 日 {pct * 100:.0f}% 分位" if turnover is not None else "换手率缺失"),
        _sub("量能趋势", vol_trend, 0.35, f"今日量 / 20日均量 {vr:.2f}；5日均量 / 20日均量 {vratio:.2f}"),
        _sub("量价配合", price_volume, 0.30, f"5 日涨跌 {ret5 * 100:+.1f}% × 量能变化 {vratio:.2f}"),
    ]
    conf, conf_detail = _confidence("D7", subs, coverage=1.0)
    direction_txt = "量能偏强" if score > 0.15 else "量能偏弱" if score < -0.15 else "量能中性"
    rationale = (
        f"{direction_txt}（{score:+.2f}）。换手率 {turnover if turnover is not None else 0:.2f}%（250 日 {pct * 100:.0f}% 分位），"
        f"今日量比 {vr:.2f}，5/20 日均量比 {vratio:.2f}，5 日涨跌 {ret5 * 100:+.1f}%。"
        + ("换手处于高位拥挤区，已按非线性规则扣分。" if pct > 0.9 else "")
    )
    metrics = {
        "turnover_pct": _r(turnover, 2), "turnover_pctile_250": _r(pct, 2),
        "vol_ratio20": _r(vr, 2), "vol_ma5_over_ma20": _r(vratio, 2),
        "ret5_pct": _r(ret5 * 100, 2), "amplitude_pct_5d": _r(_safe(last.get("amp_ma5")), 2),
        "volume": _r(vol, 0), "vol_ma20": _r(vol20, 0), "confidence_detail": conf_detail,
    }
    return _result("D7", score, conf, subs, rationale, metrics, coverage=1.0)


# ---------------------------------------------------------------------------
# D8 估值与风险溢价（需要全池截面）
# ---------------------------------------------------------------------------
def score_d8_all(quotes: dict[str, dict], forecasts: dict[str, dict | None],
                 universe: list[dict]) -> dict[str, dict]:
    """quotes: code -> {pe_ttm, pb, price}; forecasts: code -> 原始一致预期行。"""
    rows = {}
    for s in universe:
        code = s["code"]
        q = quotes.get(code) or {}
        pe = _safe(q.get("pe_ttm"), 0.0) or None
        pb = _safe(q.get("pb"), 0.0) or None
        if pe is not None and pe <= 0:
            pe = None
        if pb is not None and pb <= 0:
            pb = None
        fs = forecast_summary(forecasts.get(code), _safe(q.get("price"), 0.0) or None)
        peg = None
        if pe and fs.get("eps_cagr_pct") and fs["eps_cagr_pct"] > 0:
            peg = pe / fs["eps_cagr_pct"]
        rows[code] = {"pe": pe, "pb": pb, "peg": peg, "group": s["peer_group"], "forecast": fs}
    valid_pe = {c: r["pe"] for c, r in rows.items() if r["pe"] and r["pe"] > 0}
    valid_pb = {c: r["pb"] for c, r in rows.items() if r["pb"] and r["pb"] > 0}
    valid_peg = {c: r["peg"] for c, r in rows.items() if r["peg"] and r["peg"] > 0}
    median_peg = float(np.median(list(valid_peg.values()))) if valid_peg else None

    # 分组内百分位；组内有效样本 < 2 时退回全池
    def percentile_in_group(code, values):
        group = rows[code]["group"]
        peers = [values[c] for c, r in rows.items() if r["group"] == group and c in values]
        if len(peers) < 2:
            peers = list(values.values())
        v = values.get(code)
        if v is None or len(peers) < 2:
            return None
        arr = np.array(peers, dtype=float)
        return float((arr < v).mean() + 0.5 * (arr == v).mean())

    out = {}
    for s in universe:
        code = s["code"]
        r = rows[code]
        pe_pct = percentile_in_group(code, valid_pe)
        pb_pct = percentile_in_group(code, valid_pb)
        pe_s = (1 - 2 * pe_pct) if pe_pct is not None else 0.0
        pb_s = (1 - 2 * pb_pct) if pb_pct is not None else 0.0
        if r["peg"] is not None and median_peg:
            peg_s = _tanh(median_peg - r["peg"], max(0.30 * median_peg, 0.2))
        else:
            peg_s = 0.0
        score = _clip(0.40 * pe_s + 0.25 * pb_s + 0.35 * peg_s)
        fs = r["forecast"]
        subs = [
            _sub("PE 相对分位", pe_s, 0.40,
                 f"PE TTM {r['pe']:.1f}x，同业组内 {pe_pct * 100:.0f}% 分位" if pe_pct is not None else "PE 缺失或为负"),
            _sub("PB 相对分位", pb_s, 0.25,
                 f"PB {r['pb']:.2f}x，同业组内 {pb_pct * 100:.0f}% 分位" if pb_pct is not None else "PB 缺失"),
            _sub("PEG 匹配", peg_s, 0.35,
                 f"PEG {r['peg']:.2f}x，全池中位 {median_peg:.2f}x" if r["peg"] and median_peg else "PEG 所需的一致预期增速缺失"),
        ]
        coverage = 0.55 + 0.15 * (pe_pct is not None) + 0.15 * (pb_pct is not None) + 0.15 * (r["peg"] is not None)
        conf, conf_detail = _confidence("D8", subs, coverage=coverage)
        direction_txt = "偏便宜" if score > 0.15 else "偏贵" if score < -0.15 else "估值中性"
        rationale = (
            f"估值{direction_txt}（{score:+.2f}）。PE TTM {r['pe'] if r['pe'] else '—'}，"
            f"同业组内分位 {('%.0f%%' % (pe_pct * 100)) if pe_pct is not None else '—'}；"
            f"PB {r['pb'] if r['pb'] else '—'}；一致预期 EPS 年化增速 {fs.get('eps_cagr_pct')}%，PEG {r['peg'] if r['peg'] else '—'}。"
            f"仅为自选池截面比较，无历史估值分位，故置信度受限。"
        )
        metrics = {
            "pe_ttm": _r(r["pe"], 2), "pb": _r(r["pb"], 2), "peg": _r(r["peg"], 2),
            "pe_percentile_group": _r(pe_pct, 2), "pb_percentile_group": _r(pb_pct, 2),
            "group": r["group"], "median_peg": _r(median_peg, 2),
            "eps_cagr_pct": fs.get("eps_cagr_pct"), "confidence_detail": conf_detail,
        }
        out[code] = _result("D8", score, conf, subs, rationale, metrics, coverage=coverage)
    return out


# ---------------------------------------------------------------------------
# D9 事件与情绪（公告标题规则）
# ---------------------------------------------------------------------------
_POSITIVE_KW = [
    ("回购", 1.0), ("增持", 1.1), ("中标", 0.9), ("签订", 0.6), ("重大合同", 1.1),
    ("预增", 1.3), ("预盈", 1.0), ("扭亏", 1.1), ("激励", 0.4), ("分红", 0.35),
    ("派息", 0.35), ("获批", 0.9), ("突破", 0.5), ("上调", 0.7), ("战略合作", 0.6),
    ("快报", 0.2), ("业绩增长", 0.6),
]
_NEGATIVE_KW = [
    ("减持", -1.2), ("质押", -0.7), ("立案", -1.8), ("问询", -0.9), ("处罚", -1.3),
    ("诉讼", -0.8), ("预减", -1.1), ("预亏", -1.3), ("亏损", -1.0), ("风险提示", -0.8),
    ("退市", -1.8), ("警示", -0.9), ("解禁", -0.5), ("终止", -0.7), ("辞职", -0.3),
    ("更正", -0.3), ("下修", -0.8), ("冻结", -1.0), ("仲裁", -0.6),
]


def classify_announcement(title: str) -> tuple[float, float]:
    """返回（原始情绪得分, 绝对重要度）。简单、可解释；证据保留原始标题。"""
    title = title or ""
    raw = 0.0
    hit_kw = []
    for kw, w in _POSITIVE_KW:
        if kw in title:
            raw += w
            hit_kw.append(f"{kw}(+{w})")
    for kw, w in _NEGATIVE_KW:
        if kw in title:
            raw += w
            hit_kw.append(f"{kw}({w})")
    # 避免多个近义词重复计数过度：对极端值做软限制
    return round(float(np.tanh(raw / 2.0)), 3), round(float(np.tanh(abs(raw) / 2.0)), 3)


def score_d9(announcements: list[dict], as_of: str) -> dict:
    """announcements: 该股票截至 as_of 的公告列表（date,title,url）。"""
    if not announcements:
        return _result("D9", 0.0, 0.18, [], "无公告数据，事件维度保持中性但低置信。", {}, coverage=0.2)
    try:
        today = datetime.strptime(str(as_of)[:10], "%Y-%m-%d").date()
    except ValueError:
        today = date.today()
    scored = []
    weighted_sum = 0.0
    for a in announcements:
        try:
            ad = datetime.strptime(str(a.get("date"))[:10], "%Y-%m-%d").date()
            age = (today - ad).days
            if age < 0 or age > 150:
                continue
            title = a.get("title") or ""
            senti, imp = classify_announcement(title)
            if senti == 0:
                continue
            decay = 0.5 ** (age / 45.0)
            contribution = senti * decay
            weighted_sum += contribution
            scored.append({
                "date": str(a.get("date"))[:10], "title": title, "url": a.get("url", ""),
                "sentiment": senti, "importance": imp, "age_days": age,
                "decay_weight": round(decay, 3), "contribution": round(contribution, 3),
            })
        except Exception:  # noqa: BLE001
            continue
    scored.sort(key=lambda x: abs(x["contribution"]), reverse=True)
    score = _clip(_tanh(weighted_sum, 2.0))
    # top events = positive/negative mix; UI can show
    top = scored[:6]
    pos_cnt = sum(1 for x in scored if x["sentiment"] > 0)
    neg_cnt = sum(1 for x in scored if x["sentiment"] < 0)
    last_date = max((x["date"] for x in scored), default=None)
    coverage = 0.4 + 0.5 * min(1.0, len(announcements) / 10.0)
    subs = [
        _sub("公告事件脉冲", score, 1.0,
             f"近 150 日识别 {len(scored)} 条有效事件（偏多 {pos_cnt} / 偏空 {neg_cnt}），衰减后净得分 {weighted_sum:+.2f}"
             + (f"；最新 {last_date}" if last_date else ""))
    ]
    conf, conf_detail = _confidence("D9", subs, coverage=coverage)
    conf = round(min(0.5, conf), 3)
    direction_txt = "偏暖" if score > 0.12 else "偏冷" if score < -0.12 else "中性"
    top_txt = "；".join(f"{x['date']} {x['title'][:34]}" for x in top[:3]) if top else "无明确方向的关键词事件"
    rationale = (
        f"事件与情绪{direction_txt}（{score:+.2f}）。近 150 日识别 {len(scored)} 条有方向的关键词公告，"
        f"偏多 {pos_cnt} / 偏空 {neg_cnt}，时间衰减后净得分 {weighted_sum:+.2f}。"
        f"代表事件：{top_txt}。当前只覆盖公告标题，未接入新闻与社交情绪。"
    )
    metrics = {
        "events": top, "event_count": len(scored), "positive_count": pos_cnt, "negative_count": neg_cnt,
        "weighted_sum": _r(weighted_sum, 3), "confidence_detail": conf_detail,
    }
    return _result("D9", score, conf, subs, rationale, metrics, coverage=coverage)


# ---------------------------------------------------------------------------
# D10 风险与流动性（约束型）
# ---------------------------------------------------------------------------
def score_d10_all(feats: dict[str, pd.DataFrame], benchmark_df: pd.DataFrame) -> dict[str, dict]:
    raw = {}
    bench = benchmark_df[["date", "close"]].copy()
    bench["date"] = bench["date"].astype(str).str[:10]
    bench["ret"] = pd.to_numeric(bench["close"], errors="coerce").pct_change()
    bench = bench.dropna(subset=["ret"]).set_index("date")["ret"]
    for code, f in feats.items():
        if f is None or len(f) < 60:
            raw[code] = None
            continue
        last = f.iloc[-1]
        close = pd.to_numeric(f["close"].tail(60), errors="coerce").dropna()
        peak = close.cummax()
        max_dd = float(abs((close / peak - 1.0).min() * 100.0)) if len(close) else None
        vol20 = _safe(last.get("vol_20")) * 100.0
        atr_pct = _safe(last.get("atr_pct"))
        avg_amount = _safe(last.get("amount_ma20"))
        # beta：用 120 日收益对齐
        rr = pd.to_numeric(f["ret1"].tail(120), errors="coerce")
        dates = f["date"].astype(str).str[:10].tail(120).values
        bser = bench.reindex(pd.Index(dates)).reset_index(drop=True)
        x = rr.reset_index(drop=True)
        pair = pd.DataFrame({"x": x.values, "b": bser.values}).dropna()
        beta = 1.0
        if len(pair) >= 30 and pair["b"].var() > 0:
            beta = float(pair["x"].cov(pair["b"]) / pair["b"].var())
        raw[code] = {"vol20": vol20, "atr_pct": atr_pct, "max_dd60": max_dd,
                     "avg_amount": avg_amount, "beta": beta}

    codes_ok = [c for c, v in raw.items() if v is not None]
    if not codes_ok:
        return {}
    def rank_pct(vals):
        s = pd.Series(vals, dtype="float64")
        return s.rank(pct=True, method="average").to_dict()
    vol_rank = rank_pct({c: raw[c]["vol20"] for c in codes_ok})
    dd_rank = rank_pct({c: raw[c]["max_dd60"] for c in codes_ok})
    beta_rank = rank_pct({c: abs(raw[c]["beta"]) for c in codes_ok})
    amt_rank = rank_pct({c: raw[c]["avg_amount"] for c in codes_ok})  # 越大流动性越好
    out = {}
    for code in codes_ok:
        r = raw[code]
        liq_risk = 1.0 - amt_rank.get(code, 0.5)
        risk_rank = _clip(0.35 * vol_rank[code] + 0.25 * dd_rank[code] + 0.20 * beta_rank[code] + 0.20 * liq_risk)
        risk_budget = round(1.0 - 0.45 * risk_rank, 2)
        risk_level = "低" if risk_rank < 0.33 else "中" if risk_rank < 0.66 else "高"
        subs = [
            _sub("波动风险", vol_rank[code], 0.35, f"20 日年化波动率 {r['vol20']:.1f}%，池内 {vol_rank[code] * 100:.0f}% 分位"),
            _sub("回撤风险", dd_rank[code], 0.25, f"60 日最大回撤 {r['max_dd60']:.1f}%，池内 {dd_rank[code] * 100:.0f}% 分位"),
            _sub("流动性风险", liq_risk, 0.20, f"20 日日均成交额 {_fmt_yi(r['avg_amount'])}，池内流动性位置 {amt_rank[code] * 100:.0f}%"),
            _sub("beta 风险", beta_rank[code], 0.20, f"120 日 beta {r['beta']:.2f}，池内 {beta_rank[code] * 100:.0f}% 分位"),
        ]
        # D10 的 confidence 直接用基础可靠度与数据覆盖
        conf = round(min(0.9, 0.80 * (0.9 + 0.1 * (1 - risk_rank))), 3)
        rationale = (
            f"风险等级：{risk_level}（池内综合分位 {risk_rank * 100:.0f}%），建议风险预算 ×{risk_budget:.2f}。"
            f"20 日年化波动 {r['vol20']:.1f}%，60 日最大回撤 {r['max_dd60']:.1f}%，beta {r['beta']:.2f}，"
            f"20 日日均成交额 {_fmt_yi(r['avg_amount'])}。"
        )
        metrics = {
            "vol20_pct": _r(r["vol20"], 1), "max_drawdown_60d_pct": _r(r["max_dd60"], 1),
            "beta_120d": _r(r["beta"], 2), "avg_amount_20d": _r(r["avg_amount"], 0),
            "atr_pct": _r(r["atr_pct"], 2), "risk_rank": _r(risk_rank, 3),
            "risk_budget": risk_budget, "risk_level": risk_level,
            "vol_rank": _r(vol_rank[code], 2), "drawdown_rank": _r(dd_rank[code], 2),
            "beta_rank": _r(beta_rank[code], 2), "liquidity_risk": _r(liq_risk, 2),
        }
        out[code] = _result("D10", 0.0, conf, subs, rationale, metrics, coverage=1.0,
                            extra={"risk_budget": risk_budget, "risk_level": risk_level, "kind": "constraint"})
    return out


# ---------------------------------------------------------------------------
# 统一调度辅助
# ---------------------------------------------------------------------------
def dim_result_neutral(dim_id: str, reason: str = "数据不足或计算失败") -> dict:
    base = DIM_BASE_RELIABILITY.get(dim_id, 0.5)
    meta = DIMENSION_BY_ID[dim_id]
    return _result(dim_id, 0.0, round(base * 0.4, 3), [], reason, {}, coverage=0.2)
