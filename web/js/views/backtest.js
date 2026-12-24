import { apiGet } from '../api.js';
import { state, horizonInfo } from '../store.js';
import { esc, fmt, signed, pct } from '../utils.js';
import { icon } from '../icons.js';
import { renderEquityCurveChart, renderCalibrationChart } from '../charts.js';

function metricCard(label, value, sub, cls = '') {
  return `<div class="metric-card"><div class="metric-label">${esc(label)}</div><div class="metric-value ${cls}">${value}</div><div class="metric-sub">${sub}</div></div>`;
}

function signCls(v) { return Number(v) >= 0 ? 'pos' : 'neg'; }

export async function render(el) {
  const h = state.horizon;
  const info = horizonInfo(h);
  let bt;
  try {
    bt = await apiGet('/api/backtest', { horizon: h });
  } catch (e) {
    el.innerHTML = `<div class="view-error"><h2>无法加载回测结果</h2><p>${esc(e.message)}</p></div>`;
    return;
  }
  if (bt.error) {
    el.innerHTML = `<div class="view-error"><h2>该预测期暂无回测</h2><p>${esc(bt.error)}</p></div>`;
    return;
  }
  const dyn = bt.scores?.dynamic || {};
  const sta = bt.scores?.static || {};
  const dimMetrics = bt.scores?.dimension_metrics || {};
  const oos = bt.oos || {};
  const grade = bt.validation_grade || '—';
  const failed = /未通过/.test(grade);
  const alertCls = failed ? 'alert-bad' : /弱/.test(grade) ? 'alert-warn' : 'alert-good';
  const alertText = failed
    ? `该期限的综合信号在历史回测中 Rank IC 为 <b>${fmt(dyn.rank_ic, 3)}</b>、方向命中率 <b>${(Number(dyn.hit_rate || 0) * 100).toFixed(1)}%</b>，尚未通过验证。价格 / 行业 / 资金 / 量能四个维度的组合在这段样本里没有稳定的排序能力。请把结果当作研究线索，不应单独用于交易。`
    : /弱/.test(grade)
      ? `该期限综合信号的历史 Rank IC 为 <b>${fmt(dyn.rank_ic, 3)}</b>，方向命中率 <b>${(Number(dyn.hit_rate || 0) * 100).toFixed(1)}%</b>。方向略偏正，但幅度有限且样本仍小，需要继续积累。`
      : `该期限综合信号的历史表现见下方指标。回测不能保证未来，尤其要留意样本量、交易成本与市场状态变化。`;
  const eq = bt.equity_curve || [];
  const eqSummary = bt.equity_summary || {};
  const finals = [
    ['动态权重', eqSummary.dynamic_final, '#5ae3c0'],
    ['先验权重', eqSummary.static_final, '#6ea8ff'],
    ['沪深300', eqSummary.benchmark_final, '#8196b5'],
  ].map(([nm, v, c]) => v !== undefined ? `<span><i style="background:${c}"></i>${nm} ${((Number(v) - 1) * 100).toFixed(1)}%</span>` : '').join('');
  const allDims = state.meta?.dimensions || [];
  const dimensionRows = allDims.filter((d) => d.kind === 'direction').map((d) => {
    const m = dimMetrics[d.id];
    if (!m) {
      return `<tr><td><span class="dim-tag" style="--dim-color:${esc(d.color)}">${esc(d.id)}</span> <span style="margin-left:6px">${esc(d.name)}</span></td><td class="right muted">—</td><td class="right muted">—</td><td class="right muted">—</td><td class="right muted">—</td><td class="right"><span class="pill pill-neutral">未纳入回测</span></td></tr>`;
    }
    return `<tr>
      <td><span class="dim-tag" style="--dim-color:${esc(d.color)}">${esc(d.id)}</span> <span style="margin-left:6px">${esc(d.name)}</span></td>
      <td class="mono right">${m.n_samples ?? '—'}</td>
      <td class="mono right ${signCls((m.hit_rate || 0) - 0.5)}">${m.hit_rate !== null ? (m.hit_rate * 100).toFixed(1) + '%' : '—'}</td>
      <td class="mono right ${signCls(m.rank_ic)}">${signed(m.rank_ic, 3)}</td>
      <td class="mono right">${fmt(m.icir, 2)}</td>
      <td class="mono right">${m.ic_positive_ratio !== null ? (m.ic_positive_ratio * 100).toFixed(0) + '%' : '—'}</td>
      <td><span class="pill pill-good">已回测</span></td>
    </tr>`;
  }).join('');
  const staticDynRows = [
    ['方向命中率', dyn.hit_rate !== null && dyn.hit_rate !== undefined ? (dyn.hit_rate * 100).toFixed(1) + '%' : '—', sta.hit_rate !== null && sta.hit_rate !== undefined ? (sta.hit_rate * 100).toFixed(1) + '%' : '—'],
    ['平均 Rank IC', signed(dyn.rank_ic, 3), signed(sta.rank_ic, 3)],
    ['ICIR', fmt(dyn.icir, 2), fmt(sta.icir, 2)],
    ['平均超额收益', signed(dyn.mean_excess_pct, 2, '%'), signed(sta.mean_excess_pct, 2, '%')],
    ['样本数', dyn.n_samples ?? '—', sta.n_samples ?? '—'],
  ].map(([label, a, b]) => `<tr><td>${label}</td><td class="mono right">${a}</td><td class="mono right">${b}</td></tr>`).join('');
  const notes = (bt.notes || []).map((n) => `<li>${esc(n)}</li>`).join('');
  const calibBins = bt.calibration?.bins || [];
  const calibHtml = calibBins.length ? `<div id="bt-calib-chart" class="chart chart-medium"></div><p class="table-note">按预测概率分箱后的实际跑赢比例；理想情况下点落在对角线上。Brier 越低越好，Skill 为正表示优于基准率。</p>` : `<div class="empty-state"><div class="empty-mark">◌</div><b>暂无足够样本做分箱校准</b></div>`;

  el.innerHTML = `
    <section class="page-head">
      <div>
        <span class="eyebrow">BACKTEST & CALIBRATION · ${esc(info.id)}</span>
        <h1 class="page-title">不看过往，怎么知道有没有用。</h1>
        <p class="page-sub">用真实的未来 H 日收益检验历史判断。每一次采样只用当时可得的点时数据；先验权重和动态权重分开回测；概率校准使用前 60% 日期训练、后 40% 日期留出。</p>
      </div>
      <div style="text-align:right"><div class="chip"><span class="dot" style="background:${failed ? 'var(--coral)' : 'var(--amber)'}"></span>验证等级 <b style="margin-left:4px">${esc(grade)}</b></div></div>
    </section>

    <div class="alert ${alertCls}" style="margin-bottom:18px"><span class="alert-icon">${icon(failed ? 'warn' : /弱/.test(grade) ? 'info' : 'check', 18)}</span><div>${alertText} <a class="link-btn" href="#/dimensions">查看各维度技能卡 →</a></div></div>

    <div class="metric-grid">
      ${metricCard('平均 Rank IC', signed(dyn.rank_ic, 3), `评估 ${esc(bt.sample.date_start)} → ${esc(bt.sample.date_end)}`, signCls(dyn.rank_ic))}
      ${metricCard('方向命中率', dyn.hit_rate !== null ? (Number(dyn.hit_rate) * 100).toFixed(1) + '%' : '—', `值 >50% 才优于抛硬币 · n=${dyn.n_samples ?? '—'}`, signCls((dyn.hit_rate || 0) - 0.5))}
      ${metricCard('ICIR', fmt(dyn.icir, 2), `IC 均值 / IC 标准差 · ${dyn.n_dates ?? '—'} 个评估日`)}
      ${metricCard('Brier · 留出', oos.brier !== null && oos.brier !== undefined ? fmt(oos.brier, 3) : '—', `基准 ${fmt(oos.brier_baseline, 3)} · Skill ${oos.brier_skill !== null && oos.brier_skill !== undefined ? signed(oos.brier_skill, 3) : '—'}`, signCls(oos.brier_skill))}
      ${metricCard('样本数', dyn.n_samples ?? '—', `${bt.sample.n_dates} 个评估日 · 每日横截面 ${Math.round((dyn.n_samples || 0) / Math.max(1, bt.sample.n_dates))} 只`)}
    </div>

    <div class="grid grid-2-1">
      <div class="card chart-card">
        <div class="card-head">
          <div><div class="card-kicker">TOP 3 EQUAL-WEIGHT · NON-OVERLAPPING</div><h2 class="card-title">Top 3 组合 · 历史回放</h2><p class="card-sub">按综合分选前三，等权持有 H 日，非重叠调仓；起点净值 = 1.00。未扣交易成本。</p></div>
          <div class="chart-legend">${finals}</div>
        </div>
        <div id="bt-equity-chart" class="chart chart-medium"></div>
        <p class="table-note">曲线仅用于观察信号是否有经济意义，不是可交易业绩；调仓日为每 H 个交易日一次，和上方“逐日横截面”的指标样本并不完全相同。</p>
      </div>
      <div class="card chart-card">
        <div class="card-head"><div><div class="card-kicker">PROBABILITY CALIBRATION</div><h2 class="card-title">概率校准</h2><p class="card-sub">留出期 ${esc(oos.start)} → ${esc(oos.end)} · n=${oos.n_samples ?? '—'}</p></div></div>
        ${calibHtml}
      </div>
    </div>

    <div class="grid grid-2-1 section-gap">
      <div class="card pad">
        <div class="card-head"><div><div class="card-kicker">PRIOR VS DYNAMIC</div><h2 class="card-title">先验权重 vs 动态权重</h2><p class="card-sub">动态权重只使用当时已经到期、已知结果的历史样本估计维度表现；它是正式权重的简化版。</p></div></div>
        <div class="table-wrap"><table class="data-table">
          <thead><tr><th>指标</th><th class="right">动态权重</th><th class="right">先验权重</th></tr></thead>
          <tbody>${staticDynRows}</tbody>
        </table></div>
        <p class="table-note">如果动态权重没有稳定优于先验，就不应假设“调参”一定带来增量；下一轮应优先增加有效样本与改进维度设计。</p>
      </div>
      <div class="card pad">
        <div class="card-kicker">SAMPLE WINDOW</div>
        <h2 class="card-title" style="margin-bottom:12px">评估窗口</h2>
        <div class="kv-grid">
          <div class="kv"><label>评估起点</label><strong>${esc(bt.sample.date_start)}</strong></div>
          <div class="kv"><label>评估终点</label><strong>${esc(bt.sample.date_end)}</strong></div>
          <div class="kv"><label>训练 / 校准日期</label><strong>${esc((bt.test_dates?.train || []).join(' → ') || '—')}</strong></div>
          <div class="kv"><label>留出日期</label><strong>${esc((bt.test_dates?.holdout || []).join(' → ') || '—')}</strong></div>
          <div class="kv"><label>预测期</label><strong>${esc(bt.horizon)} · ${esc(bt.days)} 个交易日</strong></div>
          <div class="kv"><label>采样步长</label><strong>${bt.step_days} 个交易日</strong></div>
        </div>
        <p class="table-note">回测数据窗口不足两年，仅包含 16 只股票；结论对样本很敏感，请以“尚未验证”的心态看待。</p>
      </div>
    </div>

    <div class="card pad section-gap">
      <div class="card-head"><div><div class="card-kicker">DIMENSION ATTRIBUTION</div><h2 class="card-title">分维度评估</h2><p class="card-sub">在本回测的采样区间内，各维度单独对 H 日超额收益的排序能力。</p></div><span class="chip">已回测 4 / 9 方向维度</span></div>
      <div class="table-wrap"><table class="data-table">
        <thead><tr><th>维度</th><th class="right">样本数</th><th class="right">命中率</th><th class="right">Rank IC</th><th class="right">ICIR</th><th class="right">IC &gt; 0 占比</th><th>状态</th></tr></thead>
        <tbody>${dimensionRows}</tbody>
      </table></div>
      <p class="table-note">D3 财务、D4 宏观、D5 政策、D8 估值、D9 事件尚未纳入本版回测；不是它们无效，而是还没有足够长的、口径一致的点时历史。它们当前以较低置信度和人工先验权重参与，属于观察期。</p>
    </div>

    <div class="grid grid-2-1 section-gap">
      <div class="card pad">
        <div class="card-kicker">PROTOCOL</div>
        <h2 class="card-title" style="margin-bottom:10px">回测协议与已知限制</h2>
        <ul class="check-list">${notes}</ul>
        <ul class="check-list" style="margin-top:9px">
          <li>每个采样日只用 <code>≤ date</code> 的行情、资金与行业数据计算分数，未来 H 日收益只用于标签。</li>
          <li>动态权重只使用 <code>date_idx + H ≤ 当前</code> 的已到期样本，避免知道未来结果。</li>
          <li>回测覆盖 D1 / D2 / D6 / D7；没有做交易成本、涨跌停与停牌约束的完整组合仿真。</li>
        </ul>
      </div>
      <div class="card pad">
        <div class="card-kicker">HOW TO READ</div>
        <h2 class="card-title" style="margin-bottom:10px">这几个数字怎么读</h2>
        <ul class="check-list">
          <li><b>Rank IC</b>：综合分排名与未来超额收益排名的相关性；0 附近等于没有排序能力。</li>
          <li><b>方向命中率</b>：分数符号与超额收益符号一致的比例；随机基准约 50%。</li>
          <li><b>Brier</b>：概率预测的均方误差，越低越好；要和基准率比，而不是只看绝对值。</li>
          <li><b>ICIR</b>：IC 的稳定性，越大越稳定；样本少时很容易被单个时期主导。</li>
        </ul>
      </div>
    </div>
    <p class="footer-note">回测版本 ${esc(bt.model_version || '—')} · 构建时间 ${esc(bt.created_at || '—')} · 回测不代表未来，不构成投资建议。</p>
  `;

  if (eq.length) {
    renderEquityCurveChart(document.getElementById('bt-equity-chart'), eq);
  } else {
    document.getElementById('bt-equity-chart').innerHTML = '<div class="empty-state">暂无组合回放数据</div>';
  }
  if (calibBins.length) renderCalibrationChart(document.getElementById('bt-calib-chart'), calibBins);
}
