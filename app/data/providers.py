"""外部公开数据适配器。

数据源（均为公开接口，遵守宽松节流）：
- 腾讯财经：前复权日 K（含成交额/换手率）、实时行情快照（PE/PB/市值）
- 新浪财经：日度四档资金流（超大单/大单/中单/小单）
- 东方财富数据中心：F10 主要财务指标、盈利预测快照、公告、宏观序列
- 政策事件：人工整理，附官方来源链接
"""
from __future__ import annotations

import json
import re
import time
from datetime import datetime, timezone, timedelta
from typing import Any

import requests

CST = timezone(timedelta(hours=8))
UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


class DataSourceError(RuntimeError):
    pass


def now_iso() -> str:
    return datetime.now(CST).isoformat(timespec="seconds")


def _date10(value) -> str:
    """把 YYYY-MM-DD / YYYY年M月D日 / YYYY/MM/DD 统一成 YYYY-MM-DD。"""
    s = str(value or "").strip()
    m = re.match(r"(\d{4})[年/.-](\d{1,2})[月/.-](\d{1,2})", s)
    if m:
        return f"{int(m.group(1)):04d}-{int(m.group(2)):02d}-{int(m.group(3)):02d}"
    return s[:10]


def _num(value, default=None):
    if value is None:
        return default
    if isinstance(value, bool):
        return default
    if isinstance(value, (int, float)):
        return float(value)
    s = str(value).strip().replace(",", "")
    if s in ("", "-", "--", "None", "null", "nan"):
        return default
    try:
        return float(s)
    except (TypeError, ValueError):
        return default


def _get(session: requests.Session, url: str, params: dict | None = None,
         headers: dict | None = None, timeout: int = 25, retries: int = 5,
         backoff: float = 1.2) -> requests.Response:
    """带指数退避的 GET；连接被重置（东财/新浪偶发）时也会重试。"""
    last: Exception | None = None
    h = {"User-Agent": UA, "Accept": "*/*"}
    if headers:
        h.update(headers)
    for attempt in range(retries):
        try:
            r = session.get(url, params=params, headers=h, timeout=timeout)
            if r.status_code >= 400:
                raise DataSourceError(f"HTTP {r.status_code}: {url}")
            if not r.content:
                raise DataSourceError(f"empty response: {url}")
            return r
        except Exception as exc:  # noqa: BLE001 - 网络层统一重试
            last = exc
            time.sleep(backoff * (attempt + 1) + min(attempt, 2) * 0.4)
    raise DataSourceError(f"请求失败（重试 {retries} 次）{url}: {type(last).__name__}: {last}")


def _session() -> requests.Session:
    s = requests.Session()
    s.headers.update({"User-Agent": UA})
    return s


# ---------------------------------------------------------------------------
# 腾讯财经：K 线、实时快照
# ---------------------------------------------------------------------------
TENCENT_KLINE_HOSTS = [
    "https://web.ifzq.gtimg.cn",
    "https://proxy.finance.qq.com/ifzqgtimg",
    "https://ifzq.gtimg.cn",
]


def fetch_tencent_kline(symbol: str, count: int = 640, adjust: str = "qfq",
                        volume_in_shares: bool = True, code: str | None = None) -> list[dict]:
    """腾讯 newfqkline 接口。返回行：date/open/close/high/low/volume/amount/turnover。

    - 腾讯前复权为等差口径，但本框架只用于收益率/指标，不用于跨期绝对价格比较；
    - 科创板 688/689 成交量为股，其余为手；这里统一换算成股。
    - 指数/基准 volume 不做换算。
    """
    errs = []
    for host in TENCENT_KLINE_HOSTS:
        for attempt in range(2):
            try:
                s = _session()
                r = _get(
                    s,
                    host + "/appstock/app/newfqkline/get",
                    params={"param": f"{symbol},day,,,{count},{adjust}"},
                    headers={"Referer": "https://gu.qq.com/"},
                    timeout=30,
                    retries=2,
                    backoff=1.5,
                )
                payload = r.json()
                if payload.get("msg") == "param error":
                    raise DataSourceError(f"腾讯 K 线参数错误: {symbol}")
                data = payload.get("data") or {}
                node = data.get(symbol)
                if not isinstance(node, dict):
                    raise DataSourceError(f"腾讯 K 线返回无 {symbol}")
                items = node.get(adjust + "day") if adjust else None
                if not items:
                    items = node.get("day") or node.get(adjust + "day") or []
                if not isinstance(items, list) or not items:
                    raise DataSourceError(f"腾讯 K 线 {symbol} 为空")
                rows = []
                for item in items:
                    if not isinstance(item, list) or len(item) < 6:
                        continue
                    date = str(item[0])[:10]
                    o, c, h, l = _num(item[1]), _num(item[2]), _num(item[3]), _num(item[4])
                    vol_raw = _num(item[5])
                    if None in (o, c, h, l, vol_raw) or min(o, c, h, l) <= 0:
                        continue
                    vol = vol_raw
                    if volume_in_shares and code and not code.startswith(("688", "689")):
                        vol = vol_raw * 100.0
                    turnover = _num(item[7]) if len(item) > 7 else None
                    amount = _num(item[8]) * 10000.0 if len(item) > 8 and item[8] not in ("", None) else None
                    rows.append({
                        "date": date, "open": float(o), "close": float(c), "high": float(h),
                        "low": float(l), "volume": float(vol), "amount": amount, "turnover": turnover,
                    })
                if rows:
                    # 按日期升序、去重
                    dedup = {r["date"]: r for r in rows}
                    return [dedup[d] for d in sorted(dedup)]
                raise DataSourceError(f"腾讯 K 线 {symbol} 无有效行")
            except Exception as exc:  # noqa: BLE001
                errs.append(f"{host}: {exc}")
                time.sleep(1.2 + attempt)
    raise DataSourceError("腾讯 K 线全部失败: " + " | ".join(errs[-3:]))


