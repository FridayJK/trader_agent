"""一次完整的数据同步：抓取 -> 校验 -> SQLite。

为减少半途失败造成的半成品库，先把全量数据拉到内存，全部关键步骤成功后再在一个事务里替换原始表。
stocks 表是当前自选池的权威来源：全量 sync 以它为准，而不再无条件覆盖成 config.UNIVERSE。
"""
from __future__ import annotations

import json
import time
from datetime import datetime

from ..config import BENCHMARK, MODEL_VERSION
from ..db import get_conn, init_db, meta_set
from ..universe import ensure_universe, list_universe
from .policy_events import POLICY_EVENTS
from .providers import (
    CST,
    fetch_announcements,
    fetch_financials,
    fetch_forecast,
    fetch_macro,
    fetch_sina_fund_flow,
    fetch_tencent_kline,
    fetch_tencent_quotes,
    now_iso,
)


def _sym(stock: dict) -> str:
    return stock["exchange"].lower() + stock["code"]


def fetch_stock_bundle(stock: dict, quote: dict | None = None, log=None) -> dict:
    """抓取一只股票的全部原始数据（不写库）。stock 至少需有 code / exchange。"""
    code = stock["code"]
    sym = _sym(stock)
    if quote is None:
        quote = fetch_tencent_quotes([sym]).get(sym)
    if not quote:
        raise RuntimeError(f"缺少腾讯快照: {sym}")
    if log:
        log(f"[sync] {code} {stock.get('name', '')} ...")
    kline = fetch_tencent_kline(sym, count=640, adjust="qfq", volume_in_shares=True, code=code)
    flow = fetch_sina_fund_flow(stock["exchange"].lower(), code, days=300)
    fins = fetch_financials(code, stock["exchange"], size=12)
    forecast = fetch_forecast(code)
    anns = fetch_announcements(code, page_size=30)
    if not kline:
        raise RuntimeError(f"缺少 K 线: {code}")
    if not fins:
        raise RuntimeError(f"缺少财务数据: {code}")
    return {
        "quote": quote, "kline": kline, "flow": flow, "financials": fins,
        "forecast": forecast, "announcements": anns,
    }


