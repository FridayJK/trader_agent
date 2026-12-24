import { apiGet } from '../api.js';
import { state, horizonInfo } from '../store.js';
import {
  esc, fmt, pct, price, change, labelPill, confidencePill, scoreBar, toneClass, big, confMini, signed,
} from '../utils.js';
import { renderDimContributionChart } from '../charts.js';

export async function render(el) {
  const h = state.horizon;
  const info = horizonInfo(h);
  let ov, bt = null;
  try {
    [ov, bt] = await Promise.all([
      apiGet('/api/overview', { horizon: h }),
      apiGet('/api/backtest', { horizon: h }).catch(() => null),
    ]);
  } catch (e) {
    el.innerHTML = `<div class="view-error"><h2>无法加载总览</h2><p>${esc(e.message)}</p><button class="btn" onclick="location.reload()">重试</button></div>`;
    return;
  }
  const s = ov.stats;
  const r = ov.regime || {};
  const m = ov.market || {};
  const grade = bt?.validation_grade || '—';
  const gradeTone = /未通过/.test(grade) ? 'pill-bad' : /弱/.test(grade) ? 'pill-warn' : 'pill-good';
  const baseRate = bt?.calibration?.all_params?.base_rate;
  const confidenceText = s.avg_confidence >= 0.65 ? '高' : s.avg_confidence >= 0.45 ? '中' : '低';
  const gradeAlert = /未通过/.test(grade)
    ? `<div class="alert alert-bad" style="margin-top:14px"><span class="alert-icon"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><path d="M12 3 2.5 20h19L12 3Z"/><path d="M12 9v5M12 17v.2"/></svg></span><div><b>${esc(info.label)} 模型尚未通过历史验证。</b>综合信号 Rank IC 为 ${fmt(bt?.scores?.dynamic?.rank_ic, 3)}，方向命中率 ${(Number(bt?.scores?.dynamic?.hit_rate || 0) * 100).toFixed(1)}%。请把它当作研究线索，而不是交易依据。</div></div>`
    : '';
  const labelToneCounts = s.label_counts || {};
  const rows = ov.stocks.map((x) => `
    <tr class="clickable" data-href="#/stock/${esc(x.code)}">
      <td><div class="stock-cell"><div class="stock-mark">${esc(x.code.slice(0, 3))}</div><div><div class="stock-name">${esc(x.name)}</div><div class="stock-code">${esc(x.code)} · ${esc(x.industry)}</div></div></div></td>
      <td><div class="mono" style="font-size:12px">${price(x.price)}</div><div>${change(x.change_pct)}</div></td>
      <td>${scoreBar(x.composite)}</td>
      <td>${labelPill(x.label)}</td>
      <td class="mono">${x.probability !== null ? (Number(x.probability) * 100).toFixed(1) + '%' : '—'}</td>
      <td>${confMini(x.confidence)}</td>
    </tr>`).join('');
  const recentRows = (ov.recent || []).slice(0, 8).map((p) => {
    const o = p.outcome;
    let result = '<span class="muted">观察中</span>';
    if (o) {
      const v = Number(o.excess_return || 0) * 100;
      result = `<span class="outcome ${v >= 0 ? 'pos' : 'neg'}"><span>${v >= 0 ? '+' : ''}${v.toFixed(2)}% <small>${o.hit ? '命中' : '未中'}</small></span></span>`;
    }
    const src = p.source === 'replay' ? '<span class="pill pill-neutral">回放</span>' : '<span class="pill pill-blue">实时</span>';
    return `<tr class="clickable" data-pred="${esc(p.id)}">
      <td class="mono small">${esc(String(p.as_of || '').slice(5))}</td>
      <td><span class="stock-name">${esc(p.name || '—')}</span> <span class="stock-code">${esc(p.code)}</span></td>
      <td class="mono small">${esc(p.horizon)}</td>
      <td>${labelPill(p.label)}</td>
      <td class="mono">${signed(p.composite, 2)}</td>
      <td>${result}</td>
      <td>${src}</td>
    </tr>`;
  }).join('');
  el.innerHTML = `
    <section class="page-head">
      <div>
        <span class="eyebrow">RESEARCH OVERVIEW · ${esc(info.id)}</span>
        <h1 class="page-title">今天，先看全局。</h1>
        <p class="page-sub">把自选池里的 ${s.n_stocks} 只 A 股，拆成 10 个独立维度来评估。每个判断都带着概率、关键自变量与失效条件，也会被后验结果检验。</p>
      </div>
      <div style="text-align:right">
        <div class="chip"><span class="dot" style="background:var(--mint)"></span>数据截至 <span class="mono">${esc(ov.as_of)}</span> 收盘</div>
        <div class="hero-aside-note"><span class="pill ${gradeTone}">历史验证 · ${esc(grade)}</span></div>
        <div class="page-head-actions">
          <button class="btn btn-sm" type="button" data-refresh-open title="刷新全部，或只刷新一只自选股票">刷新研判</button>
          <button class="btn btn-sm" type="button" data-add-stock>+ 添加自选股</button>
        </div>
      </div>
    </section>

    <div class="kpi-grid">
      <div class="kpi-card">
        <div class="kpi-label">覆盖标的</div>
        <div class="kpi-value">${s.n_stocks}<span class="small">只</span></div>
        <div class="kpi-sub"><b>A 股核心观察池</b> · 3 个预测期</div>
      </div>
      <div class="kpi-card">
        <div class="kpi-label">偏多 / 偏空 · ${esc(info.label)}</div>
        <div class="kpi-value"><span class="pos">${s.bullish}</span><span class="small">/</span><span class="neg">${s.bearish}</span></div>
        <div class="kpi-sub">中性 <b>${s.neutral}</b> 只 · 弱势 ${labelToneCounts['偏空'] || 0} 只</div>
      </div>
      <div class="kpi-card">
        <div class="kpi-label">平均置信度</div>
        <div class="kpi-value">${(Number(s.avg_confidence || 0) * 100).toFixed(0)}<span class="small">% · ${confidenceText}</span></div>
        <div class="kpi-sub">综合维度一致性与数据质量，<b>不是胜率</b></div>
      </div>
      <div class="kpi-card">
        <div class="kpi-label">跑赢沪深300概率 · 中位</div>
        <div class="kpi-value">${s.median_probability !== null ? (Number(s.median_probability) * 100).toFixed(1) : '—'}<span class="small">%</span></div>
        <div class="kpi-sub">校准基准率 <b>${baseRate !== undefined ? (Number(baseRate) * 100).toFixed(1) + '%' : '—'}</b> · 历史区间</div>
      </div>
    </div>

    <div class="overview-layout">
      <div class="card ranking-card">
        <div class="card-head">
          <div><div class="card-kicker">COMPOSITE RANKING</div><h2 class="card-title">综合研判榜</h2><p class="card-sub">${esc(info.label)} ${esc(info.name)} · ${esc(info.hint)} · 按综合得分从高到低</p></div>
          <div class="chip"><span class="dot" style="background:var(--blue)"></span>动态权重合成</div>
        </div>
        <div class="table-wrap">
          <table class="data-table ranking-table">
            <thead><tr><th>标的</th><th>价格 / 涨跌</th><th>综合分</th><th>判断</th><th>跑赢概率</th><th>置信度</th></tr></thead>
            <tbody>${rows || '<tr><td colspan="6" class="empty-state">暂无数据</td></tr>'}</tbody>
          </table>
        </div>
      </div>

      <div class="overview-side">
        <div class="card regime-card">
          <div class="card-kicker">MARKET REGIME</div>
          <div style="display:flex;align-items:flex-start;justify-content:space-between;gap:10px"><div class="regime-label">${esc(r.label || '—')}</div><span class="chip"><span class="dot" style="background:var(--blue)"></span>状态权重</span></div>
          <p class="regime-note">市场状态只做权重微调，不单独构成方向信号。</p>
          <div class="regime-indices">
            <span class="regime-index-name">${esc(m.name || '沪深300')}</span>
            <span class="regime-index-value">${fmt(m.close, 2)}</span>
            <span class="regime-deltas">${change(m.change_pct)}<span class="muted">20日 ${signed(m.ret20_pct, 1, '%')}</span></span>
          </div>
          <div class="regime-grid">
            <div><label>趋势</label><strong>${esc(r.trend || '—')}</strong></div>
            <div><label>波动状态</label><strong>${esc(r.vol || '—')}</strong></div>
            <div><label>20日年化波动</label><strong>${fmt(r.vol20_annual_pct, 1)}%</strong></div>
            <div><label>MA60 斜率 · 20日</label><strong>${signed(r.ma60_slope_20d_pct, 1, '%')}</strong></div>
            <div><label>站上 MA20</label><strong>${fmt(r.breadth_above_ma20_pct, 1)}%</strong></div>
            <div><label>自选池风险预算</label><strong>×${fmt(ov.weight_snapshot?.d10_summary?.avg_risk_budget, 2)}</strong></div>
          </div>
        </div>
        <div class="card dim-bars-card">
          <div class="card-head">
            <div><div class="card-kicker">DIMENSION CONTRIBUTION</div><h2 class="card-title">维度平均贡献</h2><p class="card-sub">全池平均 · 正贡献 / 负贡献</p></div>
          </div>
          <div id="overview-dim-chart" class="dim-bars"></div>
          <div class="mini-legend"><span><i style="background:var(--mint)"></i>正贡献</span><span><i style="background:var(--coral)"></i>负贡献</span><span class="muted">柱长 = 平均 wᵢ·sᵢ</span></div>
          ${gradeAlert}
        </div>
      </div>
    </div>

    <div class="card pad recent-card">
      <div class="card-head">
        <div><div class="card-kicker">PREDICTION LEDGER</div><h2 class="card-title">近期预测台账</h2><p class="card-sub">实时预测 + 历史回放样本。每一条都可以点开查看维度拆解与触发器。</p></div>
        <a class="btn btn-sm" href="#/ledger">查看全部 ${s.open_predictions + s.closed_predictions} 条 →</a>
      </div>
      <div class="table-wrap">
        <table class="data-table">
          <thead><tr><th>日期</th><th>标的</th><th>期限</th><th>判断</th><th>综合分</th><th>实际超额 / 状态</th><th>来源</th></tr></thead>
          <tbody>${recentRows || '<tr><td colspan="7" class="empty-state">暂无预测记录</td></tr>'}</tbody>
        </table>
      </div>
    </div>
    <p class="footer-note">研究框架输出，不构成投资建议。概率与区间为历史校准结果，回测不代表未来。数据源：腾讯财经 / 新浪财经 / 东方财富公开数据；政策事件表附来源链接。</p>
  `;

  const chartEl = document.getElementById('overview-dim-chart');
  if (chartEl) renderDimContributionChart(chartEl, ov.dimension_summary || []);
}
