import { apiGet, apiPost, apiDelete } from './api.js';
import { toast } from './ui.js';
import { esc } from './utils.js';
import { state } from './store.js';

let searchTimer = null;
let searchSeq = 0;
let jobTimer = null;
let jobState = null;
let deleteConfirm = null;
let refreshModal = null;

function overlayRoot() {
  let el = document.getElementById('watchlist-overlay-root');
  if (!el) {
    el = document.createElement('div');
    el.id = 'watchlist-overlay-root';
    document.body.appendChild(el);
  }
  return el;
}

function syncBodyLock() {
  const locked = !!document.querySelector('.drawer.open, .modal-backdrop, .job-overlay');
  document.body.classList.toggle('no-scroll', locked);
}

function closeAddModal() {
  if (searchTimer) { clearTimeout(searchTimer); searchTimer = null; }
  document.getElementById('wl-modal-backdrop')?.remove();
  syncBodyLock();
}

function closeDeleteConfirm() {
  const active = deleteConfirm;
  if (!active) return;
  document.getElementById('wl-delete-backdrop')?.remove();
  document.removeEventListener('keydown', active.onKey);
  deleteConfirm = null;
  syncBodyLock();
  if (active.returnFocus && document.contains(active.returnFocus)) {
    active.returnFocus.focus({ preventScroll: true });
  }
}

function closeRefreshModal() {
  const active = refreshModal;
  if (!active) return;
  document.getElementById('wl-refresh-backdrop')?.remove();
  document.removeEventListener('keydown', active.onKey);
  refreshModal = null;
  syncBodyLock();
  if (active.returnFocus && document.contains(active.returnFocus)) {
    active.returnFocus.focus({ preventScroll: true });
  }
}

function marketLabel(m) {
  return m === 'SH' ? '沪市' : m === 'SZ' ? '深市' : (m || '');
}

function renderSearchPlaceholder(text) {
  const box = document.getElementById('wl-search-results');
  if (box) box.innerHTML = `<div class="wl-placeholder">${esc(text)}</div>`;
}

function renderSearchResults(items) {
  const box = document.getElementById('wl-search-results');
  if (!box) return;
  if (!items.length) {
    renderSearchPlaceholder('没有找到匹配的沪深 A 股。请确认名称或 6 位代码是否正确。');
    return;
  }
  box.innerHTML = items.map((it) => `<button type="button" class="wl-result ${it.in_watchlist ? 'added' : ''}" data-wl-code="${esc(it.code)}" data-wl-name="${esc(it.name)}" ${it.in_watchlist ? 'disabled' : ''}>
      <span class="wl-result-code"><span class="mono">${esc(it.code)}</span><small>${esc(marketLabel(it.market))}</small></span>
      <span class="wl-result-name">${esc(it.name)}</span>
      <span class="wl-result-action">${it.in_watchlist ? '已在池中' : '<span class="wl-plus">+</span> 添加'}</span>
    </button>`).join('');
  box.querySelectorAll('.wl-result:not(.added)').forEach((btn) => {
    btn.addEventListener('click', () => {
      const code = btn.dataset.wlCode;
      const name = btn.dataset.wlName;
      closeAddModal();
      startAddStock(code, name);
    });
  });
}

async function doSearch(q) {
  const seq = ++searchSeq;
  if (!q) { renderSearchPlaceholder('输入股票名称或 6 位代码开始搜索。例如：格力电器、000651。'); return; }
  renderSearchPlaceholder('搜索中…');
  try {
    const res = await apiGet('/api/watchlist/search', { q });
    if (seq !== searchSeq) return;
    renderSearchResults(res.items || []);
  } catch (e) {
    if (seq !== searchSeq) return;
    renderSearchPlaceholder('搜索失败：' + e.message);
  }
}

