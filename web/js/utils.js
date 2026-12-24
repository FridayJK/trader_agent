export function esc(s) {
  if (s === null || s === undefined) return '';
  return String(s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}

export function isNum(v) {
  return v !== null && v !== undefined && Number.isFinite(Number(v));
}

export function fmt(v, digits = 2, fallback = '—') {
  return isNum(v) ? Number(v).toFixed(digits) : fallback;
}

export function signed(v, digits = 2, suffix = '', fallback = '—') {
  if (!isNum(v)) return fallback;
  const n = Number(v);
  return `${n > 0 ? '+' : ''}${n.toFixed(digits)}${suffix}`;
}

export function pct(v, digits = 1, withSign = true, fallback = '—') {
  if (!isNum(v)) return fallback;
  const n = Number(v);
  if (withSign) return `${n > 0 ? '+' : ''}${n.toFixed(digits)}%`;
  return `${n.toFixed(digits)}%`;
}

export function price(v) {
  if (!isNum(v)) return '—';
  return Number(v).toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
}

export function big(x) {
  if (!isNum(x)) return '—';
  const n = Number(x);
  if (Math.abs(n) >= 1e12) return `${(n / 1e12).toFixed(2)}万亿`;
  if (Math.abs(n) >= 1e8) return `${(n / 1e8).toFixed(1)}亿`;
  if (Math.abs(n) >= 1e4) return `${(n / 1e4).toFixed(1)}万`;
  return `${n.toFixed(0)}`;
}

export function volFmt(v) {
  if (!isNum(v)) return '—';
  const n = Number(v);
  if (Math.abs(n) >= 1e8) return `${(n / 1e8).toFixed(2)}亿`;
  if (Math.abs(n) >= 1e4) return `${(n / 1e4).toFixed(1)}万`;
  return n.toFixed(0);
}

export function toneClass(v) {
  if (!isNum(v) || Number(v) === 0) return 'neutral-tone';
  return Number(v) > 0 ? 'pos' : 'neg';
}

export function labelPill(label) {
  const s = String(label || '中性');
  const cls = s.includes('多') ? 'pill-good' : s.includes('空') ? 'pill-bad' : 'pill-neutral';
  return `<span class="pill ${cls}">${esc(s)}</span>`;
}

export function confidencePill(label) {
  const cls = label === '高' ? 'pill-good' : label === '中' ? 'pill-blue' : 'pill-neutral';
  return `<span class="pill ${cls}">${esc(label || '—')}置信</span>`;
}

export function scoreBar(score) {
  const s = isNum(score) ? Number(score) : 0;
  const w = Math.min(50, Math.abs(s) * 50);
  const fill = s >= 0
    ? `<span class="fill up" style="width:${w}%"></span>`
    : `<span class="fill down" style="left:${50 - w}%;width:${w}%"></span>`;
  return `<div class="score-wrap"><span class="score-num ${toneClass(s)}">${signed(s, 2)}</span><div class="score-bar"><span class="zero"></span>${fill}</div></div>`;
}

export function sigScoreBar(score) {
  const s = isNum(score) ? Number(score) : 0;
  const w = Math.min(50, Math.abs(s) * 50);
  const fill = s >= 0
    ? `<span class="fill up" style="width:${w}%"></span>`
    : `<span class="fill down" style="left:${50 - w}%;width:${w}%"></span>`;
  return `<div class="score-bar" aria-label="得分 ${signed(s, 2)}"><span class="zero"></span>${fill}</div>`;
}

export function change(v, digits = 2) {
  if (!isNum(v)) return '<span class="mono muted">—</span>';
  const n = Number(v);
  return `<span class="mono ${toneClass(n)}">${n > 0 ? '+' : ''}${n.toFixed(digits)}%</span>`;
}

export function confMini(c) {
  const v = isNum(c) ? Math.max(0, Math.min(1, Number(c))) : 0;
  return `<span class="conf"><span class="meter"><i style="width:${Math.round(v * 100)}%"></i></span>${Math.round(v * 100)}%</span>`;
}

export function targetTypeLabel(t) {
  return ({ prediction: '预测', dimension: '维度', trigger: '触发器', rule: '规则', stock: '标的' }[t] || t || '—');
}

export function ratingLabel(r) {
  return ({ agree: '同意', partial: '部分同意', disagree: '不同意' }[r] || r || '—');
}

export function ratingPill(r) {
  const cls = r === 'agree' ? 'pill-good' : r === 'disagree' ? 'pill-bad' : 'pill-warn';
  return `<span class="pill ${cls}">${esc(ratingLabel(r))}</span>`;
}

export function errorTypeLabel(e) {
  return e || '其他';
}

export function feedbackStatusPill(s) {
  if (s === 'adopted') return '<span class="pill pill-good">已采纳</span>';
  if (s === 'rejected') return '<span class="pill pill-neutral">已拒绝</span>';
  return '<span class="pill pill-warn">待处理</span>';
}

export function scoreToneColor(score) {
  return Number(score) >= 0 ? '#5ae3c0' : '#ff8194';
}

export function nz(v, fallback = 0) {
  return isNum(v) ? Number(v) : fallback;
}

export function clamp(v, lo = 0, hi = 1) {
  return Math.max(lo, Math.min(hi, v));
}

export function todayStr() {
  const d = new Date();
  const p = (n) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`;
}
