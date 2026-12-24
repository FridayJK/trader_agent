import pytest
from fastapi.testclient import TestClient

from app.main import app


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


def test_meta_and_overview(client):
    meta = client.get("/api/meta")
    assert meta.status_code == 200
    m = meta.json()
    n_stocks = m["stocks"]
    assert n_stocks >= 1 and len(m["dimensions"]) == 10
    assert len(m["universe"]) == m["stocks"]
    assert "active_job" in m
    ov = client.get("/api/overview", params={"horizon": "20D"})
    assert ov.status_code == 200
    j = ov.json()
    assert len(j["stocks"]) == n_stocks
    assert len(j["dimension_summary"]) == 9
    assert j["stats"]["n_stocks"] == n_stocks


def test_stock_detail_and_ledger(client):
    s = client.get("/api/stocks/600519", params={"horizon": "20D"})
    assert s.status_code == 200
    j = s.json()
    p = j["prediction"]
    assert p["as_of"] == client.get("/api/meta").json()["as_of"]
    assert len(p["dimensions"]) == 10
    assert len(p["drivers"]) >= 4
    assert sum(round(x["probability"], 3) for x in p["scenarios"]) == pytest.approx(1.0, abs=0.002)
    assert len(j["chart"]["dates"]) == 200
    ledger = client.get("/api/predictions", params={"horizon": "20D", "limit": 5})
    assert ledger.status_code == 200
    assert ledger.json()["total"] >= 100
    assert len(ledger.json()["items"]) == 5
    one = client.get("/api/predictions", params={"source": "live", "horizon": "20D", "limit": 1}).json()["items"][0]
    detail = client.get("/api/predictions/" + one["id"])
    assert detail.status_code == 200
    assert detail.json()["payload"]["dimensions"]


def test_dimensions_weights_backtest(client):
    d = client.get("/api/dimensions", params={"horizon": "20D"})
    assert d.status_code == 200 and len(d.json()["dimensions"]) == 10
    dd = client.get("/api/dimensions/D1", params={"horizon": "20D"})
    assert dd.status_code == 200 and dd.json()["card"]["dimension"] == "D1"
    w = client.get("/api/weights", params={"horizon": "20D"}).json()
    active = [r for r in w["rows"] if r["active"]]
    assert sum(r["weight_mean"] for r in active) == pytest.approx(1.0, abs=1e-3)
    bt = client.get("/api/backtest", params={"horizon": "20D"}).json()
    assert bt["scores"]["dynamic"]["n_samples"] > 100
    assert "rank_ic" in bt["scores"]["dynamic"]
    assert bt["calibration"]["all_params"]["n"] > 100


def test_feedback_validation_without_mutation(client):
    r = client.post("/api/feedback", json={"target_type": "prediction", "target_id": "", "comment": ""})
    assert r.status_code == 400


def test_watchlist_validation_without_mutation(client):
    r = client.post("/api/watchlist", json={"code": "not-a-stock"})
    assert r.status_code == 400
    r = client.delete("/api/watchlist/not-a-stock")
    assert r.status_code == 400
    r = client.get("/api/jobs/does-not-exist")
    assert r.status_code == 404


def test_frontend_assets_are_not_cached(client):
    for path in ("/", "/static/js/app.js", "/static/js/watchlist.js", "/api/meta"):
        r = client.get(path)
        assert r.status_code == 200
        assert "no-store" in r.headers.get("cache-control", "")


def test_refresh_validation_and_start_payload_without_running(client, monkeypatch):
    r = client.post("/api/refresh", json={"scope": "bogus"})
    assert r.status_code == 400
    r = client.post("/api/refresh", json={"scope": "stock"})
    assert r.status_code == 400
    r = client.post("/api/refresh", json={"scope": "stock", "code": "not-a-stock"})
    assert r.status_code == 400

    universe = {item["code"] for item in client.get("/api/meta").json()["universe"]}
    missing = next(code for code in ("000651", "000002", "600000", "601888") if code not in universe)
    r = client.post("/api/refresh", json={"scope": "stock", "code": missing})
    assert r.status_code == 404

    import app.main as main_module
    calls = []

    def fake_start_job(kind, fn, payload=None):
        calls.append({"kind": kind, "payload": payload})
        return "job_test"

    monkeypatch.setattr(main_module, "start_job", fake_start_job)
    target = client.get("/api/meta").json()["universe"][0]

    all_resp = client.post("/api/refresh", json={"scope": "all"})
    assert all_resp.status_code == 202
    assert all_resp.json()["scope"] == "all"
    assert calls[-1] == {"kind": "refresh_all", "payload": {"scope": "all"}}

    stock_resp = client.post("/api/refresh", json={"scope": "stock", "code": target["code"]})
    assert stock_resp.status_code == 202
    assert stock_resp.json()["scope"] == "stock"
    assert stock_resp.json()["code"] == target["code"]
    assert calls[-1] == {
        "kind": "refresh_stock",
        "payload": {"scope": "stock", "code": target["code"], "name": target["name"]},
    }
