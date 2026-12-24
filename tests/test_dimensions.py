import json

import pytest

from app.db import get_conn
from app.engine import dimensions as D
from app.engine.context import load_context


@pytest.fixture(scope="module")
def ctx():
    conn = get_conn()
    try:
        c = load_context(conn)
    finally:
        conn.close()
    if not c["stocks"]:
        pytest.skip("数据库尚未同步")
    return c



def test_all_dimensions_return_bounded_scores(ctx):
    stock = ctx["stock_by_code"]["600519"]
    f = ctx["feats"]["600519"]
    d1 = D.score_d1(f)
    d2 = D.score_d2(ctx["groups"][stock["peer_group"]].loc[:ctx["as_of"]], stock["peer_group"], stock)
    d3 = D.score_d3(ctx["financials"]["600519"], ctx["forecasts"].get("600519"), stock["price"])
    d4 = D.score_d4(ctx["macro_ctx"], stock)
    d5 = D.score_d5(ctx["policy_events"], ctx["macro_ctx"], stock["industry"], ctx["as_of"])
    flow = ctx["flows"]["600519"]
    d6 = D.score_d6(flow[flow["date"] <= ctx["as_of"]], float(f["ret5"].iloc[-1] * 100))
    d7 = D.score_d7(f)
    d8all = D.score_d8_all(ctx["quotes"], ctx["forecasts"], ctx["stocks"])
    d9 = D.score_d9([a for a in ctx["announcements"]["600519"] if a["date"] <= ctx["as_of"]], ctx["as_of"])
    d10all = D.score_d10_all(ctx["feats"], ctx["benchmark"])
    for r in [d1, d2, d3, d4, d5, d6, d7, d8all["600519"], d9, d10all["600519"]]:
        assert -1 <= r["score"] <= 1
        assert 0.05 <= r["confidence"] <= 0.95
        assert r["rationale"]
        assert "metrics" in r
    assert d1["metrics"]["support"] < d1["metrics"]["close"] < d1["metrics"]["resistance"]
    assert "risk_budget" in d10all["600519"]["metrics"]
    assert d8all["600519"]["metrics"]["pe_ttm"] > 0
    assert 0 <= d9["score"] <= 1


def test_first_dimension_has_required_fields(ctx):
    d = D.score_d1(ctx["feats"]["000001"])
    for key in ["dimension", "score", "confidence", "subscores", "rationale", "metrics"]:
        assert key in d
    assert d["dimension"] == "D1"
