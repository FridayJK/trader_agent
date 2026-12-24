import { apiGet } from '../api.js';
import { state, horizonInfo } from '../store.js';
import { esc, fmt, signed, labelPill, pct, change } from '../utils.js';

export async function render(el) {
  const h = state.horizon;
  const info = horizonInfo(h);
  let data;
  try {
    data = await apiGet('/api/predictions', { horizon: h, limit: 1000 });
  } catch (e) {
    el.innerHTML = `<div class="view-error"><h2>无法加载预测台账</h2><p>${esc(e.message)}</p></div>`;
    return;
  }
  const all = data.items || [];
  const ui = { source: 'all', status: 'all', query: '', page: 1, pageSize: 20 };

  const closedAll = all.filter((x) => x.outcome);
  const openAll = all.filter((x) => !x.outcome);
  const hitRate = closedAll.length ? closedAll.filter((x) => Number(x.outcome.hit) === 1).length / closedAll.length : null;
  const avgExcess = closedAll.length ? closedAll.reduce((s, x) => s + Number(x.outcome.excess_return || 0) * 100, 0) / closedAll.length : null;

  el.innerHTML = `
    <section class="page-head">
      <div>
        <span class="eyebrow">PREDICTION LEDGER · ${esc(info.id)}</span>
        <h1 class="page-title">每一次判断，都有据可查。</h1>
        <p class="page-sub">实时预测处于“观察中”，到期后自动填入结果；回放样本则按同一套规则在历史上重放。所有记录都包含当时的维度得分、触发器与概率，可逐条回看。</p>
      </div>
      <div style="text-align:right"><div class="chip"><span class="dot" style="background:var(--blue)"></span>${esc(info.label)} · ${esc(info.name)}</div></div>
    </section>

    <div class="kpi-grid">
      <div class="kpi-card"><div class="kpi-label">台账记录</div><div class="kpi-value">${all.length}<span class="small">条</span></div><div class="kpi-sub"><b>实时 ${all.filter(x => x.source === 'live').length}</b> · 回放 ${all.filter(x => x.source === 'replay').length}</div></div>
      <div class="kpi-card"><div class="kpi-label">观察中</div><div class="kpi-value">${openAll.length}<span class="small">条</span></div><div class="kpi-sub">最新交易日生成的 live 预测</div></div>
      <div class="kpi-card"><div class="kpi-label">已到期命中率</div><div class="kpi-value">${hitRate !== null ? (hitRate * 100).toFixed(1) : '—'}<span class="small">%</span></div><div class="kpi-sub">已到期 <b>${closedAll.length}</b> 条 · 按超额收益符号判定</div></div>
      <div class="kpi-card"><div class="kpi-label">平均超额收益</div><div class="kpi-value ${avgExcess !== null && avgExcess >= 0 ? 'pos' : avgExcess !== null ? 'neg' : ''}">${signed(avgExcess, 2)}<span class="small">%</span></div><div class="kpi-sub">相对沪深300 · 未扣交易成本</div></div>
    </div>

    <div class="card pad" style="padding-bottom:18px">
      <div class="filter-bar">
        <div class="filter-group" id="source-filter">
          <button class="filter-btn active" data-source="all">全部来源</button>
          <button class="filter-btn" data-source="live">实时</button>
          <button class="filter-btn" data-source="replay">回放</button>
        </div>
        <div class="filter-group" id="status-filter">
          <button class="filter-btn active" data-status="all">全部状态</button>
          <button class="filter-btn" data-status="open">观察中</button>
          <button class="filter-btn" data-status="closed">已到期</button>
        </div>
        <div class="search-box"><input class="input" id="ledger-search" placeholder="搜索代码 / 名称 / 预测编号" autocomplete="off" /></div>
      </div>
      <div class="table-wrap"><table class="data-table" id="ledger-table">
        <thead><tr><th>日期</th><th>标的</th><th>期限</th><th>判断</th><th>综合分</th><th>跑赢概率</th><th>实际超额 / 状态</th><th>来源</th></tr></thead>
        <tbody id="ledger-body"></tbody>
      </table></div>
      <div class="pagination"><div id="ledger-count"></div><div class="pages" id="ledger-pages"></div></div>
      <p class="table-note">回放记录覆盖回测期的全部采样日期，仅用于验证框架；不应当作当时真实发出的预测。实时记录的到期结果会在下一次数据同步并重建时自动补齐。命中 = 相对沪深300超额收益为正。</p>
    </div>
  `;

  function filtered() {
    const q = ui.query.trim().toLowerCase();
    return all.filter((x) => {
      if (ui.source !== 'all' && x.source !== ui.source) return false;
      if (ui.status === 'open' && x.outcome) return false;
      if (ui.status === 'closed' && !x.outcome) return false;
      if (q) {
        const hay = `${x.code} ${x.name || ''} ${x.id} ${x.industry || ''}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
  }

  function resultCell(x) {
    if (!x.outcome) return '<span class="pill pill-blue">观察中</span>';
    const v = Number(x.outcome.excess_return || 0) * 100;
    return `<span class="outcome"><span class="${v >= 0 ? 'pos' : 'neg'}">${v > 0 ? '+' : ''}${v.toFixed(2)}%</span><small>${x.outcome.hit ? '命中' : '未中'} · 超额</small></span>`;
  }

  function renderTable() {
    const rows = filtered();
    const pages = Math.max(1, Math.ceil(rows.length / ui.pageSize));
    if (ui.page > pages) ui.page = pages;
    const start = (ui.page - 1) * ui.pageSize;
    const pageRows = rows.slice(start, start + ui.pageSize);
    const body = document.getElementById('ledger-body');
    body.innerHTML = pageRows.map((x) => `<tr class="clickable" data-pred="${esc(x.id)}">
      <td class="mono small">${esc(String(x.as_of || '').slice(5))}</td>
      <td><div class="stock-cell"><div class="stock-mark">${esc(String(x.code).slice(0, 3))}</div><div><div class="stock-name">${esc(x.name || '—')}</div><div class="stock-code">${esc(x.code)} · ${esc(x.industry || '—')}</div></div></div></td>
      <td><span class="chip mono">${esc(x.horizon)}</span></td>
      <td>${labelPill(x.label)}</td>
      <td class="mono">${signed(x.composite, 2)}</td>
      <td class="mono">${x.probability !== null ? (Number(x.probability) * 100).toFixed(1) + '%' : '—'}</td>
      <td>${resultCell(x)}</td>
      <td>${x.source === 'live' ? '<span class="pill pill-blue">实时</span>' : '<span class="pill pill-neutral">回放</span>'}</td>
    </tr>`).join('');
    if (!pageRows.length) body.innerHTML = '<tr><td colspan="8"><div class="empty-state"><div class="empty-mark">⌕</div><b>没有符合条件的记录</b>换一个筛选条件或清空搜索。</div></td></tr>';
    document.getElementById('ledger-count').textContent = rows.length ? `显示第 ${start + 1}–${Math.min(start + ui.pageSize, rows.length)} 条，共 ${rows.length} 条` : '0 条记录';
    let pagesHTML = `<button ${ui.page <= 1 ? 'disabled' : ''} data-page="${ui.page - 1}">‹</button>`;
    const nums = [];
    for (let i = 1; i <= pages; i++) {
      if (i === 1 || i === pages || Math.abs(i - ui.page) <= 1) nums.push(i);
      else if (nums[nums.length - 1] !== '…') nums.push('…');
    }
    nums.forEach((n) => { pagesHTML += n === '…' ? '<span style="padding:0 4px;color:var(--text-4)">…</span>' : `<button class="${n === ui.page ? 'active' : ''}" data-page="${n}">${n}</button>`; });
    pagesHTML += `<button ${ui.page >= pages ? 'disabled' : ''} data-page="${ui.page + 1}">›</button>`;
    document.getElementById('ledger-pages').innerHTML = pagesHTML;
    document.getElementById('ledger-pages').querySelectorAll('button[data-page]').forEach((b) => b.addEventListener('click', () => { if (!b.disabled) { ui.page = Number(b.dataset.page); renderTable(); window.scrollTo({ top: 220, behavior: 'smooth' }); } }));
  }

  document.getElementById('source-filter').addEventListener('click', (ev) => {
    const b = ev.target.closest('button[data-source]'); if (!b) return;
    ui.source = b.dataset.source; ui.page = 1;
    document.querySelectorAll('#source-filter button').forEach((x) => x.classList.toggle('active', x === b));
    renderTable();
  });
  document.getElementById('status-filter').addEventListener('click', (ev) => {
    const b = ev.target.closest('button[data-status]'); if (!b) return;
    ui.status = b.dataset.status; ui.page = 1;
    document.querySelectorAll('#status-filter button').forEach((x) => x.classList.toggle('active', x === b));
    renderTable();
  });
  document.getElementById('ledger-search').addEventListener('input', (ev) => { ui.query = ev.target.value; ui.page = 1; renderTable(); });
  renderTable();
}