export function openAddStockModal() {
  closeAddModal();
  closeDeleteConfirm();
  closeRefreshModal();
  closeJobOverlay();
  const count = state.meta?.stocks ?? 0;
  overlayRoot().insertAdjacentHTML('beforeend', `
    <div class="modal-backdrop" id="wl-modal-backdrop">
      <div class="modal" role="dialog" aria-modal="true" aria-labelledby="wl-modal-title">
        <div class="modal-head">
          <div><div class="eyebrow">WATCHLIST · ADD</div><h2 class="modal-title" id="wl-modal-title">添加自选股</h2></div>
          <button class="drawer-close" id="wl-modal-close" aria-label="关闭">×</button>
        </div>
        <p class="modal-desc">输入名称或 6 位 A 股代码。添加后系统会<strong>自动抓取</strong>该股票的行情、K 线、资金流、财务、公告与一致预期，然后重跑 <strong>D1–D10 十维评估 → 回测 → 动态权重 → 综合预测 → 台账与技能卡</strong>。整个过程通常需要几十秒。</p>
        <div class="wl-search-row">
          <span class="wl-search-icon">⌕</span>
          <input class="input" id="wl-search-input" placeholder="例如：格力电器 / 000651 / 600519" autocomplete="off" spellcheck="false" />
          <span class="wl-search-hint">沪深 A 股</span>
        </div>
        <div class="wl-search-results" id="wl-search-results"></div>
        <div class="modal-foot">当前自选池 ${count} 只 · 演示数据来自公开接口 · 添加后不会影响已有预测记录与人工反馈。</div>
      </div>
    </div>
  `);
  document.body.classList.add('no-scroll');
  const input = document.getElementById('wl-search-input');
  input.addEventListener('input', () => {
    const q = input.value.trim();
    if (searchTimer) clearTimeout(searchTimer);
    searchTimer = setTimeout(() => doSearch(q), 320);
  });
  input.addEventListener('keydown', (ev) => {
    if (ev.key === 'Enter') { ev.preventDefault(); if (searchTimer) clearTimeout(searchTimer); doSearch(input.value.trim()); }
    if (ev.key === 'Escape') closeAddModal();
  });
  document.getElementById('wl-modal-close').addEventListener('click', closeAddModal);
  document.getElementById('wl-modal-backdrop').addEventListener('click', (ev) => { if (ev.target.id === 'wl-modal-backdrop') closeAddModal(); });
  input.focus({ preventScroll: true });
  renderSearchPlaceholder('输入股票名称或 6 位代码开始搜索。例如：格力电器、000651。');
}

function closeJobOverlay() {
  if (jobTimer) { clearTimeout(jobTimer); jobTimer = null; }
  document.getElementById('mdw-job-overlay')?.remove();
  jobState = null;
  syncBodyLock();
}

function jobContext(kind, code, name) {
  const labels = {
    add: '正在添加并完整评估',
    remove: '正在删除并重算',
    refresh_all: '正在刷新全部研判',
    refresh_stock: '正在刷新该股研判',
  };
  return {
    kind, code: code || '', name: name || '',
    isAdd: kind === 'add',
    isRemove: kind === 'remove',
    isRefreshAll: kind === 'refresh_all',
    isRefreshStock: kind === 'refresh_stock',
    title: labels[kind] || '正在评估',
    subject: kind === 'refresh_all'
      ? `${state.meta?.stocks ?? ''} 只自选股票`
      : ([name || '', code || ''].filter(Boolean).join(' ') || '自选股'),
  };
}

function jobOverlayMarkup() {
  return `<div class="job-overlay" id="mdw-job-overlay" role="dialog" aria-modal="true" aria-labelledby="job-title">
    <div class="job-card">
      <div class="job-head">
        <div class="job-spinner" id="job-spinner" aria-hidden="true"></div>
        <div style="min-width:0">
          <div class="eyebrow" id="job-eyebrow">后台处理中</div>
          <h2 class="job-title" id="job-title">正在启动评估任务…</h2>
          <p class="job-sub" id="job-sub">请保持页面打开；完成后会自动刷新结果。</p>
        </div>
      </div>
      <div class="job-steps">
        <span>01 获取最新资料</span><span>02 十个观察角度</span><span>03 历史检验</span><span>04 各角度份量</span><span>05 预测与记录</span>
      </div>
      <div class="job-log" id="job-log"></div>
      <div class="job-foot" id="job-foot">计算在服务端后台执行；当前页面会自动刷新结果。</div>
    </div>
  </div>`;
}

function openJobOverlay(ctx) {
  closeJobOverlay();
  jobState = ctx;
  overlayRoot().insertAdjacentHTML('beforeend', jobOverlayMarkup());
  document.body.classList.add('no-scroll');
}

