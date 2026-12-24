import { apiGet } from '../api.js';
import { state, horizonInfo } from '../store.js';
import { esc, fmt, signed, pct } from '../utils.js';
import { icon } from '../icons.js';

function validationTable(byH, currentH) {
  const keys = Object.keys(byH || {});
  if (!keys.length) {
    return `<div class="alert alert-warn"><span class="alert-icon">${icon('info', 18)}</span><div><b>观察期 · 未纳入回测。</b>当前版本没有足够长的点时历史或权威数据，因此该维度保留先验权重与较低置信度，等待后续补齐。</div></div>`;
  }
  const rows = keys.map((h) => {
    const m = byH[h]; if (!m) return '';
    return `<tr style="${h === currentH ? 'background:rgba(111,231,200,.04)' : ''}">
      <td>${esc(h)}${h === currentH ? ' <span class="pill pill-blue">当前</span>' : ''}</td>
      <td class="mono right">${m.n_samples ?? '—'}</td>
      <td class="mono right ${m.hit_rate >= 0.5 ? 'pos' : 'neg'}">${m.hit_rate !== null ? (m.hit_rate * 100).toFixed(1) + '%' : '—'}</td>
      <td class="mono right ${m.rank_ic >= 0 ? 'pos' : 'neg'}">${signed(m.rank_ic, 3)}</td>
      <td class="mono right">${fmt(m.icir, 2)}</td>
      <td class="mono right">${m.ic_positive_ratio !== null ? (m.ic_positive_ratio * 100).toFixed(0) + '%' : '—'}</td>
    </tr>`;
  }).join('');
  return `<div class="table-wrap"><table class="data-table">
    <thead><tr><th>预测期</th><th class="right">样本数</th><th class="right">方向命中率</th><th class="right">Rank IC</th><th class="right">ICIR</th><th class="right">IC &gt; 0 占比</th></tr></thead>
    <tbody>${rows}</tbody>
  </table></div>
  <p class="table-note">样本为按预测期步进采样的横截面；表现只代表历史，不代表未来。未回测的维度不会因为样本少而获得虚高权重。</p>`;
}

