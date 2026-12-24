import { apiGet } from '../api.js';
import { state } from '../store.js';
import { icon } from '../icons.js';
import {
  esc, fmt, pct, price, change, labelPill, scoreBar, signed, confMini, toneClass, big, isNum,
} from '../utils.js';
import { renderRadarChart, renderKlineChart } from '../charts.js';
import { requestDeleteStock } from '../watchlist.js';

function legendDot(color) { return `<i style="background:${color}"></i>`; }

function dimRow(d, open) {
  const isConstraint = d.kind === 'constraint';
  const col = d.color || (state.meta?.dimensions || []).find((x) => x.id === d.dimension)?.color || '#6fe7c8';
  const m = d.metrics || {};
  const risk = m.risk_level || d.risk_level || '';
  const riskCls = risk === '低' ? 'pill-good' : risk === '高' ? 'pill-bad' : 'pill-warn';
  const active = Number(d.weight) > 0;
  const scoreCell = isConstraint
    ? `<span class="pill ${riskCls}">风险 ${esc(risk || '—')}</span>`
    : scoreBar(d.score);
  const weightCell = isConstraint
    ? `<span title="风险预算">×${fmt(m.risk_budget, 2)}</span>`
    : active ? `${pct(Number(d.weight) * 100, 0, false)}` : '未启用';
  const contribCell = isConstraint ? '约束' : (active ? signed(d.contribution, 2) : '—');
  const subs = (d.subscores || []).map((s) => `<span class="dim-sub" title="${esc(s.evidence || '')}"><b>${esc(s.name)}</b> ${signed(s.value, 2)}<em>${esc(s.evidence || '')}</em></span>`).join('');
  const note = isConstraint
    ? `约束型维度不参与方向权重。风险预算 ×${fmt(m.risk_budget, 2)}，风险等级：${esc(risk || '—')}。`
    : (!active ? '本预测期先验权重为 0，因此未参与方向合成。' : '');
  return `<div class="dim-row ${open ? 'open' : ''}" style="--dim-color:${esc(col)}">
    <div class="dim-main" role="button" tabindex="0" aria-label="展开 ${esc(d.short)} 的依据">
      <div class="dim-ident"><span class="dim-tag" style="background:transparent;color:${esc(col)};border:1px solid color-mix(in srgb, ${esc(col)} 38%, transparent)">${esc(d.dimension)}</span><span class="dim-ident-name">${esc(d.short)}</span></div>
      <div>${scoreCell}</div>
      <div class="dim-conf-cell">${confMini(d.confidence)}</div>
      <div class="dim-weight" title="${isConstraint ? '风险预算系数' : '预测期权重'}">${weightCell}</div>
      <div class="dim-contrib ${toneClass(d.contribution)}">${contribCell}</div>
      <div class="dim-chev">›</div>
    </div>
    <div class="dim-extra">
      <p class="rationale">${esc(d.rationale || '')}</p>
      ${subs ? `<div class="dim-subs">${subs}</div>` : ''}
      ${note ? `<p class="dim-note">${esc(note)}</p>` : ''}
    </div>
  </div>`;
}

function driverItem(d) {
  const triggered = d.status === 'triggered';
  return `<div class="driver">
    <div style="flex:1;min-width:0">
      <div class="driver-head">
        <span class="dim-tag" style="--dim-color:var(--blue)">${esc(d.dimension || '—')}</span>
        <span class="driver-name">${esc(d.name)}</span>
        <span class="pill ${triggered ? 'pill-good' : 'pill-warn'}">${triggered ? '已触发' : '待触发'}</span>
      </div>
      <div class="driver-def">${esc(d.definition || '')}</div>
      <div class="driver-values">
        <span class="driver-val">当前 ${esc(d.current_text || '—')}</span>
        <span class="driver-val">阈值 ${esc(d.threshold_text || '—')}</span>
      </div>
      <div class="driver-if"><b>若触发：</b>${esc(d.if_triggered || '—')}</div>
    </div>
  </div>`;
}

function scenarioItem(s) {
  const isBull = s.kind === 'bull';
  const isBear = s.kind === 'bear';
  const color = isBull ? '#5ae3c0' : isBear ? '#ff8194' : '#6ea8ff';
  const name = isBull ? '乐观情景' : isBear ? '悲观情景' : '基准情景';
  const p = Math.max(0, Math.min(1, Number(s.probability || 0)));
  return `<div class="scenario">
    <div class="scenario-top"><span class="scenario-name"><i style="background:${color}"></i>${name}</span><span class="scenario-prob" style="color:${color}">${Math.round(p * 100)}%</span></div>
    <div class="scenario-bar"><i style="width:${Math.round(p * 100)}%;background:${color}"></i></div>
    <div class="scenario-desc">${esc(s.description || '')}</div>
  </div>`;
}

