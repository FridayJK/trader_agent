import { apiGet } from '../api.js';
import { state, horizonInfo } from '../store.js';
import { esc, fmt, pct, signed, change } from '../utils.js';

function factorText(v) {
  if (v === null || v === undefined) return '<span class="muted">—</span>';
  const n = Number(v);
  const cls = n > 1.02 ? 'factor-up' : n < 0.98 ? 'factor-down' : '';
  return `<span class="mono ${cls}">${n.toFixed(2)}</span>`;
}

export async function render(el) {
  const h = state.horizon;
  const info = horizonInfo(h);
  let w;
  try {
    w = await apiGet('/api/weights', { horizon: h });
  } catch (e) {
    el.innerHTML = `<div class="view-error"><h2>无法加载权重快照</h2><p>${esc(e.message)}</p></div>`;
    return;
  }
  const r = w.regime || {};
  const rows = w.rows || [];
  const tableRows = rows.map((x) => `<tr style="${x.active ? '' : 'opacity:.55'}">
    <td><div class="weight-dim"><span class="dim-tag" style="--dim-color:${esc(x.color)};background:transparent;color:${esc(x.color)};border:1px solid rgba(143,177,230,.16)">${esc(x.dimension)}</span><span>${esc(x.short)}</span>${x.backtested ? '' : '<span class="faint" style="font-size:10px">· 观察</span>'}</div></td>
    <td class="mono right">${x.prior > 0 ? Math.round(x.prior * 100) + '%' : '0%'}</td>
    <td class="right">${factorText(x.performance_factor)}</td>
    <td class="right">${factorText(x.confidence_factor)}</td>
    <td class="right">${factorText(x.regime_factor)}</td>
    <td class="right">${factorText(x.feedback_factor)}</td>
    <td class="right">${factorText(x.correlation_factor)}</td>
    <td><div class="final-weight"><strong>${x.active ? (Number(x.weight_mean) * 100).toFixed(1) + '%' : '未启用'}</strong><span class="wbar"><i style="width:${Math.min(100, Number(x.weight_mean) * 100 / 34 * 100)}%;background:${esc(x.color)}"></i></span></div></td>
  </tr>`).join('');
  const feedbackCounts = w.feedback_counts || {};
  const fbEntries = Object.entries(feedbackCounts).filter(([, v]) => v > 0);
  const fbText = fbEntries.length ? fbEntries.map(([k, v]) => `${k}×${v}`).join(' · ') : '当前没有已采纳的维度级反馈，反馈因子均为 1.00。';
  const riskLevels = (w.d10_summary || {}).risk_levels || {};
  const riskLevelText = Object.entries(riskLevels).map(([k, v]) => `${k} ${v} 只`).join(' · ') || '—';
  const fmtLine = w.meta || {};
  const topWeight = rows.slice().sort((a, b) => b.weight_mean - a.weight_mean)[0];

  el.innerHTML = `
    <section class="page-head">
      <div>
        <span class="eyebrow">DYNAMIC WEIGHTS & REGIME · ${esc(info.id)}</span>
        <h1 class="page-title">权重，不是拍脑袋。</h1>
        <p class="page-sub">先验 × 历史表现 × 置信度 × 市场状态 × 已审核反馈 × 相关性折扣；归一化后再设单维上限。权重每隔预测期分别计算，并且随每只股票的置信度微调。</p>
      </div>
      <div style="text-align:right"><div class="chip"><span class="dot" style="background:var(--mint)"></span>快照日 <span class="mono">${esc(w.as_of || '—')}</span></div></div>
    </section>

    <div class="weights-layout">
      <div class="card pad">
        <div class="card-head">
          <div><div class="card-kicker">WEIGHT DECOMPOSITION</div><h2 class="card-title">当前权重拆解 · ${esc(h)}</h2><p class="card-sub">全池平均；最终权重 = 先验 × 表现 × 置信<sup>½</sup> × 状态 × 反馈 × 相关性，归一化 + 单维上限 34%。</p></div>
          <span class="chip">最高权重 ${esc(topWeight?.short || '—')} ${topWeight ? (Number(topWeight.weight_mean) * 100).toFixed(1) + '%' : '—'}</span>
        </div>
        <div class="table-wrap"><table class="data-table weight-table">
          <thead><tr><th>维度</th><th class="right">先验</th><th class="right">表现</th><th class="right">置信<sup>½</sup></th><th class="right">状态</th><th class="right">反馈</th><th class="right">相关性</th><th class="right">最终权重</th></tr></thead>
          <tbody>${tableRows}</tbody>
        </table></div>
        <div class="formula-block" style="margin-top:16px">
          <div><span class="hl">wᵢ ∝</span> priorᵢ × <span class="hl">Rᵢ</span> × Cᵢ<sup>0.5</sup> × <span class="hl">Mᵢ</span> × Fᵢ × Kᵢ</div>
          <div class="muted" style="margin-top:5px">${esc(w.formula || '')}</div>
          <div class="muted" style="margin-top:5px">表现因子：<code>${esc(fmtLine.performance_factor_definition || '')}</code></div>
        </div>
        <p class="table-note">表现因子只对已回测维度生效；未回测维度表现因子为 1.00。某维度一旦先验为 0，本预测期就不参与方向合成（例如 5D 的宏观/估值或 60D 的量能）。</p>
      </div>

      <div class="regime-side">
        <div class="card">
          <div class="card-kicker">REGIME STATE</div>
          <div style="display:flex;justify-content:space-between;align-items:flex-start;gap:10px"><div><div class="regime-label" style="font-size:26px">${esc(r.label || '—')}</div><div class="regime-note" style="margin-bottom:10px">${esc(r.note || '')}</div></div><span class="chip">状态权重</span></div>
          <div class="regime-indices" style="margin-bottom:13px"><span class="regime-index-name">沪深300</span><span class="regime-index-value">${fmt(r.benchmark_close, 2)}</span><span class="regime-deltas">${change(r.benchmark_change_pct)}<span class="muted">20日 ${signed(r.benchmark_ret20_pct, 1, '%')}</span></span></div>
          <div class="regime-grid">
            <div><label>趋势</label><strong>${esc(r.trend || '—')}</strong></div><div><label>波动状态</label><strong>${esc(r.vol || '—')}</strong></div>
            <div><label>MA20 / MA60</label><strong>${fmt(r.ma20, 0)} / ${fmt(r.ma60, 0)}</strong></div><div><label>20日年化波动</label><strong>${fmt(r.vol20_annual_pct, 1)}%</strong></div>
            <div><label>站上 MA20</label><strong>${fmt(r.breadth_above_ma20_pct, 1)}%</strong></div><div><label>波动分位</label><strong>${Math.round(Number(r.vol_percentile || 0) * 100)}%</strong></div>
          </div>
        </div>

        <div class="card">
          <div class="card-kicker">CONSTRAINT</div>
          <h2 class="card-title" style="margin-bottom:10px">D10 · 风险与流动性</h2>
          <div class="compare-grid" style="grid-template-columns:1fr 1fr">
            <div class="compare-cell"><label>平均风险预算</label><strong>×${fmt(w.d10_summary?.avg_risk_budget, 2)}</strong><span>全池平均</span></div>
            <div class="compare-cell"><label>风险分布</label><strong style="font-size:12px">${esc(riskLevelText)}</strong><span>池内分位</span></div>
          </div>
          <p class="table-note">风险约束维度不参与方向权重和得分求和，只在查看个股研判时展示风险预算参考。</p>
        </div>

        <div class="card">
          <div class="card-kicker">LEARNING INPUTS</div>
          <h2 class="card-title" style="margin-bottom:10px">反馈与平滑</h2>
          <div class="code-note"><b>已采纳反馈：</b>${esc(fbText)}<br><b>平滑：</b>${esc(w.smoothing?.note || '—')}<br><b>置信因子：</b>Cᵢ<sup>0.5</sup>，全池平均后显示。<br><b>相关性规则：</b>${esc(fmtLine.correlation_rule || '—')}</div>
        </div>
      </div>
    </div>
    <p class="footer-note">权重是根据预测期、状态与历史表现动态调整的叙事；它不承诺任何维度一定有效。每次权重快照都可以回看，后续调整会记录原因与版本。</p>
  `;
}