export async function render(el, dimId) {
  const h = state.horizon;
  let d;
  try {
    d = await apiGet(`/api/dimensions/${dimId}`, { horizon: h });
  } catch (e) {
    el.innerHTML = `<div class="view-error"><h2>无法加载技能卡</h2><p>${esc(e.message)}</p><a class="btn" href="#/dimensions">返回维度库</a></div>`;
    return;
  }
  const c = d.card || {};
  const m = d.meta || {};
  const cur = d.current || {};
  const w = cur.weight || {};
  const subRows = (c.sub_signals || []).map((s) => `<tr>
    <td style="font-weight:600">${esc(s.name)}</td>
    <td><span class="mono">${Math.round(Number(s.weight) * 100)}%</span><span class="weightbar"><i style="width:${Math.round(Number(s.weight) * 100)}%"></i></span></td>
    <td style="color:var(--text-2);line-height:1.65">${esc(s.rule)}</td>
  </tr>`).join('');
  const inputs = (c.data_inputs || []).map((x) => `<span class="data-input-chip">${esc(x)}</span>`).join('');
  const failures = (c.failure_modes || []).map((x) => `<li>${esc(x)}</li>`).join('');
  const lessons = (c.lessons || []).map((x) => `<li>${esc(x)}</li>`).join('');
  const logs = (c.change_log || []).map((x) => `<div style="display:flex;gap:10px;padding:7px 0;border-top:1px solid var(--line-soft)"><span class="pill pill-neutral">${esc(x.version)}</span><span style="color:var(--text-3);font-size:12px;flex:1">${esc(x.note)}</span><span class="mono" style="font-size:10px;color:var(--text-4)">${esc(String(x.date).slice(0, 10))}</span></div>`).join('');

  el.innerHTML = `
    <a class="back-link" href="#/dimensions">${icon('arrowLeft', 14)} 返回维度库</a>
    <div class="skill-hero" style="--dim-color:${esc(c.color || m.color || '#6fe7c8')}">
      <div>
        <span class="eyebrow" style="color:${esc(c.color || m.color || '#6fe7c8')}">SKILL CARD · ${esc(dimId)}</span>
        <h1><span style="color:${esc(c.color || m.color || '#6fe7c8')}">${esc(dimId)}</span>　${esc(c.name || m.name || '')}</h1>
        <p class="page-sub">${esc(c.question || m.question || '')}</p>
        <div class="skill-badges" style="margin-top:14px">
          <span class="pill pill-good">${esc(c.version || 'v0.1.0')}</span>
          <span class="pill ${c.status && c.status.includes('已回测') ? 'pill-good' : 'pill-warn'}">${esc(c.status || '观察中')}</span>
          <span class="chip">${esc(c.frequency || m.frequency || '—')} · ${esc(c.frequency_code || m.freq_code || '—')}</span>
          <span class="chip">主要预测期 ${esc(c.horizon_focus || m.horizon_focus || '—')}</span>
          <span class="chip">更新至 ${esc(c.updated_at || '—')}</span>
        </div>
      </div>
      <div style="display:flex;gap:8px;flex-wrap:wrap"><a class="btn btn-sm" href="#/backtest">查看回测 →</a><a class="btn btn-sm" href="#/weights">当前权重 →</a></div>
    </div>

    <div class="kpi-grid">
      <div class="kpi-card"><div class="kpi-label">池内平均分 · ${esc(horizonInfo(h).label)}</div><div class="kpi-value ${Number(cur.avg_score) >= 0 ? 'pos' : 'neg'}">${signed(cur.avg_score, 2)}<span class="small">/ ±1</span></div><div class="kpi-sub">${esc(c.name || '')} 的最新截面对比</div></div>
      <div class="kpi-card"><div class="kpi-label">平均置信度</div><div class="kpi-value">${(Number(cur.avg_confidence) * 100).toFixed(0)}<span class="small">%</span></div><div class="kpi-sub">数据覆盖 × 新鲜度 × 子信号一致性</div></div>
      <div class="kpi-card"><div class="kpi-label">当前平均权重 · ${esc(h)}</div><div class="kpi-value">${w.weight_mean !== undefined ? (Number(w.weight_mean) * 100).toFixed(1) : '—'}<span class="small">%</span></div><div class="kpi-sub">区间 ${w.weight_min !== undefined ? (Number(w.weight_min) * 100).toFixed(1) + '% ~ ' + (Number(w.weight_max) * 100).toFixed(1) + '%' : '—'} · 先验 ${w.prior !== undefined ? Math.round(Number(w.prior) * 100) + '%' : '—'}</div></div>
      <div class="kpi-card"><div class="kpi-label">子信号数量</div><div class="kpi-value">${(c.sub_signals || []).length}<span class="small">个</span></div><div class="kpi-sub">独立打分 → 归一化 → 维度聚合</div></div>
    </div>

    <div class="skill-grid">
      <div class="stack">
        <div class="card pad">
          <div class="card-kicker">WHAT IT ASKS</div>
          <h2 class="card-title" style="font-size:19px;line-height:1.4">${esc(c.question || m.question || '')}</h2>
          <p style="color:var(--text-2);font-size:13px;line-height:1.8;margin:10px 0 0">${esc(c.definition || m.description || '')}</p>
        </div>
        <div class="card pad">
          <div class="card-head"><div><div class="card-kicker">SUB-SIGNALS & RULES</div><h2 class="card-title">子信号与规则</h2><p class="card-sub">每个子信号独立打分并披露证据；权重是该维度内部的权重。</p></div></div>
          <div class="table-wrap"><table class="data-table subsignal-table">
            <thead><tr><th>子信号</th><th>内部权重</th><th>规则 / 阈值</th></tr></thead>
            <tbody>${subRows || '<tr><td colspan="3" class="empty-state">暂无子信号配置</td></tr>'}</tbody>
          </table></div>
        </div>
        <div class="card pad">
          <div class="card-head"><div><div class="card-kicker">VALIDATION</div><h2 class="card-title">回测验证 · 分预测期</h2><p class="card-sub">只在该维度的点时历史足够长时才有结果。</p></div></div>
          ${validationTable(c.validation_by_horizon, h)}
        </div>
      </div>
      <div class="stack">
        <div class="card pad">
          <div class="card-kicker">DATA INPUTS</div>
          <h2 class="card-title" style="margin-bottom:12px">数据输入</h2>
          <div class="chip-list">${inputs || '<span class="muted">—</span>'}</div>
          <p class="table-note">所有输入都按 available_time 进入评分；低频数据随新鲜度衰减置信度。</p>
        </div>
        <div class="card pad">
          <div class="card-kicker">FAILURE MODES</div>
          <h2 class="card-title" style="margin-bottom:10px">已知失效场景</h2>
          <ul class="check-list">${failures || '<li>待积累。</li>'}</ul>
        </div>
        <div class="card pad">
          <div class="card-kicker">LESSONS</div>
          <h2 class="card-title" style="margin-bottom:10px">经验与待验证教训</h2>
          <ul class="check-list">${lessons || '<li>暂无人工反馈。</li>'}</ul>
        </div>
        <div class="card pad">
          <div class="card-kicker">CHANGE LOG</div>
          <h2 class="card-title" style="margin-bottom:8px">版本记录</h2>
          ${logs || '<p class="muted">暂无记录</p>'}
          <p class="table-note">${esc(c.source_note || '')}</p>
        </div>
      </div>
    </div>
    <p class="footer-note">技能卡由当前引擎配置与回测结果自动生成；后续每次阈值/权重调整都应保留旧版本并写明原因。</p>
  `;
}
