"""MDW-EF 研究框架配置：股票池、维度元数据、预测期与先验权重。"""
from __future__ import annotations

MODEL_VERSION = "MDW-EF-v0.1.0"
APP_NAME = "MERIDIAN · 多维研判台"
ASOF_LABEL = "数据截至最新交易日收盘后"

# 初始研究观察池：仅作为首次建库的种子。之后以 SQLite stocks 表为权威来源（网页可增删）。
# 框架本身不依赖固定数量。
UNIVERSE = [
    {"code": "600519", "name": "贵州茅台", "exchange": "SH", "industry": "白酒", "peer_group": "消费", "macro_sensitivity": 0.75},
    {"code": "000858", "name": "五粮液", "exchange": "SZ", "industry": "白酒", "peer_group": "消费", "macro_sensitivity": 0.75},
    {"code": "000001", "name": "平安银行", "exchange": "SZ", "industry": "银行", "peer_group": "金融", "macro_sensitivity": 0.80},
    {"code": "600036", "name": "招商银行", "exchange": "SH", "industry": "银行", "peer_group": "金融", "macro_sensitivity": 0.80},
    {"code": "601318", "name": "中国平安", "exchange": "SH", "industry": "保险", "peer_group": "金融", "macro_sensitivity": 0.95},
    {"code": "600030", "name": "中信证券", "exchange": "SH", "industry": "证券", "peer_group": "金融", "macro_sensitivity": 1.10},
    {"code": "300059", "name": "东方财富", "exchange": "SZ", "industry": "互联网金融", "peer_group": "金融", "macro_sensitivity": 1.05},
    {"code": "300750", "name": "宁德时代", "exchange": "SZ", "industry": "电池", "peer_group": "科技制造", "macro_sensitivity": 1.10},
    {"code": "002594", "name": "比亚迪", "exchange": "SZ", "industry": "汽车整车", "peer_group": "科技制造", "macro_sensitivity": 1.15},
    {"code": "688981", "name": "中芯国际", "exchange": "SH", "industry": "半导体", "peer_group": "科技制造", "macro_sensitivity": 1.20},
    {"code": "600276", "name": "恒瑞医药", "exchange": "SH", "industry": "化学制药", "peer_group": "医药", "macro_sensitivity": 0.60},
    {"code": "300760", "name": "迈瑞医疗", "exchange": "SZ", "industry": "医疗器械", "peer_group": "医药", "macro_sensitivity": 0.65},
    {"code": "000333", "name": "美的集团", "exchange": "SZ", "industry": "家用电器", "peer_group": "家电", "macro_sensitivity": 0.90},
    {"code": "600690", "name": "海尔智家", "exchange": "SH", "industry": "家用电器", "peer_group": "家电", "macro_sensitivity": 0.85},
    {"code": "601899", "name": "紫金矿业", "exchange": "SH", "industry": "有色金属", "peer_group": "资源公用", "macro_sensitivity": 1.20},
    {"code": "600900", "name": "长江电力", "exchange": "SH", "industry": "电力", "peer_group": "资源公用", "macro_sensitivity": 0.55},
]

UNIVERSE_BY_CODE = {s["code"]: s for s in UNIVERSE}
CODES = [s["code"] for s in UNIVERSE]
PEER_GROUPS = {}
for _s in UNIVERSE:
    PEER_GROUPS.setdefault(_s["peer_group"], []).append(_s["code"])

BENCHMARK = {"code": "000300", "name": "沪深300", "symbol": "sh000300"}

HORIZONS = [
    {"id": "5D", "days": 5, "label": "5日", "name": "短线", "hint": "量价与资金主导"},
    {"id": "20D", "days": 20, "label": "20日", "name": "中短线", "hint": "技术、行业与基本面兼顾"},
    {"id": "60D", "days": 60, "label": "60日", "name": "中线", "hint": "财务预期、宏观与估值权重上升"},
]
HORIZON_DAYS = {h["id"]: h["days"] for h in HORIZONS}
HORIZON_LABEL = {h["id"]: h["label"] for h in HORIZONS}

# 方向维度（D10 为约束型维度，不参与方向权重求和）
DIRECTION_DIMS = ["D1", "D2", "D3", "D4", "D5", "D6", "D7", "D8", "D9"]
ALL_DIMS = DIRECTION_DIMS + ["D10"]