def write_stock_bundle(conn, stock: dict, sdata: dict, fetched_at: str) -> str:
    """把一只股票的全部原始数据写入当前连接（不 commit）。返回最新 K 线日期。"""
    code = stock["code"]
    q = sdata["quote"]
    conn.execute(
        """INSERT OR REPLACE INTO stocks(code,name,exchange,industry,peer_group,macro_sensitivity,
           price,change_pct,pe_ttm,pb,market_cap,float_mcap,turnover_pct,amount,quote_payload,updated_at)
           VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (
            code, stock["name"], stock["exchange"], stock["industry"], stock["peer_group"],
            stock["macro_sensitivity"], q.get("price"), q.get("change_pct"), q.get("pe_ttm"),
            q.get("pb"), q.get("mcap_yi", 0) * 1e8, q.get("float_mcap_yi", 0) * 1e8,
            q.get("turnover_pct"), q.get("amount_wan", 0) * 1e4,
            json.dumps(q, ensure_ascii=False), fetched_at,
        ),
    )
    conn.executemany(
        "INSERT OR REPLACE INTO bars(code,date,open,high,low,close,volume,amount,turnover) VALUES(?,?,?,?,?,?,?,?,?)",
        [(code, r["date"], r["open"], r["high"], r["low"], r["close"], r["volume"], r["amount"], r["turnover"])
         for r in sdata["kline"]],
    )
    conn.executemany(
        "INSERT OR REPLACE INTO fund_flows(code,date,super_net,large_net,medium_net,small_net,main_net,total_amount,main_net_pct) VALUES(?,?,?,?,?,?,?,?,?)",
        [(code, r["date"], r["super_net"], r["large_net"], r["medium_net"], r["small_net"],
          r["main_net"], r["total_amount"], r["main_net_pct"]) for r in sdata["flow"]],
    )
    conn.executemany(
        "INSERT OR REPLACE INTO financials(code,report_date,notice_date,report_name,payload) VALUES(?,?,?,?,?)",
        [(code, f["report_date"], f["notice_date"], f["report_name"], json.dumps(f["payload"], ensure_ascii=False))
         for f in sdata["financials"]],
    )
    if sdata["forecast"]:
        conn.execute(
            "INSERT OR REPLACE INTO forecasts(code,payload,fetched_at) VALUES(?,?,?)",
            (code, json.dumps(sdata["forecast"], ensure_ascii=False), fetched_at),
        )
    conn.executemany(
        "INSERT OR REPLACE INTO announcements(id,code,date,title,url,category,sentiment,importance) VALUES(?,?,?,?,?,?,?,?)",
        [(a["id"], code, a["date"], a["title"], a.get("url", ""), a.get("category", ""), None, None)
         for a in sdata["announcements"]],
    )
    return sdata["kline"][-1]["date"]


def sync_all(log=print) -> dict:
    t0 = time.time()
    conn = get_conn()
    init_db(conn)
    ensure_universe(conn)
    universe = list_universe(conn)
    if not universe:
        conn.close()
        raise RuntimeError("自选池为空：请先在网页添加至少一只股票")

    log("[sync] 拉取腾讯实时快照 ...")
    symbols = [_sym(s) for s in universe]
    quotes = fetch_tencent_quotes(symbols)

    bundle = {"stocks": {}}
    for i, stock in enumerate(universe, 1):
        code = stock["code"]
        sym = _sym(stock)
        log(f"[sync] {i:02d}/{len(universe)} {code} {stock['name']} ...")
        bundle["stocks"][code] = fetch_stock_bundle(stock, quotes.get(sym))
        time.sleep(0.35)

    log("[sync] 拉取沪深300基准日线 ...")
    bench_rows = fetch_tencent_kline(BENCHMARK["symbol"], count=640, adjust="qfq", volume_in_shares=False)
    bundle["benchmark"] = bench_rows

    log("[sync] 拉取宏观序列 ...")
    macro_obs, macro_errors = fetch_macro()
    bundle["macro_obs"] = macro_obs
    bundle["macro_errors"] = macro_errors

    # ---- 事务写库 ----
    raw_tables = [
        "stocks", "bars", "benchmark_bars", "fund_flows", "financials", "forecasts",
        "announcements", "macro_observations", "policy_events",
    ]
    for t in raw_tables:
        conn.execute(f"DELETE FROM {t}")

    fetched_at = now_iso()
    as_of_dates = []
    latest_bar_by_code = {}
    for stock in universe:
        code = stock["code"]
        latest = write_stock_bundle(conn, stock, bundle["stocks"][code], fetched_at)
        latest_bar_by_code[code] = latest
        as_of_dates.append(latest)

    conn.executemany(
        "INSERT OR REPLACE INTO benchmark_bars(symbol,date,open,high,low,close,volume) VALUES(?,?,?,?,?,?,?)",
        [(BENCHMARK["symbol"], r["date"], r["open"], r["high"], r["low"], r["close"], r["volume"]) for r in bench_rows],
    )
    conn.executemany(
        "INSERT OR REPLACE INTO macro_observations(series,date,value,extra) VALUES(?,?,?,?)",
        [(o["series"], o["date"], o["value"], o["extra"]) for o in macro_obs],
    )
    conn.executemany(
        "INSERT OR REPLACE INTO policy_events(id,date,title,summary,stance,strength,industries,source_url,source_name) VALUES(?,?,?,?,?,?,?,?,?)",
        [(e["id"], e["date"], e["title"], e["summary"], e["stance"], e["strength"],
          json.dumps(e.get("industries", ["*"]), ensure_ascii=False), e.get("source_url", ""), e.get("source_name", ""))
         for e in POLICY_EVENTS],
    )

    # 统一 as_of：取所有股票最新交易日的较早值（避免个别停牌造成日期不一致）
    as_of = min(as_of_dates) if as_of_dates else ""
    sync_log = {
        "fetched_at": fetched_at,
        "as_of": as_of,
        "universe": len(universe),
        "macro_errors": macro_errors,
        "latest_bar_by_code": latest_bar_by_code,
        "elapsed_sec": round(time.time() - t0, 1),
        "source": "tencent_kline + tencent_quote + sina_fundflow + eastmoney_f10 + eastmoney_macro",
    }
    meta_set(conn, "as_of", as_of)
    meta_set(conn, "last_sync_at", fetched_at)
    meta_set(conn, "sync_log", sync_log)
    meta_set(conn, "model_version", MODEL_VERSION)
    conn.commit()
    conn.close()
    log(f"[sync] done. as_of={as_of}, elapsed={sync_log['elapsed_sec']}s, macro_errors={len(macro_errors)}")
    return sync_log


if __name__ == "__main__":
    print(json.dumps(sync_all(), ensure_ascii=False, indent=2))