function renderJobProgress(job) {
  if (!job || !jobState) return;
  const finished = job.status === 'done';
  const failed = job.status === 'failed';
  const title = document.getElementById('job-title');
  const sub = document.getElementById('job-sub');
  const spinner = document.getElementById('job-spinner');
  const eyebrow = document.getElementById('job-eyebrow');
  const log = document.getElementById('job-log');
  const foot = document.getElementById('job-foot');
  if (!title) return;
  if (finished) {
    spinner.className = 'job-spinner done'; spinner.textContent = '✓';
    eyebrow.textContent = '评估完成';
    if (jobState.isAdd) title.textContent = '评估完成 · 已加入自选池';
    else if (jobState.isRemove) title.textContent = '删除完成 · 评估已更新';
    else if (jobState.isRefreshAll) title.textContent = '刷新完成 · 全部研判已更新';
    else if (jobState.isRefreshStock) title.textContent = '刷新完成 · 该股研判已更新';
    else title.textContent = '评估完成';
    sub.textContent = (job.result && job.result.message) || '全部评估流程已完成。';
    if (jobState.isAdd || jobState.isRefreshStock) foot.textContent = '即将打开这只股票的完整研判…';
    else if (jobState.isRemove) foot.textContent = '即将回到市场总览…';
    else foot.textContent = '即将刷新当前页面…';
  } else if (failed) {
    spinner.className = 'job-spinner failed'; spinner.textContent = '!';
    eyebrow.textContent = '评估失败';
    title.textContent = jobState.title + '失败';
    sub.textContent = job.error || '未知错误';
    foot.innerHTML = '<span class="muted">可关闭后重试，或检查服务端日志。</span> <button class="btn btn-sm" id="job-close">关闭</button>';
  } else {
    spinner.className = 'job-spinner'; spinner.textContent = '';
    eyebrow.textContent = '后台处理中';
    title.textContent = jobState.title + ' · ' + jobState.subject;
    sub.textContent = '正在获取最新资料并重新计算；请保持页面打开，完成后会自动刷新结果。';
  }
  const items = job.progress || [];
  if (log) {
    log.innerHTML = items.slice(-12).map((p) => {
      const t = String(p.time || '').slice(11, 19);
      return `<div class="job-log-line"><span class="job-time">${esc(t)}</span><span>${esc(p.message || '')}</span></div>`;
    }).join('') || '<div class="job-log-line muted">等待任务输出…</div>';
    log.scrollTop = log.scrollHeight;
  }
  document.getElementById('job-close')?.addEventListener('click', closeJobOverlay);
  syncBodyLock();
}

function renderJobFailed(message) {
  if (!jobState) return;
  renderJobProgress({ status: 'failed', error: message, progress: [] });
}

function successNavigate(result) {
  if (!jobState) return;
  if (jobState.isAdd || jobState.isRefreshStock) {
    const code = (result && result.code) || jobState.code;
    try { localStorage.setItem('mdw-last-stock', code); } catch (e) {}
    window.location.hash = '#/stock/' + code;
    window.location.reload();
  } else if (jobState.isRemove) {
    window.location.hash = '#/overview';
    window.location.reload();
  } else {
    window.location.reload();
  }
}

function pollJob(jobId) {
  if (jobTimer) clearTimeout(jobTimer);
  const tick = async () => {
    if (!document.getElementById('mdw-job-overlay')) return;
    try {
      const job = await apiGet('/api/jobs/' + encodeURIComponent(jobId));
      renderJobProgress(job);
      if (job.status === 'done') {
        jobTimer = setTimeout(() => {
          const result = job.result || {};
          const ctx = jobState;
          closeJobOverlay();
          if (result.message) toast(result.message);
          // 让 toast 出现后再刷新；保存上下文，防止 closeJobOverlay 清空 jobState
          const snapshot = ctx;
          jobState = snapshot;
          successNavigate(result);
        }, 900);
        return;
      }
      if (job.status === 'failed') return;
      jobTimer = setTimeout(tick, 750);
    } catch (e) {
      renderJobFailed(e.message);
    }
  };
  tick();
}

async function startAddStock(code, name) {
  const ctx = jobContext('add', code, name);
  openJobOverlay(ctx);
  try {
    const r = await apiPost('/api/watchlist', { code });
    pollJob(r.job_id);
  } catch (e) {
    renderJobFailed(e.message);
  }
}