# 设计文档附录 A 的初始先验权重（待回测校准）
PRIOR_WEIGHTS = {
    "5D": {"D1": 0.30, "D2": 0.10, "D3": 0.05, "D4": 0.00, "D5": 0.05, "D6": 0.20, "D7": 0.20, "D8": 0.00, "D9": 0.10},
    "20D": {"D1": 0.20, "D2": 0.15, "D3": 0.15, "D4": 0.05, "D5": 0.10, "D6": 0.15, "D7": 0.10, "D8": 0.05, "D9": 0.05},
    "60D": {"D1": 0.10, "D2": 0.15, "D3": 0.25, "D4": 0.15, "D5": 0.10, "D6": 0.05, "D7": 0.00, "D8": 0.15, "D9": 0.05},
}

DIMENSIONS = [
    {
        "id": "D1", "name": "价格结构与技术面", "short": "价格结构", "frequency": "高频", "freq_code": "H",
        "color": "#6ee7c8", "kind": "direction", "backtest": True,
        "question": "趋势、关键点位、动量与量价结构现在处于什么状态？",
        "description": "从 K 线趋势、均线结构、KDJ / RSI / MACD、支撑压力位和量价配合，判断价格所处的位置与赔率。",
        "horizon_focus": "5D / 20D",
        "data_inputs": ["复权日 K（OHLCV）", "成交额与换手率", "MA5 / MA20 / MA60", "MACD、KDJ、RSI、ATR", "近 20/60 日高低点与前高前低"],
        "sub_signals": [
            {"name": "趋势结构", "weight": 0.35, "rule": "收盘价相对 MA20/MA60 的位置、均线斜率；强趋势中不机械套用超买阈值"},
            {"name": "动量指标", "weight": 0.25, "rule": "MACD 柱、RSI(14)、KDJ(9,3,3) 的方向与钝化；动态调整过热惩罚"},
            {"name": "点位与赔率", "weight": 0.20, "rule": "最近支撑/压力的距离、ATR 归一化的风险收益比、突破/跌破确认"},
            {"name": "量价配合", "weight": 0.20, "rule": "收益率与成交量变化的 20 日相关，以及 5 日量价的方向一致性"},
        ],
        "failure_modes": ["技术指标滞后", "震荡市假突破与来回打脸", "单边强趋势中的指标钝化", "复权/停牌造成价格跳变"],
        "lessons": ["阈值需结合趋势状态，不能机械使用“KDJ 高位即看空”。"],
    },
    {
        "id": "D2", "name": "行业走向", "short": "行业走向", "frequency": "中频", "freq_code": "M",
        "color": "#78b6ff", "kind": "direction", "backtest": True,
        "question": "所在行业 / 主题组相对市场在变强还是变弱？",
        "description": "用自选池内同业等权指数作为行业代理，评估相对沪深300 的强弱、趋势与组内广度。",
        "horizon_focus": "20D / 60D",
        "data_inputs": ["自选池同业组等权价格指数（代理）", "沪深300 同期收益", "20 / 60 日相对收益", "组内成员站上 MA20 的比例"],
        "sub_signals": [
            {"name": "20 日相对强弱", "weight": 0.30, "rule": "行业代理指数 20 日收益减沪深300 收益，tanh(超额/4%)"},
            {"name": "60 日相对强弱", "weight": 0.35, "rule": "行业代理指数 60 日收益减沪深300 收益，tanh(超额/8%)"},
            {"name": "行业趋势", "weight": 0.15, "rule": "行业代理指数相对其 MA20 的位置与斜率"},
            {"name": "组内广度", "weight": 0.20, "rule": "组内成员站上 MA20 的比例映射到 [-1,1]"},
        ],
        "failure_modes": ["主题拥挤后的反转", "自选池等权代理与实际官方行业指数存在偏差", "组内样本少时代表性不足", "行业分类静态、不随历史变迁"],
        "lessons": ["当前版本使用自选池同业组等权代理并下调置信度；官方行业指数接入后应切换口径并重跑回测。"],
    },
    {
        "id": "D3", "name": "财务与财务预期", "short": "财务预期", "frequency": "低频 + 事件", "freq_code": "L",
        "color": "#f6c667", "kind": "direction", "backtest": False,
        "question": "基本面质量如何，增长是否在加速，实际与一致预期相比有没有预期差？",
        "description": "从最新财报的增长、盈利质量、单季加速和分析师一致预期 / 目标价，评估财务与预期维度。",
        "horizon_focus": "60D",
        "data_inputs": ["季报 / 年报主要财务指标（点时公告日）", "营收与归母净利润同比", "ROE、毛利率、经营现金流/营收、负债率", "分析师一致预期 EPS 与目标价（快照）"],
        "sub_signals": [
            {"name": "增长", "weight": 0.30, "rule": "营收同比与归母净利润同比，按 25% / 30% 量纲做 tanh 归一"},
            {"name": "盈利质量", "weight": 0.25, "rule": "加权 ROE、毛利率同比变化、经营现金流相对净利润的覆盖"},
            {"name": "增长加速度", "weight": 0.20, "rule": "单季同比相对累计同比的差值（营收与利润各半）"},
            {"name": "预期与一致预期", "weight": 0.25, "rule": "一致 EPS 增速、目标价隐含空间与评级分布，来自最新分析师快照"},
        ],
        "failure_modes": ["财报滞后于股价", "重述后数据造成前视偏差", "低基数或周期高点导致的高增速陷阱", "一致预期仅有当前快照、无历史修正序列"],
        "lessons": ["本版强调“超预期”但缺少历史一致预期修订序列，因此置信度受限；后续应接入历史预测快照。"],
    },
    {
        "id": "D4", "name": "宏观经济周期", "short": "宏观周期", "frequency": "低频", "freq_code": "L",
        "color": "#a68cff", "kind": "direction", "backtest": False,
        "question": "当前宏观周期位置，对这家公司的收入与盈利是顺风还是逆风？",
        "description": "用 PMI、GDP、社零、M1/M2 等构造增长动能分数，再乘以公司所在行业的历史敏感性。",
        "horizon_focus": "60D",
        "data_inputs": ["制造业 / 非制造业 PMI", "GDP 同比、社零同比、CPI、PPI", "M1 / M2 同比、LPR、存款准备金率", "行业宏观敏感度（配置的先验系数）"],
        "sub_signals": [
            {"name": "PMI 合成", "weight": 0.35, "rule": "制造业与非制造业 PMI 相对 50 的偏离及边际变化"},
            {"name": "GDP 与消费", "weight": 0.25, "rule": "GDP 同比相对 5% 的偏离、社零同比相对 4% 的偏离"},
            {"name": "货币活性", "weight": 0.20, "rule": "M1 / M2 同比的方向与剪刀差"},
            {"name": "公司敏感度", "weight": 0.20, "rule": "行业先验敏感度（0.55–1.20）乘以宏观增长动能"},
        ],
        "failure_modes": ["宏观数据滞后且会被修订", "市场先于宏观数据定价", "行业敏感度目前是配置先验，未做时变估计", "政策冲击可以压倒周期"],
        "lessons": ["先保持低频权重审慎；需要用滚动回归估计个股的时变宏观敏感度。"],
    },
    {
        "id": "D5", "name": "金融政策", "short": "金融政策", "frequency": "事件 + 低频", "freq_code": "E",
        "color": "#f28b82", "kind": "direction", "backtest": False,
        "question": "货币、财政、产业与资本市场的政策方向与力度，对该公司意味着什么？",
        "description": "政策事件时间线（带来源与强度）按时间衰减映射到受影响行业，再叠加 LPR / 存准率 / M2 等货币条件代理。",
        "horizon_focus": "20D / 60D",
        "data_inputs": ["政策事件表（官方来源、日期、方向、强度、影响范围）", "LPR 1Y/5Y 历史", "存款准备金率变化", "M1 / M2 同比"],
        "sub_signals": [
            {"name": "政策事件脉冲", "weight": 0.65, "rule": "立场 × 力度 × 0.5^(距今天数/60)，按行业匹配求和后 tanh"},
            {"name": "货币条件代理", "weight": 0.35, "rule": "LPR 变化、存准率变化与 M2/M1 同比方向的正则化组合"},
        ],
        "failure_modes": ["讲话与实际行动之间有时间差", "政策已被提前定价", "文本理解歧义", "事件表为人工维护，覆盖不完整"],
        "lessons": ["政策以可追溯事件驱动，不把新闻标题直接喂给模型打分；人工维护需版本化。"],
    },
    {
        "id": "D6", "name": "资金流向", "short": "资金流向", "frequency": "高频", "freq_code": "H",
        "color": "#4dd0e1", "kind": "direction", "backtest": True,
        "question": "真金白银是在流入还是流出，是否持续，与价格是否背离？",
        "description": "以新浪日度资金流（超大单 + 大单）作为主力 proxies，考察 5/10/20 日流入强度、持续性与量价背离。",
        "horizon_focus": "5D / 20D",
        "data_inputs": ["新浪日度资金流（r0 超大单、r1 大单、r2 中单、r3 小单净额）", "每日成交额（用于归一化主力净流入率）", "5 / 10 / 20 日滚动汇总", "价格 5 日收益（用来观察背离）"],
        "sub_signals": [
            {"name": "5 日主力净流入率", "weight": 0.30, "rule": "5 日（r0_net + r1_net）/ 5 日总成交额；tanh 归一"},
            {"name": "10 日主力净流入率", "weight": 0.30, "rule": "10 日（r0_net + r1_net）/ 10 日总成交额；tanh 归一"},
            {"name": "流入持续性", "weight": 0.20, "rule": "近 10 日主力净流入为正的比例映射到 [-1,1]"},
            {"name": "量价背离", "weight": 0.20, "rule": "5 日价格方向 × 5 日主力净流入方向的一致程度"},
        ],
        "failure_modes": ["大单拆分与数据商分类差异", "事件驱动的单日异常流入", "ETF 被动申赎不等于个股主动看多", "资金流是衍生统计而非因果"],
        "lessons": ["本版以新浪四档单净额统一口径，主力 = 超大单 + 大单；与东财大单口径不完全可比。"],
    },
    {
        "id": "D7", "name": "资金热度 / 成交量能", "short": "量能热度", "frequency": "高频", "freq_code": "H",
        "color": "#f6a35c", "kind": "direction", "backtest": True,
        "question": "量能是在健康放大，还是无人问津 / 过热拥挤？",
        "description": "从成交量、换手率历史分位、量比、量价配合和振幅，判断注意力与筹码交换的热度。",
        "horizon_focus": "5D / 20D",
        "data_inputs": ["成交量与 5/20 日均量", "换手率及 250 日分位", "5 日涨跌幅", "振幅（5 日均值）"],
        "sub_signals": [
            {"name": "换手热度", "weight": 0.35, "rule": "换手率 250 日分位；45–80 分位偏正，95 分位以上计入过热回撤"},
            {"name": "量能趋势", "weight": 0.35, "rule": "5 日均量 / 20 日均量 - 1 的 tanh 归一"},
            {"name": "量价配合", "weight": 0.30, "rule": "5 日收益方向 × 量能变化方向；放量下跌给负分"},
        ],
        "failure_modes": ["事件驱动的一次性放量", "小流通盘换手失真", "高换手既可能活跃也可能出货", "拥挤交易后反转"],
        "lessons": ["热度使用非线性映射，避免“量越大越好”的线性假设。"],
    },
    {
        "id": "D8", "name": "估值与风险溢价", "short": "估值水平", "frequency": "低频", "freq_code": "L",
        "color": "#91d18b", "kind": "direction", "backtest": False,
        "question": "当前估值相对同业和自身增长是贵还是便宜，长期赔率如何？",
        "description": "用 PE TTM、PB 在自选池同业组中的相对分位，以及 PE / 一致 EPS 增速的 PEG 做估值匹配。",
        "horizon_focus": "60D",
        "data_inputs": ["PE TTM、PB、总市值（腾讯行情）", "分析师一致预期 EPS 增速（快照）", "自选池内同业组估值分位"],
        "sub_signals": [
            {"name": "PE 相对分位", "weight": 0.40, "rule": "同业组内 PE TTM 越低得分越高；负 PE 以 0 分和低置信处理"},
            {"name": "PB 相对分位", "weight": 0.25, "rule": "同业组内 PB 越低得分越高"},
            {"name": "PEG 匹配", "weight": 0.35, "rule": "PE / 预期 EPS 增速，相对全池中位 PEG 越便宜越正"},
        ],
        "failure_modes": ["会计失真与一次性损益", "周期股盈利高点导致 PE 看起来很低", "负利润时 PE 无意义", "历史估值分位缺失、只用截面相对分位"],
        "lessons": ["当前版本仅在自选池内做截面比较且无 60D 以外历史估值序列，因此权重先验保持较低并纳入观察期。"],
    },
    {
        "id": "D9", "name": "事件与情绪", "short": "事件情绪", "frequency": "事件", "freq_code": "E",
        "color": "#e68adf", "kind": "direction", "backtest": False,
        "question": "近期公司公告 / 事件中，有没有会改变预期的增量信息或风险？",
        "description": "对最新公告标题做规则化的利好/利空/风险事件识别，按时间衰减汇总，并提供证据列表。",
        "horizon_focus": "5D / 20D",
        "data_inputs": ["东方财富个股公告（最近 30 条）", "公告标题关键词与类别", "时间衰减权重", "未来可扩展：新闻、社交热度、分析师评级变化"],
        "sub_signals": [
            {"name": "公告事件脉冲", "weight": 1.00, "rule": "关键词情绪 × 重要度 × 0.5^(距今天数/45)，汇总后 tanh 归一；风险类事件优先处理"},
        ],
        "failure_modes": ["公告旧闻重炒、利好出尽", "关键词规则误分类", "缺少社交媒体与新闻情绪", "未捕捉公告正文的量级"],
        "lessons": ["当前只覆盖公告标题，置信度上限设为 0.5；每条事件保留原文链接与标题。"],
    },
    {
        "id": "D10", "name": "风险与流动性", "short": "风险约束", "frequency": "高频 + 中频", "freq_code": "H / M",
        "color": "#9aa8c7", "kind": "constraint", "backtest": False,
        "question": "波动、回撤、beta 与流动性，允许多大仓位？",
        "description": "约束型维度：输出风险等级与风险预算系数，不直接计入方向分数，只约束综合置信度与仓位参考。",
        "horizon_focus": "所有预测期",
        "data_inputs": ["20 日年化波动率、ATR%", "60 日最大回撤", "120 日 beta（对沪深300）", "20 日平均成交额", "风险排序（自选池内）"],
        "sub_signals": [
            {"name": "波动风险", "weight": 0.35, "rule": "20 日年化波动率在池内的分位"},
            {"name": "回撤风险", "weight": 0.25, "rule": "60 日最大回撤幅度在池内的分位"},
            {"name": "流动性风险", "weight": 0.20, "rule": "20 日平均成交额越低风险越高（池内分位）"},
            {"name": "beta 风险", "weight": 0.20, "rule": "120 日 beta 在池内的分位"},
        ],
        "failure_modes": ["历史波动率低估尾部风险", "低流动性股票历史波动失真", "仓位还要考虑组合相关性与个人风险承受度"],
        "lessons": ["风险预算 = 1 - 0.45 × 风险分位；只作为参考，不代替个人风险评估。"],
    },
]

