import { apiGet } from '../api.js';
import { state } from '../store.js';
import { esc, fmt, pct, signed, labelPill, confidencePill } from '../utils.js';

let escHandler = null;

export function closePredictionDrawer() {
  const root = document.getElementById('drawer-root');
  if (!root) return;
  root.querySelector('.drawer-backdrop')?.classList.remove('open');
  root.querySelector('.drawer')?.classList.remove('open');
  document.body.classList.remove('no-scroll');
  window.setTimeout(() => { if (!root.querySelector('.drawer.open')) root.innerHTML = ''; }, 260);
  if (escHandler) { window.removeEventListener('keydown', escHandler); escHandler = null; }
}

function dimRow(d) {
  const kind = d.kind === 'constraint';
  const col = d.color || (state.meta?.dimensions || []).find((x) => x.id === d.dimension)?.color || '#6fe7c8';
  const score = kind ? (d.metrics?.risk_level ? `风险 ${d.metrics.risk_level}` : '约束') : signed(d.score, 2);
  const weight = kind ? '约束' : (Number(d.weight) > 0 ? pct(Number(d.weight) * 100, 0, false) : '未启用');
  return `<tr>
    <td><span class="dim-tag" style="background:transparent;color:${esc(col)};border:1px solid color-mix(in srgb, ${esc(col)} 35%, transparent)">${esc(d.dimension || d.id || '—')}</span> <span style="margin-left:5px">${esc(d.short || d.name || '')}</span></td>
    <td class="mono right ${kind ? '' : (Number(d.score) >= 0 ? 'pos' : 'neg')}">${esc(score)}</td>
    <td class="mono right">${d.confidence !== undefined ? (Number(d.confidence) * 100).toFixed(0) + '%' : '—'}</td>
    <td class="mono right">${weight}</td>
    <td class="mono right">${kind ? '—' : signed(d.contribution, 3)}</td>
  </tr>`;
}

