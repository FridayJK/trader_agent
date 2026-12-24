"""手动刷新研判：重新取得最新资料，再重新计算整个自选股票清单。

设计要点：
- “刷新全部”会重新获取全部股票、沪深300指数和宏观数据，再重算全部研判。
- “刷新指定个股”只重新获取这一只股票的资料。若它已经有新的交易日，为了让所有股票
  仍能在同一天比较，会自动升级为同步全部股票，再重算全池。
- 两者都复用同一把后台任务锁；同一时间只能有一个任务。
"""
from __future__ import annotations

import re
import time

from .data.providers import now_iso
from .data.sync import fetch_stock_bundle, sync_all, write_stock_bundle
from .db import get_conn, meta_get, meta_set
from .engine import pipeline
from .universe import ensure_universe
from .watchlist import normalize_stock_code

_HORIZON_PLAIN = {"5D": "5 个交易日", "20D": "20 个交易日", "60D": "60 个交易日"}


def _relay_sync(message, progress) -> None:
    """把同步程序的日志换成面向用户的短句（保留必要进度，不显示程序前缀）。"""
    text = str(message or "").strip()
    if "拉取腾讯实时快照" in text:
        progress("正在获取全部自选股票的最新行情…")
        return
    m = re.match(r"\[sync\] (\d+)/(\d+) (\d{6}) (.*?) \.\.\.$", text)
    if m:
        progress(f"正在获取第 {m.group(1)}/{m.group(2)} 只：{m.group(4)}（{m.group(3)}）…")
        return
    if "拉取沪深300基准日线" in text:
        progress("正在获取沪深300指数的最新走势…")
        return
    if "拉取宏观序列" in text:
        progress("正在获取最新的宏观经济数据…")
        return
    m = re.search(r"as_of=([^,]+), elapsed=([\d.]+)s, macro_errors=(\d+)", text)
    if m:
        extra = f"，有 {m.group(3)} 项宏观数据没有取到" if m.group(3) != "0" else ""
        progress(f"最新资料已取回：数据日期 {m.group(1)}，用时约 {m.group(2)} 秒{extra}。")
        return
    # 不把内部前缀和程序字段直接展示给用户。
    if text and not text.startswith("["):
        progress(text)


def _relay_pipeline(message, progress) -> None:
    """重算过程中的进度也用日常中文说明。"""
    text = str(message or "").strip()
    if "loading context" in text:
        progress("正在读入全部股票的资料和十个角度的规则…")
        return
    if "running walk-forward backtest" in text:
        progress("资料读入完毕；开始按时间做历史检验（只用当时能看到的数据）…")
        return
    m = re.match(r"\[backtest\] (5D|20D|60D) (\d+)/(\d+) \.\.\.", text)
    if m:
        progress(f"正在准备 {_HORIZON_PLAIN[m.group(1)]}的历史检验：第 {m.group(2)}/{m.group(3)} 个样本…")
        return
    m = re.match(r"\[backtest\] (5D|20D|60D) done: n=(\d+)", text)
    if m:
        progress(f"{_HORIZON_PLAIN[m.group(1)]}的历史检验完成，共 {m.group(2)} 个样本。")
        return
    if "computing latest dimension scores" in text:
        progress("正在给十个观察角度重新打分，并记录每个结论的把握度…")
        return
    if "building live predictions" in text:
        progress("正在生成三个预测期限的当前预测、概率和提醒条件…")
        return
    if "building replay ledger" in text:
        progress("正在写入历史复演记录，供以后检验…")
        return
    if "writing skill cards" in text:
        progress("正在更新十个角度的规则卡…")
        return
    if "closed live prediction" in text:
        progress("已给一条到期的旧预测补上实际结果。")
        return
    if "evaluate open live warning" in text:
        progress("补算到期预测时出现提示，系统会继续完成其他计算。")
        return
    m = re.search(r"\[pipeline\] done\. as_of=([^;]+); live=(\d+)", text)
    if m:
        progress(f"全部重算完成：数据日期 {m.group(1)}，得到 {m.group(2)} 条当前预测。")
        return
    # 其余信息对用户没有帮助，或者会在最终结果里用大白话说明。
    if text and not text.startswith("["):
        progress(text)


def _latest_bar_date(bundle: dict) -> str:
    dates = [str(row.get("date") or "")[:10] for row in (bundle.get("kline") or []) if row.get("date")]
    return max(dates) if dates else ""