DIMENSION_BY_ID = {d["id"]: d for d in DIMENSIONS}

# 权重页里的市场状态调节乘数（先验规则，样本外继续校准；只对方向维度生效）
REGIME_FACTORS = {
    "trend": {
        "上行": {"D1": 1.08, "D2": 1.05, "D6": 1.03, "D7": 1.03, "D8": 0.95},
        "下行": {"D1": 0.94, "D2": 0.98, "D3": 1.03, "D6": 0.95, "D7": 0.95, "D8": 1.08},
        "震荡": {"D1": 0.95, "D8": 1.05, "D9": 1.05},
    },
    "vol": {
        "高波动": {"D7": 1.05, "D8": 1.05, "D1": 0.95, "D9": 1.05},
        "低波动": {"D1": 1.03, "D8": 0.95},
    },
}

# 需要回测的维度（D1 / D2 / D6 / D7 有足够长的点时历史价格与资金流数据）
BACKTEST_DIMS = ["D1", "D2", "D6", "D7"]

# 置信度基础可靠度（未回测时为保守先验；回测后由表现修正权重，不改这个基础值）
DIM_BASE_RELIABILITY = {
    "D1": 0.70, "D2": 0.55, "D3": 0.62, "D4": 0.55, "D5": 0.55,
    "D6": 0.62, "D7": 0.64, "D8": 0.55, "D9": 0.42, "D10": 0.80,
}

DATA_SOURCES = [
    {"name": "腾讯财经", "what": "日 K（前复权，含成交额与换手率）与实时快照（PE/PB/市值）", "frequency": "日", "status": "已接入"},
    {"name": "新浪财经", "what": "日度四档资金净流（超大单 / 大单 / 中单 / 小单）", "frequency": "日", "status": "已接入"},
    {"name": "东方财富数据中心", "what": "F10 主要财务指标、盈利预测快照、公告、宏观数据（PMI/CPI/PPI/GDP/社零/M1/M2/LPR/存准率）", "frequency": "季 / 月 / 日", "status": "已接入"},
    {"name": "中国政府网 / 公开政策文件", "what": "政策事件表（人工整理、附原文链接）", "frequency": "事件", "status": "人工维护"},
]
