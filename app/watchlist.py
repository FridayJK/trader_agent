"""自选池管理：规范化代码、搜索候选、添加 / 删除并自动重跑完整评估。"""
from __future__ import annotations

import re
import time
from typing import Iterable

from .data.providers import (
    fetch_forecast,
    fetch_tencent_quotes,
    now_iso,
    search_tencent_stocks,
)
from .data.sync import fetch_stock_bundle, write_stock_bundle
from .db import get_conn, meta_set
from .universe import ensure_universe, list_universe

_GROUP_DEFAULT_SENSITIVITY = {
    "消费": 0.75, "金融": 0.95, "科技制造": 1.12, "医药": 0.62,
    "家电": 0.875, "资源公用": 0.90, "其他": 1.0,
}


def normalize_stock_code(text: str) -> str:
    """接受 000651 / sz000651 / 000651.SZ 等写法，返回 6 位代码。"""
    raw = str(text or "").strip().lower().replace(" ", "")
    raw = re.sub(r"^(sh|sz)[.:]?", "", raw)
    raw = re.sub(r"[.](sh|sz)$", "", raw)
    if not re.fullmatch(r"\d{6}", raw):
        raise ValueError("请输入 6 位 A 股代码（例如 000651 或 600519）")
    if raw.startswith(("4", "8", "92")):
        raise ValueError("暂不支持北交所股票（当前数据源与回测口径只覆盖沪深 A 股）")
    if not raw.startswith(("0", "3", "6")):
        raise ValueError("只支持沪深 A 股：代码应以 0 / 3 / 6 开头")
    return raw


def infer_exchange(code: str) -> str:
    return "SH" if code.startswith("6") else "SZ"


def infer_peer_group(industry: str) -> str:
    """把行业名（东财 INDUSTRY_BOARD 或人工填写）映射到现有的同业代理组。"""
    s = str(industry or "").strip()
    if any(k in s for k in ("家用电器", "白色家电", "小家电", "厨卫", "家电")):
        return "家电"
    if any(k in s for k in ("白酒", "食品", "饮料", "乳品", "调味", "零食", "啤酒", "软饮",
                            "餐饮", "酒店", "旅游", "零售", "商贸", "美容", "护理", "纺织", "服装", "教育")):
        return "消费"
    if any(k in s for k in ("银行", "保险", "证券", "金融", "信托", "期货", "租赁")):
        return "金融"
    if any(k in s for k in ("电池", "光伏", "风电", "储能", "电网", "电源", "电力设备", "汽车",
                            "半导体", "电子", "芯片", "消费电子", "通信", "计算机", "软件",
                            "互联网", "传媒", "游戏", "机械", "军工", "航空", "航天",
                            "自动化", "机器人", "电气")):
        return "科技制造"
    if any(k in s for k in ("制药", "医药", "医疗", "生物", "中药", "疫苗", "CXO")):
        return "医药"
    if any(k in s for k in ("有色", "煤炭", "石油", "钢铁", "化工", "化学", "电力", "公用",
                            "燃气", "环保", "建材", "建筑", "房地产", "地产", "交通", "运输",
                            "港口", "航运", "物流", "稀土", "锂")):
        return "资源公用"
    return "其他"


def _sensitivity_for_group(conn, group: str) -> float:
    """优先用该同业组现有成员的平均宏观敏感度；新组用默认值。"""
    row = conn.execute("SELECT AVG(macro_sensitivity) FROM stocks WHERE peer_group=?", (group,)).fetchone()
    if row and row[0] is not None:
        return round(float(row[0]), 2)
    return float(_GROUP_DEFAULT_SENSITIVITY.get(group, 1.0))


def resolve_stock_profile(code: str, conn=None) -> dict:
    """校验代码并从公开数据解析名称、行业、同业组与宏观敏感度。

    这里做的是「添加前」的轻量解析：实时快照 + 搜索 + 一致预期行业。真正的
    K 线 / 资金流 / 财务 / 公告抓取在后台任务中统一执行。
    """
    code = normalize_stock_code(code)
    exchange = infer_exchange(code)
    sym = exchange.lower() + code
    quotes = fetch_tencent_quotes([sym])
    q = quotes.get(sym)
    if not q or not q.get("price"):
        raise ValueError(f"未找到 {code} 的有效行情，请确认代码是否正确")
    candidates = []
    try:
        candidates = search_tencent_stocks(code, count=10)
    except Exception:  # noqa: BLE001
        candidates = []
    exact = next((c for c in candidates if c["code"] == code), None)
    fc = fetch_forecast(code) or {}
    name = (fc.get("SECURITY_NAME_ABBR") or (exact or {}).get("name")
            or re.sub(r"^(XD|XR|DR)", "", q.get("quote_name") or "") or code)
    industry = str(fc.get("INDUSTRY_BOARD") or (exact or {}).get("industry") or "未分类").strip()
    peer_group = infer_peer_group(industry)
    if conn is not None:
        sensitivity = _sensitivity_for_group(conn, peer_group)
    else:
        sensitivity = _GROUP_DEFAULT_SENSITIVITY.get(peer_group, 1.0)
    return {
        "code": code, "name": name, "exchange": exchange, "industry": industry,
        "peer_group": peer_group, "macro_sensitivity": sensitivity,
    }


