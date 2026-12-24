import numpy as np
import pandas as pd

from app.engine.indicators import add_indicators, find_levels


def make_bars(n=140, start=10.0, trend=0.08):
    dates = pd.bdate_range("2025-01-02", periods=n).strftime("%Y-%m-%d")
    x = np.arange(n)
    close = start + trend * x + np.sin(x / 6.0) * 0.6
    open_ = close + np.sin(x / 4.0) * 0.15
    high = np.maximum(open_, close) + 0.25
    low = np.minimum(open_, close) - 0.25
    volume = 1_000_000 + (x % 17) * 50_000
    return pd.DataFrame({
        "date": dates, "open": open_, "high": high, "low": low, "close": close,
        "volume": volume, "amount": volume * close, "turnover": 0.8 + np.sin(x / 9) * 0.3,
    })


def test_add_indicators_contract():
    f = add_indicators(make_bars())
    for col in ["ma5", "ma20", "ma60", "rsi", "kdj_k", "kdj_d", "kdj_j", "macd_dif", "macd_dea", "macd_hist", "atr", "vol_20"]:
        assert col in f.columns
    assert f["rsi"].dropna().between(0, 100).all()
    assert f["ma20"].iloc[-1] > 0
    assert np.isfinite(f["atr"].iloc[-1])


def test_levels_order():
    f = add_indicators(make_bars())
    levels = find_levels(f)
    c = float(f["close"].iloc[-1])
    assert levels["support"] < c < levels["resistance"]
    assert levels["support_distance_pct"] > 0
    assert levels["resistance_distance_pct"] > 0
    assert 0 <= levels["range_pos_60"] <= 1