def _parse_tencent_quote_line(line: str) -> tuple[str, dict] | None:
    if "=" not in line or '"' not in line:
        return None
    key = line.split("=")[0].strip().split("_")[-1]
    vals = line.split('"')[1].split("~")
    if len(vals) < 53:
        return None
    q = {
        "quote_name": vals[1],
        "price": _num(vals[3]) or 0.0,
        "last_close": _num(vals[4]) or 0.0,
        "open": _num(vals[5]) or 0.0,
        "change_amt": _num(vals[31]) or 0.0,
        "change_pct": _num(vals[32]) or 0.0,
        "high": _num(vals[33]) or 0.0,
        "low": _num(vals[34]) or 0.0,
        "amount_wan": _num(vals[37]) or 0.0,
        "turnover_pct": _num(vals[38]) or 0.0,
        "pe_ttm": _num(vals[39]) or 0.0,
        "amplitude_pct": _num(vals[43]) or 0.0,
        "float_mcap_yi": _num(vals[44]) or 0.0,
        "mcap_yi": _num(vals[45]) or 0.0,
        "pb": _num(vals[46]) or 0.0,
        "limit_up": _num(vals[47]) or 0.0,
        "limit_down": _num(vals[48]) or 0.0,
        "vol_ratio": _num(vals[49]) or 0.0,
        "pe_static": _num(vals[52]) or 0.0,
    }
    return key, q


def fetch_tencent_quotes(symbols: list[str]) -> dict[str, dict]:
    """批量实时快照。symbols 形如 ['sh600519','sz000001']。返回 {symbol: quote}。"""
    if not symbols:
        return {}
    s = _session()
    r = _get(
        s, "https://qt.gtimg.cn/q=" + ",".join(symbols),
        headers={"Referer": "https://gu.qq.com/"}, timeout=20, retries=4,
    )
    text = r.content.decode("gbk", "replace")
    out = {}
    for line in text.split(";"):
        parsed = _parse_tencent_quote_line(line)
        if parsed:
            key, q = parsed
            out[key] = q
    if not out:
        raise DataSourceError("腾讯行情返回为空")
    return out


def _parse_tencent_suggest_text(text: str) -> list[dict]:
    """解析腾讯 smartbox 的 v_hint 字符串（包含 \\uXXXX 转义）。

    只保留沪深 A 股（GP-A），过滤同代码的基金 / 港美股等噪声。
    """
    m = re.search(r'v_hint="(.*)"', text or "", re.S)
    if not m or not m.group(1).strip():
        return []
    raw = m.group(1).strip()
    try:
        decoded = json.loads('"' + raw.replace('"', '\\"') + '"')
    except Exception:  # noqa: BLE001
        decoded = raw
    out, seen = [], set()
    for chunk in str(decoded).split("^"):
        parts = chunk.split("~")
        if len(parts) < 5:
            continue
        market, code, name, pinyin, sec_type = parts[:5]
        if market not in ("sh", "sz") or len(code) != 6 or not code.isdigit():
            continue
        if not code.startswith(("0", "3", "6")):
            continue
        if not sec_type.startswith("GP-A"):
            continue
        if code in seen:
            continue
        seen.add(code)
        out.append({"code": code, "name": name, "market": market.upper(),
                    "symbol": market + code, "exchange": market.upper()})
    return out


def search_tencent_stocks(query: str, count: int = 10) -> list[dict]:
    """按名称或代码搜索沪深 A 股；数据来源为腾讯 smartbox 公开接口。"""
    q = str(query or "").strip()
    if not q:
        return []
    r = _get(
        _session(), "https://smartbox.gtimg.cn/s3/",
        params={"v": "2", "q": q, "t": "all", "c": "1"},
        headers={"Referer": "https://gu.qq.com/"}, timeout=15, retries=3,
    )
    text = r.content.decode("gbk", "replace")
    return _parse_tencent_suggest_text(text)[:count]


