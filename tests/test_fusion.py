import math

from app.config import DIRECTION_DIMS, DIMENSIONS, HORIZON_DAYS, PRIOR_WEIGHTS
from app.engine.fusion import (
    _bounded_normalize, compute_weights, confidence_label, label_from_score, scenario_probabilities,
)


def test_prior_sums():
    for h, w in PRIOR_WEIGHTS.items():
        assert abs(sum(w.values()) - 1.0) < 1e-9


def test_scenario_probabilities_sum():
    ps = scenario_probabilities(0.2, 8.0, 4.0)
    assert abs(sum(x["probability"] for x in ps) - 1.0) < 1e-9
    assert all(0 <= x["probability"] <= 1 for x in ps)
    assert [x["kind"] for x in ps] == ["bull", "base", "bear"]


def test_bounded_normalize_and_weights():
    w = _bounded_normalize({"A": 10, "B": 1, "C": 0.0001}, cap=0.34)
    assert abs(sum(w.values()) - 1.0) < 1e-9
    assert all(v <= 0.34 + 1e-9 for v in w.values())
    dim_results = {d["id"]: {"score": 0.2, "confidence": 0.6} for d in DIMENSIONS}
    for h in ("5D", "20D", "60D"):
        res = compute_weights(dim_results, h)
        assert abs(res["sum"] - 1.0) < 1e-6
        assert all(v >= 0 for v in res["weights"].values())
    assert label_from_score(0.5) == "强多"
    assert label_from_score(-0.2) == "偏空"
    assert confidence_label(0.5) == "中"


def test_every_dimension_defined():
    assert [d["id"] for d in DIMENSIONS] == [f"D{i}" for i in range(1, 11)]
    assert DIRECTION_DIMS == [f"D{i}" for i in range(1, 10)]
    assert HORIZON_DAYS == {"5D": 5, "20D": 20, "60D": 60}
