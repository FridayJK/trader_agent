import { apiGet } from '../api.js';
import { state, horizonInfo } from '../store.js';
import { esc, fmt, pct, signed, scoreBar } from '../utils.js';

export async function render(el) {
  const h = state.horizon;
  const info = horizonInfo(h);
  let data;
  try {
    data = await apiGet('/api/dimensions', { horizon: h });
  } catch (e) {
    el.innerHTML = `<div class="view-error"><h2>无法加载维度库</h2><p>${esc(e.message)}</p></div>`;
    return;
  }
  const dims = data.dimensions || [];
  const backtested = dims.filter((d) => d.backtested).length;
  const constraint = dims.filter((d) => d.kind === 'constraint').length;
  const observing = dims.length - backtested - constraint;
  const cards = dims.map((d) => {
    const active = d.weight_active;
    return `<a class="card card-hover dim-card" href="#/dimension/${esc(d.id)}" style="--dim-color:${esc(d.color)};display:block">
      <div class="dim-card-top">
        <span class="dim-tag" style="--dim-color:${esc(d.color)}">${esc(d.id)}</span>
        <span class="chip"><span class="dot" style="background:${esc(d.color)}"></span>${esc(d.freq_code)} · ${esc(d.frequency)}</span>
      </div>
      <h2 class="dim-card-title">${esc(d.name)}</h2>
      <p class="dim-card-desc">${esc(d.description)}</p>
      <div class="dim-card-stats">
        <div><label>池内平均分</label><strong class="${Number(d.avg_score) >= 0 ? 'pos' : 'neg'}">${signed(d.avg_score, 2)}</strong></div>
        <div><label>平均置信</label><strong>${(Number(d.avg_confidence) * 100).toFixed(0)}%</strong></div>
        <div><label>${d.kind === 'constraint' ? '约束' : '平均权重'}</label><strong>${active && d.kind !== 'constraint' ? pct(Number(d.weight_mean) * 100, 0, false) : d.kind === 'constraint' ? '约束' : '未启用'}</strong></div>
      </div>
      <div class="dim-card-foot"><span class="pill ${d.backtested ? 'pill-good' : d.kind === 'constraint' ? 'pill-purple' : 'pill-neutral'}">${esc(d.status)}</span><span>${esc(d.version)} · ${d.sub_signal_count} 个子信号　查看 →</span></div>
    </a>`;
  }).join('');

  el.innerHTML = `
    <section class="page-head">
      <div>
        <span class="eyebrow">DIMENSION LIBRARY · ${esc(info.id)}</span>
        <h1 class="page-title">十个视角，各自积累经验。</h1>
        <p class="page-sub">每个维度独立打分、独立置信、独立回测；维度之间不是互相“投票”，而是按预测期、状态与历史表现动态分配话语权。点击任意维度查看技能卡与当前用法。</p>
      </div>
      <div style="text-align:right"><div class="chip"><span class="dot" style="background:var(--mint)"></span>${dims.length} 个维度 · 10 个 = 9 方向 + 1 约束</div></div>
    </section>
    <div class="kpi-grid">
      <div class="kpi-card"><div class="kpi-label">方向维度</div><div class="kpi-value">${dims.filter((d) => d.kind === 'direction').length}<span class="small">个</span></div><div class="kpi-sub">各自独立输出 score / confidence</div></div>
      <div class="kpi-card"><div class="kpi-label">已回测</div><div class="kpi-value">${backtested}<span class="small">个</span></div><div class="kpi-sub">D1 / D2 / D6 / D7 · 有足够点时历史</div></div>
      <div class="kpi-card"><div class="kpi-label">观察期</div><div class="kpi-value">${observing}<span class="small">个</span></div><div class="kpi-sub">先保留先验权重，等数据与样本</div></div>
      <div class="kpi-card"><div class="kpi-label">风险约束</div><div class="kpi-value">${constraint}<span class="small">个</span></div><div class="kpi-sub">D10 只约束风险预算，不参与方向</div></div>
    </div>
    <div class="dimensions-grid">${cards}</div>
    <p class="footer-note">技能卡记录每个维度的定义、公式、阈值、失败模式与验证结果。维度权重不是固定值：它随预测期、市场状态、置信度、历史表现和经过审核的反馈而变化。未回测的维度仍可参与当期评分，但置信度与权重先验更保守。</p>
  `;
}