# ---------------------------------------------------------------------------
# 新浪财经：个股日度资金流（四档）
# ---------------------------------------------------------------------------
def fetch_sina_fund_flow(prefix: str, code: str, days: int = 300) -> list[dict]:
    """新浪资金流历史：r0 超大单、r1 大单、r2 中单、r3 小单。

    主力净额 = r0_net + r1_net（口径固定）；总成交额 = r0+r1+r2+r3（用于归一化）。
    """
    url = (
        "https://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php/"
        "MoneyFlow.ssl_qsfx_lscjfb"
    )
    s = _session()
    r = _get(
        s, url,
        params={"page": 1, "num": days, "sort": "opendate", "asc": 0, "daima": prefix + code},
        headers={"Referer": "https://finance.sina.com.cn/"}, timeout=25, retries=5,
    )
    text = r.text.strip()
    try:
        arr = r.json()
    except Exception:
        # 个别响应会在 JSON 外有空白/注释，做一次安全带截取
        start, end = text.find("["), text.rfind("]")
        if start < 0 or end <= start:
            raise DataSourceError(f"新浪资金流解析失败: {code}: {text[:120]}")
        arr = json.loads(text[start:end + 1])
    if not isinstance(arr, list) or not arr:
        raise DataSourceError(f"新浪资金流为空: {code}")
    rows = []
    for x in arr:
        d = str(x.get("opendate") or "")[:10]
        if not d:
            continue
        super_net = _num(x.get("r0_net"), 0.0) or 0.0
        large_net = _num(x.get("r1_net"), 0.0) or 0.0
        medium_net = _num(x.get("r2_net"), 0.0) or 0.0
        small_net = _num(x.get("r3_net"), 0.0) or 0.0
        total = sum((_num(x.get(k), 0.0) or 0.0) for k in ("r0", "r1", "r2", "r3"))
        main_net = super_net + large_net
        rows.append({
            "code": code, "date": d,
            "super_net": super_net, "large_net": large_net, "medium_net": medium_net, "small_net": small_net,
            "main_net": main_net, "total_amount": total,
            "main_net_pct": (main_net / total * 100.0) if total > 0 else None,
        })
    dedup = {r["date"]: r for r in rows}
    return [dedup[d] for d in sorted(dedup)]


# ---------------------------------------------------------------------------
# 东方财富：财务、盈利预测、公告、宏观
# ---------------------------------------------------------------------------
DATACENTER_WEB = "https://datacenter-web.eastmoney.com/api/data/v1/get"
DATACENTER_F10 = "https://datacenter.eastmoney.com/securities/api/data/v1/get"


def _em_get(session: requests.Session, url: str, params: dict, retries: int = 5) -> dict:
    r = _get(
        session, url, params=params,
        headers={"Referer": "https://data.eastmoney.com/", "Accept": "application/json"},
        timeout=30, retries=retries,
    )
    try:
        j = r.json()
    except Exception as exc:  # noqa: BLE001
        raise DataSourceError(f"东财响应不是 JSON: {url}: {r.text[:120]}") from exc
    if j.get("success") is False or (j.get("code") not in (0, None) and j.get("success") is not True):
        raise DataSourceError(f"东财接口返回失败: {j.get('message')}")
    return j


def fetch_financials(code: str, exchange: str, size: int = 12) -> list[dict]:
    secucode = f"{code}.{exchange}"
    params = {
        "reportName": "RPT_F10_FINANCE_MAINFINADATA",
        "columns": "ALL",
        "filter": f'(SECUCODE="{secucode}")',
        "pageNumber": 1,
        "pageSize": size,
        "sortTypes": -1,
        "sortColumns": "REPORT_DATE",
        "source": "HSF10",
        "client": "PC",
    }
    j = _em_get(_session(), DATACENTER_F10, params)
    data = ((j.get("result") or {}).get("data")) or []
    rows = []
    for r in data:
        if not r.get("REPORT_DATE"):
            continue
        rd = str(r["REPORT_DATE"])[:10]
        nd = str(r.get("NOTICE_DATE") or r["REPORT_DATE"])[:10]
        rows.append({
            "code": code, "report_date": rd, "notice_date": nd,
            "report_name": r.get("REPORT_DATE_NAME") or r.get("REPORT_TYPE") or rd,
            "payload": r,
        })
    # 按报告期降序
    rows.sort(key=lambda x: x["report_date"], reverse=True)
    return rows


