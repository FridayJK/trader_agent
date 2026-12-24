#!/usr/bin/env python3
"""Generate a self-contained visual evaluation dossier for one watchlist stock.

The document is a static, offline HTML file built from the live local API and
SQLite snapshot. It explains the add -> rebuild -> predict pipeline and uses
the current prediction payload of the requested stock as the worked example.

The explanatory prose and example numbers are written against the current
snapshot (2026-12-19 21:14:13, 17-stock watchlist). Data tables and scores are
read from the API each run; if the pool later changes, review the prose before
republishing the page.

Usage:
    .venv/bin/python scripts/build_evaluation_dossier.py
    .venv/bin/python scripts/build_evaluation_dossier.py --code 603986 \
        --out docs/603986-add-evaluation-flow.html
"""
from __future__ import annotations

import argparse
import html
import json
import sqlite3
import urllib.parse
import urllib.request
from collections import OrderedDict
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DB_PATH = ROOT / "data" / "equity.db"
DEFAULT_BASE = "http://127.0.0.1:8777"
DEFAULT_OUT = ROOT / "docs" / "603986-add-evaluation-flow.html"
HORIZON_ORDER = ("5D", "20D", "60D")
HORIZON_PLAIN = {"5D": "5 日", "20D": "20 日", "60D": "60 日"}
HORIZON_HINT_PLAIN = {"5D": "看短期强弱和资金", "20D": "技术、同行业和财务都看一些", "60D": "更看财务、宏观经济和估值"}


def esc(value) -> str:
    return html.escape(str(value), quote=True)


def minus(text: str) -> str:
    return text.replace("-", "−")


def signed(value, digits: int = 3) -> str:
    if value is None:
        return "—"
    return minus(f"{float(value):+.{digits}f}")


def number(value, digits: int = 2) -> str:
    if value is None:
        return "—"
    return minus(f"{float(value):,.{digits}f}")


def pct(value, digits: int = 1) -> str:
    if value is None:
        return "—"
    return f"{float(value) * 100:.{digits}f}%"


def pct_points(value, digits: int = 2) -> str:
    if value is None:
        return "—"
    return minus(f"{float(value):+.{digits}f}%")


def display_time(value) -> str:
    """Render ISO timestamps without the T and timezone suffix."""
    if not value:
        return "—"
    return str(value).replace("T", " ").split("+", 1)[0][:19]


def tone(value) -> str:
    v = float(value or 0)
    if v > 0.01:
        return "pos"
    if v < -0.01:
        return "neg"
    return "flat"


def grade_tone(text: str | None) -> str:
    text = text or ""
    if "未通过" in text:
        return "bad"
    if "弱正" in text:
        return "good"
    if "微弱" in text:
        return "warn"
    return "neutral"