function fundCell(label, value, sub) {
  return `<div class="fund-item"><label>${esc(label)}</label><strong>${value}</strong>${sub ? `<span>${esc(sub)}</span>` : ''}</div>`;
}

function sentimentPill(v) {
  if (Number(v) > 0.05) return '<span class="pill pill-good event-tag">偏多</span>';
  if (Number(v) < -0.05) return '<span class="pill pill-bad event-tag">偏空</span>';
  return '<span class="pill pill-neutral event-tag">中性</span>';
}

function formatRange(low, high) {
  if (!isNum(low) || !isNum(high)) return '—';
  return `${signed(low, 1, '%')} ~ ${signed(high, 1, '%')}`;
}

export async function render(el, code) {
  const h = state.horizon;
  let d;
  try {
    d = await apiGet(`/api/stocks/${code}`, { horizon: h });
  } catch (e) {
    el.innerHTML = `<div class="view-error"><h2>无法加载个股研判</h2><p>${esc(e.message)}</p><a class="btn" href="#/overview">返回总览</a></div>`;
    return;
  }
  const p = d.prediction;
  const st = d.stock;
  const dims = p.dimensions || [];
  const dirDims = dims.filter((x) => x.kind === 'direction');
  const needOpen = dirDims.slice().sort((a, b) => Math.abs(b.contribution || 0) - Math.abs(a.contribution || 0))[0];
  const grade = p.validation_grade || '—';
  const failed = /未通过/.test(grade);
  const weak = /弱/.test(grade);
  const prob = isNum(p.probability) ? Number(p.probability) * 100 : null;
  const base = isNum(p.probability_baseline) ? Number(p.probability_baseline) * 100 : null;
  const d1m = dims.find((x) => x.dimension === 'D1')?.metrics || {};
  const levels = p.levels || {};
  const risk = p.risk || {};
  const rm = risk.metrics || {};
  const d3 = d.financials || {};
  const f = d3.forecast || {};
  const announcements = d.announcements || [];
  const chartLegend = `<div class="chart-legend"><span>${legendDot('#f5c56d')}MA5</span><span>${legendDot('#6ea8ff')}MA20</span><span>${legendDot('#b09cff')}MA60</span><span>${legendDot('#657794')}成交量</span></div>`;
  const periods = (d.periods || []).map((x) => `<button class="chip" data-period="${esc(x.horizon)}" style="${x.horizon === h ? 'border-color:rgba(111,231,200,.4);color:var(--mint);background:rgba(111,231,200,.07)' : ''}">${esc(x.horizon)} · ${esc(x.label)} <span class="mono">${signed(x.score, 2)}</span></button>`).join('');
  const rows = dims.map((x) => dimRow(x, needOpen && x.dimension === needOpen.dimension)).join('');
  const drivers = (p.drivers || []).map(driverItem).join('');
  const scenarios = (p.scenarios || []).map(scenarioItem).join('');
  const invalidations = (p.invalidation || []).map((x) => `<li>${esc(x)}</li>`).join('');
  const annHTML = announcements.length ? announcements.map((a) => `<div class="event">
      <span class="event-date">${esc(String(a.date || '').slice(5))}</span>
      <div class="event-body"><a class="event-title" href="${esc(a.url || '#')}" target="_blank" rel="noopener noreferrer" title="${esc(a.title || '')}">${esc(a.title || '')}</a></div>
      ${sentimentPill(a.sentiment)}
    </div>`).join('') : '<div class="event-empty">近期暂无公告记录。</div>';

  const fgrid = [
    fundCell('营收同比', signed(d3.revenue_yoy_pct, 1, '%'), `最新 ${esc(d3.report_name || '—')}`),
    fundCell('归母净利润同比', signed(d3.net_profit_yoy_pct, 1, '%'), `扣非 ${signed(d3.deducted_yoy_pct, 1, '%')}`),
    fundCell('ROE（加权）', `${fmt(d3.roe_pct, 1)}%`, '最新报告期'),
    fundCell('毛利率', `${fmt(d3.gross_margin_pct, 1)}%`, `同比 ${signed(d3.gross_margin_change_pp, 1, 'pp')}`),
    fundCell('PE TTM', `${fmt(st.pe_ttm, 1)}x`, `PB ${fmt(st.pb, 2)}x`),
    fundCell('一致 EPS 年化增速', f.eps_cagr_pct !== null && f.eps_cagr_pct !== undefined ? signed(f.eps_cagr_pct, 1, '%') : '—', f.analyst_count ? `覆盖 ${f.analyst_count} 家` : '无一致预期'),
    fundCell('目标价隐含空间', isNum(f.upside_pct) ? signed(f.upside_pct, 1, '%') : '—', f.target_price ? `目标价 ${fmt(f.target_price, 2)}` : '快照缺失'),
    fundCell('经营现金流 / 净利润', fmt(d3.cash_conversion, 2), '现金流质量代理'),
  ].join('');

  el.innerHTML = `
    <a class="back-link" href="#/overview">${icon('arrowLeft', 14)} 返回市场总览</a>
    <div class="stock-head">
      <div>
        <span class="eyebrow">${esc(st.industry)} · ${esc(st.exchange)} · ${esc(h)}</span>
        <h1>${esc(st.name)}<span class="code">${esc(st.code)}</span></h1>
        <div class="subline"><span>${esc(st.peer_group)}同业观察组</span><span class="faint">·</span><span>${periods}</span></div>
      </div>
      <div class="stock-head-right">
        <div class="price-block">
          <span class="price">¥${price(st.price)}</span> ${change(st.change_pct, 2)}
          <div class="meta">市值 ${big(st.market_cap)}　换手 ${fmt(st.turnover_pct, 2)}%　PE ${fmt(st.pe_ttm, 1)}x　PB ${fmt(st.pb, 2)}x</div>
        </div>
        <div class="stock-actions">
          <button class="btn btn-sm" type="button" data-refresh-open data-refresh-code="${esc(code)}" title="刷新这只股票，或刷新全部自选股票">刷新研判</button>
          <button class="btn btn-sm" type="button" data-add-stock>+ 添加股票</button>
          <button class="btn btn-sm btn-danger-soft" type="button" data-delete-stock data-stock-name="${esc(st.name)}">删除该股</button>
          <a class="btn btn-sm" href="#/feedback" data-feedback-target="${esc(p.prediction_id)}" data-feedback-type="prediction">${icon('feedback', 13)} 写下反馈</a>
        </div>
      </div>
    </div>

    <div class="detail-top">
      <div class="card verdict-card">
        <div class="verdict-top">
          <span class="eyebrow">COMPOSITE VIEW · ${esc(h)}</span>
          <div style="display:flex;gap:7px;flex-wrap:wrap">
            <span class="pill ${failed ? 'pill-bad' : weak ? 'pill-warn' : 'pill-good'}">回测验证 · ${esc(grade)}</span>
            <span class="chip" title="${esc(p.prediction_id)}"><span class="dot" style="background:var(--mint)"></span>${esc(p.source === 'live' ? '实时预测' : '历史回放')}</span>
          </div>
        </div>
        <div class="verdict-main">
          <div class="verdict-score ${Number(p.composite_score) < 0 ? 'neg' : ''}">${signed(p.composite_score, 2)}</div>
          <div style="min-width:0">
            <div class="verdict-label-row"><span class="verdict-label">${esc(p.label)}</span>${labelPill('') ? '' : ''}<span class="pill ${p.confidence_label === '高' ? 'pill-good' : p.confidence_label === '中' ? 'pill-blue' : 'pill-neutral'}">${esc(p.confidence_label)}置信</span></div>
            <div class="verdict-summary">${esc(p.summary || '')}</div>
          </div>
        </div>
        <div class="verdict-stats">
          <div class="verdict-stat"><label>跑赢沪深300概率</label><strong>${prob !== null ? prob.toFixed(1) + '%' : '—'}</strong><span>${p.probability_status === 'flat' ? '校准斜率为 0 · 基准率 ' + (base !== null ? base.toFixed(1) + '%' : '—') : (base !== null ? '校准基准率 ' + base.toFixed(1) + '%' : '')}</span></div>
          <div class="verdict-stat"><label>置信度</label><strong>${esc(p.confidence_label || '—')}</strong><span>数值 ${fmt(p.confidence, 2)} · 维度一致性调整</span></div>
          <div class="verdict-stat"><label>预期超额 · 50% 残差区间</label><strong style="font-size:15px">${formatRange(p.expected_low, p.expected_high)}</strong><span>中枢 ${signed(p.expected_center_pct, 1, '%')} · 相对沪深300</span></div>
          <div class="verdict-stat"><label>风险预算</label><strong>×${fmt(risk.risk_budget, 2)}</strong><span>风险等级 ${esc(risk.risk_level || '—')} · 不参与方向分</span></div>
        </div>
        <div class="verdict-foot">${p.probability_status === 'flat' ? '该期限的分数尚未通过概率校准（斜率约束为 0），概率退化为历史基准率；方向判断只作为研究线索。' : '概率为 logistic 校准后的历史估计，不是确定预测。'} 预测窗口至 <span class="mono">${esc(d.prediction_row.review_at || '—')}</span>；预测编号 <span class="mono">${esc(p.prediction_id)}</span>。</div>
      </div>
      <div class="card radar-card">
        <div class="card-head"><div><div class="card-kicker">DIMENSION SNAPSHOT</div><h2 class="card-title">多维雷达</h2><p class="card-sub">9 个方向维度的原始得分（-1 ~ +1，映射到 0–100）</p></div></div>
        <div id="stock-radar" class="radar-chart"></div>
      </div>
    </div>

    <div class="card chart-card">
      <div class="card-head">
        <div><div class="card-kicker">PRICE ACTION</div><h2 class="card-title">价格结构 · K 线</h2><p class="card-sub">前复权日线 · 近 200 个交易日 · 鼠标悬浮查看开盘 / 收盘 / 量能 / 指标</p></div>
        <div class="chart-toolbar">
          ${chartLegend}
          <div class="chart-tabs"><button class="active" data-indicator="MACD">MACD</button><button data-indicator="KDJ">KDJ</button></div>
        </div>
      </div>
      <div id="stock-kline" class="chart chart-tall"></div>
      <div class="indicator-chips">
        <span class="indicator-chip">RSI14 <b>${fmt(d1m.rsi14, 1)}</b></span>
        <span class="indicator-chip">KDJ-J <b>${fmt(d1m.kdj_j, 1)}</b></span>
        <span class="indicator-chip">MACD柱 <b>${signed(d1m.macd_hist, 3)}</b></span>
        <span class="indicator-chip">ATR <b>${fmt(d1m.atr_pct, 1)}%</b></span>
        <span class="indicator-chip">支撑 <b>${fmt(d1m.support, 2)}</b></span>
        <span class="indicator-chip">压力 <b>${fmt(d1m.resistance, 2)}</b></span>
      </div>
    </div>

    <div class="grid grid-2-1 section-gap">
      <div class="card dim-panel">
        <div class="dim-panel-head">
          <div><div class="card-kicker">DIMENSION MATRIX</div><h2 class="card-title">维度评估矩阵</h2><p class="card-sub">每个维度独立评估；点击一行展开子信号与依据。贡献 = 权重 × 得分。</p></div>
          <div class="chip"><span class="dot" style="background:var(--mint)"></span>加权求和</div>
        </div>
        ${rows}
      </div>
      <div class="stack">
        <div class="card levels-card">
          <div class="card-kicker">KEY LEVELS & RISK</div>
          <div class="levels-headline"><span class="lvl-name">关键价位</span><span class="pill ${risk.risk_level === '低' ? 'pill-good' : risk.risk_level === '高' ? 'pill-bad' : 'pill-warn'}">${esc(risk.risk_level || '—')}风险</span><span class="chip">风险预算 ×${fmt(rm.risk_budget, 2)}</span></div>
          <div class="levels-grid">
            <div class="level-box"><label>支撑位</label><strong>${fmt(levels.support, 2)}</strong><span>${esc(levels.support_label || '—')} · 向下 ${fmt(levels.support_distance_pct, 1)}%</span></div>
            <div class="level-box"><label>压力位</label><strong>${fmt(levels.resistance, 2)}</strong><span>${esc(levels.resistance_label || '—')} · 向上 ${fmt(levels.resistance_distance_pct, 1)}%</span></div>
            <div class="level-box"><label>风险收益比</label><strong>${fmt(levels.risk_reward, 2)}</strong><span>上行空间 / 下行空间</span></div>
            <div class="level-box"><label>ATR14</label><strong>${fmt(levels.atr, 2)}</strong><span>占现价 ${fmt(levels.atr_pct, 1)}%</span></div>
          </div>
          <div class="risk-lines">
            <div class="risk-line"><label>20 日年化波动</label><strong>${fmt(rm.vol20_pct, 1)}%</strong></div>
            <div class="risk-line"><label>60 日最大回撤</label><strong>${fmt(rm.max_drawdown_60d_pct, 1)}%</strong></div>
            <div class="risk-line"><label>120 日 beta</label><strong>${fmt(rm.beta_120d, 2)}</strong></div>
            <div class="risk-line"><label>20 日日均成交额</label><strong>${big(rm.avg_amount_20d)}</strong></div>
          </div>
          <p class="dim-note">${esc(risk.rationale || '风险与流动性约束维度。')}</p>
        </div>
        <div class="card pad" style="padding-top:18px;padding-bottom:16px">
          <div class="card-kicker">VALIDATION</div>
          <div class="alert ${failed ? 'alert-bad' : weak ? 'alert-warn' : 'alert-good'}" style="margin-top:6px">
            <span class="alert-icon">${icon(failed ? 'warn' : 'check', 18)}</span>
            <div><b>${esc(grade)}</b><br>${failed ? '该预测期的综合信号在历史回测中 Rank IC 为负。方向标签只作为研究线索。' : weak ? '综合信号历史 Rank IC 为正但幅度有限，仍需积累样本。' : '历史验证数据可查看回测页。'} <a class="link-btn" href="#/backtest">去回测页 →</a></div>
          </div>
        </div>
      </div>
    </div>

    <div class="grid grid-2-1 section-gap">
      <div class="card drivers-card">
        <div class="card-head"><div><div class="card-kicker">KEY INDEPENDENT VARIABLES</div><h2 class="card-title">关键自变量 · 触发器</h2><p class="card-sub">这些变量达到阈值时会改变判断。每条触发器都应在预测期结束前被判定为触发 / 未触发。</p></div></div>
        ${drivers || '<div class="event-empty">本预测没有写入触发器。</div>'}
      </div>
      <div class="card scenarios-card">
        <div class="card-header card-head" style="margin-bottom:8px"><div><div class="card-kicker">SCENARIOS</div><h2 class="card-title">情景推演</h2><p class="card-sub">概率来自历史残差分布；三项加总为 100%。</p></div></div>
        ${scenarios || '<div class="event-empty">暂无情景数据。</div>'}
        <div class="invalidation">
          <h4>失效条件</h4>
          <ul>${invalidations || '<li>暂无额外失效条件。</li>'}</ul>
        </div>
      </div>
    </div>

    <div class="grid grid-2-1 section-gap">
      <div class="card pad">
        <div class="card-head"><div><div class="card-kicker">FUNDAMENTALS & CONSENSUS</div><h2 class="card-title">财务与一致预期</h2><p class="card-sub">最新报告期的增长、盈利质量与分析师快照。预期数据无历史修订序列，权重由人工先验设定。</p></div></div>
        <div class="fund-meta"><span class="pill pill-blue">${esc(d3.report_name || '—')}</span><span class="chip">报告期 <span class="mono">${esc(d3.report_date || '—')}</span></span>${f.analyst_count ? `<span class="chip">一致预期 · ${f.analyst_count} 家机构</span>` : ''}<span class="chip">数据时点：公告日</span></div>
        <div class="fund-grid">${fgrid}</div>
        <p class="table-note">财务口径来自东方财富 F10 主要指标；一致预期为当前快照，无法检验历史修订。<a class="link-btn" href="#/dimension/D3">看 D3 技能卡 →</a></p>
      </div>
      <div class="card pad">
        <div class="card-head"><div><div class="card-kicker">EVENTS & ANNOUNCEMENTS</div><h2 class="card-title">近期公告</h2><p class="card-sub">只覆盖公告标题的规则化事件识别，未接入社交情绪。</p></div></div>
        <div class="events-list">${annHTML}</div>
      </div>
    </div>

    <p class="footer-note">以上为研究框架输出，不构成投资建议。关键价位由均线、枢轴与近期高低点计算；风险预算用于约束仓位参考，不代表个人风险承受能力。</p>
  `;

  renderRadarChart(document.getElementById('stock-radar'), dims);
  const chartEl = document.getElementById('stock-kline');
  let indicator = 'MACD';
  renderKlineChart(chartEl, d.chart, indicator, levels);

  el.querySelectorAll('[data-indicator]').forEach((btn) => {
    btn.addEventListener('click', () => {
      indicator = btn.dataset.indicator;
      el.querySelectorAll('[data-indicator]').forEach((b) => b.classList.toggle('active', b === btn));
      renderKlineChart(chartEl, d.chart, indicator, levels);
    });
  });
  el.querySelectorAll('.dim-main').forEach((row) => {
    const activate = () => row.closest('.dim-row').classList.toggle('open');
    row.addEventListener('click', activate);
    row.addEventListener('keydown', (ev) => { if (ev.key === 'Enter' || ev.key === ' ') { ev.preventDefault(); activate(); } });
  });
  el.querySelectorAll('[data-period]').forEach((btn) => {
    btn.addEventListener('click', () => window.dispatchEvent(new CustomEvent('mdw:set-horizon', { detail: btn.dataset.period })));
  });
  el.querySelector('[data-delete-stock]')?.addEventListener('click', () => requestDeleteStock(code, st.name));
}
