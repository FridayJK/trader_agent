import { apiGet } from './api.js';
import { state, setHorizon } from './store.js';
import { icon } from './icons.js';
import { esc } from './utils.js';
import { disposeCharts } from './charts.js';
import { closePredictionDrawer, openPredictionDrawer } from './views/prediction_drawer.js';
import { render as renderOverview } from './views/overview.js';
import { render as renderStock } from './views/stock.js';
import { render as renderLedger } from './views/ledger.js';
import { render as renderDimensions } from './views/dimensions.js';
import { render as renderDimension } from './views/dimension.js';
import { render as renderBacktest } from './views/backtest.js';
import { render as renderWeights } from './views/weights.js';
import { render as renderFeedback } from './views/feedback.js';
import { openAddStockModal, openRefreshModal, resumeActiveJob } from './watchlist.js';

const ROUTES = {
  overview: { label: '市场总览', render: renderOverview },
  stock: { label: '个股研判', render: renderStock },
  ledger: { label: '预测台账', render: renderLedger },
  dimensions: { label: '维度技能库', render: renderDimensions },
  dimension: { label: '维度技能卡', render: renderDimension },
  backtest: { label: '回测与校准', render: renderBacktest },
  weights: { label: '权重与状态', render: renderWeights },
  feedback: { label: '反馈中心', render: renderFeedback },
};

const NAV = [
  { group: '研究', items: [
    { key: 'overview', label: '市场总览', icon: 'overview', href: '#/overview' },
    { key: 'stock', label: '个股研判', icon: 'stock', href: () => `#/stock/${localStorage.getItem('mdw-last-stock') || '600519'}` },
  ] },
  { group: '系统', items: [
    { key: 'ledger', label: '预测台账', icon: 'ledger', href: '#/ledger' },
    { key: 'dimensions', label: '维度技能库', icon: 'dimensions', href: '#/dimensions' },
    { key: 'backtest', label: '回测与校准', icon: 'backtest', href: '#/backtest' },
    { key: 'weights', label: '权重与状态', icon: 'weights', href: '#/weights' },
    { key: 'feedback', label: '反馈中心', icon: 'feedback', href: '#/feedback' },
  ] },
];

let currentRoute = 'overview';
let routeToken = 0;