/** 手动刷新：可选“全部标的”或“指定个股”；默认跟随当前页面。 */
export function openRefreshModal(defaultCode = '') {
  closeAddModal();
  closeDeleteConfirm();
  closeRefreshModal();
  closeJobOverlay();
  const universe = state.meta?.universe || [];
  if (!universe.length) {
    toast('当前没有可刷新的自选股票，请先添加股票。');
    return;
  }
  const current = universe.find((item) => item.code === defaultCode) || null;
  const defaultScope = current ? 'stock' : 'all';
  const selectedCode = current ? current.code : universe[0].code;
  const options = universe.map((item) => `<option value="${esc(item.code)}" ${item.code === selectedCode ? 'selected' : ''}>${esc(item.name)}（${esc(item.code)}）</option>`).join('');
  const last = state.meta?.last_refresh;
  let lastLine = '还没有通过按钮手动刷新过。';
  if (last && last.at) {
    const when = String(last.at).replace('T', ' ').slice(0, 19);
    lastLine = last.scope === 'all'
      ? `上次手动刷新：${when} · 全部自选股票`
      : `上次手动刷新：${when} · ${last.name || last.code || ''}`;
  }
  const returnFocus = document.activeElement instanceof HTMLElement ? document.activeElement : null;
  overlayRoot().insertAdjacentHTML('beforeend', `
    <div class="modal-backdrop" id="wl-refresh-backdrop">
      <div class="modal refresh-modal" role="dialog" aria-modal="true" aria-labelledby="wl-refresh-title" aria-describedby="wl-refresh-desc">
        <div class="modal-head">
          <div><div class="eyebrow">手动刷新</div><h2 class="modal-title" id="wl-refresh-title">刷新研判</h2></div>
          <button class="drawer-close" id="wl-refresh-close" type="button" aria-label="关闭">×</button>
        </div>
        <p class="modal-desc" id="wl-refresh-desc">刷新会用公开接口的最新资料重新计算；不会增删自选股票，也不会改动你写下的反馈。</p>
        <div class="refresh-options" role="radiogroup" aria-label="刷新范围">
          <div class="refresh-option" data-refresh-choice="all">
            <label class="refresh-option-main" for="wl-refresh-all">
              <input id="wl-refresh-all" type="radio" name="wl-refresh-scope" value="all" ${defaultScope === 'all' ? 'checked' : ''}>
              <span><b>全部标的（${universe.length} 只）</b><small>重新获取全部股票、大盘指数和宏观经济数据，然后重算所有研判。</small></span>
            </label>
          </div>
          <div class="refresh-option" data-refresh-choice="stock">
            <label class="refresh-option-main" for="wl-refresh-stock-scope">
              <input id="wl-refresh-stock-scope" type="radio" name="wl-refresh-scope" value="stock" ${defaultScope === 'stock' ? 'checked' : ''}>
              <span><b>指定个股</b><small>只重新获取这一只的资料。若它出现了新的交易日，会自动更新全部股票，保证所有股票在同一天比较。</small></span>
            </label>
            <div class="refresh-stock-pick">
              <label for="wl-refresh-stock">选择要刷新的股票</label>
              <select id="wl-refresh-stock" aria-label="选择要刷新的个股">${options}</select>
            </div>
          </div>
        </div>
        <div class="modal-foot">${esc(lastLine)} 刷新可能持续几十秒，期间请保持页面打开。</div>
        <div class="modal-actions">
          <button class="btn" id="wl-refresh-cancel" type="button">取消</button>
          <button class="btn btn-primary" id="wl-refresh-confirm" type="button">开始刷新</button>
        </div>
      </div>
    </div>
  `);
  syncBodyLock();
  const backdrop = document.getElementById('wl-refresh-backdrop');
  const stockSelect = document.getElementById('wl-refresh-stock');
  const radios = Array.from(document.querySelectorAll('input[name="wl-refresh-scope"]'));
  const syncChoice = () => {
    const isStock = radios.some((radio) => radio.checked && radio.value === 'stock');
    stockSelect.disabled = !isStock;
    document.querySelectorAll('.refresh-option').forEach((box) => {
      box.classList.toggle('is-active', box.querySelector('input')?.checked);
    });
  };
  radios.forEach((radio) => radio.addEventListener('change', syncChoice));
  syncChoice();
  const onKey = (ev) => {
    if (ev.key === 'Escape') { ev.preventDefault(); closeRefreshModal(); }
  };
  refreshModal = { returnFocus, onKey };
  document.addEventListener('keydown', onKey);
  document.getElementById('wl-refresh-close').addEventListener('click', closeRefreshModal);
  document.getElementById('wl-refresh-cancel').addEventListener('click', closeRefreshModal);
  backdrop.addEventListener('click', (ev) => { if (ev.target.id === 'wl-refresh-backdrop') closeRefreshModal(); });
  document.getElementById('wl-refresh-confirm').addEventListener('click', () => {
    const chosen = radios.find((radio) => radio.checked)?.value || 'all';
    const code = chosen === 'stock' ? stockSelect.value : '';
    if (chosen === 'stock' && !code) { toast('请选择要刷新的股票。'); stockSelect.focus(); return; }
    const target = universe.find((item) => item.code === code);
    closeRefreshModal();
    startRefresh(chosen, code, target?.name || '');
  });
  radios.find((radio) => radio.checked)?.focus({ preventScroll: true });
}