export async function openPredictionDrawer(id) {
  const root = document.getElementById('drawer-root');
  if (!root) return;
  root.innerHTML = `<div class="drawer-backdrop" id="drawer-bg"></div><aside class="drawer" id="pred-drawer" role="dialog" aria-modal="true" aria-label="预测详情"><div class="drawer-inner"><div class="view-loading"><div class="loader"></div>正在读取预测记录…</div></div></aside>`;
  requestAnimationFrame(() => { root.querySelector('.drawer-backdrop')?.classList.add('open'); root.querySelector('.drawer')?.classList.add('open'); document.body.classList.add('no-scroll'); });
  const close = () => closePredictionDrawer();
  root.querySelector('#drawer-bg')?.addEventListener('click', close);
  escHandler = (ev) => { if (ev.key === 'Escape') close(); };
  window.addEventListener('keydown', escHandler);

  let d;
  try {
    d = await apiGet(`/api/predictions/${encodeURIComponent(id)}`);
  } catch (e) {
    const inner = root.querySelector('.drawer-inner');
    if (inner) inner.innerHTML = `<div class="drawer-head"><div><div class="eyebrow">PREDICTION RECORD</div><div class="drawer-title">读取失败</div></div><button class="drawer-close" id="drawer-close">×</button></div><div class="alert alert-bad">${esc(e.message)}</div>`;
    root.querySelector('#drawer-close')?.addEventListener('click', close);
    return;
  }
  const p = d.payload || {};
  const o = d.outcome;
  const dims = p.dimensions || [];
  const drv = p.drivers || [];
  const scn = p.scenarios || [];
  const inv = p.invalidation || [];
  const outcomeHTML = o ? `<div class="drawer-section"><h4>后验结果</h4><div class="kv-grid">
      <div class="kv"><label>实际收益</label><strong>${signed(Number(o.realized_return) * 100, 2, '%')}</strong></div>
      <div class="kv"><label>同期沪深300</label><strong>${signed(Number(o.benchmark_return) * 100, 2, '%')}</strong></div>
      <div class="kv"><label>超额收益</label><strong class="${Number(o.excess_return) >= 0 ? 'pos' : 'neg'}">${signed(Number(o.excess_return) * 100, 2, '%')}</strong></div>
      <div class="kv"><label>是否命中 · Brier</label><strong>${o.hit ? '命中' : '未中'} · ${fmt(o.brier, 3)}</strong></div>
    </div><p class="table-note">到期日 ${esc(o.end_date || '—')} · 评估时间 ${esc(o.evaluated_at || '—')}</p></div>` : `<div class="drawer-section"><div class="alert alert-warn"><span class="alert-icon">◷</span><div><b>观察中</b>，尚未到期。复核日期 <span class="mono">${esc(d.review_at || '—')}</span>。系统在后续数据到齐后自动填写结果。</div></div></div>`;

  const dimTable = dims.length ? `<div class="table-wrap"><table class="data-table" style="font-size:11.5px">
    <thead><tr><th>维度</th><th class="right">得分</th><th class="right">置信</th><th class="right">权重</th><th class="right">贡献</th></tr></thead>
    <tbody>${dims.map(dimRow).join('')}</tbody>
  </table></div>` : `<p class="muted">该记录没有维度明细。</p>`;

  const driversHTML = drv.length ? `<div class="drawer-section"><h4>关键自变量 / 触发器</h4>${drv.map((x) => `<div class="driver" style="padding:9px 0">
      <div style="flex:1"><div class="driver-head"><span class="driver-name">${esc(x.name)}</span><span class="pill ${x.status === 'triggered' ? 'pill-good' : 'pill-warn'}">${x.status === 'triggered' ? '已触发' : '待触发'}</span> <span class="muted">${esc(x.dimension || '')}</span></div>
      <div class="driver-def">${esc(x.definition || '')}</div><div class="driver-values"><span class="driver-val">当前 ${esc(x.current_text || '—')}</span><span class="driver-val">阈值 ${esc(x.threshold_text || '—')}</span></div></div></div>`).join('')}</div>` : '';
  const scenariosHTML = scn.length ? `<div class="drawer-section"><h4>情景推演</h4>${scn.map((x) => `<div class="scenario"><div class="scenario-top"><span class="scenario-name"><i style="background:${x.kind === 'bull' ? '#5ae3c0' : x.kind === 'bear' ? '#ff8194' : '#6ea8ff'}"></i>${x.kind === 'bull' ? '乐观' : x.kind === 'bear' ? '悲观' : '基准'}</span><span class="scenario-prob">${Math.round(Number(x.probability) * 100)}%</span></div><div class="scenario-desc">${esc(x.description || '')}</div></div>`).join('')}</div>` : '';
  const invHTML = inv.length ? `<div class="drawer-section"><h4>失效条件</h4><ul class="check-list">${inv.map((x) => `<li>${esc(x)}</li>`).join('')}</ul></div>` : '';

  root.querySelector('.drawer-inner').innerHTML = `
    <div class="drawer-head">
      <div><div class="eyebrow">PREDICTION RECORD</div>
        <div class="drawer-title">${esc(d.name || p.name || '')} · ${esc(d.label || '')}</div>
        <div class="drawer-sub">${esc(d.id)} · ${esc(d.horizon)} · ${esc(d.as_of)} · ${d.source === 'live' ? '实时预测' : '历史回放'}</div>
      </div>
      <button class="drawer-close" id="drawer-close" aria-label="关闭">×</button>
    </div>
    <div class="kv-grid">
      <div class="kv"><label>综合分</label><strong>${signed(d.composite, 2)}</strong></div>
      <div class="kv"><label>跑赢沪深300概率</label><strong>${d.probability !== null ? (Number(d.probability) * 100).toFixed(1) + '%' : '—'}</strong></div>
      <div class="kv"><label>置信度</label><strong>${esc(d.confidence_label || '—')} · ${fmt(d.confidence, 2)}</strong></div>
      <div class="kv"><label>当前状态</label><strong>${d.status === 'open' ? '观察中' : '已到期'}${d.source === 'replay' ? ' · 回放' : ''}</strong></div>
      <div class="kv"><label>基准</label><strong>${esc(p.benchmark || d.benchmark || '—')}</strong></div>
      <div class="kv"><label>复核 / 到期日</label><strong>${esc(d.review_at || '—')}</strong></div>
    </div>
    <div class="drawer-section"><p class="summary-quote">${esc(p.summary || '—')}</p></div>
    ${d.source === 'live' ? `<div class="drawer-section"><a class="link-btn" href="#/stock/${esc(d.code)}" data-close-drawer="1">打开 ${esc(d.name)} 的完整研判 →</a></div>` : ''}
    ${p.replay_note ? `<div class="drawer-section"><div class="alert alert-warn"><span class="alert-icon">◷</span><div>${esc(p.replay_note)}</div></div></div>` : ''}
    <div class="drawer-section"><h4>维度拆解</h4>${dimTable}</div>
    ${driversHTML}${scenariosHTML}${invHTML}${outcomeHTML}
    <p class="table-note">模型版本 ${esc(d.model_version || '—')} · 研究框架输出，不构成投资建议。</p>
  `;
  root.querySelector('#drawer-close')?.addEventListener('click', close);
  root.querySelector('#drawer-bg')?.addEventListener('click', close);
  root.querySelector('[data-close-drawer]')?.addEventListener('click', close);
}