function parseHash() {
  const raw = location.hash.replace(/^#\/?/, '') || 'overview';
  const parts = raw.split('/');
  return { name: parts[0] || 'overview', id: parts.slice(1).join('/') || '' };
}

function brandSVG() {
  return `<svg viewBox="0 0 24 24" fill="none" stroke="#062019" stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round"><path d="M4 18V11l4-3 4 3 4-7 4 2v12" /></svg>`;
}

function renderSidebar(routeName) {
  const meta = state.meta || {};
  const items = NAV.map((section) => `
    <div class="nav-label">${esc(section.group)}</div>
    ${section.items.map((it) => {
      const href = typeof it.href === 'function' ? it.href() : it.href;
      const active = routeName === it.key || (it.key === 'dimensions' && routeName === 'dimension');
      return `<a class="nav-item ${active ? 'active' : ''}" href="${esc(href)}" ${active ? 'aria-current="page"' : ''}><span class="nav-icon">${icon(it.icon, 18)}</span><span class="nav-text">${esc(it.label)}</span></a>`;
    }).join('')}
  `).join('');
  const sidebar = document.getElementById('sidebar');
  sidebar.innerHTML = `
    <div class="brand">
      <div class="brand-mark">${brandSVG()}</div>
      <div class="brand-copy"><div class="brand-title">MERIDIAN</div><div class="brand-sub">MULTI-DIM RESEARCH</div></div>
    </div>
    <nav class="nav-list" aria-label="主导航">${items}</nav>
    <div class="sidebar-footer">
      <div class="side-status"><span class="dot"></span><span class="text">数据截至 <span class="mono">${esc(meta.as_of || '—')}</span></span></div>
      <div class="version">${esc(meta.model_version || 'MDW-EF v0.1.0')} · 本地研究终端</div>
      <div class="disc">研究框架输出，不构成投资建议。不自动交易。</div>
    </div>
  `;
}

function renderTopbar(routeName) {
  const meta = state.meta || {};
  const label = ROUTES[routeName]?.label || '研究终端';
  const hz = meta.horizons || [];
  const topbar = document.getElementById('topbar');
  topbar.innerHTML = `
    <div class="crumb"><span>MERIDIAN</span><span class="slash">/</span><span class="current">${esc(label)}</span></div>
    <div class="topbar-right">
      <div class="horizon-switch" id="horizon-switch" role="group" aria-label="预测期切换">
        ${hz.map((x) => `<button type="button" data-horizon="${esc(x.id)}" class="${state.horizon === x.id ? 'active' : ''}" title="${esc(x.name)} · ${esc(x.hint)}">${esc(x.label)}</button>`).join('')}
      </div>
      <div class="asof-chip"><span class="dot"></span>数据截至 <span class="mono">${esc(meta.as_of || '—')}</span></div>
    </div>
  `;
  topbar.querySelectorAll('[data-horizon]').forEach((btn) => {
    btn.addEventListener('click', () => {
      if (state.horizon === btn.dataset.horizon) return;
      setHorizon(btn.dataset.horizon);
      renderRoute();
    });
  });
}

function renderError(el, err, retry = true) {
  el.innerHTML = `<div class="view-error"><h2>这一页暂时加载失败</h2><p>${esc(err.message || String(err))}</p><div style="display:flex;gap:8px"><button class="btn" id="retry-btn">重试</button><a class="btn" href="#/overview">返回总览</a></div></div>`;
  if (retry) el.querySelector('#retry-btn')?.addEventListener('click', () => renderRoute());
}

async function renderRoute() {
  const token = ++routeToken;
  const parsed = parseHash();
  let name = parsed.name;
  if (!ROUTES[name]) {
    name = 'overview';
  }
  currentRoute = name;
  if (name === 'stock' && parsed.id) {
    try { localStorage.setItem('mdw-last-stock', parsed.id); } catch (e) {}
  }
  renderSidebar(name);
  renderTopbar(name);
  disposeCharts();
  closePredictionDrawer();
  const el = document.getElementById('view');
  el.innerHTML = '<div class="view-loading"><div class="loader"></div>正在加载研究数据…</div>';
  window.scrollTo(0, 0);
  document.title = `${ROUTES[name].label} · MERIDIAN`;
  try {
    if (!ROUTES[name]) throw new Error('未知页面：' + esc(parsed.name));
    await ROUTES[name].render(el, parsed.id);
    if (token !== routeToken) return;
  } catch (err) {
    if (token !== routeToken) return;
    renderError(el, err);
  }
}

function installEvents() {
  window.addEventListener('hashchange', renderRoute);
  window.addEventListener('mdw:set-horizon', (ev) => {
    const h = ev.detail;
    if (!state.meta?.horizons?.some((x) => x.id === h)) return;
    setHorizon(h);
    renderRoute();
  });
  document.addEventListener('click', (ev) => {
    const refresh = ev.target.closest('[data-refresh-open]');
    if (refresh) {
      ev.preventDefault();
      openRefreshModal(refresh.dataset.refreshCode || '');
      return;
    }
    const addStock = ev.target.closest('[data-add-stock]');
    if (addStock) {
      ev.preventDefault();
      openAddStockModal();
      return;
    }
    const fb = ev.target.closest('[data-feedback-target]');
    if (fb) {
      try {
        sessionStorage.setItem('mdw_feedback_prefill', JSON.stringify({
          target_type: fb.dataset.feedbackType || 'prediction',
          target_id: fb.dataset.feedbackTarget,
        }));
      } catch (e) {}
      ev.preventDefault();
      if (location.hash === '#/feedback') renderRoute();
      else location.hash = '#/feedback';
      return;
    }
    const pred = ev.target.closest('[data-pred]');
    if (pred && !ev.target.closest('a,button')) {
      ev.preventDefault();
      openPredictionDrawer(pred.dataset.pred);
      return;
    }
    const navig = ev.target.closest('[data-href]');
    if (navig && !ev.target.closest('a,button')) {
      ev.preventDefault();
      location.hash = navig.dataset.href;
    }
  });
}

async function boot() {
  const bootEl = document.getElementById('view');
  try {
    state.meta = await apiGet('/api/meta');
  } catch (e) {
    bootEl.innerHTML = `<div class="view-error"><h2>无法连接数据服务</h2><p>${esc(e.message)}</p><p>请确认已在项目目录运行后端服务与模型构建脚本。</p></div>`;
    return;
  }
  const valid = (state.meta.horizons || []).some((x) => x.id === state.horizon);
  if (!valid) setHorizon('20D');
  installEvents();
  renderRoute();
  if (state.meta.active_job) resumeActiveJob(state.meta.active_job);
}

boot();