async function startRefresh(scope, code, name) {
  const kind = scope === 'all' ? 'refresh_all' : 'refresh_stock';
  const ctx = jobContext(kind, code, name);
  openJobOverlay(ctx);
  try {
    const body = scope === 'all' ? { scope: 'all' } : { scope: 'stock', code };
    const r = await apiPost('/api/refresh', body);
    pollJob(r.job_id);
  } catch (e) {
    renderJobFailed(e.message);
  }
}

/** 用页面内确认框代替 window.confirm：部分浏览器 / 内嵌预览会静默忽略原生确认框。 */
export function requestDeleteStock(code, name) {
  closeAddModal();
  closeDeleteConfirm();
  closeRefreshModal();
  const label = `${name || code}（${code}）`;
  const returnFocus = document.activeElement instanceof HTMLElement ? document.activeElement : null;
  overlayRoot().insertAdjacentHTML('beforeend', `
    <div class="modal-backdrop" id="wl-delete-backdrop">
      <div class="modal modal-confirm" role="alertdialog" aria-modal="true" aria-labelledby="wl-delete-title" aria-describedby="wl-delete-desc">
        <div class="modal-head">
          <div><div class="eyebrow">WATCHLIST · REMOVE</div><h2 class="modal-title" id="wl-delete-title">删除这只股票？</h2></div>
          <button class="drawer-close" id="wl-delete-close" type="button" aria-label="关闭">×</button>
        </div>
        <p class="modal-desc" id="wl-delete-desc">即将把 <strong>${esc(label)}</strong> 从自选池移除，并重跑剩余股票的完整评估。</p>
        <div class="delete-warning">将删除这只股票的本地行情、财务、公告、预测与台账记录；重算完成前请保持页面打开。此操作不可撤销。</div>
        <div class="modal-actions">
          <button class="btn" id="wl-delete-cancel" type="button">取消</button>
          <button class="btn btn-danger" id="wl-delete-confirm" type="button">确认删除</button>
        </div>
      </div>
    </div>
  `);
  syncBodyLock();
  const backdrop = document.getElementById('wl-delete-backdrop');
  const onKey = (ev) => {
    if (ev.key === 'Escape') { ev.preventDefault(); closeDeleteConfirm(); }
  };
  deleteConfirm = { returnFocus, onKey };
  document.addEventListener('keydown', onKey);
  document.getElementById('wl-delete-close').addEventListener('click', closeDeleteConfirm);
  document.getElementById('wl-delete-cancel').addEventListener('click', closeDeleteConfirm);
  backdrop.addEventListener('click', (ev) => { if (ev.target.id === 'wl-delete-backdrop') closeDeleteConfirm(); });
  document.getElementById('wl-delete-confirm').addEventListener('click', (ev) => {
    ev.currentTarget.disabled = true;
    closeDeleteConfirm();
    startDeleteStock(code, name);
  });
  document.getElementById('wl-delete-cancel').focus({ preventScroll: true });
}

async function startDeleteStock(code, name) {
  const ctx = jobContext('remove', code, name);
  openJobOverlay(ctx);
  try {
    const r = await apiDelete('/api/watchlist/' + encodeURIComponent(code));
    pollJob(r.job_id);
  } catch (e) {
    renderJobFailed(e.message);
  }
}

/** 页面刷新后若服务端仍有正在运行的评估任务，继续展示进度。 */
export function resumeActiveJob(job) {
  if (!job || job.status !== 'running') return;
  if (document.getElementById('mdw-job-overlay')) return;
  let kind = 'add';
  if (job.kind === 'remove_stock') kind = 'remove';
  else if (job.kind === 'refresh_all') kind = 'refresh_all';
  else if (job.kind === 'refresh_stock') kind = 'refresh_stock';
  const code = (job.payload && job.payload.code) || '';
  const name = (job.payload && job.payload.name) || '';
  openJobOverlay(jobContext(kind, code, name));
  renderJobProgress(job);
  pollJob(job.id);
}