def _record_refresh(scope: str, code: str | None, name: str | None, as_of: str, auto_expanded: bool) -> None:
    conn = get_conn()
    try:
        meta_set(conn, "last_refresh", {
            "scope": scope, "code": code, "name": name, "at": now_iso(),
            "as_of": as_of, "auto_expanded": bool(auto_expanded),
        })
        conn.commit()
    finally:
        conn.close()


def refresh_all(progress=print) -> dict:
    """后台任务：重新获取全部股票、指数和宏观数据，然后重算全部研判。"""
    started = time.time()
    progress("开始刷新全部研判：先重新获取全部自选股票的最新资料。")
    sync_log = sync_all(log=lambda message: _relay_sync(message, progress))
    as_of = sync_log.get("as_of") or ""
    progress(f"最新资料已更新到 {as_of or '未知日期'}；现在重新计算全部股票。")
    summary = pipeline.rebuild_all(progress=lambda message: _relay_pipeline(message, progress))
    as_of = summary.get("as_of") or as_of
    n = summary.get("n_stocks") or 0
    result = {
        "scope": "all", "updated_scope": "all", "code": None, "name": None,
        "as_of": as_of, "n_stocks": n, "auto_expanded": False,
        "elapsed_sec": round(time.time() - started, 1),
        "message": f"已用最新资料刷新全部 {n} 只股票的研判，数据日期 {as_of}。",
    }
    _record_refresh("all", None, None, as_of, False)
    progress("全部研判刷新完成。")
    return result


def refresh_stock(progress=print, code: str = "") -> dict:
    """后台任务：先尝试只刷新一只股票；若出现新的交易日，就自动同步全部股票。"""
    started = time.time()
    code = normalize_stock_code(code)
    conn = get_conn()
    ensure_universe(conn)
    row = conn.execute(
        "SELECT code,name,exchange,industry,peer_group,macro_sensitivity FROM stocks WHERE code=?",
        (code,),
    ).fetchone()
    current_as_of = meta_get(conn, "as_of") or ""
    conn.close()
    if not row:
        raise ValueError(f"{code} 不在自选池中")
    stock = dict(row)
    name = stock.get("name") or code

    progress(f"正在获取 {name}（{code}）的最新资料…")
    bundle = fetch_stock_bundle(stock)
    latest = _latest_bar_date(bundle)

    # 其它股票还停在旧日期时，单独推进这一只会让同组、估值排名和风险排名失去同一把尺子。
    # 所以遇到新的交易日，直接同步全池（其中当然也包含这只股票）。
    if latest and (not current_as_of or latest > current_as_of):
        progress(
            f"发现 {name} 有新的交易日 {latest}（原先全池的数据日期是 {current_as_of or '未知'}）。"
            "为了让所有股票在同一天比较，自动改为刷新全部股票。"
        )
        sync_log = sync_all(log=lambda message: _relay_sync(message, progress))
        as_of = sync_log.get("as_of") or ""
        progress(f"最新资料已更新到 {as_of or '未知日期'}；现在重新计算全部股票。")
        summary = pipeline.rebuild_all(progress=lambda message: _relay_pipeline(message, progress))
        as_of = summary.get("as_of") or as_of
        n = summary.get("n_stocks") or 0
        result = {
            "scope": "stock", "updated_scope": "all", "code": code, "name": name,
            "as_of": as_of, "n_stocks": n, "auto_expanded": True,
            "elapsed_sec": round(time.time() - started, 1),
            "message": (
                f"发现新的交易日，已同步全部 {n} 只股票，再一起重算；"
                f"{name}与全部股票的研判都已更新（数据日期 {as_of}）。"
            ),
        }
        _record_refresh("stock", code, name, as_of, True)
        progress("全部研判刷新完成。")
        return result

    conn = get_conn()
    try:
        ensure_universe(conn)
        write_stock_bundle(conn, stock, bundle, now_iso())
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    progress(f"{name} 的资料已更新到 {latest or '已有日期'}；开始重新计算全部股票。")
    summary = pipeline.rebuild_all(progress=lambda message: _relay_pipeline(message, progress))
    as_of = summary.get("as_of") or latest or current_as_of
    n = summary.get("n_stocks") or 0
    result = {
        "scope": "stock", "updated_scope": "stock", "code": code, "name": name,
        "as_of": as_of, "n_stocks": n, "auto_expanded": False,
        "elapsed_sec": round(time.time() - started, 1),
        "message": (
            f"已刷新 {name}（{code}）的资料；为了保证同组、估值和风险能相互比较，"
            f"全部 {n} 只股票也按同一数据日期重新计算。"
        ),
    }
    _record_refresh("stock", code, name, as_of, False)
    progress("该股和全池的研判刷新完成。")
    return result