def fetch_forecast(code: str) -> dict | None:
    params = {
        "reportName": "RPT_WEB_RESPREDICT",
        "columns": "WEB_RESPREDICT",
        "pageNumber": 1,
        "pageSize": 10,
        "filter": f'(SECURITY_CODE="{code}")',
        "source": "WEB",
        "client": "WEB",
    }
    try:
        j = _em_get(_session(), DATACENTER_WEB, params, retries=4)
    except DataSourceError:
        return None
    data = ((j.get("result") or {}).get("data")) or []
    if not data:
        return None
    row = data[0]
    # 保留完整原始字段，价格与 EPS 字段都带年份/标记
    return row


def fetch_announcements(code: str, page_size: int = 30) -> list[dict]:
    url = "https://np-anotice-stock.eastmoney.com/api/security/ann"
    params = {
        "sr": -1, "page_size": page_size, "page_index": 1, "ann_type": "A",
        "client_source": "web", "stock_list": code, "f_node": 0, "s_node": 0,
    }
    try:
        r = _get(_session(), url, params=params, headers={"Referer": "https://data.eastmoney.com/"},
                 timeout=25, retries=4)
        j = r.json()
    except Exception:
        return []
    items = (((j.get("data") or {}).get("list")) or [])
    out = []
    for x in items:
        art = x.get("art_code") or ""
        cols = x.get("columns") or []
        category = cols[0].get("column_name") if cols and isinstance(cols[0], dict) else ""
        date = str(x.get("notice_date") or x.get("display_time") or "")[:10]
        if not art or not date:
            continue
        out.append({
            "id": art, "code": code, "date": date,
            "title": x.get("title") or "",
            "url": f"https://data.eastmoney.com/notices/detail/{code}/{art}.html" if art.startswith("AN") else "",
            "category": category,
        })
    return out


# 宏观序列：全部来自东方财富数据中心公开报表
MACRO_SERIES = [
    ("pmi_mfg", "制造业PMI", "RPT_ECONOMY_PMI", "MAKE_INDEX", "REPORT_DATE", 36),
    ("pmi_nonmfg", "非制造业PMI", "RPT_ECONOMY_PMI", "NMAKE_INDEX", "REPORT_DATE", 36),
    ("cpi_yoy", "CPI 同比", "RPT_ECONOMY_CPI", "NATIONAL_SAME", "REPORT_DATE", 24),
    ("ppi_yoy", "PPI 同比", "RPT_ECONOMY_PPI", "BASE_SAME", "REPORT_DATE", 24),
    ("gdp_yoy", "GDP 同比", "RPT_ECONOMY_GDP", "SUM_SAME", "REPORT_DATE", 16),
    ("retail_yoy", "社零同比", "RPT_ECONOMY_TOTAL_RETAIL", "RETAIL_TOTAL_SAME", "REPORT_DATE", 24),
    ("m2_yoy", "M2 同比", "RPT_ECONOMY_CURRENCY_SUPPLY", "BASIC_CURRENCY_SAME", "REPORT_DATE", 24),
    ("m1_yoy", "M1 同比", "RPT_ECONOMY_CURRENCY_SUPPLY", "CURRENCY_SAME", "REPORT_DATE", 24),
    ("lpr_1y", "LPR 1 年期", "RPTA_WEB_RATE", "LPR1Y", "TRADE_DATE", 36),
    ("lpr_5y", "LPR 5 年期", "RPTA_WEB_RATE", "LPR5Y", "TRADE_DATE", 36),
    ("rrr_large", "大型存款类金融机构存准率", "RPT_ECONOMY_DEPOSIT_RESERVE", "INTEREST_RATE_BB", "TRADE_DATE", 16),
    ("rrr_small", "中小存款类金融机构存准率", "RPT_ECONOMY_DEPOSIT_RESERVE", "INTEREST_RATE_SB", "TRADE_DATE", 16),
]


def fetch_macro() -> tuple[list[dict], list[str]]:
    """返回 (observations, errors)。某一条失败不影响其他序列。"""
    obs: list[dict] = []
    errors: list[str] = []
    for series, label, report, field, sort_col, size in MACRO_SERIES:
        try:
            params = {
                "reportName": report, "columns": "ALL", "pageNumber": 1, "pageSize": size,
                "sortColumns": sort_col, "sortTypes": -1,
            }
            j = _em_get(_session(), DATACENTER_WEB, params, retries=4)
            data = ((j.get("result") or {}).get("data")) or []
            for r in data:
                dt = r.get(sort_col) or r.get("REPORT_DATE") or r.get("TRADE_DATE")
                val = r.get(field)
                if dt is None or val is None:
                    continue
                obs.append({
                    "series": series, "date": _date10(dt), "value": float(val),
                    "extra": json.dumps({"label": label, "field": field, "time": r.get("TIME")}, ensure_ascii=False),
                })
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{series}: {type(exc).__name__}: {exc}")
    return obs, errors
