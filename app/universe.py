"""自选池（= stocks 表中的当前观察标的）的初始化与读取。

stocks 表本身是 watchlist 的权威来源：
- 首次建库（meta universe_initialized 尚未标记）且 stocks 为空时，用 config.UNIVERSE 作为初始种子；
- 之后用户在网页里添加 / 删除股票只修改 stocks 与相关原始表，不再被静态 config 覆盖；
- 定期全量 sync 也以 stocks 表里的当前成员为准。
"""
from __future__ import annotations

from .config import UNIVERSE
from .db import meta_get, meta_set


def ensure_universe(conn) -> None:
    """首次使用时把 config.UNIVERSE 作为自选池种子。"""
    if meta_get(conn, "universe_initialized") in (1, True, "1"):
        return
    cnt = conn.execute("SELECT COUNT(*) FROM stocks").fetchone()[0]
    if cnt == 0:
        for s in UNIVERSE:
            conn.execute(
                """INSERT OR IGNORE INTO stocks(code,name,exchange,industry,peer_group,macro_sensitivity)
                   VALUES(?,?,?,?,?,?)""",
                (s["code"], s["name"], s["exchange"], s["industry"], s["peer_group"], s["macro_sensitivity"]),
            )
    meta_set(conn, "universe_initialized", 1)
    conn.commit()


def list_universe(conn) -> list[dict]:
    """当前自选池成员及静态评价元数据。"""
    ensure_universe(conn)
    rows = conn.execute(
        "SELECT code,name,exchange,industry,peer_group,macro_sensitivity FROM stocks ORDER BY code"
    ).fetchall()
    return [dict(r) for r in rows]


def peer_group_map(stocks: list[dict]) -> dict[str, list[str]]:
    """按当前 stocks 的 peer_group 字段动态构建同业组（不能用静态 config.PEER_GROUPS）。"""
    out: dict[str, list[str]] = {}
    for s in stocks:
        group = (s.get("peer_group") or "其他").strip() or "其他"
        out.setdefault(group, []).append(s["code"])
    return out
