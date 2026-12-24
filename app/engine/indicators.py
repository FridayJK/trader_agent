"""技术指标与关键价格点位（全部为向量化 pandas 计算，无未来函数）。"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd


def add_indicators(df: pd.DataFrame) -> pd.DataFrame:
    """输入日线 DataFrame（date, open, high, low, close, volume, amount, turnover），返回带指标的副本。"""
    f = df.copy()
    f["date"] = f["date"].astype(str).str[:10]
    f = f.sort_values("date").drop_duplicates("date").reset_index(drop=True)
    for c in ["open", "high", "low", "close", "volume", "amount", "turnover"]:
        if c not in f.columns:
            f[c] = np.nan
        f[c] = pd.to_numeric(f[c], errors="coerce")

    close, high, low, volume = f["close"], f["high"], f["low"], f["volume"]
    f["ret1"] = close.pct_change()
    f["ret5"] = close.pct_change(5)
    f["ret20"] = close.pct_change(20)
    f["ret60"] = close.pct_change(60)

    for n in (5, 10, 20, 60):
        f[f"ma{n}"] = close.rolling(n, min_periods=n).mean()
    f["ma20_slope"] = f["ma20"] / f["ma20"].shift(10) - 1.0
    f["ma60_slope"] = f["ma60"] / f["ma60"].shift(20) - 1.0

    # RSI14 (Wilder)
    diff = close.diff()
    gain = diff.clip(lower=0.0)
    loss = (-diff.clip(upper=0.0))
    avg_gain = gain.ewm(alpha=1 / 14, adjust=False, min_periods=14).mean()
    avg_loss = loss.ewm(alpha=1 / 14, adjust=False, min_periods=14).mean()
    rs = avg_gain / avg_loss.replace(0.0, np.nan)
    rsi = 100.0 - 100.0 / (1.0 + rs)
    rsi = rsi.where(avg_loss > 0, 100.0)
    rsi = rsi.where(avg_gain.notna() & avg_loss.notna(), np.nan)
    f["rsi"] = rsi.clip(0, 100)

    # KDJ (9, 3, 3)
    low9 = low.rolling(9, min_periods=1).min()
    high9 = high.rolling(9, min_periods=1).max()
    rng = (high9 - low9).replace(0.0, np.nan)
    rsv = ((close - low9) / rng * 100.0).fillna(50.0)
    f["kdj_k"] = rsv.ewm(alpha=1 / 3, adjust=False).mean()
    f["kdj_d"] = f["kdj_k"].ewm(alpha=1 / 3, adjust=False).mean()
    f["kdj_j"] = 3.0 * f["kdj_k"] - 2.0 * f["kdj_d"]

    # MACD (12, 26, 9)
    ema12 = close.ewm(span=12, adjust=False).mean()
    ema26 = close.ewm(span=26, adjust=False).mean()
    f["macd_dif"] = ema12 - ema26
    f["macd_dea"] = f["macd_dif"].ewm(span=9, adjust=False).mean()
    f["macd_hist"] = 2.0 * (f["macd_dif"] - f["macd_dea"])

    # ATR14
    prev_close = close.shift(1)
    tr = pd.concat(
        [high - low, (high - prev_close).abs(), (low - prev_close).abs()], axis=1
    ).max(axis=1)
    f["atr"] = tr.rolling(14, min_periods=1).mean()
    f["atr_pct"] = f["atr"] / close * 100.0

    # 量能
    f["vol_ma5"] = volume.rolling(5, min_periods=2).mean()
    f["vol_ma20"] = volume.rolling(20, min_periods=5).mean()
    f["vol_ma60"] = volume.rolling(60, min_periods=20).mean()
    f["amount_ma20"] = f["amount"].rolling(20, min_periods=5).mean() if "amount" in f else np.nan
    f["turnover_ma20"] = f["turnover"].rolling(20, min_periods=5).mean()
    f["vol_ratio20"] = volume / f["vol_ma20"]
    f["amount_ratio20"] = f["amount"] / f["amount_ma20"] if "amount" in f else np.nan
    f["amplitude"] = (high - low) / close.shift(1) * 100.0
    f["amp_ma5"] = f["amplitude"].rolling(5, min_periods=2).mean()

    f["vol_20"] = f["ret1"].rolling(20, min_periods=10).std() * math.sqrt(252)
    f["vol_60"] = f["ret1"].rolling(60, min_periods=20).std() * math.sqrt(252)

    # 52 周高低 / 区间位置
    f["high_60"] = high.rolling(60, min_periods=20).max()
    f["low_60"] = low.rolling(60, min_periods=20).min()
    rng60 = (f["high_60"] - f["low_60"]).replace(0.0, np.nan)
    f["range_pos_60"] = (close - f["low_60"]) / rng60

    return f


def _valid(x) -> bool:
    return x is not None and isinstance(x, (int, float, np.floating)) and math.isfinite(float(x))


def _round_level(x: float) -> float:
    return round(float(x), 2)


def find_levels(f: pd.DataFrame) -> dict:
    """找最近的支撑位与压力位（候选：20/60/120 日高低、MA、枢轴点、局部极值）。"""
    if len(f) < 30:
        last = float(f["close"].iloc[-1])
        return {
            "support": _round_level(last * 0.95), "support_label": "数据不足（-5% 参考）",
            "resistance": _round_level(last * 1.05), "resistance_label": "数据不足（+5% 参考）",
            "support_distance_pct": 5.0, "resistance_distance_pct": 5.0,
            "range_pos_60": 0.5, "atr": _round_level(last * 0.02), "atr_pct": 2.0,
        }
    last = f.iloc[-1]
    c = float(last["close"])
    atr = float(last["atr"]) if _valid(last["atr"]) else c * 0.02
    supports: list[tuple[str, float]] = []
    resistances: list[tuple[str, float]] = []

    window_specs = [(20, "20日"), (60, "60日"), (120, "120日")]
    for w, label in window_specs:
        if len(f) >= w:
            supports.append((f"{label}低点", float(f["low"].iloc[-w:].min())))
            resistances.append((f"{label}高点", float(f["high"].iloc[-w:].max())))
    for n in (20, 60):
        if pd.notna(last.get(f"ma{n}")):
            supports.append((f"MA{n}", float(last[f"ma{n}"])))
            resistances.append((f"MA{n}", float(last[f"ma{n}"])))

    # 枢轴点
    h, l = float(last["high"]), float(last["low"])
    p = (h + l + c) / 3.0
    supports.append(("枢轴 S1", 2 * p - h))
    resistances.append(("枢轴 R1", 2 * p - l))

    # 局部极值（最近 120 个交易日，5 日窗口）
    tail = f.tail(120).reset_index(drop=True)
    if len(tail) > 10:
        smin = tail["low"].rolling(5, center=True).min()
        smax = tail["high"].rolling(5, center=True).max()
        for i in range(2, len(tail) - 2):
            if tail.loc[i, "low"] <= smin.iloc[i] and _valid(smin.iloc[i]):
                supports.append(("前低", float(tail.loc[i, "low"])))
            if tail.loc[i, "high"] >= smax.iloc[i] and _valid(smax.iloc[i]):
                resistances.append(("前高", float(tail.loc[i, "high"])))

    # 只要确实在现价下方 / 上方，留 0.25% 缓冲
    s_ok = [(name, v) for name, v in supports if v < c * 0.9975]
    r_ok = [(name, v) for name, v in resistances if v > c * 1.0025]

    if s_ok:
        # 最近（最高）的支撑优先；同值优先取窗口更近的名字
        sup_name, sup_val = max(s_ok, key=lambda x: x[1])
    else:
        sup_name, sup_val = "ATR 参考", c - max(2.0 * atr, c * 0.02)
    if r_ok:
        res_name, res_val = min(r_ok, key=lambda x: x[1])
    else:
        res_name, res_val = "ATR 参考", c + max(2.0 * atr, c * 0.02)

    return {
        "support": _round_level(sup_val), "support_label": sup_name,
        "resistance": _round_level(res_val), "resistance_label": res_name,
        "support_distance_pct": round((c - sup_val) / c * 100.0, 2),
        "resistance_distance_pct": round((res_val - c) / c * 100.0, 2),
        "range_pos_60": round(float(last["range_pos_60"]) if pd.notna(last.get("range_pos_60")) else 0.5, 3),
        "atr": _round_level(atr), "atr_pct": round(atr / c * 100.0, 2),
    }