def fetch_json(base_url: str, path: str):
    req = urllib.request.Request(base_url.rstrip("/") + path, headers={"Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=20) as response:  # noqa: S310 - localhost only
        return json.loads(response.read().decode("utf-8"))


def bipolar_bar(value: float, maximum: float | None = None) -> str:
    """A small centered bar for [-1, 1] scores."""
    maxv = float(maximum or 1.0)
    width = min(abs(float(value)) / maxv, 1.0) * 50.0
    side = "pos" if float(value) >= 0 else "neg"
    return f'<span class="bipolar"><i class="{side}" style="width:{width:.1f}%"></i></span>'


def risk_bar(value: float) -> str:
    return f'<span class="bipolar risk"><i class="pos" style="left:0;width:{min(max(float(value), 0), 1) * 100:.1f}%"></i></span>'


# ---------------------------------------------------------------------------
# The human-readable explanation of each dimension's scoring rule.  Numeric
# subscores, weights, evidence and confidence details are always read from the
# prediction payload, not repeated here.
# ---------------------------------------------------------------------------
DIMENSION_LOGIC = {
    "D1": (
        "「均线趋势」35%：看收盘价相对 20 日、60 日均线（最近 20/60 个交易日收盘价的平均）的位置，"
        "以及 20 日均线最近 10 天在升还是在降。「短期强弱」25%：看 14 日相对强弱指标（RSI，"
        "把近期涨跌放在 0 到 100 之间）、随机指标 KDJ 的 J 值（看最近几天价格在高低区间中的位置）、"
        "平滑异同移动平均线 MACD 的柱值（看两条不同速度的均线相差多少）；"
        "过热会扣分。「关键价位与性价比」20%：看离下方支撑和上方压力多远、上涨空间相对下跌空间多大、"
        "有没有向上突破或向下破位。「涨跌与成交量是否配合」20%：看近 20 天涨跌与成交量变化是否同步，"
        "以及近 5 天涨跌和量能变化。四个小项先按平滑曲线压到 −1 到 +1，再加权。"
    ),
    "D2": (
        "把同组股票每天的涨跌按相同份数平均，做成一支“同业指数”（当前是科技制造组 4 只）。"
        "「近 20 日相对强弱」30%：近 20 个交易日比沪深300 多涨或少涨多少；「近 60 日相对强弱」35%；"
        "「行业趋势」15%：同业指数相对它自己的 20 日均线；「组内广度」20%：组里有多少只股票站上自己的"
        " 20 日均线。少于 2 只股票时，数据只代表自己，数据齐全度只有 0.35，把握度上限 0.45。"
        "这不是官方行业指数，只是一个小的同业平均。"
    ),
    "D3": (
        "「增长」30%：营业收入同比（45%）和归母净利润同比（55%）；「盈利质量」25%："
        "净资产收益率（ROE，净利润÷股东权益）40%、毛利率同比变化30%、经营现金流÷净利润30%；"
        "「增长加速」20%：最近一个季度的同比，对比年初至今的累计同比；「机构预期」25%："
        "机构预测的每股收益年均增速40%、机构目标价相对现价的空间40%、买入/增持评级的占比20%。"
        "四块按 30/25/20/25 合成。能查到的分析师少于 5 家时，预期项乘 0.6。"
    ),
    "D4": (
        "「宏观增长动能」由四块构成：采购经理指数（PMI）40%、国内生产总值（GDP）同比 20%、"
        "社会消费品零售总额同比 20%、货币活跃程度 20%。PMI 同时看制造业和非制造业：50 以上通常说明多数受访企业认为经营在变好，50 以下说明多数认为在变差。"
        "这个角度的得分 = 增长动能 × 行业的宏观敏感度（当前 1.15，大于 1 表示放大影响）。"
        "敏感度是人工设定的起点，不是用历史数据估出来的。"
    ),
    "D5": (
        "先找过去一年内、适用于该行业或所有行业的政策事件。每条的影响 = 方向评分 × 力度评分 × "
        "时间衰减（每过 60 天减半）。把影响相加，再压到 −1 到 +1，得到「政策消息得分」。"
        "这个角度的得分 = 政策消息 70% + 货币环境松紧 30%。近 30 天内出现过匹配事件时，"
        "把握度加 0.05。政策事件表由人工维护。"
    ),
    "D6": (
        "「近 5 日大单净买入占成交额」30%、「近 10 日同口径」30%、「近 10 日大单净买入的天数」20%、"
        "「近 5 日股价方向与资金方向是否一致」20%。大单净买入 = 超大单和大单的买入金额减卖出金额；"
        "通常把这部分叫“主力”。数据来自新浪的每日四档资金流。"
    ),
    "D7": (
        "「换手热度」35%：今天的换手率（成交股数÷可流通股数）在自身过去 250 个交易日里排第几成。"
        "45% 到 80% 的位置最有利；太低说明冷清，太高说明拥挤，都会减分。「成交量趋势」35%："
        "最近 5 天平均成交量÷最近 20 天平均成交量。「涨跌与成交量配合」30%：近 5 天涨跌×量能变化。"
        "换手率位于自身 90% 以上的极高位时，还会额外扣分。"
    ),
    "D8": (
        "「市盈率」40%：用最近 12 个月利润算的市盈率（股价÷每股利润），在同一个同业组里从低到高排；"
        "「市净率」25%：股价÷每股净资产，同样按组内排名；「PEG」35%：市盈率÷机构预测的利润年均增速，"
        "再和全池中位数比较。市盈率、市净率越低，PEG 越低，越“便宜”，得分越高。组内不足 2 只时用全池排名。"
        "只和同一时刻的其他股票比较，没有这只股票自己的历史估值可比较。"
    ),
    "D9": (
        "只读最近 150 天的公告标题：见到“增持”“回购”“预增”等词记一点利好，见到“减持”“亏损”等词"
        "记一点利空；每条再按“距今多久”打折（每过 45 天减半）。把累计值压到 −1 到 +1 就是该角度得分。"
        "只有这一个总项。数据只来自标题，不读公告全文、研报或社交平台；把握度最高 0.50。"
    ),
    "D10": (
        "这项不回答“看多还是看空”，只回答“风险有多大”。用四件事在全池排名：20 日价格波动 35%、"
        "过去 60 天从高点的最大跌幅25%、相对沪深300 的波动倍数 20%、买卖活跃度（20 日平均成交额，"
        "越低风险越高）20%。风险排名越高越危险；低于 0.33 为低、低于 0.66 为中，其余为高。"
        "仓位参考系数 = 1 − 0.45×风险排名。该项得分固定为 0，不进入方向总分。"
    ),
}

# Short labels used in the dim-chip rows.  Subscore weights are generated from
# the actual payload so this document cannot drift from the engine on weights.
LOGIC_EXTRA = {
    "D4": "注意：这里不是把四个小项直接相加，而是先用增长动能，再乘以行业敏感度。",
    "D2": "当前科技制造组：比亚迪、宁德时代、兆易创新、中芯国际，共 4 只。",
    "D8": "当前市盈率位于同组 38% 的位置（数字小=便宜）→ 估值便宜度得分 0.25。",
}


DIM_PLAIN = {
    "D1": "价格走势与成交量",
    "D2": "同行业表现",
    "D3": "财务与机构预期",
    "D4": "宏观经济",
    "D5": "金融政策",
    "D6": "资金进出",
    "D7": "成交热度",
    "D8": "估值高低",
    "D9": "公告消息",
    "D10": "风险与流动性",
}

SUB_PLAIN = {
    "趋势结构": "均线趋势",
    "动量指标": "短期强弱",
    "点位与赔率": "关键价位与性价比",
    "量价配合": "涨跌与成交量是否配合",
    "20日相对强弱": "近 20 日相对沪深300",
    "60日相对强弱": "近 60 日相对沪深300",
    "行业趋势": "同业指数相对 20 日均线",
    "组内广度": "同组站上 20 日均线的比例",
    "增长": "营收和利润增长",
    "盈利质量": "盈利质量",
    "增长加速度": "增长是否在加速",
    "一致预期": "机构平均预测",
    "PMI 合成": "采购经理指数",
    "GDP 与消费": "国内生产总值与消费",
    "货币活性": "货币供应活跃程度",
    "公司敏感度": "行业对宏观的敏感度",
    "政策事件脉冲": "政策消息得分",
    "货币条件代理": "货币环境松紧",
    "5日主力净流入率": "近 5 日大单净买入占成交额",
    "10日主力净流入率": "近 10 日大单净买入占成交额",
    "流入持续性": "大单净买入的天数",
    "量价背离": "股价与资金是否同向",
    "换手热度": "换手率在自身历史中的高低",
    "量能趋势": "成交量在放大还是缩小",
    "PE 相对分位": "市盈率的同组排名",
    "PB 相对分位": "市净率的同组排名",
    "PEG 匹配": "市盈率相对增长（PEG）",
    "公告事件脉冲": "公告消息得分",
    "波动风险": "价格波动幅度",
    "回撤风险": "从近期高点的最大跌幅",
    "流动性风险": "买卖是否活跃",
    "beta 风险": "相对大盘的波动倍数",
}


def load_snapshot(code: str, base_url: str) -> dict:
    meta = fetch_json(base_url, "/api/meta")
    if code not in {x["code"] for x in meta.get("universe", [])}:
        raise SystemExit(f"{code} 不在当前自选池中，无法生成评估档案。")
    stocks = OrderedDict(
        (h, fetch_json(base_url, f"/api/stocks/{code}?horizon={h}")) for h in HORIZON_ORDER
    )
    weights = OrderedDict(
        (h, fetch_json(base_url, f"/api/weights?horizon={h}")) for h in HORIZON_ORDER
    )
    backtests = OrderedDict(
        (h, fetch_json(base_url, f"/api/backtest?horizon={h}")) for h in HORIZON_ORDER
    )
    conn = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    one = lambda sql, args=(): conn.execute(sql, args).fetchone()[0]  # noqa: E731
    counts = {
        "stocks": one("SELECT COUNT(*) FROM stocks"),
        "bars": one("SELECT COUNT(*) FROM bars WHERE code=?", (code,)),
        "bars_total": one("SELECT COUNT(*) FROM bars"),
        "bar_min": one("SELECT MIN(date) FROM bars WHERE code=?", (code,)),
        "bar_max": one("SELECT MAX(date) FROM bars WHERE code=?", (code,)),
        "flows": one("SELECT COUNT(*) FROM fund_flows WHERE code=?", (code,)),
        "flows_total": one("SELECT COUNT(*) FROM fund_flows"),
        "flow_min": one("SELECT MIN(date) FROM fund_flows WHERE code=?", (code,)),
        "flow_max": one("SELECT MAX(date) FROM fund_flows WHERE code=?", (code,)),
        "financials": one("SELECT COUNT(*) FROM financials WHERE code=?", (code,)),
        "financials_total": one("SELECT COUNT(*) FROM financials"),
        "financial_min": one("SELECT MIN(report_date) FROM financials WHERE code=?", (code,)),
        "financial_max": one("SELECT MAX(report_date) FROM financials WHERE code=?", (code,)),
        "announcements": one("SELECT COUNT(*) FROM announcements WHERE code=?", (code,)),
        "announcements_total": one("SELECT COUNT(*) FROM announcements"),
        "announcement_min": one("SELECT MIN(date) FROM announcements WHERE code=?", (code,)),
        "announcement_max": one("SELECT MAX(date) FROM announcements WHERE code=?", (code,)),
        "forecast_fetched_at": one("SELECT fetched_at FROM forecasts WHERE code=?", (code,)),
        "benchmark": one("SELECT COUNT(*) FROM benchmark_bars"),
        "benchmark_min": one("SELECT MIN(date) FROM benchmark_bars"),
        "benchmark_max": one("SELECT MAX(date) FROM benchmark_bars"),
        "macro": one("SELECT COUNT(*) FROM macro_observations"),
        "policy": one("SELECT COUNT(*) FROM policy_events"),
        "live_total": one("SELECT COUNT(*) FROM predictions WHERE source='live'"),
        "replay_total": one("SELECT COUNT(*) FROM predictions WHERE source='replay'"),
        "live_code": one("SELECT COUNT(*) FROM predictions WHERE source='live' AND code=?", (code,)),
        "replay_code": one("SELECT COUNT(*) FROM predictions WHERE source='replay' AND code=?", (code,)),
        "dim_scores": one("SELECT COUNT(*) FROM dimension_scores WHERE as_of=?", (stocks["20D"]["as_of"],)),
        "dim_scores_code": one("SELECT COUNT(*) FROM dimension_scores WHERE code=? AND as_of=?", (code, stocks["20D"]["as_of"])),
        "weight_snapshots": one("SELECT COUNT(*) FROM weight_snapshots WHERE as_of=?", (stocks["20D"]["as_of"],)),
        "outcomes": one("SELECT COUNT(*) FROM outcomes"),
        "skill_cards": one("SELECT COUNT(*) FROM skill_cards"),
        "backtest_runs": one("SELECT COUNT(*) FROM backtest_runs"),
        "feedback": one("SELECT COUNT(*) FROM feedback"),
        "live_outcomes": one("SELECT COUNT(*) FROM outcomes o JOIN predictions p ON p.id=o.prediction_id WHERE p.code=? AND p.source='live'", (code,)),
    }
    stock_db = dict(conn.execute("SELECT * FROM stocks WHERE code=?", (code,)).fetchone())
    latest_change_raw = conn.execute("SELECT value FROM meta WHERE key='last_watchlist_change'").fetchone()
    try:
        latest_change = json.loads(latest_change_raw[0]) if latest_change_raw else None
    except Exception:  # noqa: BLE001
        latest_change = None
    conn.close()
    return {
        "meta": meta, "stocks": stocks, "weights": weights, "backtests": backtests,
        "counts": counts, "stock_db": stock_db, "latest_change": latest_change,
        "code": code, "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
    }


CSS = r"""
:root{
  --bg:#06101e; --bg2:#08172b; --panel:#0b1c34; --panel-2:#0d2542; --panel-3:#102b4d;
  --line:rgba(137,169,207,.17); --line-soft:rgba(137,169,207,.09); --line-strong:rgba(137,169,207,.32);
  --text:#e6f0ff; --muted:#9fb2cc; --dim:#6f86a4; --faint:#50657f;
  --mint:#6fe7c8; --blue:#7fb9ff; --gold:#f6c667; --red:#ff8b9e; --violet:#b59dff; --orange:#f6a35c;
  --mono:ui-monospace,SFMono-Regular,Menlo,Consolas,"Liberation Mono",monospace;
  --sans:-apple-system,BlinkMacSystemFont,"PingFang SC","Hiragino Sans GB","Microsoft YaHei",sans-serif;
  --radius:18px; --max:1420px;
}
*{box-sizing:border-box}
html{scroll-behavior:smooth}
body{margin:0;background:
  radial-gradient(1100px 640px at 12% -5%, rgba(45,123,154,.20), transparent 65%),
  radial-gradient(980px 600px at 95% 8%, rgba(74,108,235,.14), transparent 65%), var(--bg);
  color:var(--text);font-family:var(--sans);font-size:14px;line-height:1.7;}
body::before{content:"";position:fixed;inset:0;z-index:0;pointer-events:none;opacity:.28;
  background-image:linear-gradient(rgba(125,160,200,.05) 1px,transparent 1px),linear-gradient(90deg,rgba(125,160,200,.05) 1px,transparent 1px);
  background-size:44px 44px;mask-image:linear-gradient(to bottom,black,transparent 72%)}
main,header,toc,nav,footer{position:relative;z-index:1}
::selection{background:rgba(111,231,200,.25);color:#fff}
a{color:var(--blue);text-decoration:none}
a:hover{text-decoration:underline}
button{font:inherit}
code,.mono{font-family:var(--mono);font-variant-numeric:tabular-nums}
.wrap{width:min(var(--max),calc(100% - 56px));margin-inline:auto}
.skip{position:absolute;left:-999px;top:10px;background:var(--mint);color:#031411;padding:8px 12px;z-index:99}
.skip:focus{left:12px}
.topline{display:flex;justify-content:space-between;align-items:center;gap:20px;padding:22px 0 16px;border-bottom:1px solid var(--line);color:var(--dim);font-size:11px;letter-spacing:.12em}
.brand{display:flex;align-items:center;gap:10px;color:var(--text);letter-spacing:.16em;font-weight:650}
.brand-mark{display:grid;place-items:center;width:25px;height:25px;border-radius:8px;background:var(--mint);color:#04130f;font-size:16px;font-weight:800;letter-spacing:0}
.hero{padding-bottom:8px}
.hero-layout{display:grid;grid-template-columns:minmax(0,1.75fr) minmax(300px,.67fr);gap:56px;align-items:end;padding:44px 0 32px}
.eyebrow{color:var(--mint);font-size:11px;font-weight:650;letter-spacing:.15em;text-transform:uppercase}
h1{font-size:clamp(50px,7.2vw,100px);line-height:.98;letter-spacing:-.055em;margin:13px 0 12px;font-weight:760}
.hero-code{display:inline-block;vertical-align:middle;margin-left:16px;border:1px solid var(--line-strong);border-radius:11px;padding:7px 11px 5px;color:var(--dim);font-family:var(--mono);font-size:13px;line-height:1.2;letter-spacing:.07em}
.hero-sub{font-size:clamp(21px,2.45vw,35px);letter-spacing:-.03em;margin:0 0 14px;font-weight:600;color:#c9d9ef}
.hero-desc{font-size:15px;line-height:1.8;color:var(--muted);max-width:780px;margin:0 0 22px}
.hero-tags{display:flex;gap:8px;flex-wrap:wrap}
.pill{display:inline-flex;align-items:center;gap:7px;border:1px solid var(--line);border-radius:999px;padding:5px 10px;font-size:11px;line-height:1.5;color:var(--muted);white-space:nowrap;background:rgba(255,255,255,.02)}
.pill i.dot{display:inline-block;width:6px;height:6px;border-radius:50%;background:var(--mint)}
.hero-cta{display:inline-flex;align-items:center;gap:8px;margin-top:22px;border-radius:11px;padding:10px 14px;border:1px solid rgba(111,231,200,.4);background:rgba(111,231,200,.08);color:var(--mint);font-weight:650}
.hero-cta:hover{background:rgba(111,231,200,.16);text-decoration:none}
.hero-scope{border:1px solid var(--line);border-radius:22px;overflow:hidden;background:linear-gradient(145deg,rgba(17,42,74,.96),rgba(8,22,43,.96));box-shadow:0 24px 70px rgba(0,0,0,.28)}
.scope-head{padding:15px 18px 12px;border-bottom:1px solid var(--line-soft);color:var(--dim);font-size:10px;letter-spacing:.13em}
.scope-grid{display:grid;grid-template-columns:1fr 1fr}
.scope-cell{padding:15px 18px 14px;border-bottom:1px solid var(--line-soft);border-right:1px solid var(--line-soft)}
.scope-cell:nth-child(2n){border-right:0}.scope-cell:nth-last-child(-n+2){border-bottom:0}
.scope-cell small{display:block;color:var(--dim);font-size:10px;letter-spacing:.04em}
.scope-cell b{display:block;font-family:var(--mono);font-size:27px;line-height:1.25;color:var(--text);font-weight:600;letter-spacing:-.04em;margin-top:2px}
.scope-cell b span{font-size:11px;color:var(--dim);font-weight:500;letter-spacing:0}
.scope-note{padding:11px 18px 15px;border-top:1px solid var(--line-soft);color:var(--dim);font-size:10.5px;line-height:1.65}
.toc{position:sticky;top:0;z-index:50;border-top:1px solid var(--line);border-bottom:1px solid var(--line);background:rgba(5,14,27,.9);backdrop-filter:blur(18px)}
.toc-inner{display:flex;align-items:center;gap:2px;overflow-x:auto;padding-top:8px;padding-bottom:8px;scrollbar-width:thin}
.toc a{white-space:nowrap;border-radius:7px;padding:5px 9px;color:var(--dim);font-size:11px}
.toc a:hover{text-decoration:none;color:var(--text);background:rgba(255,255,255,.04)}
.toc a.active{color:var(--mint);background:rgba(111,231,200,.08)}
.toc .print{margin-left:auto;flex:0 0 auto;border:1px solid var(--line);background:transparent;color:var(--muted);border-radius:8px;padding:5px 10px;cursor:pointer}
.toc .print:hover{border-color:var(--line-strong);color:var(--text)}
.sec{padding:62px 0 0;scroll-margin-top:64px}
.sec-head{display:flex;gap:22px;align-items:flex-start;border-top:1px solid var(--line);padding-top:17px;margin-bottom:16px}
.sec-num{font-family:var(--mono);font-size:12px;letter-spacing:.08em;color:var(--mint);padding-top:6px;min-width:26px}
h2{font-size:clamp(27px,3.2vw,43px);line-height:1.15;letter-spacing:-.04em;margin:5px 0 0;font-weight:720}
.sec-lead{color:var(--muted);font-size:15px;line-height:1.8;max-width:1000px;margin:0 0 24px;padding-left:48px}
h3{font-size:21px;letter-spacing:-.02em;margin:32px 0 12px;font-weight:650}
h4{font-size:14px;margin:0 0 8px;color:var(--text);font-weight:650}
p{margin:0 0 12px}
.muted{color:var(--muted)}.dim{color:var(--dim)}
.small{font-size:11.5px;line-height:1.75}.tiny{font-size:10.5px;line-height:1.65}
.note{margin:15px 0 0;color:var(--dim);font-size:11px;line-height:1.75}
.note b{color:var(--muted)}
.callout{border:1px solid var(--line);border-left:2px solid var(--blue);border-radius:0 12px 12px 0;background:rgba(64,108,165,.07);padding:13px 16px;color:#c4d5ec;font-size:12px;line-height:1.8;margin:16px 0}
.callout.warn{border-left-color:var(--gold);background:rgba(246,198,103,.06);color:#e9d8b5}
.callout.bad{border-left-color:var(--red);background:rgba(255,139,158,.06);color:#efc5cc}
.callout.good{border-left-color:var(--mint);background:rgba(111,231,200,.055);color:#c9e8e1}
.callout b{color:var(--text)}
.kicker{font-size:11px;color:var(--dim);letter-spacing:.07em}
.hgrid{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:14px}
.hcard{position:relative;border:1px solid var(--line);border-radius:var(--radius);padding:19px 20px 16px;background:linear-gradient(155deg,rgba(15,38,67,.95),rgba(8,22,40,.93));overflow:hidden}
.hcard.focus{border-color:rgba(111,231,200,.5);box-shadow:0 0 0 1px rgba(111,231,200,.07),0 22px 60px rgba(16,92,83,.16)}
.hcard.focus::after{content:"本文主样本";position:absolute;right:14px;top:14px;font-size:9px;letter-spacing:.08em;color:var(--mint);border:1px solid rgba(111,231,200,.28);border-radius:99px;padding:2px 7px;background:rgba(111,231,200,.06)}
.hcard-top{display:flex;align-items:baseline;gap:9px;margin-bottom:9px}
.hcard-h{font-family:var(--mono);font-size:19px;font-weight:650;letter-spacing:-.02em}
.hcard-name{color:var(--dim);font-size:11px}
.hcard-score{font-family:var(--mono);font-size:42px;line-height:1.05;letter-spacing:-.055em;font-weight:600}
.hcard-score small{font-family:var(--sans);font-size:13px;font-weight:600;letter-spacing:0;margin-left:9px}
.pos{color:var(--mint)!important}.neg{color:var(--red)!important}.flat{color:var(--text)!important}
.hcard-grid{display:grid;grid-template-columns:1fr 1fr;border-top:1px solid var(--line-soft);margin-top:11px}
.hcard-grid div{padding:8px 0 6px}
.hcard-grid div:nth-child(2n){padding-left:14px;border-left:1px solid var(--line-soft)}
.hcard-grid span{display:block;color:var(--dim);font-size:10px}
.hcard-grid b{display:block;font-family:var(--mono);font-weight:550;font-size:14px;margin-top:1px}
.hcard-range{margin-top:4px;padding-top:9px;border-top:1px solid var(--line-soft);display:flex;justify-content:space-between;gap:8px;color:var(--dim);font-size:10.5px}
.hcard-range b{font-family:var(--mono);font-weight:550;color:var(--muted)}
.hcard-foot{display:flex;justify-content:space-between;align-items:center;gap:10px;margin-top:8px}
.grade{display:inline-flex;align-items:center;border:1px solid var(--line);border-radius:99px;padding:2px 8px;font-size:10px;line-height:1.65;white-space:nowrap}
.grade.good{color:var(--mint);border-color:rgba(111,231,200,.3);background:rgba(111,231,200,.05)}
.grade.bad{color:var(--red);border-color:rgba(255,139,158,.3);background:rgba(255,139,158,.05)}
.grade.warn{color:var(--gold);border-color:rgba(246,198,103,.3);background:rgba(246,198,103,.05)}
.grade.neutral{color:var(--muted)}
.takeaway{display:grid;grid-template-columns:auto 1fr;gap:18px;margin-top:16px;border:1px solid var(--line);border-radius:14px;padding:16px 18px;background:rgba(255,255,255,.018)}
.takeaway .kicker{padding-top:2px;white-space:nowrap}
.takeaway p{margin:0;color:#d7e4f4;font-size:13px;line-height:1.85}
.stack{display:flex;flex-direction:column;gap:14px}
.grid2{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:14px}
.grid2 .span2{grid-column:1/-1}
.panel{border:1px solid var(--line);border-radius:var(--radius);padding:19px 21px;background:linear-gradient(148deg,rgba(14,35,62,.94),rgba(8,22,40,.9));position:relative;overflow:hidden}
.panel h3,.panel h4{margin-top:0}
.panel .eyebrow{font-size:10px;margin-bottom:6px}
.formula{font-family:var(--mono);font-size:13px;line-height:1.95;color:#d1e4fb;background:rgba(3,13,26,.6);border:1px solid var(--line-soft);border-radius:11px;padding:12px 14px;overflow-x:auto;white-space:nowrap}
.formula code{color:var(--mint)}
.formula .muted{color:var(--dim)}
.flow{display:flex;align-items:stretch;gap:6px;padding:2px 0 8px}
.flow-node{flex:1 1 0;min-width:166px;border:1px solid var(--line);border-radius:15px;padding:14px 14px 13px;background:linear-gradient(160deg,rgba(16,42,76,.95),rgba(8,22,42,.96));position:relative}
.flow-node.focus{border-color:rgba(111,231,200,.48);box-shadow:0 16px 50px rgba(19,86,78,.13)}
.flow-arrow{flex:0 0 22px;display:grid;place-items:center;color:var(--mint);font-size:22px;line-height:1;opacity:.8}
.flow-k{display:flex;justify-content:space-between;align-items:center;color:var(--dim);font-family:var(--mono);font-size:9.5px;letter-spacing:.08em;margin-bottom:7px}
.flow-k b{font-weight:500;color:var(--mint);letter-spacing:0}
.flow-title{font-size:14px;font-weight:650;line-height:1.35;margin-bottom:5px}
.flow-desc{font-size:11px;line-height:1.68;color:var(--muted)}
.flow-meta{margin-top:9px;padding-top:8px;border-top:1px solid var(--line-soft);font-family:var(--mono);font-size:10px;color:var(--dim);line-height:1.6}
.flow-meta b{color:var(--text);font-weight:550}
.engine-block{margin-top:16px;border:1px solid var(--line);border-radius:20px;padding:20px 20px 15px;background:linear-gradient(160deg,rgba(13,42,71,.86),rgba(6,23,41,.88))}
.engine-head{display:flex;justify-content:space-between;align-items:flex-start;gap:20px;margin-bottom:14px}
.engine-head h3{margin:0 0 4px;font-size:19px}
.engine-grid{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:10px}
.eng{border:1px solid var(--line-soft);border-radius:12px;padding:12px 13px 11px;background:rgba(3,14,29,.34);min-height:95px}
.eng-k{font-family:var(--mono);font-size:10px;color:var(--mint);letter-spacing:.05em}
.eng-t{font-size:12px;font-weight:650;margin-top:2px}
.eng-d{font-size:10.5px;color:var(--dim);line-height:1.65;margin-top:4px}
.table-wrap{border:1px solid var(--line);border-radius:15px;overflow-x:auto;background:rgba(7,21,39,.66)}
table.data{width:100%;border-collapse:collapse;font-size:12px;line-height:1.68}
table.data th{text-align:left;color:var(--dim);font-size:10.5px;font-weight:550;letter-spacing:.03em;background:rgba(15,39,67,.66);border-bottom:1px solid var(--line);padding:11px 15px;white-space:nowrap}
table.data td{border-bottom:1px solid var(--line-soft);padding:11px 15px;vertical-align:top;color:#cfdcec}
table.data tr:last-child td{border-bottom:0}
table.data tbody tr:hover{background:rgba(111,231,200,.026)}
table.data td.num,table.data th.num{text-align:right;font-family:var(--mono);font-variant-numeric:tabular-nums;white-space:nowrap}
table.data td.nowrap,table.data th.nowrap{white-space:nowrap}
table.data td.mini,table.data th.mini{font-size:11px;padding:9px 12px}
table.data thead th{position:sticky;top:0;z-index:2}
.glossary td:first-child{color:var(--text)}
.glossary td{padding-top:13px;padding-bottom:13px}
.stage{font-family:var(--mono);font-size:11px;color:var(--mint);white-space:nowrap}
.stepcode{display:inline-block;font-family:var(--mono);font-size:10.5px;color:var(--blue);background:rgba(127,185,255,.07);border:1px solid rgba(127,185,255,.13);border-radius:6px;padding:2px 6px;margin:0 0 5px;word-break:break-word}
.obj{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:8px;margin-top:12px}
.obj div{border:1px solid var(--line-soft);border-radius:10px;padding:10px 12px;background:rgba(3,14,29,.25)}
.obj span{display:block;color:var(--dim);font-size:10px}.obj b{font-family:var(--mono);font-weight:550;font-size:14px;color:var(--text)}
.obj small{display:block;color:var(--dim);font-size:10px;line-height:1.5;margin-top:2px}
.tag{display:inline-flex;align-items:center;font-family:var(--mono);font-size:10px;border:1px solid color-mix(in srgb,var(--c,var(--mint)) 36%,transparent);border-radius:6px;padding:1px 6px;color:var(--c,var(--mint));background:color-mix(in srgb,var(--c,var(--mint)) 8%,transparent);vertical-align:middle}
.dim-ident{display:flex;flex-direction:column;gap:5px;min-width:124px}
.dim-ident .getname{font-size:12px;color:var(--muted);line-height:1.4}
.dim-ident .orig{font-size:9.5px;line-height:1.45;color:var(--faint)}
.bt-badge{display:inline-block;white-space:nowrap;border:1px solid var(--line);border-radius:99px;padding:1px 6px;font-size:9.5px;color:var(--dim)}
.bt-badge.obs{color:var(--gold);border-color:rgba(246,198,103,.25)}
.bt-badge.bt{color:var(--mint);border-color:rgba(111,231,200,.25)}
.bt-badge.constraint{color:var(--violet);border-color:rgba(181,157,255,.25)}
.logicchips{display:flex;flex-wrap:wrap;gap:4px;margin-bottom:7px}
.logic-chip{display:inline-flex;align-items:center;gap:4px;border:1px solid var(--line-soft);border-radius:6px;padding:1px 5px;background:rgba(255,255,255,.018);font-size:10px;color:var(--muted)}
.logic-chip b{font-weight:500;color:var(--text)}
.logic-chip em{font-family:var(--mono);font-style:normal;font-size:9px;color:var(--dim)}
.logic-detail{font-size:11px;line-height:1.72;color:var(--muted)}
.subs{display:flex;flex-direction:column;gap:6px;min-width:205px}
.submini{display:grid;grid-template-columns:1fr auto;column-gap:8px;align-items:baseline}
.submini .nm{font-size:10.5px;color:var(--muted)}
.submini .vv{font-family:var(--mono);font-size:10px;color:var(--text)}
.submini .wt{font-family:var(--mono);font-size:9px;color:var(--faint);margin-left:5px}
.submini .bipolar{grid-column:1/-1;margin-top:2px}
.bipolar{display:block;height:3px;border-radius:4px;background:rgba(145,170,205,.12);position:relative;overflow:hidden}
.bipolar::after{content:"";position:absolute;left:50%;top:0;bottom:0;width:1px;background:rgba(230,240,255,.32);z-index:1}
.bipolar i{position:absolute;top:0;bottom:0;display:block;border-radius:3px}
.bipolar i.pos{left:50%;background:linear-gradient(90deg,rgba(111,231,200,.5),var(--mint))}
.bipolar i.neg{right:50%;background:linear-gradient(90deg,#ff8b9e,rgba(255,139,158,.4))}
.bipolar.risk::after{display:none}.bipolar.risk i.pos{left:0;background:linear-gradient(90deg,#f6c667,#ff8b9e)}
.scored{min-width:105px}
.scored .big{font-family:var(--mono);font-size:23px;line-height:1.15;font-weight:600;letter-spacing:-.03em}
.scored .cl{font-family:var(--mono);font-size:11px;color:var(--muted);margin-top:2px}
.scored .cd{color:var(--faint);font-size:9.5px;line-height:1.6;margin-top:2px}
details.evidence{margin-top:5px;font-size:10.5px;color:var(--dim)}
details.evidence summary{cursor:pointer;color:var(--blue);font-size:10px;line-height:1.5}
details.evidence p{margin:5px 0 0;line-height:1.75}
.tablefoot{display:flex;justify-content:space-between;gap:15px;padding:10px 15px;color:var(--dim);font-size:10px;border-top:1px solid var(--line-soft);line-height:1.6}
.metricstrip{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:10px;margin:14px 0}
.metric{border:1px solid var(--line-soft);border-radius:12px;padding:12px 14px;background:rgba(255,255,255,.017)}
.metric span{display:block;color:var(--dim);font-size:10px}
.metric b{display:block;font-family:var(--mono);font-size:20px;font-weight:550;letter-spacing:-.025em;margin-top:2px}
.metric small{display:block;color:var(--faint);font-size:9.5px;line-height:1.55;margin-top:3px}
.legend{display:flex;flex-wrap:wrap;gap:12px;align-items:center;color:var(--dim);font-size:10px;margin:7px 0 16px}
.legend i{display:inline-block;width:12px;height:6px;border-radius:2px;margin-right:5px;vertical-align:middle}
.scenario-bar{display:flex;height:34px;border-radius:9px;overflow:hidden;margin:8px 0 4px;border:1px solid var(--line-soft)}
.scenario-bar span{display:flex;align-items:center;justify-content:center;font-family:var(--mono);font-size:11px;font-weight:600;min-width:0;white-space:nowrap}
.scenario-bar .bull{background:linear-gradient(90deg,#1d8c7a,#6fe7c8);color:#031510}
.scenario-bar .base{background:linear-gradient(90deg,#3f6ba3,#7fb9ff);color:#061528}
.scenario-bar .bear{background:linear-gradient(90deg,#9e3548,#ff8b9e);color:#26060a}
.scenario-grid{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:10px;margin-top:10px}
.scenario{border:1px solid var(--line-soft);border-radius:10px;padding:11px 12px;background:rgba(255,255,255,.015)}
.scenario strong{display:block;font-family:var(--mono);font-size:12px}
.scenario p{font-size:11px;line-height:1.7;color:var(--muted);margin:4px 0 0}
.contrib{margin:12px 0 4px}
.contrib-row{display:grid;grid-template-columns:minmax(155px,190px) minmax(200px,1fr) 70px;gap:12px;align-items:center;margin:8px 0}
.contrib-label{font-size:11px;color:var(--muted);white-space:nowrap}
.contrib-label .tag{margin-right:5px}
.contrib-track{height:9px;border-radius:4px;background:rgba(139,169,207,.08);position:relative}
.contrib-track::after{content:"";position:absolute;left:50%;top:-3px;bottom:-3px;width:1px;background:rgba(229,240,255,.34)}
.contrib-fill{position:absolute;top:0;bottom:0;border-radius:4px}
.contrib-fill.pos{left:50%;background:linear-gradient(90deg,rgba(111,231,200,.35),var(--mint))}
.contrib-fill.neg{right:50%;background:linear-gradient(90deg,var(--red),rgba(255,139,158,.35))}
.contrib-val{font-family:var(--mono);font-size:11px;text-align:right;color:var(--text)}
.signal-scale{display:flex;align-items:stretch;gap:1px;margin:8px 0 16px;font-size:9px;overflow:hidden;border-radius:8px}
.signal-scale span{flex:1;text-align:center;padding:6px 4px;background:rgba(125,165,205,.06);border:1px solid transparent;color:var(--dim);white-space:nowrap}
.signal-scale span.cur{border-color:rgba(111,231,200,.4);background:rgba(111,231,200,.1);color:var(--mint)}
.weightbar{display:inline-block;width:53px;height:3px;border-radius:3px;background:rgba(145,170,205,.12);vertical-align:middle;margin-left:6px;overflow:hidden}
.weightbar i{display:block;height:100%;background:var(--mint);border-radius:3px}
.triggered{color:var(--mint)!important;font-weight:650}.pending{color:var(--gold)!important}
.ok{color:var(--mint)}.bad{color:var(--red)}.warning{color:var(--gold)}
.matrix th:first-child{position:sticky;left:0;z-index:1}
.timeline{display:flex;gap:0;align-items:center;overflow-x:auto;padding:9px 0 12px;margin-top:7px}
.tl-item{flex:1 0 126px;border:1px solid var(--line);border-radius:10px;padding:9px 10px;background:rgba(255,255,255,.018)}
.tl-item .k{font-family:var(--mono);font-size:10px;color:var(--dim)}
.tl-item .v{display:block;font-family:var(--mono);font-size:12px;color:var(--text);margin-top:2px}
.tl-item .s{display:block;font-size:10px;color:var(--dim);margin-top:2px}
.tl-item.open{border-color:rgba(111,231,200,.3)}
.tl-link{flex:0 0 24px;text-align:center;color:var(--faint);font-size:17px}
.flowgrid2{display:grid;grid-template-columns:1fr 1fr;gap:14px}
.smallcards{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:10px}
.smallcard{border:1px solid var(--line-soft);border-radius:11px;padding:12px 13px;background:rgba(255,255,255,.015)}
.smallcard .lab{font-family:var(--mono);font-size:9.5px;color:var(--dim);letter-spacing:.04em}
.smallcard .val{display:block;font-family:var(--mono);font-size:18px;font-weight:550;margin-top:2px}
.smallcard .desc{display:block;font-size:10px;line-height:1.6;color:var(--dim);margin-top:2px}
.footer{margin-top:66px;padding:24px 0 44px;border-top:1px solid var(--line);color:var(--dim);font-size:10.5px;line-height:1.8}
.footer strong{color:var(--muted);font-weight:600}
.backtop{position:fixed;right:22px;bottom:22px;z-index:60;border:1px solid var(--line-strong);background:rgba(8,24,44,.88);color:var(--muted);border-radius:50%;width:37px;height:37px;display:none;cursor:pointer;backdrop-filter:blur(8px)}
@media (max-width:1080px){
 .hero-layout{grid-template-columns:1fr;gap:24px}.hero-scope{max-width:520px}
 .engine-grid{grid-template-columns:repeat(2,minmax(0,1fr))}
 .flow{overflow-x:auto;padding-bottom:12px}
 .flow-node{flex:0 0 178px}
 .smallcards{grid-template-columns:repeat(2,minmax(0,1fr))}
}
@media (max-width:760px){
 .wrap{width:min(100% - 30px,var(--max))}
 .topline{font-size:9px;letter-spacing:.06em;gap:8px}.topline>span:nth-child(2){display:none}
 .hero-layout{padding-top:30px}.hero-code{font-size:10px;display:block;margin:10px 0 0;width:max-content}
 .hero-scope{width:100%}
 .toc .print{display:none}
 .sec{padding-top:46px}.sec-head{gap:11px}.sec-lead{padding-left:0}
 .hgrid,.grid2,.flowgrid2,.smallcards,.scenario-grid{grid-template-columns:1fr}
 .hcard.focus::after{right:12px}
 .metricstrip{grid-template-columns:1fr 1fr}
 .flow{flex-direction:column}.flow-arrow{transform:rotate(90deg);flex-basis:18px;height:18px}
 .flow-node{flex:auto;min-width:0}
 .contrib-row{grid-template-columns:110px 1fr 55px;gap:6px}
 .contrib-label{font-size:10px;white-space:normal}
 .engine-block{padding:16px 14px 12px}.engine-grid{grid-template-columns:1fr}
 .takeaway{grid-template-columns:1fr;gap:4px}
 .scored{min-width:88px}
 .table-wrap{border-radius:11px}
 .signal-scale{flex-wrap:wrap}.signal-scale span{flex:1 0 25%;border-radius:5px}
}
@media (prefers-reduced-motion:reduce){html{scroll-behavior:auto}}
@media print{
 :root{--bg:#fff;--panel:#f7f9fc;--panel-2:#edf3f9;--panel-3:#e7eef6;--line:#d3dce9;--line-soft:#e5ebf3;--line-strong:#b2bfd1;--text:#162033;--muted:#40516a;--dim:#62718a;--faint:#7c8ba0;--mint:#087964;--blue:#1b5dad;--gold:#855a00;--red:#aa243b;--violet:#6247b5;--orange:#a45b00}
 html{scroll-behavior:auto}body{background:#fff;color:var(--text);font-size:11.5px}body::before{display:none}
 .wrap{width:100%;max-width:none}.skip,.toc,.backtop,.hero-cta{display:none!important}
 main,header,footer{position:static}.hero-layout{padding-top:16px;grid-template-columns:1.5fr .7fr}
 .sec{padding-top:28px;break-inside:auto}.sec-head,.hero{break-after:avoid}.panel,.hcard,.flow-node,.eng,.callout,.table-wrap,.contrib-row,.smallcard{break-inside:avoid}
 .panel,.hcard,.engine-block,.table-wrap,.hero-scope{box-shadow:none;background:#fff}
 .flow{overflow:visible;flex-wrap:wrap}.flow-node{flex:1 1 145px;min-width:123px}.flow-arrow{flex-basis:12px;font-size:14px}
 .flow-desc,.logic-detail,.submini .nm,.flow-meta{font-size:9px}.flow-title{font-size:11px}
 table.data{font-size:10px}table.data th{font-size:9px}table.data td,table.data th{padding:7px 8px}
 .hero-sub,.takeaway p,.callout,.callout.warn,.callout.bad,.callout.good,.formula,table.data td{color:var(--text)!important}
 .hero-sub{font-weight:650}h1{font-size:68px}
 .panel,.hcard,.engine-block,.table-wrap,.hero-scope,.flow-node,.eng,.scenario,.metric,.obj div,.formula,.callout{background:#fff!important}
 details:not([open])>*:not(summary){display:block}details.evidence summary{display:none}
 .metric b,.hcard-score{font-size:25px}.hcard-grid b{font-size:11px}
 .callout,.note{font-size:9.5px}.formula{font-size:10px;white-space:normal}
 .contrib,.signal-scale,.timeline{break-inside:avoid}
}
"""


def build_html(data: dict, base_url: str) -> str:
    code = data["code"]
    meta = data["meta"]
    stocks = data["stocks"]
    weights = data["weights"]
    backtests = data["backtests"]
    counts = data["counts"]
    sd = data["stock_db"]
    p = stocks["20D"]["prediction"]
    st = stocks["20D"]["stock"]
    name = st["name"]
    dim_meta = {d["id"]: d for d in meta["dimensions"]}
    horizons_meta = {h["id"]: h for h in meta["horizons"]}
    dims = p["dimensions"]
    direction = [x for x in dims if x["kind"] != "constraint"]
    dim_by_id = {x["dimension"]: x for x in dims}
    wf = p.get("weight_factors") or {}
    counts

    def plain_grade(text: str | None) -> str:
        text = text or ""
        if "未通过" in text:
            return "未通过：排序相关为负"
        if "弱正" in text:
            return "略偏正：还需更多样本"
        if "微弱" in text:
            return "几乎无信号：继续观察"
        return text or "—"

    def grade_html(text: str) -> str:
        return f'<span class="grade {grade_tone(text)}" title="界面原文：{esc(text or "")}">{esc(plain_grade(text))}</span>'

    def hcard(h: str) -> str:
        q = stocks[h]["prediction"]
        hm = horizons_meta[h]
        focus = " focus" if h == "20D" else ""
        glow = tone(q.get("composite_score"))
        status = ""
        if q.get("probability_status") == "flat":
            status = '<span class="tiny muted">分数与结果关系不稳定 → 概率接近历史平均</span>'
        return f'''<article class="hcard{focus}">
          <div class="hcard-top"><span class="hcard-h">{HORIZON_PLAIN[h]}</span><span class="hcard-name">{HORIZON_HINT_PLAIN[h]}</span></div>
          <div class="hcard-score {glow}">{signed(q.get("composite_score"), 3)}<small>{esc(q.get("label", ""))}</small></div>
          <div class="hcard-grid">
            <div><span>高于沪深300的概率</span><b>{pct(q.get("probability"), 2)}</b></div>
            <div><span>整体把握度</span><b>{esc(q.get("confidence_label", ""))} · {number(q.get("confidence"), 3)}</b></div>
          </div>
          <div class="hcard-range"><span>中间一半情况的可能区间</span><b>{signed(q.get("expected_low"), 2)}% ~ {signed(q.get("expected_high"), 2)}%</b></div>
          <div class="hcard-foot">{grade_html(q.get("validation_grade") or "")}<span class="tiny dim">复核 {esc(q.get("review_at", ""))}</span></div>
          {status}
        </article>'''

    cards = "\n".join(hcard(h) for h in HORIZON_ORDER)

    # ---- 01: main flow nodes -------------------------------------------------
    flow = [
        ("01", "提出", "提交添加", "提交 6 位股票代码 603986", "网页把代码交给后台：先看格式对不对、是不是已经在清单里、有没有别的重算任务在运行。通过后显示“已受理”。", "<b>已受理，后台开始工作</b>"),
        ("02", "识别", "认出这只股票", "靠公开资料确认身份", "用腾讯的实时行情和搜索、东方财富的行业信息，确定名字、行业、同组股票，以及这个行业对经济冷热有多敏感。", "<b>兆易创新 · 半导体 · 同组“科技制造”</b>"),
        ("03", "取数", "取回这只股票的数据", "这次新取 6 类资料", "每日价格、每日资金进出、财报、机构预测、公告、最新行情；整笔存进本地数据库。", "<b>最新价格日期 2026-12-18</b>"),
        ("04", "重算", "把 17 只股票一起重算", "不是只算 603986", "用同一套办法重新给全部股票打分、互相比排名、调整各角度的份量、生成预测和提醒。", "<b>这是最耗时的一步</b>"),
        ("05", "发布", "保存结果", "当前预测 + 历史复演 + 规则卡", "生成 51 条当前预测、1,509 条历史复演、510 条各角度分数，并保存 3 份权重结果。", "<b>603986 得到 3 条当前预测</b>"),
        ("06", "回到网页", "网页自动打开结果", "每隔 0.75 秒看一次进度", "进度条走完后，自动打开 603986 的个股页，显示新一轮结果。", "<b>显示 603986 当前结果</b>"),
    ]
    flow_html = []
    for i, (num, key, title, codebit, desc, meta_bit) in enumerate(flow):
        if i:
            flow_html.append('<div class="flow-arrow" aria-hidden="true">→</div>')
        focus = " focus" if i == 3 else ""
        flow_html.append(f'''<article class="flow-node{focus}">
          <div class="flow-k"><span>{key}</span><b>{num}</b></div>
          <div class="flow-title">{title}</div>
          <div class="flow-desc">{codebit}<br>{desc}</div>
          <div class="flow-meta">{meta_bit}</div>
        </article>''')
    flow_html = "\n".join(flow_html)

    engine = [
        ("01", "读入全部资料", "17 只股票、每只 640 个交易日的价格，先算成均线、强弱指标等中间数据；同业组、宏观、公告、机构预测一起读入。"),
        ("02", "按时间做历史检验", "分别检查 5、20、60 个交易日后的结果，只拿当时能看到的数据打分；目前只有四个角度有足够历史可检验。"),
        ("03", "给旧预测收尾、清掉旧结果", "先把已经到期的当前预测补上实际结果；再删掉当天的旧预测、全部历史复演、各角度分数和旧权重结果。"),
        ("04", "十个角度重新打分", "对 17 只股票的十个角度分别打分，并单独记录每个结论的把握度；三个期限共保存 510 行分数。"),
        ("05", "重算各角度的份量", "先识别大盘状态，再看各角度是否重复，再把初始份量、历史表现、把握度、市场状态、人工反馈等相乘并缩放。"),
        ("06", "生成当前预测", "对 17 只 × 3 个期限，算出综合得分、换算概率、预期区间、三种情景、要盯的条件和失效条件。"),
        ("07", "保存历史与规则卡", "生成 1,509 条历史复演及对应结果；更新 10 张规则卡、最长保留 5 次检验记录，并写好“最后更新时间”。"),
    ]
    engine_html = "\n".join(
        f'''<div class="eng"><div class="eng-k">{num}</div><div class="eng-t">{title}</div><div class="eng-d">{desc}</div></div>'''
        for num, title, desc in engine
    )

    # ---- 02: detailed steps ------------------------------------------------
    step_rows = [
        ("00", "提交请求", "在搜索框输入名称或代码，选中候选后点添加。网页先显示“已受理”，不等到全部算完。", "搜索「兆易创新」得到 <b>603986</b>；后台接单后立即出现进度浮层，网页每 0.75 秒查看一次进度。", "只做入口，不计算分数。"),
        ("01", "校验并占用任务", "先把输入统一成 6 位数字，支持 600519、sh600519、600519.SH 等写法；只接受 0、3、6 开头的沪深 A 股。再检查是否已在清单中，并确认没有别的重算在跑。", "603986 格式正确；这次不是重复添加，也没有另一个任务在运行。", "不合法、已存在或正在重算时会说明原因，不会毫无反应。"),
        ("02", "认出这只股票", "用腾讯的实时行情与搜索、东方财富的行业信息，确认名字、行业、同组股票，以及行业的“宏观敏感度”（对经济冷暖有多敏感）。敏感度取同组已有股票的平均值。", "<b>兆易创新</b> · 行业 <b>半导体</b> · 同组 <b>科技制造</b> · 宏观敏感度 <b>1.15</b>。", "同组只是自选名单内的小组，不是官方行业分类。"),
        ("03", "取回六类资料", "取这只股票自己的：最近 640 个交易日的每日价格、300 天的资金进出、12 期财务、30 条公告、1 份机构预测、1 份最新行情。", "价格 2024-05-06→2026-12-18；资金 2025-09-22→2026-12-18；最新财报 2026三季报；19 家机构预测；公告 30 条；最新收盘 225.12 元。", "大盘、宏观、政策不重取，沿用 <b>20:39:43</b> 那一次同步的结果。"),
        ("04", "存进本地数据库", "先清掉这只股票可能残留的旧数据，再把股票清单、价格、资金、财务、机构预测、公告一起写入；中途失败就整笔撤回。", "603986 数据写入时间为 20:48:00；当时行情：现价 225.12 元、市盈率 13.63 倍、市净率 2.06 倍、总市值 1,584.78 亿元。随后开始整套重算。", "要么整笔写入，要么不留半截。"),
        ("05", "读入并加工全部资料", "读 17 只股票；用每只 640 天的价格算 20 日、60 日均线和强弱指标等中间量；用同组股票做同业平均；读宏观、政策、机构预测和公告。", "数据日期 <b>2026-12-18</b>；科技制造组 <b>4 只</b>；宏观数据 310 条（12 类）；政策事件 3 条。", "所有股票用同一数据日期，横向比较才有意义。"),
        ("06", "按时间做历史检验", "选一个历史日期，只用当天已经知道的数据给四个可检验角度打分；等到 5、20 或 60 个交易日之后，再和实际相对大盘的涨跌对答案。详见第 06 节。", "20 个交易日：491 个样本、29 个评估日；排序相关 <b>+0.0750</b>，结论“略偏正，还需更多样本”。5 日和 60 日未通过。", "历史检验会随自选名单变化，不能当成未来保证。"),
        ("07", "十个角度重新打分", "对 17 只股票的十个角度逐个打分，并单独记录每个角度的把握度；每个角度都留有小项、证据和关键数据。某一步出错就用“中性 + 低把握度”占位。", "603986 的 20 日结果见第 05 节：<b>财务与机构预期</b>最强（+0.727），<b>同行业表现</b>最弱（−0.673），风险与流动性只作约束。", "得分和把握度是两回事：分数说方向，把握度说有多可靠。"),
        ("08", "重算各角度的份量", "先用沪深300指数判断大盘状态，再看九个参与打分的角度是否彼此高度同步；若同步就打个折扣，避免重复算同一件事。最后每个期限、每只股票分别算。", "当前：下行·中波动；最高两两相关 0.716，没超过 0.80 的折扣线；没有已采纳的人工反馈；20 日权重最高是价格走势 22.37%、同行业 15.18%、资金进出 14.80%。", "见第 07 节；风险与流动性不参与权重。"),
        ("09", "合成并生成预测", "综合得分 = 各角度得分×份量的总和。看得分落在哪一段，给一个文字标签；用历史数据把分数换算成概率；用一条拟合直线估出中心，用过去误差的中间一半估区间；按分布切三种情景；写出 5 个要盯的条件和 3 个失效条件。", "603986 的 20 日：综合得分 <b>−0.023</b> →「中性」；概率 43.61%；区间 −5.88% ~ +4.57%；仓位参考系数 0.64；复核日 2027-01-15。", "见第 08 节：三个期限对照、关键条件。"),
        ("10", "写历史、规则卡和记录", "把历史检验的每条预测与结果写入历史复演；保存权重；更新 10 张规则卡；追加一次历史检验记录，最多留 5 次；更新最后重算时间。", "总数：1,560 条预测（51 条当前 + 1,509 条历史复演），1,509 条已验结果；603986 有 89 条历史复演；10 张规则卡；当前人工反馈 0 条。", "历史复演只用于检验，不代表当时真的发布过。"),
        ("11", "任务完成", "后台标记完成并记下这次添加；网页自动跳回 603986 当前个股页。", "进度浮层消失；603986 有 3 条当前预测（5 日、20 日、60 日），状态都是“等待验证”。", "以后数据走到复核日时，会补上实际结果。"),
    ]
    step_html = "\n".join(
        f'''<tr>
          <td><span class="stage">{num}</span></td>
          <td class="nowrap"><b>{stage}</b></td>
          <td>{logic}</td>
          <td>{actual}</td>
          <td class="mini">{note}</td>
        </tr>''' for num, stage, logic, actual, note in step_rows
    )

    # ---- 03: data intake ---------------------------------------------------
    intake_rows = [
        ("最新行情", "腾讯财经", "1 条", "—",
         "现价 225.12 元 · 当日涨跌 −0.81% · 市盈率（最近 12 个月）13.63 倍 · 市净率 2.06 倍 · 总市值 1,584.78 亿元 · 换手率 3.58% · 成交额 54.57 亿元。",
         "确认名称与行业；估值、风险与流动性"),
        ("每日价格（已调平分红送股）", "腾讯财经", f"{counts['bars']:,} 根", f"{counts['bar_min']} → {counts['bar_max']}",
         "每天的开盘、最高、最低、收盘、成交量和换手率；最新收盘 225.12 元，20 日均线 223.32 元，60 日均线 267.53 元，14 日相对强弱指标 45.9。",
         "价格走势；成交热度；风险与流动性；历史检验"),
        ("每日资金进出", "新浪财经", f"{counts['flows']:,} 日", f"{counts['flow_min']} → {counts['flow_max']}",
         "按成交金额把订单分成四档（超大单、大单、中单、小单），记录买入减卖出。近 5 日大单和超大单合计净卖出 7.59 亿元，占同期成交额 −2.99%。",
         "资金进出"),
        ("财务主要指标", "东方财富", f"{counts['financials']} 期", f"{counts['financial_min']} → {counts['financial_max']}",
         "最新 2026三季报（报告日 2026-09-30）：营业收入同比 +197.1%、归母净利润同比 +921.5%、净资产收益率 22.15%、毛利率 66.22%。",
         "财务与机构预期"),
        ("多家机构的平均预测", "东方财富", "1 份", f"获取于 {esc(display_time(counts['forecast_fetched_at']))}",
         "2025 年实际、2026—2028 年预测的每股收益：2.34 / 19.29 / 23.50 / 25.33 元；19 家机构，平均目标价 570.85 元，比现价高 153.58%。",
         "财务与机构预期；估值"),
        ("公告标题", "东方财富", f"{counts['announcements']} 条", f"{counts['announcement_min']} → {counts['announcement_max']}",
         "近 150 天识别出 8 条带方向词的公告，全部偏利好；最近的重要一条是 2026-12-15 的股东首次增持。",
         "公告消息"),
        ("沪深300指数", "数据库已有", f"{counts['benchmark']} 根", f"{counts['benchmark_min']} → {counts['benchmark_max']}",
         "用来比较“这只股票相对大盘强不强”；也用于大盘状态和历史检验。添加时<b>不重新抓取</b>。",
         "同行业表现；市场状态；历史检验"),
        ("宏观经济数据", "数据库已有 · 东方财富", f"{counts['macro']} 条 / 12 类", "2018-10-15 → 2026-11-20",
         "采购经理指数：制造业 49.4、非制造业 49.7；国内生产总值同比 4.6%；社会消费品零售总额同比 0.5%；狭义货币供应量同比 4.2%、广义货币供应量同比 7.1%。",
         "宏观经济；金融政策里的货币环境"),
        ("政策事件记录", "人工维护 · 附原文链接", f"{counts['policy']} 条", "最近 2026-12-10",
         "1 条与半导体有关的全国性政策：中央经济工作会议。方向评分 0.55、力度 0.85，距今 8 天。",
         "金融政策"),
    ]
    intake_html = "\n".join(
        f'<tr><td><b>{esc(t)}</b></td><td class="small">{esc(s)}</td><td class="num">{n}</td><td class="num nowrap">{esc(rng)}</td><td class="small">{actual}</td><td class="small dim">{use}</td></tr>'
        for t, s, n, rng, actual, use in intake_rows
    )

    # ---- 04: dimension matrix ----------------------------------------------
    def dim_logic_cell(d):
        did = d["dimension"]
        chips = "".join(
            f'<span class="logic-chip"><b>{esc(SUB_PLAIN.get(s["name"], s["name"]))}</b><em>{s["weight"] * 100:.0f}%</em></span>'
            for s in d["subscores"]
        )
        extra = LOGIC_EXTRA.get(did, "")
        return f'<div class="logicchips">{chips}</div><div class="logic-detail">{esc(DIMENSION_LOGIC[did])}' + (f' <span class="tiny dim">{esc(extra)}</span>' if extra else "") + "</div>"

    def sub_cell(d):
        did = d["dimension"]
        rows = []
        for s in d["subscores"]:
            bar = risk_bar(s["value"]) if did == "D10" else bipolar_bar(s["value"])
            rows.append(
                f'<div class="submini"><span class="nm">{esc(SUB_PLAIN.get(s["name"], s["name"]))}</span>'
                f'<span class="vv">{signed(s["value"], 2)}<span class="wt">{s["weight"] * 100:.0f}%</span></span>{bar}</div>'
            )
        return '<div class="subs">' + "".join(rows) + "</div>"

    def conf_detail(d):
        did = d["dimension"]
        c = d["confidence"]
        m = d.get("metrics") or {}
        cd = m.get("confidence_detail") or {}
        if did == "D10":
            rr = m.get("risk_rank", 0)
            text = f"0.80 ×（0.90 + 0.10 ×（1−{rr:.3f}））= {c:.3f}"
        elif cd:
            text = f"基础 {cd.get('base',0):.2f} · 小项一致度 {cd.get('agreement',0):.2f} · 数据齐全度 {cd.get('coverage',1):.2f}"
            if did == "D5":
                text += " · 近30日事件 +0.05"
            if did == "D9":
                text += " · 上限0.50"
            text += f" → {c:.3f}"
        else:
            text = f"{c:.3f}"
        return text

    def plain_explain(d) -> str:
        """Explain this result in everyday words, without API field names."""
        did, m = d["dimension"], d.get("metrics") or {}
        if did == "D1":
            return (
                f"收盘 {number(m.get('close'), 2)} 元，20 日均线 {number(m.get('ma20'), 2)} 元、"
                f"60 日均线 {number(m.get('ma60'), 2)} 元；20 日均线近 10 日变化 "
                f"{signed(m.get('ma20_slope_10d_pct'), 1)}%。14 日相对强弱指标 {number(m.get('rsi14'), 1)}，"
                f"平滑异同移动平均线的柱值 {signed(m.get('macd_hist'), 2)}；下方支撑 {number(m.get('support'), 2)} 元，"
                f"上方压力 {number(m.get('resistance'), 2)} 元，风险收益比 {number(m.get('risk_reward'), 2)}。"
                f"近 20 日涨跌 {signed(m.get('ret20_pct'), 1)}%，近 5 日涨跌 {signed(m.get('ret5_pct'), 1)}%。"
                "均线偏空，但短期强弱和关键价位偏正，合起来接近中性。"
            )
        if did == "D2":
            return (
                f"“{m.get('group')}”同组共 {m.get('group_size')} 只。把它们的涨跌等权平均后，"
                f"近 20 个交易日相对沪深300 {signed(m.get('rel20_pct'), 2)}%，近 60 日 "
                f"{signed(m.get('rel60_pct'), 2)}%；{m.get('above_ma20_count')}/{m.get('group_size')} 只"
                f"站上自己的 20 日均线，同业指数相对 20 日均线 {signed(m.get('group_index_vs_ma20_pct'), 2)}%。"
                "同组整体偏弱。"
            )
        if did == "D3":
            f = m.get("forecast") or {}
            return (
                f"最新报告期 {m.get('report_date')}：营业收入同比 {signed(m.get('revenue_yoy_pct'), 1)}%，"
                f"归母净利润同比 {signed(m.get('net_profit_yoy_pct'), 1)}%，净资产收益率 "
                f"{number(m.get('roe_pct'), 1)}%，毛利率变化 {signed(m.get('gross_margin_change_pp'), 1)} 个百分点。"
                f"{f.get('analyst_count', '—')} 家机构预计未来几年每股收益年均增长 {number(f.get('eps_cagr_pct'), 1)}%，"
                f"平均目标价比现价高 {number(f.get('upside_pct'), 1)}%。财务和机构预期明显偏强。"
            )
        if did == "D4":
            mm = m.get("macro") or {}
            return (
                f"宏观数据：制造业采购经理指数 {mm.get('pmi_mfg')}、非制造业 {mm.get('pmi_nonmfg')}，"
                f"国内生产总值同比 {mm.get('gdp_yoy')}%，社会消费品零售总额同比 {mm.get('retail_yoy')}%，"
                f"狭义货币供应量同比 {mm.get('m1_yoy')}%、广义货币供应量同比 {mm.get('m2_yoy')}%。"
                f"宏观增长动能 {signed(m.get('growth_score'), 2)}，乘行业敏感度 {number(m.get('macro_sensitivity'), 2)}，"
                "结果为偏空。"
            )
        if did == "D5":
            events = m.get("events") or []
            evtxt = ""
            if events:
                evtxt = (
                    f"最相关的一条是 {events[0].get('date')} 的“{events[0].get('title')}”，"
                    f"距今 {events[0].get('age_days')} 天。"
                )
            return (
                f"匹配到 {len(events)} 条适用于该行业的政策消息。{evtxt}"
                f"政策消息分数 {signed(m.get('event_score'), 2)}，货币环境松紧分数 "
                f"{signed(m.get('monetary_score'), 2)}，合成为偏暖的政策面。"
            )
        if did == "D6":
            return (
                f"近 5 日大单和超大单合计 {number((m.get('main_net_5') or 0) / 1e8, 2)} 亿元，占成交额 "
                f"{signed(m.get('main_net_5_pct'), 2)}%；近 10 日 {number((m.get('main_net_10') or 0) / 1e8, 2)} 亿元"
                f"（{signed(m.get('main_net_10_pct'), 2)}%）。近 10 日只有 {m.get('positive_days_10')} 天是净买入；"
                f"近 5 日股价 {signed(m.get('ret5_pct'), 1)}%，和资金方向相反。资金面偏空。"
            )
        if did == "D7":
            return (
                f"换手率 {number(m.get('turnover_pct'), 2)}%，在自身过去约 250 个交易日里排 "
                f"{number((m.get('turnover_pctile_250') or 0) * 100, 0)}% 的位置；今日成交量是 20 日均量的 "
                f"{number(m.get('vol_ratio20'), 2)} 倍，近 5 日均量是 20 日均量的 "
                f"{number(m.get('vol_ma5_over_ma20'), 2)} 倍。成交活跃度低，得分为负。"
            )
        if did == "D8":
            pe_pct = number((m.get("pe_percentile_group") or 0) * 100, 0)
            pb_pct = number((m.get("pb_percentile_group") or 0) * 100, 0)
            return (
                f"市盈率（最近 12 个月）{number(m.get('pe_ttm'), 2)} 倍，在同组 {pe_pct}% 的位置；"
                f"市净率 {number(m.get('pb'), 2)} 倍，位于 {pb_pct}% 的位置；"
                f"市盈率相对增长（PEG）为 {number(m.get('peg'), 2)}，全池中位数 {number(m.get('median_peg'), 2)}。"
                "按这个口径，估值偏便宜。"
            )
        if did == "D9":
            return (
                f"近 150 天识别出 {m.get('event_count')} 条带方向词的公告，偏利好 {m.get('positive_count')} 条、"
                f"偏利空 {m.get('negative_count')} 条；按时间打折后合计 {signed(m.get('weighted_sum'), 2)}。"
                "公告消息偏暖，但只是标题里的关键词，没有读正文。"
            )
        if did == "D10":
            return (
                f"20 日价格年化波动 {number(m.get('vol20_pct'), 1)}%，过去 60 天最大回撤 "
                f"{number(m.get('max_drawdown_60d_pct'), 1)}%，相对大盘的波动倍数 {number(m.get('beta_120d'), 2)}，"
                f"20 日平均成交额 {number((m.get('avg_amount_20d') or 0) / 1e8, 2)} 亿元。"
                f"综合风险排名（0 最低、1 最高）{number(m.get('risk_rank'), 3)}，属于高风险，"
                f"仓位参考系数 {number(m.get('risk_budget'), 2)}。"
            )
        return ""

    dim_rows = []
    for d in dims:
        did = d["dimension"]
        dm = dim_meta[did]
        col = dm.get("color", "#6fe7c8")
        if dm.get("backtest"):
            badge = '<span class="bt-badge bt">有历史检验</span>'
        elif d.get("kind") == "constraint":
            badge = '<span class="bt-badge constraint">只作风险约束</span>'
        else:
            badge = '<span class="bt-badge obs">未检验，观察中</span>'
        dim_rows.append(f'''<tr style="--c:{esc(col)}">
          <td><div class="dim-ident"><div><span class="tag" style="--c:{esc(col)}">{did}</span> {badge}</div><div class="getname">{esc(DIM_PLAIN[did])}</div><div class="orig">{esc(d["name"])}</div></div></td>
          <td>{dim_logic_cell(d)}</td>
          <td>{sub_cell(d)}</td>
          <td><div class="scored"><div class="big {tone(d.get("score"))}">{signed(d.get("score"), 3)}</div><div class="cl">得分 · 把握度 {number(d.get("confidence"), 3)}</div><div class="cd">{esc(conf_detail(d))}</div><details class="evidence"><summary>用数字解释这句话</summary><p>{esc(plain_explain(d))}</p></details></div></td>
        </tr>''')
    dim_rows = "\n".join(dim_rows)

    # ---- 05: backtest -------------------------------------------------------
    bt_rows = []
    for h in HORIZON_ORDER:
        b = backtests[h]
        s = b["scores"]["dynamic"]
        o = b["oos"]
        sample = b.get("sample") or {}
        bt_rows.append(f'''<tr>
          <td><span class="hcard-h" style="font-size:15px">{HORIZON_PLAIN[h]}</span></td>
          <td class="num">{sample.get("n_samples",0)} / {sample.get("n_dates",0)}<br><span class="tiny dim">{esc(sample.get("date_start",""))} → {esc(sample.get("date_end",""))}</span></td>
          <td class="num {tone(s.get("rank_ic"))}">{signed(s.get("rank_ic"),4)}</td>
          <td class="num">{pct(s.get("hit_rate"),1)}</td>
          <td class="num">{signed(s.get("icir"),3)}</td>
          <td class="num">{signed(o.get("brier_skill"),4)}</td>
          <td class="num">{signed(o.get("dynamic",{}).get("rank_ic"),4)}<br><span class="tiny dim">n={o.get("n_samples")}</span></td>
          <td>{grade_html(b.get("validation_grade") or "")}</td>
        </tr>''')
    bt_rows = "\n".join(bt_rows)

    bt_dim_rows = []
    for did in ("D1", "D2", "D6", "D7"):
        cells = []
        for h in HORIZON_ORDER:
            m = backtests[h].get("scores", {}).get("dimension_metrics", {}).get(did, {})
            cells.append(f'<td class="num">{signed(m.get("rank_ic"),4)}<br><span class="tiny dim">方向命中 {pct(m.get("hit_rate"),1)}</span></td>')
        fac = (dims and (wf.get(did) or {}).get("performance_factor")) or 1.0
        bt_dim_rows.append(f'<tr><td><span class="tag" style="--c:{esc(dim_meta[did]["color"])}">{did}</span> <b>{esc(DIM_PLAIN[did])}</b></td>{"".join(cells)}<td class="num">{number(fac,3)}</td></tr>')
    bt_dim_rows = "\n".join(bt_dim_rows)

    # ---- 06: weight table ---------------------------------------------------
    wrows = []
    for d in direction:
        did = d["dimension"]
        f = wf.get(did) or {}
        sd_meta = dim_meta[did]
        wgt = float(d.get("weight") or 0)
        wbar = f'<span class="weightbar"><i style="width:{min(100, wgt / max([x.get("weight",0) for x in direction] or [1]) * 100):.1f}%"></i></span>'
        wrows.append(f'''<tr>
          <td><span class="tag" style="--c:{esc(sd_meta["color"])}">{did}</span> <b>{esc(DIM_PLAIN[did])}</b></td>
          <td class="num">{number(f.get("prior"),3)}</td>
          <td class="num">{number(f.get("performance_factor"),3)}</td>
          <td class="num">{number(f.get("confidence_factor"),3)}</td>
          <td class="num">{number(f.get("regime_factor"),3)}</td>
          <td class="num">{number(f.get("feedback_factor"),3)}</td>
          <td class="num">{number(f.get("correlation_factor"),3)}</td>
          <td class="num">{number(f.get("raw"),4)}</td>
          <td class="num"><b>{wgt * 100:.2f}%</b>{wbar}</td>
          <td class="num {tone(d.get("contribution"))}">{signed(d.get("contribution"),4)}</td>
        </tr>''')
    wrows = "\n".join(wrows)

    wmatrix = []
    for d in direction:
        did = d["dimension"]
        cells = []
        for h in HORIZON_ORDER:
            q = dim_by_id_did = stocks[h]["prediction"]["dimensions"]
            w = next((x["weight"] for x in q if x["dimension"] == did), 0)
            cells.append(f'<td class="num {"dim" if (not w or w < 0.0001) else ""}">{w * 100:.2f}%</td>')
        wmatrix.append(f'<tr><td><span class="tag" style="--c:{esc(dim_meta[did]["color"])}">{did}</span> {esc(DIM_PLAIN[did])}</td>{"".join(cells)}</tr>')
    wmatrix = "\n".join(wmatrix)

    # ---- 07: 20D composite --------------------------------------------------
    contribs = sorted([d for d in direction], key=lambda x: float(x.get("contribution") or 0), reverse=True)
    maxc = max([abs(float(x.get("contribution") or 0)) for x in contribs] or [1])
    contrib_rows = []
    for d in contribs:
        c = float(d.get("contribution") or 0)
        width = abs(c) / maxc * 50
        side = "pos" if c >= 0 else "neg"
        contrib_rows.append(
            f'<div class="contrib-row"><div class="contrib-label"><span class="tag" style="--c:{esc(dim_meta[d["dimension"]]["color"])}">{d["dimension"]}</span>{esc(DIM_PLAIN[d["dimension"]])}</div><div class="contrib-track"><i class="contrib-fill {side}" style="width:{width:.1f}%"></i></div><div class="contrib-val {tone(c)}">{signed(c,4)}</div></div>'
        )
    contrib_rows = "\n".join(contrib_rows)

    scens = p.get("scenarios", [])
    scen_order = {"bull": 0, "base": 1, "bear": 2}
    scens = sorted(scens, key=lambda s: scen_order.get(s.get("kind"), 9))
    scen_label = {"bull": "乐观", "base": "中间", "bear": "悲观"}
    scen_colors = {"bull": "bull", "base": "base", "bear": "bear"}
    thr20 = float(backtests["20D"].get("threshold_pct") or 4)
    level20 = p.get("levels") or {}
    support20 = number(level20.get("support"), 2)
    resistance20 = number(level20.get("resistance"), 2)
    scen_desc = {
        "bull": f"比沪深300多涨至少 {thr20:.0f}%：需要放量突破 {resistance20} 元，或出现新的好消息。",
        "base": f"与沪深300的涨幅差在 −{thr20:.0f}% 到 +{thr20:.0f}% 之间：大致跟着大盘走。",
        "bear": f"比沪深300少涨至少 {thr20:.0f}%：若收盘跌破 {support20} 元，或资金继续流出，就可能走到这一档。",
    }
    scen_bar = "".join(
        f'<span class="{scen_colors.get(s["kind"],"base")}" style="width:{float(s.get("probability",0))*100:.1f}%">{scen_label.get(s["kind"],s["kind"])} {float(s.get("probability",0))*100:.1f}%</span>'
        for s in scens
    )
    scen_cards = "".join(
        f'<div class="scenario"><strong class="{"ok" if s["kind"]=="bull" else "bad" if s["kind"]=="bear" else ""}">{scen_label.get(s["kind"],s["kind"])} · {pct(s.get("probability"),1)}</strong><p>{esc(scen_desc.get(s["kind"], ""))}</p></div>'
        for s in scens
    )

    driver_plain = {
        "price_breakout": ("突破上方压力位", "收盘价站上最近的前期高点", "价格走势（D1）会上调；若同时放量，趋势更可信。"),
        "volume_expand": ("成交量明显放大", "当天成交量 ÷ 20 个交易日平均成交量", "成交热度（D7）会提高；若价格同向，更可信。"),
        "fund_inflow": ("大单资金持续净买入", "近 5 日（超大单 + 大单）净买入金额 ÷ 近 5 日成交额", "资金进出（D6）会提高；连续多日更有效。"),
        "industry_rs": ("同行业相对大盘转强", "同组股票的等权平均近 20 日涨跌 − 沪深300同期涨跌", "同行业表现（D2）会提高；同组一起走强时更可信。"),
        "financial": ("业绩保持正增长", "下一报告期归母净利润同比 ≥ 0（目前用最新累计同比）", "财务与机构预期（D3）会提高；若同时超过机构预测，份量更高。"),
    }
    driver_rows = []
    for d in p.get("drivers", []):
        trig = d.get("status") == "triggered"
        pname, pdef, peffect = driver_plain.get(
            d.get("key"), (d.get("name"), d.get("definition"), d.get("if_triggered"))
        )
        driver_rows.append(f'''<tr>
          <td><span class="tag" style="--c:{esc(dim_meta.get(d.get("dimension"),{}).get("color","#6fe7c8"))}">{esc(d.get("dimension"))}</span> <b>{esc(pname)}</b></td>
          <td class="small">{esc(pdef)}</td>
          <td class="num">{esc(d.get("current_text","—"))}</td>
          <td class="num">{esc(d.get("threshold_text","—"))}</td>
          <td><span class="{"triggered" if trig else "pending"}">{'已满足' if trig else '尚未满足'}</span><br><span class="tiny dim">计划核对 {esc(d.get("verify_by",""))}</span></td>
          <td class="small dim">{esc(peffect)}</td>
        </tr>''')
    driver_rows = "\n".join(driver_rows)

    support_txt = number(level20.get("support"), 2)
    invalidation = (
        f"<li>收盘价跌破 {support_txt} 元，价格走势的结构被破坏（价格走势的判断失效）。</li>"
        "<li>近 5 日大单净买入占成交额继续为负，同时成交量放大（资金进出的判断失效）。</li>"
        "<li>下一报告期归母净利润同比转为负数，或明显低于机构平均预测（财务与机构预期的判断失效）。</li>"
    )

    pred20 = p
    cal = backtests["20D"].get("calibration", {})
    ap = cal.get("all_params") or {}
    em = backtests["20D"].get("expected_return_model", {})
    risk = pred20.get("risk", {})
    rm = risk.get("metrics", {})
    wconf = sum(x["weight"] * x["confidence"] for x in dims if x["kind"] != "constraint")
    S = float(pred20.get("composite_score") or 0)
    disp = sum(x["weight"] * abs(x["score"] - S) for x in dims if x["kind"] != "constraint")
    penalty = 1 - 0.35 * min(1.0, disp / 0.5)
    pvl = ap.get("slope")
    pil = ap.get("intercept")
    expected_center = float(em.get("intercept") or 0) + float(em.get("slope") or 0) * S
    top_add = [d for d in contribs if float(d.get("contribution") or 0) > 0.005][:2]
    top_sub = [d for d in reversed(contribs) if float(d.get("contribution") or 0) < -0.005][:2]
    add_txt = "、".join(f"{DIM_PLAIN[d['dimension']]} {signed(d.get('contribution'), 2)}" for d in top_add)
    sub_txt = "、".join(f"{DIM_PLAIN[d['dimension']]} {signed(d.get('contribution'), 2)}" for d in top_sub)
    summary_plain = (
        f"综合得分 {signed(S, 2)}，落在「{pred20.get('label')}」；模型估计高于沪深300指数的概率约 "
        f"{pct(pred20.get('probability'), 1)}，整体把握度{pred20.get('confidence_label')}。"
        f"主要加分是{add_txt}；主要减分是{sub_txt}。各角度分歧较大，整体把握度因此被调低。"
        f"仓位参考系数为 {number(rm.get('risk_budget'), 2)}。"
    )

    # ---- 08: horizon summary / live review --------------------------------
    horizon_rows = []
    for h in HORIZON_ORDER:
        q = stocks[h]["prediction"]
        horizon_rows.append(f'''<tr>
          <td><b>{HORIZON_PLAIN[h]}</b></td><td class="num {tone(q.get("composite_score"))}">{signed(q.get("composite_score"),3)}</td><td>{esc(q.get("label"))}</td>
          <td class="num">{pct(q.get("probability"),2)}</td><td class="num">{signed(q.get("expected_low"),2)}% ~ {signed(q.get("expected_high"),2)}%</td>
          <td class="num">{number(q.get("confidence"),3)} · {esc(q.get("confidence_label"))}</td><td>{grade_html(q.get("validation_grade"))}</td><td class="num">{esc(q.get("review_at"))}</td>
        </tr>''')
    horizon_rows = "\n".join(horizon_rows)

    live_rows = []
    for row in [stocks[h]["prediction_row"] for h in HORIZON_ORDER]:
        live_rows.append(f'<tr><td class="mono">{esc(row.get("id"))}</td><td>{ "等待验证" if row.get("status") == "open" else "已验证" }</td><td class="num">{esc(row.get("review_at"))}</td><td class="num">{esc(display_time(row.get("created_at")))}</td></tr>')
    live_rows = "\n".join(live_rows)

    review_timeline = ""
    for i, h in enumerate(HORIZON_ORDER):
        q = stocks[h]["prediction"]
        if i:
            review_timeline += '<div class="tl-link">→</div>'
        review_timeline += f'<div class="tl-item open"><span class="k">{HORIZON_PLAIN[h]} · 等待验证</span><span class="v">{esc(q.get("review_at"))}</span><span class="s">到期核对结果</span></div>'

    # ---- Assemble -----------------------------------------------------------
    asof = stocks["20D"].get("as_of", "")
    built = meta.get("last_build_at", "")
    added_at = sd.get("updated_at", "")
    horizon_tabs = "".join(f'<a href="#flow">{esc(h)}</a>' for h in HORIZON_ORDER)
    # section nav
    nav_items = [
        ("reading", "先看结论"), ("glossary", "白话词典"), ("flow", "整体流程"), ("steps", "逐步拆解"),
        ("data", "数据从哪来"), ("dims", "十个角度"), ("backtest", "历史检验"), ("weights", "各角度份量"),
        ("result", "20 日结果"), ("artifacts", "结果与核对"), ("limits", "限制与重做"),
    ]
    toc = "".join(f'<a href="#{sid}" data-toc>{esc(label)}</a>' for sid, label in nav_items)

    header = f'''<header class="hero wrap" id="top">
      <div class="topline"><div class="brand"><span class="brand-mark">M</span><span>MERIDIAN</span></div><span>股票评估过程说明 · {esc(code)}</span><span>仅供研究，不构成投资建议</span></div>
      <div class="hero-layout">
        <div>
          <div class="eyebrow">从点下添加，到生成预测</div>
          <h1>兆易创新<span class="hero-code">{esc(code)}.SH</span></h1>
          <div class="hero-sub">添加之后，系统到底重算了哪些事</div>
          <p class="hero-desc">点一次「+ 添加股票」后，系统不会只给新股票补算一个分。它把 <b>603986</b> 放进 17 只自选股票里，取回这只股票自己的每日价格、资金进出、财报和公告，再让整个清单重新算一遍。下面用当前结果，按“先看全貌，再看细节”的顺序拆开：拿到什么、怎么算、这次算出什么、哪些地方不能当成保证。</p>
          <div class="hero-tags"><span class="pill"><i class="dot"></i>当前 17 只自选股票</span><span class="pill">3 个预测期限</span><span class="pill">10 个观察角度</span><span class="pill">数据日期 2026-12-18</span></div>
          <a class="hero-cta" href="{esc(base_url)}/#/stock/{esc(code)}" target="_blank" rel="noopener">打开网页上的 603986 个股页 ↗</a>
        </div>
        <aside class="hero-scope">
          <div class="scope-head">这份说明的读数范围</div>
          <div class="scope-grid">
            <div class="scope-cell"><small>自选股票</small><b>{counts['stocks']}<span> 只</span></b></div>
            <div class="scope-cell"><small>预测期限</small><b>3<span> 个</span></b></div>
            <div class="scope-cell"><small>最新重算</small><b style="font-size:18px">{esc(built[11:19])}<span> · 12-19</span></b></div>
            <div class="scope-cell"><small>603986 当前预测</small><b>{counts['live_code']}<span> 条</span></b></div>
          </div>
          <div class="scope-note">数据日期 <b>{esc(asof)}</b> · 最新重算 <b>{esc(display_time(built))}</b><br>下面的数字来自当时的结果。603986 于 <b>{esc(display_time(added_at))}</b> 加入；之后 21:14 自选清单里删掉了五粮液，系统又全部重算了一次，所以这不是加入那一分钟的旧版本。</div>
        </aside>
      </div>
    </header>'''

    toc_html = f'<nav class="toc" id="toc" aria-label="页内目录"><div class="wrap toc-inner">{toc}<button class="print" type="button" onclick="window.print()">打印</button></div></nav>'

    glossary_html = '''
    <div class="table-wrap"><table class="data glossary" style="min-width:840px">
      <thead><tr><th style="width:210px">文中的说法</th><th>换成大白话</th></tr></thead>
      <tbody>
        <tr><td><b>观察角度</b><br><span class="tiny dim">页面编号 D1–D10</span></td><td>判断一只股票时看的一个方面。系统一共有十个角度；编号只是代号，后面每处都会写出它是什么，例如“价格走势与成交量（D1）”。</td></tr>
        <tr><td><b>得分</b></td><td>每个角度给出的 −1 到 +1 的判断：正数偏多，负数偏空，0 附近表示中性。它是系统内部的相对刻度，不是涨跌幅。</td></tr>
        <tr><td><b>把握度</b><br><span class="tiny dim">页面写作“置信度”</span></td><td>0 到 1，表示系统对这个结论有多有把握。0.45 以下为低，0.45–0.65 为中，0.65 以上为高。把握度和得分是两回事：一个说方向，一个说有多可靠。</td></tr>
        <tr><td><b>权重</b></td><td>把十个角度合成一个总分时，各角度占的份量。九个参与判断的角度合计 100%；“风险与流动性”不参与总分，只给出仓位参考系数。</td></tr>
        <tr><td><b>市盈率 / 市净率</b></td><td>市盈率 = 股价 ÷ 过去 12 个月每股利润；市净率 = 股价 ÷ 每股净资产。这两个数越低，通常表示相对越“便宜”。</td></tr>
        <tr><td><b>净资产收益率 / 毛利率</b></td><td>净资产收益率 = 净利润 ÷ 股东权益，衡量股东投入的钱赚钱效率如何；毛利率 =（营业收入−直接成本）÷ 营业收入，衡量产品本身的赚钱能力。</td></tr>
        <tr><td><b>归母净利润 / 每股收益</b></td><td>归母净利润是公司净利润中属于母公司股东的那一份；每股收益 = 归母净利润 ÷ 总股本，表示每股能赚多少钱。</td></tr>
        <tr><td><b>换手率</b></td><td>当天成交的股数 ÷ 可流通股数。越高通常说明交易越活跃。</td></tr>
        <tr><td><b>支撑位 / 压力位</b></td><td>过去几次跌到这里就止跌的价位叫支撑位，这里通常有买盘；几次涨到这里就上不去的价位叫压力位，这里通常有卖盘。它们只是按过去高低点算出的参考价，不是保证。</td></tr>
        <tr><td><b>M1 / M2</b></td><td>M1（狭义货币供应量）主要包括现金和企业活期存款；M2（广义货币供应量）还包括定期存款等。增速快通常表示市场里的钱更活跃。</td></tr>
        <tr><td><b>采购经理指数（PMI）</b></td><td>每月向企业采购经理询问订单、生产、库存是在变多还是变少。50 以上通常表示多数认为在扩张，50 以下表示多数认为在收缩。</td></tr>
        <tr><td><b>标准差</b></td><td>衡量一组数值有多分散：越大，说明它们彼此差距越远。</td></tr>
        <tr><td><b>5 日 / 20 日 / 60 日</b></td><td>指 5 个、20 个、60 个交易日之后的预测，不是自然日。页面把三者写成 5D、20D、60D，D 就是交易日。</td></tr>
        <tr><td><b>交易日</b></td><td>交易所开门交易的日子；周末和休市日不算。文中所有“×日”的预测期限都指交易日。</td></tr>
        <tr><td><b>同比</b></td><td>和去年同一时期相比。例如“营收同比增长 20%”就是今年这一期营收比去年这一期高 20%。</td></tr>
        <tr><td><b>沪深300</b></td><td>由 A 股 300 家大公司组成的股票指数，用来看“大盘”的整体涨跌。</td></tr>
        <tr><td><b>当前预测</b><br><span class="tiny dim">原文 live</span></td><td>这一次重新算出来、还没到复核日期的预测。状态显示“等待验证”。</td></tr>
        <tr><td><b>历史复演</b><br><span class="tiny dim">原文 replay</span></td><td>把过去某个日期当成“当时”，只用当时能看到的数据做判断，再对照之后真实结果的记录。它和“当时真的发布过的预测”不是一回事。</td></tr>
        <tr><td><b>历史检验</b><br><span class="tiny dim">通常也叫“回测”</span></td><td>用历史数据重演当时能做出的判断，再看后来有没有猜对。它说明过去是否有效，不能保证未来。</td></tr>
        <tr><td><b>排序相关</b><br><span class="tiny dim">原文 Rank IC</span></td><td>同一天，把各股票的得分从高到低排，再把它们之后相对沪深300的收益从高到低排。两组名次有多像？取值 −1 到 +1：1 是完全一致，0 是看不出关系，负数是反着来。</td></tr>
        <tr><td><b>稳定度</b><br><span class="tiny dim">原文 ICIR</span></td><td>排序相关的平均值 ÷ 它的波动。数值越高，说明这个关系不是靠某一天碰巧；但它只是历史统计，不是保证。</td></tr>
        <tr><td><b>概率改善</b><br><span class="tiny dim">原文 Brier Skill</span></td><td>把模型给出的概率和后来真实结果相比的误差，与“永远按历史平均概率猜”的办法相比，改进了多少。正数更好；0 等于没改进；负数是更差。</td></tr>
        <tr><td><b>相对沪深300超额</b></td><td>这只股票同期的涨跌幅 − 沪深300指数同期的涨跌幅。正数就是比大盘多涨。</td></tr>
        <tr><td><b>仓位参考系数</b><br><span class="tiny dim">页面也叫“风险预算”</span></td><td>风险越大，这个数越小。0.64 就是把原本的仓位参考乘以 0.64；它只是风险提示，不是自动交易指令。</td></tr>
        <tr><td><b>数据日期</b><br><span class="tiny dim">原文 as_of</span></td><td>这一次判断统一使用哪一天的收盘数据。当前是 2026-12-18。</td></tr>
      </tbody>
    </table></div>
    <div class="note">这些说法在下面各节会反复出现。若一个专业简称第一次出现，后文会在括号里说明它是什么意思。</div>'''

    body = f'''
<main id="main" class="wrap">
  <section class="sec" id="reading">
    <div class="sec-head"><div class="sec-num">00</div><div><div class="eyebrow">先看结果</div><h2>三个期限，三种不同的说法。</h2></div></div>
    <p class="sec-lead">同一组十个角度的得分，换一个预测期限就会得出不同结果，因为不同期限对各角度的初始重视程度不同。5 日、20 日、60 日分别指 5、20、60 个交易日之后。本文以 20 日为主例；三条预测目前都还没有到期，状态是“等待验证”。</p>
    <div class="hgrid">{cards}</div>
    <div class="takeaway"><div class="kicker">20 日怎么看</div><p>{esc(summary_plain)}</p></div>
    <div class="callout"><b>先别只看标签。</b> 603986 的 20 日结论是「中性」，整体把握度是「低」；60 日的标签虽然是「偏多」，它的历史检验结论却是「未通过：排序相关为负」。标签只是模型说“更偏哪边”，不等于可信。请继续看后面的历史检验、把握度和限制。</div>
    <div class="note">所有 603986 的数字来自最新一次重算（{esc(display_time(built))}）。最初加入时的结果，已被 21:14 自选清单中删掉五粮液后的一次全部重算覆盖；流程和字段相同。</div>
  </section>

  <section class="sec" id="glossary">
    <div class="sec-head"><div class="sec-num">01</div><div><div class="eyebrow">先把词说清楚</div><h2>不靠术语也能读懂：文中说法的大白话解释。</h2></div></div>
    <p class="sec-lead">下面这些说法会反复出现。先花两分钟读这张表：后面的图、表和数字都会按这个意思使用。若还有专业简称，第一次出现时会在括号里说明。</p>
    {glossary_html}
  </section>

  <section class="sec" id="flow">
    <div class="sec-head"><div class="sec-num">02</div><div><div class="eyebrow">整体流程</div><h2>从点下添加，到拿到三条预测：六步。</h2></div></div>
    <p class="sec-lead">实际工作可以看成六步。最费时的是第 4 步：系统不把新股票当成一件独立的事，而是让 17 只自选股票一起重新算一遍。</p>
    <div class="flow" aria-label="添加股票的六步流程图">{flow_html}</div>
    <div class="engine-block">
      <div class="engine-head"><div><div class="eyebrow">放大第 4 步：整套重算</div><h3>“全部重新算一遍”里面还有七个小步骤</h3></div><span class="pill">17 只股票 × 3 个期限 × 10 个角度</span></div>
      <div class="engine-grid">{engine_html}</div>
    </div>
    <div class="grid2" style="margin-top:14px">
      <div class="callout warn"><b>这次新取的只有 603986 自己的数据。</b> 沪深300指数、宏观经济数据、政策事件记录沿用数据库里上一次全部同步的结果（最近一次是 {esc(display_time(meta.get("last_sync_at","")))}）。如果要更新它们，需要在项目目录运行 <code>./run.sh sync</code> 或 <code>./run.sh rebuild</code>。</div>
      <div class="callout bad"><b>如果出错：</b>代码不合法、股票已经在清单里、已有别的重算在运行，或者取数、重算失败，页面都会说明原因，不会静默结束。若整套重算失败，系统会删掉刚加入的 603986，并把原来的清单重算回去。这次一切正常：603986 保住了 3 条当前预测和 89 条历史复演。</div>
    </div>
  </section>

  <section class="sec" id="steps">
    <div class="sec-head"><div class="sec-num">03</div><div><div class="eyebrow">逐步拆开</div><h2>每一步具体做了什么，这次得到了什么。</h2></div></div>
    <p class="sec-lead">这张表把流程图中的六步展开成 12 行：网页入口 1 行，取数和保存 4 行，整套重算内部 6 行，最后收尾 1 行。拿到什么、怎么处理、需要留意什么，都写在每一行里。</p>
    <div class="table-wrap"><table class="data" style="min-width:1130px">
      <thead><tr><th style="width:40px">#</th><th>阶段</th><th style="width:36%">具体动作 / 怎么判断</th><th style="width:31%">这次 603986 的结果</th><th style="width:15%">说明</th></tr></thead>
      <tbody>{step_html}</tbody>
    </table>
    <div class="tablefoot"><span>00 是网页入口；01–04 是取数与保存；05–10 是整套重算内部；11 是收尾。</span><span>三条当前预测目前的状态都是“等待验证”。</span></div></div>
  </section>

  <section class="sec" id="data">
    <div class="sec-head"><div class="sec-num">04</div><div><div class="eyebrow">数据从哪来</div><h2>它新取了什么，又沿用了什么？</h2></div></div>
    <p class="sec-lead">添加 603986 时，新取的只有它自己的六类资料。行业比较、估值排名和风险排名，还要用到清单里其他股票；沪深300指数、宏观经济与政策沿用数据库里已有的结果。</p>
    <div class="table-wrap"><table class="data" style="min-width:1180px">
      <thead><tr><th>资料</th><th>来源</th><th class="num">条数 / 根数</th><th class="num">日期范围或时点</th><th>603986 的具体数字</th><th>用在哪里</th></tr></thead>
      <tbody>{intake_html}</tbody>
    </table>
    <div class="tablefoot"><span>603986：最新收盘 225.12 元；最新财报是 2026三季报；机构平均预测获取于 20:48:00；公告 30 条。</span><span>资料只用于研究，不构成投资建议。</span></div></div>
    <div class="callout" style="margin-top:14px"><b>为什么只加一只，也要重算全部？</b> 同行业强弱要把同组 4 只放在一起比较；估值排名和风险排名要在完整清单里排；各角度是否在重复计分、多个预测期限的权重，也都依赖整组股票。只算 603986 一只，就会和其他股票不在同一把尺子上。所以系统会删掉旧的当前预测、历史复演和分数，再把整个清单重新算一遍。</div>
  </section>

  <section class="sec" id="dims">
    <div class="sec-head"><div class="sec-num">05</div><div><div class="eyebrow">十个观察角度</div><h2>每个角度怎么打分，603986 拿了多少。</h2></div></div>
    <p class="sec-lead">每个角度先看几个小项，再合成该角度的得分；另外还有一个单独的把握度，表示这个结论有多可靠。四个角度有历史检验：价格走势、同行业表现、资金进出、成交热度。其余五个还在观察，不能凭过去证明它们可信，只按设定份量参与；风险与流动性只给风险提示，不参加总分。下表是 603986 的 20 日结果。</p>
    <div class="table-wrap"><table class="data" style="min-width:1250px">
      <thead><tr><th style="width:150px">角度（界面编号）</th><th style="width:33%">打分方法（每项后面的百分比是份量）</th><th style="width:22%">603986 的小项得分</th><th style="width:22%">这个角度的结果</th></tr></thead>
      <tbody>{dim_rows}</tbody>
    </table>
    <div class="tablefoot"><span>小项得分和份量来自 603986 的 20 日结果；百分比四舍五入到整数。得分在 −1 到 +1 之间，把握度在 0 到 1 之间。</span><span>点“用数字解释这句话”，可以看这个角度的具体依据。</span></div></div>
    <div class="grid2" style="margin-top:14px">
      <div class="panel"><div class="eyebrow">把握度怎么算</div><h3>不是只看资料多不多，还要看小项是否互相印证</h3>
        <div class="formula">把握度 = 基础可靠度 ×（0.85 + 0.30 × 小项一致度）× 数据齐全度 × 额外调整<br><span class="muted">小项一致度 = 1 − 各小项得分的标准差 ÷ 0.6；算出来小于 0 就按 0</span></div>
        <p class="small muted" style="margin-top:11px">基础可靠度是人工给每个角度设的起点（例如价格走势 0.70、公告消息 0.42）；小项一致度会惩罚“小项说法互相打架”；数据齐全度会惩罚资料缺失。“标准差”是衡量几个数值有多分散的常用量，越分散越大。同组少于 2 只时，同行业角度按 0.35 计资料齐全度、把握度最高 0.45；公告消息最高 0.50；政策消息若最近 30 天有匹配事件，额外加 0.05。风险与流动性用另一条专门的风险公式。</p>
      </div>
      <div class="panel"><div class="eyebrow">分数和把握度怎么读</div><h3>一个说方向，一个说有多可靠</h3>
        <div class="signal-scale"><span>明显偏空 &lt; −0.45</span><span>偏空 −0.45 ~ −0.15</span><span class="cur">中性 −0.15 ~ +0.15</span><span>偏多 +0.15 ~ +0.45</span><span>明显偏多 &gt; +0.45</span></div>
        <div class="signal-scale"><span>低把握 &lt; 0.45</span><span class="cur">中把握 0.45 ~ 0.65</span><span>高把握 ≥ 0.65</span></div>
        <p class="small muted">603986 的 20 日综合得分是 −0.023，落在「中性」；整体把握度 0.408，属于「低」。标签由得分落在哪一段直接决定，不代表概率；概率要另外用历史数据换算。风险与流动性的得分固定为 0，但它给出的仓位参考系数 0.64 会影响仓位提示。</p>
      </div>
    </div>
  </section>

  <section class="sec" id="backtest">
    <div class="sec-head"><div class="sec-num">06</div><div><div class="eyebrow">历史检验</div><h2>这套打分过去有没有用：按时间从头演一遍。</h2></div></div>
    <p class="sec-lead">历史检验不是“拿今天的结果看今天”。系统挑一个过去的日期，只用当天已经知道的资料给四个角度打分；再等 5、20 或 60 个交易日，看之后股票相对沪深300是涨得多还是少。只有当时确实不知道之后结果的样本，才算数。</p>
    <div class="grid2">
      <div class="panel"><div class="eyebrow">一次检验怎么做</div><h3>选过去某天 → 等结果 → 对答案</h3><div class="flow" style="margin-top:10px">
        <div class="flow-node"><div class="flow-k"><span>选一个过去的日期</span><b>01</b></div><div class="flow-title">只看当天及以前</div><div class="flow-desc">给价格走势、同行业表现、资金进出、成交热度四个角度打分，同时记下把握度。</div></div>
        <div class="flow-arrow">→</div>
        <div class="flow-node"><div class="flow-k"><span>过了 5 / 20 / 60 个交易日</span><b>02</b></div><div class="flow-title">看后来实际涨跌</div><div class="flow-desc">记录这只股票的涨幅，以及同期沪深300的涨幅；两者相减就是“相对大盘多涨或少涨”。</div></div>
        <div class="flow-arrow">→</div>
        <div class="flow-node"><div class="flow-k"><span>对答案</span><b>03</b></div><div class="flow-title">方向和名次检验</div><div class="flow-desc">得分的方向和后来相对大盘的方向一致，算“方向命中”；再把当天全部股票的得分名次，和它们后来的相对表现名次做比较，得到“排序相关”。</div></div>
      </div><div class="note">检验从 2025-07-01 开始；三个期限分别每隔 8、12、20 个交易日取一个日期，避免把每天高度重复的样本都算一遍。历史长度只够检验四个角度，另外五个还没有进入。</div></div>
      <div class="panel"><div class="eyebrow">当时只能用当时已知的结果</div><h3>历史权重不能偷看未来</h3><div class="formula">只选“评估日 + 5 / 20 / 60 个交易日 ≤ 当前日”的旧样本<br>历史表现倍率 = 1 + 0.25 × 一个 −1 到 +1 的强弱值<br><span class="muted">强弱值 = 0.7 ×（排序相关 ÷ 0.05）+ 0.3 ×（方向命中率 − 0.5）÷ 0.10，超过 ±1 就压到 ±1</span><br>历史权重按 ∝ 初始份量 × 历史表现倍率 × 把握度的平方根</div><p class="small muted" style="margin-top:10px">在某个历史日期，只能拿那些已经过了足够多天、已经知道结果的旧样本来估计各角度的表现，不能用后来才发生的结果。这里的权重还是简化版：只看初始份量、过去表现和把握度，不含后面的市场状态、人工反馈、重复计分折扣。正式权重见下一节。概率换算的规则用前 60% 的日期来学，后 40% 只用于验收；页面上最终的当前预测则用全部历史样本来换算。</p></div>
    </div>
    <h3>17 只自选股票的检验结果</h3>
    <div class="table-wrap"><table class="data" style="min-width:1160px">
      <thead><tr><th>期限</th><th class="num">全部样本（条 / 日期数）</th><th class="num">排序相关（按当时权重）</th><th class="num">方向命中率</th><th class="num">稳定度</th><th class="num">概率误差改善（验收期）</th><th class="num">排序相关（验收期）</th><th>历史检验结论</th></tr></thead>
      <tbody>{bt_rows}</tbody>
    </table>
    <div class="tablefoot"><span>全部样本从 2025-07-01 开始按固定间隔取；验收期是日期靠后的 40%。概率误差改善 &gt;0：比一直按历史平均概率猜更准；&lt;0：更差。稳定度 = 排序相关的平均值 ÷ 它的波动。</span><span>历史检验结论只看“按当时权重”的排序相关：&gt;0.03 为略偏正，0–0.03 为几乎无信号，≤0 为未通过。</span></div></div>
    <h3>四个有历史可检验的角度：得分和后来的涨跌有没有关系？</h3>
    <div class="table-wrap"><table class="data" style="min-width:900px">
      <thead><tr><th>角度</th><th class="num">5 日：排序相关 / 方向命中</th><th class="num">20 日：排序相关 / 方向命中</th><th class="num">60 日：排序相关 / 方向命中</th><th class="num">20 日的历史表现倍率</th></tr></thead>
      <tbody>{bt_dim_rows}</tbody>
    </table>
    <div class="tablefoot"><span>排序相关越高，说明得分排名与之后相对大盘的收益排名越一致；方向命中率是“得分方向和之后相对大盘方向相同”的比例。</span><span>其余五个参与总分的角度没有可用历史，历史表现倍率按 1 算。风险与流动性不参加总分。</span></div></div>
    <div class="callout warn"><b>不要把重新算过的历史成绩，当成可靠的未来证明。</b> 603986 是今天加入的，但它带着 640 天历史价格，系统也把它的过去补进了历史检验；删掉别的股票，还会改变每个日期的比较对象。所以名单一改，“历史成绩”就会变，还可能有挑样本的偏差：先看到哪些股票不错，再把它放进名单。现在 20 日的排序相关 +0.0750 只是“略偏正，还需更多样本”；5 日和 60 日没有通过。</div>
  </section>

  <section class="sec" id="weights">
    <div class="sec-head"><div class="sec-num">07</div><div><div class="eyebrow">各角度的份量</div><h2>权重不是固定投票：每次按同一套规则重新算。</h2></div></div>
    <p class="sec-lead">同样的十个角度得分，换一个期限就会改变各角度的份量，因为每个期限的初始重视程度不同。每个期限、每只股票都单独算一套。下面的份量表是 603986 的 20 日结果。</p>
    <div class="panel"><div class="eyebrow">20 日份量的算法</div>
      <div class="formula">调整前份量 = 初始份量 × 历史表现倍率 × 把握度的平方根 × 市场状态倍率 × 人工反馈倍率 × 重复计分折扣<br><span class="muted">再把九个角度的调整前份量按比例缩放到合计 100%（这一步叫“归一化”）；单个最高 34%，最低 1%</span></div>
      <p class="small muted" style="margin-top:10px">“重复计分折扣”看的是两个角度的得分是不是总一起涨落。用相关系数表示同步程度：1 是完全同步，0 是没关系。如果某个角度与别的角度最高超过 0.80，它的份量就乘 0.95，避免同一件事被算两遍。风险与流动性的仓位参考系数另外给出，不参加这些份量。</p>
      <div class="metricstrip">
        <div class="metric"><span>市场状态</span><b>{esc(stocks["20D"]["weight_snapshot"]["regime"].get("label"))}</b><small>沪深300 收盘 {number(stocks["20D"]["weight_snapshot"]["regime"].get("benchmark_close"),2)}；近 20 日涨跌 {signed(stocks["20D"]["weight_snapshot"]["regime"].get("benchmark_ret20_pct"),2)}%；20 日波动换算成年率约 {number(stocks["20D"]["weight_snapshot"]["regime"].get("vol20_annual_pct"),1)}%</small></div>
        <div class="metric"><span>人工反馈倍率</span><b>1.000</b><small>目前没有已采纳的人工反馈（0 条），所以不调整。</small></div>
        <div class="metric"><span>重复计分折扣</span><b>1.000</b><small>最高的两两相关系数是 0.716（宏观经济 ↔ 成交热度），低于 0.80，没有折扣。</small></div>
        <div class="metric"><span>份量最高的三个角度</span><b style="font-size:18px">价格走势 / 同行业 / 资金进出</b><small>22.37% / 15.18% / 14.80%；九个角度合计 100%。</small></div>
      </div>
      <div class="table-wrap"><table class="data" style="min-width:1290px">
        <thead><tr><th>角度</th><th class="num">初始份量</th><th class="num">历史表现倍率</th><th class="num">把握度平方根</th><th class="num">市场状态倍率</th><th class="num">人工反馈倍率</th><th class="num">重复计分折扣</th><th class="num">调整前份量</th><th class="num">最终权重</th><th class="num">贡献（权重×得分）</th></tr></thead>
        <tbody>{wrows}</tbody>
      </table>
      <div class="tablefoot"><span>权重来自 603986 的 20 日结果；初始份量合计 100%，最终权重也缩放到合计 100%。</span><span>贡献之和 {signed(S,4)}，就是综合得分。</span></div></div>
      <p class="small muted" style="margin-top:10px"><b>举个乘法例子：</b>价格走势的初始份量是 20%，历史表现倍率 1.179，把握度 0.679（平方根 0.824），市场状态倍率 0.94，几个数乘起来是调整前份量 0.1826；再把九个角度的份量一起缩放到 100%，就成了 22.37%。同行业的历史表现倍率更高（1.197），但把握度只有 0.496（平方根 0.704），最后占 15.18%。财务与机构预期、宏观经济、金融政策、估值高低、公告消息这五个角度没有历史检验，历史表现倍率按 1 算，是“观察中”的份量，不是已经被证明。</p>
      <div class="callout"><b>市场状态只会小幅调整：</b>当前是“下行 · 中波动”。下行时，价格走势 ×0.94、同行业表现 ×0.98、财务与机构预期 ×1.03、资金进出 ×0.95、成交热度 ×0.95、估值高低 ×1.08；其余角度 ×1。“中波动”没有额外调整。这个状态本身不是买卖信号。</div>
    </div>
    <h3>同一组得分，三个期限的份量不同</h3>
    <div class="grid2">
      <div class="table-wrap"><table class="data" style="min-width:450px">
        <thead><tr><th>角度</th><th class="num">5 日权重</th><th class="num">20 日权重</th><th class="num">60 日权重</th></tr></thead>
        <tbody>{wmatrix}</tbody>
      </table></div>
      <div class="panel"><div class="eyebrow">为什么三个期限不一样</div><h3>初始份量决定“先听哪个角度”</h3><p class="small muted">5 日更看重价格走势和成交热度，宏观经济、估值高低一开始不参与；20 日兼顾价格、同行业、财务和资金；60 日把财务与机构预期、估值高低、宏观经济的初始份量抬高。初始份量只是起点，还要乘历史表现、把握度、市场状态等倍率，才得到最终权重。</p><div class="formula">20 日：财务与机构预期 权重 14.46% → 贡献 +0.1052<br>60 日：同一角度 权重 26.37% → 贡献 +0.1917<br>5 日：成交热度 权重 21.26% → 贡献 −0.1293</div><p class="small muted" style="margin-top:10px">所以 20 日综合得分 −0.023（中性），60 日 +0.213（偏多），5 日 −0.125（中性）。但 60 日的历史检验没有通过，不能只看标签。</p></div>
    </div>
  </section>

  <section class="sec" id="result">
    <div class="sec-head"><div class="sec-num">08</div><div><div class="eyebrow">20 日完整算例</div><h2>九个角度的加减分，最后合成什么。</h2></div></div>
    <p class="sec-lead">综合得分，就是把九个参与判断的角度各算“得分 × 权重”，再相加。风险与流动性不参加这个总分。下面就是 603986 的 20 日结果：谁加分、谁减分、概率、区间、三种情景、要盯的条件和失效条件。</p>
    <div class="grid2">
      <div class="panel"><div class="eyebrow">各部分对总分的加减</div><h3>谁把总分抬高，谁把总分压低</h3>
        <div class="contrib">{contrib_rows}</div>
        <div class="legend"><span><i style="background:var(--mint)"></i>加分</span><span><i style="background:var(--red)"></i>减分</span><span>综合得分 {signed(S,4)} → <b>{esc(pred20.get("label"))}</b></span></div>
        <p class="small muted" style="margin-top:10px">每一条的数字 = 该角度权重 × 该角度得分。正数就是加分，负数就是减分；九条加起来得到综合得分 {signed(S,3)}。</p>
      </div>
      <div class="panel"><div class="eyebrow">得分、把握度、概率、区间</div><h3>四个数，各说一件事</h3>
        <div class="obj" style="grid-template-columns:1fr 1fr">
          <div><span>综合得分</span><b class="{tone(S)}">{signed(S,3)}</b><small>{esc(pred20.get("label"))}</small></div>
          <div><span>整体把握度</span><b>{number(pred20.get("confidence"),3)}</b><small>{esc(pred20.get("confidence_label"))}</small></div>
          <div><span>高于沪深300的概率</span><b>{pct(pred20.get("probability"),2)}</b><small>历史平均基准 {pct(pred20.get("probability_baseline"),2)}</small></div>
          <div><span>中间一半情况的可能区间</span><b>{signed(pred20.get("expected_low"),2)}% ~ {signed(pred20.get("expected_high"),2)}%</b><small>预期中心 {signed(pred20.get("expected_center_pct"),2)}%</small></div>
        </div>
        <div class="formula" style="margin-top:13px">把各角度的把握度按权重平均 = {number(wconf,3)}<br>各角度说法有多不一致 = {number(disp,3)} → 因此乘上折扣 {number(penalty,3)}<br>整体把握度 = {number(wconf,3)} × {number(penalty,3)} = <b>{number(pred20.get("confidence"),3)}</b>（低）<br>概率 = S 形曲线（{number(pil,5)} + {number(pvl,5)} × 综合得分） = <b>{pct(pred20.get("probability"),2)}</b></div>
        <p class="small muted" style="margin-top:10px">20 日的分数与之后是否跑赢大盘有正向关系（换算公式里乘 0.30048，大于 0），所以可以把分数换成概率；但 43.61% 仍低于 50%，并不是“看多”的依据。5 日的分数与之后涨跌没有稳定的正向关系（换算公式里乘的数是 0），算出来的概率接近历史平均 47.46%，不能靠分数区分高低。</p>
      </div>
    </div>
    <div class="grid2" style="margin-top:14px">
      <div class="panel"><div class="eyebrow">预测的相对涨跌中心与区间</div><h3>一条拟合直线给中心，过去的误差给区间</h3><div class="formula">预期中心（%）= {number(em.get("intercept"),4)} + {number(em.get("slope"),4)} × 综合得分 = {number(expected_center,4)}%<br>过去误差的中间 50% 分界 = {signed(em.get("resid_q25"),4)} 和 {signed(em.get("resid_q75"),4)} 个百分点<br>所以区间 = {signed(pred20.get("expected_low"),2)}% ~ {signed(pred20.get("expected_high"),2)}%<br><span class="muted">误差的通常波动 = {number(em.get("resid_std"),4)} 个百分点 · 用了 {em.get("n")} 个历史样本</span></div><p class="small muted" style="margin-top:10px">这里的“相对涨跌”是这只股票相对沪深300多涨或少涨的幅度，不是绝对涨跌预测，也不是最低价和最高价。预期中心是 {signed(pred20.get("expected_center_pct"),2)}%。</p></div>
      <div class="panel"><div class="eyebrow">三种情景 · 以 ±4% 为界</div><h3>比大盘多涨、差不多、比大盘少涨</h3><div class="scenario-bar">{scen_bar}</div><div class="scenario-grid">{scen_cards}</div><p class="small muted" style="margin-top:10px">把预测误差看成一个中间密、两边稀的“钟形”分布，用 ±{thr20:.0f}% 的界线切成三档。三项概率四舍五入后再调到 100%。它们是模型给的概率，不是三条确定会走的路。</p></div>
    </div>
    <h3>20 日要盯的条件</h3>
    <div class="table-wrap"><table class="data" style="min-width:1120px">
      <thead><tr><th>角度 / 要盯的事</th><th>具体怎么算</th><th class="num">现在</th><th class="num">达到多少</th><th>现在满足吗</th><th>满足后会怎样</th></tr></thead>
      <tbody>{driver_rows}</tbody>
    </table><div class="tablefoot"><span>五个条件中，只有“业绩保持正增长”现在已满足；其余还没有满足。计划在 2027-01-15 前后核对。</span><span>条件达到不等于买入信号；到期时要按实际结果回填，用于历史检验。</span></div></div>
    <div class="grid2" style="margin-top:14px">
      <div class="panel"><div class="eyebrow">什么情况下这次判断算错</div><h4>失效条件</h4><ul class="small muted" style="margin:0;padding-left:18px;line-height:1.9">{invalidation}</ul></div>
      <div class="panel"><div class="eyebrow">风险与流动性 · 仓位参考系数</div><h4>风险等级高 · 仓位参考系数 ×{number(rm.get("risk_budget"),2)}</h4><p class="small muted">近 20 个交易日的价格波动折算成年率约 {number(rm.get("vol20_pct"),1)}%；过去 60 天从阶段高点的最大跌幅 {number(rm.get("max_drawdown_60d_pct"),1)}%；相对大盘的波动倍数 {number(rm.get("beta_120d"),2)}；20 日平均成交额 {number(rm.get("avg_amount_20d")/1e8,2)} 亿元。综合风险排名（0 最低、1 最高）是 {number(rm.get("risk_rank"),3)}，所以风险等级定为高。风险与流动性的得分固定为 0，不参加总分；这个 0.64 只是仓位风险的参考，不是自动交易指令。</p></div>
    </div>
    <h3>三个期限现在都还在等待验证</h3>
    <div class="table-wrap"><table class="data" style="min-width:1090px">
      <thead><tr><th>期限</th><th class="num">综合得分</th><th>标签</th><th class="num">高于沪深300概率</th><th class="num">中间一半可能区间</th><th class="num">整体把握度</th><th>历史检验结论</th><th class="num">复核日</th></tr></thead>
      <tbody>{horizon_rows}</tbody>
    </table><div class="tablefoot"><span>5 日的分数换算关系不稳定（换算公式里的系数为 0），算出的概率是 47.46%，接近历史平均 47.05%，不能靠分数区分高低；20 日和 60 日可以正常换算。</span><span>603986 当前的三条预测都还没有到期，所以已有验证结果 {counts['live_outcomes']} 条。</span></div></div>
    <div class="table-wrap" style="margin-top:14px"><table class="data" style="min-width:800px">
      <thead><tr><th>当前预测编号</th><th>状态</th><th class="num">计划核对日</th><th class="num">生成时间</th></tr></thead>
      <tbody>{live_rows}</tbody>
    </table></div>
  </section>

  <section class="sec" id="artifacts">
    <div class="sec-head"><div class="sec-num">09</div><div><div class="eyebrow">结果存到哪里</div><h2>这些结果放在哪里，以后怎么核对。</h2></div></div>
    <p class="sec-lead">添加完成后，不只是页面上多一张卡片：本地数据库里会同时留下原始资料、各角度分数、权重、当前预测、历史复演和验证结果。下一次预测到期后，系统会用实际涨跌来对答案。</p>
    <div class="table-wrap"><table class="data" style="min-width:1020px">
      <thead><tr><th>存了什么</th><th class="num">全部 17 只</th><th class="num">其中 603986</th><th>有什么用</th></tr></thead>
      <tbody>
        <tr><td><b>自选股票清单</b></td><td class="num">{counts['stocks']}</td><td class="num">1 条</td><td>决定哪些股票在清单里；保存名字、行业、同组和行情摘要。</td></tr>
        <tr><td><b>原始资料：每日价格 / 资金 / 财报 / 公告</b></td><td class="num">{counts['bars_total']:,} 条 / {counts['flows_total']:,} 条 / {counts['financials_total']} 期 / {counts['announcements_total']} 条</td><td class="num">{counts['bars']} / {counts['flows']} / {counts['financials']} / {counts['announcements']}</td><td>价格走势、财务与机构预期、资金进出、公告消息和风险与流动性的原始材料。</td></tr>
        <tr><td><b>机构平均预测</b></td><td class="num">{counts['stocks']} 份</td><td class="num">1 份</td><td>机构预测的每股收益、目标价和评级分布。</td></tr>
        <tr><td><b>各角度得分</b></td><td class="num">{counts['dim_scores']:,} 条</td><td class="num">{counts['dim_scores_code']} 条</td><td>17 只 × 3 个期限 × 10 个角度的得分与解释（每条都另记把握度）。</td></tr>
        <tr><td><b>权重结果</b></td><td class="num">{counts['weight_snapshots']} 份</td><td class="num">3 份结果里都有</td><td>每个期限里，全部股票、各个角度的份量及其计算过程。</td></tr>
        <tr><td><b>当前预测 / 历史复演</b></td><td class="num">{counts['live_total']} / {counts['replay_total']:,}</td><td class="num">{counts['live_code']} / {counts['replay_code']}</td><td>当前预测等以后验证；历史复演用来检验过去这套方法灵不灵。</td></tr>
        <tr><td><b>验证结果</b></td><td class="num">{counts['outcomes']:,}</td><td class="num">{counts['live_outcomes']} 条（当前预测还没到期）</td><td>预测到期后，记录实际涨跌、沪深300同期涨跌、相对多涨或少涨、方向对不对、概率误差多大。</td></tr>
        <tr><td><b>规则卡 / 检验记录 / 人工反馈</b></td><td class="num">{counts['skill_cards']} / {counts['backtest_runs']} / {counts['feedback']}</td><td class="num">—</td><td>每个角度的规则说明；最近 5 次历史检验；用户写过的反馈（目前 0 条）。</td></tr>
      </tbody>
    </table><div class="tablefoot"><span>还保存了最后重算时间、每次重算的摘要和最近一次自选股票变化；当前最近一次变化是 21:14 删除五粮液，它覆盖了更早的“添加 603986”记录。</span><span>条数与 21:14:13 的重算结果对齐。</span></div></div>
    <div class="grid2" style="margin-top:14px">
      <div class="panel"><div class="eyebrow">以后怎么核对</div><h3>这些预测什么时候、怎样验对错</h3><div class="timeline">{review_timeline}</div><ol class="small muted" style="padding-left:18px;line-height:1.9;margin:0"><li>现在 603986 的三条当前预测都是“等待验证”，还没有实际结果。</li><li>下一次数据日期往前走、系统再做重算时，会找出那些“预测日期早于今天”且已经过了 5 / 20 / 60 个交易日的当前预测。到期后，用那天的收盘价计算：这只股票涨了多少、沪深300同期涨了多少、相对多涨或少涨；再记下方向对不对，以及当时给的概率误差有多大。</li><li>这些结果会进入下一次的权重和历史检验；人工反馈目前 0 条，采纳后也要等下一次全部重算才生效。</li></ol></div>
      <div class="panel"><div class="eyebrow">读结论前必须知道的限制</div><h4>这些数字不能说明什么</h4><ul class="small muted" style="margin:0;padding-left:18px;line-height:1.85"><li><b>同行业表现</b>只是清单内 4 只股票的等权平均，不是官方行业指数；同组很小。</li><li>只有价格走势、同行业表现、资金进出、成交热度有历史检验；其余五个角度还在观察。当前 5 日和 60 日未通过，20 日只是略偏正。</li><li>财务与机构预期只有一个当前时点的机构预测，没有过去的修订记录；宏观敏感度是人工设定的；政策记录由人工维护；估值只用当前的同组比较，没有历史；公告只看标题。</li><li>全部重算会把新股票补进过去的历史；名单变化会改变样本数和分数，不能当成一份固定不变的历史成绩。</li><li>概率是用历史数据换算的，区间只包住过去误差的中间一半；不是收益保证，也不会自动交易。</li></ul></div>
    </div>
  </section>

  <section class="sec" id="limits">
    <div class="sec-head"><div class="sec-num">10</div><div><div class="eyebrow">限制、口径和重做</div><h2>哪些没有做，数字怎么复现。</h2></div></div>
    <div class="grid2">
      <div class="panel"><div class="eyebrow">这份评估的范围</div><h4>它没有做什么</h4><ul class="small muted" style="margin:0;padding-left:18px;line-height:1.9"><li>添加时只取 603986 自己的数据，<b>不重取</b>沪深300指数、宏观经济和政策；这些沿用上一次全部同步的结果。</li><li>同一时间只允许一个重算任务。服务进程重启会丢掉屏幕上的任务进度，但已经写入数据库的资料和预测还在。</li><li>不支持北交所；只接受 0、3、6 开头的 6 位沪深 A 股代码。</li><li>模型版本是 {esc(meta.get("model_version"))}；分界值、初始份量和规则是研究起点，不是最优参数。</li></ul></div>
      <div class="panel"><div class="eyebrow">数字从哪里来，怎样重做</div><h4>数据来源和生成方式</h4><p class="small muted">本页的数字来自当前运行的本地服务：个股详情、权重、历史检验和总览信息；另外读取本地数据库来统计条数。生成这份文档的脚本是 <code>scripts/build_evaluation_dossier.py</code>。</p><div class="formula">.venv/bin/python scripts/build_evaluation_dossier.py<br>&nbsp;&nbsp;--code {esc(code)} --out docs/{esc(code)}-add-evaluation-flow.html</div><p class="small muted" style="margin-top:11px">日期口径：数据日期 <b>{esc(asof)}</b>（沪市收盘）；重算时间 <b>{esc(display_time(built))}</b>；自选股票 <b>{counts['stocks']}</b> 只；603986 加入时间 <b>{esc(display_time(added_at))}</b>。回到网页看当前结果：<a href="{esc(base_url)}/#/stock/{esc(code)}" target="_blank" rel="noopener">{esc(base_url)}/#/stock/{esc(code)}</a></p></div>
    </div>
    <div class="note">这份文档只用于研究，不构成投资建议；不承诺收益，也不自动交易。页面是一个静态文件，所有样式和图形都写在里面；离线可打开，不需要联网加载外部字体、样式或追踪脚本。</div>
  </section>

  <footer class="footer">
    <strong>MERIDIAN · 股票多维动态权重评估框架</strong>　/　{esc(name)} {esc(code)}　/　生成于 {esc(display_time(data["generated_at"]))}<br>
    数据来源：17 只自选股票 · 数据日期 {esc(asof)} · 模型版本 {esc(meta.get("model_version"))} · 预测 {counts['live_total']} 条当前 + {counts['replay_total']:,} 条历史复演。<br>
    本文件是本地研究工具生成的示例，不是投资建议。请先看历史检验结论、把握度和限制，再读标签。
  </footer>
</main>
<button class="backtop" id="backtop" type="button" aria-label="回到顶部">↑</button>
<script>
(function(){{
  var btn=document.getElementById('backtop');
  function onScroll(){{ if(btn) btn.style.display=window.scrollY>700?'block':'none'; }}
  window.addEventListener('scroll',onScroll,{{passive:true}}); onScroll();
  if(btn) btn.addEventListener('click',function(){{window.scrollTo({{top:0,behavior:'smooth'}});}});
  var links=Array.prototype.slice.call(document.querySelectorAll('.toc a[data-toc]'));
  var map={{}}; links.forEach(function(a){{map[a.getAttribute('href').slice(1)]=a;}});
  var sections=Array.prototype.slice.call(document.querySelectorAll('main section[id]'));
  if('IntersectionObserver' in window){{
    var io=new IntersectionObserver(function(entries){{
      entries.forEach(function(en){{ if(en.isIntersecting){{ links.forEach(function(a){{a.classList.remove('active');}}); var a=map[en.target.id]; if(a) a.classList.add('active'); }} }});
    }}, {{rootMargin:'-15% 0px -72% 0px', threshold:0}});
    sections.forEach(function(s){{io.observe(s);}});
  }}
  var opened=[];
  window.addEventListener('beforeprint',function(){{ document.querySelectorAll('details').forEach(function(d){{if(!d.open){{opened.push(d);d.open=true;}}}}); }});
  window.addEventListener('afterprint',function(){{ opened.forEach(function(d){{d.open=false;}}); opened=[]; }});
}})();
</script>'''

    html_doc = f'''<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<meta name="color-scheme" content="dark">
<meta name="description" content="以兆易创新 603986 为例，用流程图、表格和大白话说明添加自选股票后的整套重新评估：取了什么数据、十个角度怎么打分、历史检验和各角度份量、20 日结果，以及哪些限制。">
<title>兆易创新 603986 · 添加后系统怎样重新评估 | MERIDIAN</title>
<style>{CSS}</style>
</head>
<body>
<a class="skip" href="#main">跳到正文</a>
{header}
{toc_html}
{body}
</body>
</html>'''
    return html_doc


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--code", default="603986")
    parser.add_argument("--base-url", default=DEFAULT_BASE)
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args()
    data = load_snapshot(args.code, args.base_url)
    out = args.out or (ROOT / "docs" / f"{args.code}-add-evaluation-flow.html")
    html_doc = build_html(data, args.base_url)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(html_doc, encoding="utf-8")
    print(f"wrote {out} ({len(html_doc):,} bytes) · {data['stocks']['20D']['stock']['name']} {args.code}")
    print(f"as_of={data['stocks']['20D']['as_of']} · build={data['meta'].get('last_build_at')} · stocks={data['counts']['stocks']}")


if __name__ == "__main__":
    main()