def search_candidates(q: str, conn) -> list[dict]:
    """返回 A 股候选与是否已在当前自选池。"""
    try:
        items = search_tencent_stocks(q, count=10)
    except Exception:
        raise
    existing = {r[0] for r in conn.execute("SELECT code FROM stocks").fetchall()}
    out = []
    for it in items:
        it = dict(it)
        it["in_watchlist"] = it["code"] in existing
        out.append(it)
    return out


def remove_stock_rows(conn, code: str) -> None:
    """从所有原始表 / 预测表中删除一只股票（不 commit；调用者负责事务）。"""
    pred_ids = [r[0] for r in conn.execute("SELECT id FROM predictions WHERE code=?", (code,)).fetchall()]
    if pred_ids:
        conn.executemany("DELETE FROM outcomes WHERE prediction_id=?", [(p,) for p in pred_ids])
    conn.execute("DELETE FROM predictions WHERE code=?", (code,))
    conn.execute("DELETE FROM dimension_scores WHERE code=?", (code,))
    for table in ("bars", "fund_flows", "financials", "forecasts", "announcements"):
        conn.execute(f"DELETE FROM {table} WHERE code=?", (code,))
    conn.execute("DELETE FROM stocks WHERE code=?", (code,))


def add_stock(progress, code: str) -> dict:
    """后台任务：解析 → 抓取全部原始数据 → 写入 → 重跑全量评估。"""
    code = normalize_stock_code(code)
    conn = get_conn()
    ensure_universe(conn)
    if conn.execute("SELECT 1 FROM stocks WHERE code=?", (code,)).fetchone():
        conn.close()
        raise ValueError(f"{code} 已在自选池中")
    progress(f"[watchlist] 正在解析 {code} 的股票概况（腾讯快照 / 搜索 / 一致预期行业）...")
    profile = resolve_stock_profile(code, conn)
    conn.close()
    progress(f"[watchlist] 识别为 {profile['name']}（{profile['industry']} → 同业组「{profile['peer_group']}」）")
    progress("[watchlist] 正在抓取该股票的 K 线、资金流、财务、公告与一致预期 ...")
    try:
        sdata = fetch_stock_bundle(profile)
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError(f"抓取 {code} 数据失败：{type(exc).__name__}: {exc}") from exc
    conn = get_conn()
    ensure_universe(conn)
    try:
        fetched_at = now_iso()
        # 若此前有残留的孤儿数据，先清干净再写入（正常情况下没有）
        remove_stock_rows(conn, code)
        latest = write_stock_bundle(conn, profile, sdata, fetched_at)
        conn.commit()
    except Exception:
        conn.rollback()
        conn.close()
        raise
    conn.close()
    progress(f"[watchlist] 数据已入库（最新 K 线 {latest}）；开始重跑 D1–D10 → 回测 → 动态权重 → 预测 / 台账 / 技能卡 ...")
    from .engine.pipeline import rebuild_all
    try:
        summary = rebuild_all(progress=progress)
    except Exception as exc:  # noqa: BLE001
        # 评估失败：回滚新增标的，并重跑一次之前的自选池，避免留下半成品。
        progress(f"[watchlist] 全量评估失败：{exc}；正在回滚新增标的并恢复原评估 ...")
        try:
            conn = get_conn()
            remove_stock_rows(conn, code)
            conn.commit()
            conn.close()
            rebuild_all(progress=progress)
        except Exception:  # noqa: BLE001
            pass
        raise
    conn = get_conn()
    meta_set(conn, "last_watchlist_change", {
        "action": "add", "code": code, "name": profile["name"], "at": now_iso(),
        "as_of": summary.get("as_of"),
    })
    conn.commit()
    conn.close()
    progress(f"[watchlist] 已加入 {profile['name']}（{code}），全部评估流程完成。")
    return {"action": "add", "code": code, "name": profile["name"], "industry": profile["industry"],
            "peer_group": profile["peer_group"], "as_of": summary.get("as_of"),
            "message": f"已添加 {profile['name']} 并完成全部评估"}


def remove_stock(progress, code: str) -> dict:
    """后台任务：从自选池删除并重跑全量评估。"""
    code = normalize_stock_code(code)
    conn = get_conn()
    ensure_universe(conn)
    row = conn.execute("SELECT code,name FROM stocks WHERE code=?", (code,)).fetchone()
    if not row:
        conn.close()
        raise ValueError(f"{code} 不在自选池中")
    name = row["name"]
    total = conn.execute("SELECT COUNT(*) FROM stocks").fetchone()[0]
    if total <= 1:
        conn.close()
        raise ValueError("至少保留一只自选股；请先添加新的股票后再删除当前最后一只")
    remove_stock_rows(conn, code)
    conn.commit()
    conn.close()
    progress(f"[watchlist] 已从自选池移除 {name}（{code}）；开始重跑剩余股票的全量评估 ...")
    from .engine.pipeline import rebuild_all
    summary = rebuild_all(progress=progress)
    conn = get_conn()
    meta_set(conn, "last_watchlist_change", {
        "action": "remove", "code": code, "name": name, "at": now_iso(),
        "as_of": summary.get("as_of"),
    })
    conn.commit()
    conn.close()
    progress(f"[watchlist] 已删除 {name}（{code}），剩余自选池的评估已更新。")
    return {"action": "remove", "code": code, "name": name, "as_of": summary.get("as_of"),
            "message": f"已删除 {name}，其余自选股已重新评估"}
