"""政策事件表（人工维护，可版本化）。

每条事件必须包含：日期、官方/权威来源、原始表述摘要、方向 stance ∈ [-1,1]、
力度 strength ∈ [0,1]、影响行业。行业为 "*" 表示全市场。新增事件请追加并记录来源。
本表是 D5 的输入之一，不代表对政策的投资建议。
"""
from __future__ import annotations

POLICY_EVENTS = [
    {
        "id": "PE-2026-12-10-CEWC",
        "date": "2026-12-10",
        "title": "中央经济工作会议：实施适度宽松的货币政策",
        "summary": "会议提出综合运用降准降息等多种货币政策工具，保持流动性充裕；保持适当的财政赤字、债务规模和财政支出强度。",
        "stance": 0.55,
        "strength": 0.85,
        "industries": ["*"],
        "source_url": "https://www.gov.cn/yaowen/liebiao/202612/content_7088335.htm",
        "source_name": "中国政府网",
    },
    {
        "id": "PE-2026-09-11-CSRC",
        "date": "2026-09-11",
        "title": "证监会：持续深入推进资本市场“1+N”体系落地",
        "summary": "围绕打造安全、规范、透明、开放、有活力、有韧性的资本市场总目标，持续深化投融资综合改革，提高上市公司质量与投资价值。",
        "stance": 0.45,
        "strength": 0.60,
        "industries": ["证券", "互联网金融", "保险"],
        "source_url": "https://www.ceweekly.cn/finance/banking/2026/0911/500049.html",
        "source_name": "经济网",
    },
    {
        "id": "PE-2025-05-07-RRR",
        "date": "2025-05-07",
        "title": "中国人民银行决定下调金融机构存款准备金率 0.5 个百分点",
        "summary": "自 2025 年 5 月 15 日起，下调金融机构存款准备金率 0.5 个百分点（不含已执行 5% 存款准备金率的金融机构）。",
        "stance": 0.50,
        "strength": 0.70,
        "industries": ["*"],
        "source_url": "https://www.pbc.gov.cn/",
        "source_name": "中国人民银行（转引自东方财富数据中心公告摘要）",
    },
]
