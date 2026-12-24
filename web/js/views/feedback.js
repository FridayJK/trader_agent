import { apiGet, apiPost } from '../api.js';
import { state, horizonInfo } from '../store.js';
import { esc, targetTypeLabel, ratingPill, feedbackStatusPill } from '../utils.js';
import { toast } from '../ui.js';

function when(s) {
  if (!s) return '';
  return String(s).replace('T', ' ').slice(0, 16);
}

function feedbackItem(f) {
  return `<div class="feedback-item">
    <div class="feedback-item-top">
      <span class="pill pill-blue">${esc(targetTypeLabel(f.target_type))}</span>
      <span class="chip mono">${esc(f.target_id)}</span>
      ${ratingPill(f.rating)}
      <span class="pill pill-neutral">${esc(f.error_type || '其他')}</span>
      ${feedbackStatusPill(f.status)}
      ${f.status === 'pending' ? `<div class="feedback-actions"><button class="btn btn-sm" data-resolve="${f.id}" data-status="adopted">采纳</button><button class="btn btn-sm" data-resolve="${f.id}" data-status="rejected">拒绝</button></div>` : ''}
    </div>
    ${f.comment ? `<p class="feedback-item-desc">${esc(f.comment)}</p>` : ''}
    ${f.suggested_change ? `<div class="feedback-item-suggest"><b>建议修改：</b>${esc(f.suggested_change)}</div>` : ''}
    ${f.resolution ? `<div class="feedback-item-suggest"><b>处理：</b>${esc(f.resolution)}</div>` : ''}
    <div class="feedback-item-meta"><span>${esc(f.reviewer || '—')}</span><span>·</span><span class="mono">${esc(when(f.created_at))}</span>${f.dimension ? `<span>·</span><span>维度 ${esc(f.dimension)}</span>` : ''}${f.resolved_at ? `<span>·</span><span>处理于 ${esc(when(f.resolved_at))}</span>` : ''}</div>
  </div>`;
}

export async function render(el) {
  const h = state.horizon;
  const info = horizonInfo(h);
  let fb, preds;
  try {
    [fb, preds] = await Promise.all([
      apiGet('/api/feedback'),
      apiGet('/api/predictions', { horizon: h, source: 'live', limit: 50 }),
    ]);
  } catch (e) {
    el.innerHTML = `<div class="view-error"><h2>无法加载反馈中心</h2><p>${esc(e.message)}</p></div>`;
    return;
  }
  const items = fb.items || [];
  const pending = items.filter((x) => x.status === 'pending').length;
  const adopted = items.filter((x) => x.status === 'adopted').length;
  const resolved = items.filter((x) => x.status !== 'pending').length;
  const dims = state.meta?.dimensions || [];
  const targetOptions = [
    ...(preds.items || []).map((p) => `<option value="${esc(p.id)}">${esc(p.name)} · ${esc(p.horizon)} · ${esc(p.label)}</option>`),
    ...dims.map((d) => `<option value="${esc(d.id)}">${esc(d.id)} ${esc(d.name)}</option>`),
  ].join('');

  el.innerHTML = `
    <section class="page-head">
      <div>
        <span class="eyebrow">HUMAN FEEDBACK LOOP · ${esc(info.id)}</span>
        <h1 class="page-title">反馈是原料，不是开关。</h1>
        <p class="page-sub">对预测、维度或触发器的评价，会先被归类为数据 / 逻辑 / 权重 / 校准等问题，再经过回测与审核，才进入下一版技能卡与权重。单次反馈不会直接改写本次判断。</p>
      </div>
      <div style="text-align:right"><div class="chip"><span class="dot" style="background:var(--mint)"></span>人工在环 · Human-in-the-loop</div></div>
    </section>

    <div class="kpi-grid">
      <div class="kpi-card"><div class="kpi-label">反馈总数</div><div class="kpi-value">${items.length}<span class="small">条</span></div><div class="kpi-sub">所有维度与预测的人工评价</div></div>
      <div class="kpi-card"><div class="kpi-label">待处理</div><div class="kpi-value">${pending}<span class="small">条</span></div><div class="kpi-sub">等待归类 / 回测 / 审核</div></div>
      <div class="kpi-card"><div class="kpi-label">已采纳</div><div class="kpi-value pos">${adopted}<span class="small">条</span></div><div class="kpi-sub">进入下一版权重 / 技能卡校准</div></div>
      <div class="kpi-card"><div class="kpi-label">采纳率</div><div class="kpi-value">${resolved ? Math.round(adopted / resolved * 100) + '%' : '—'}</div><div class="kpi-sub">已处理 ${resolved} 条中的比例</div></div>
    </div>

    <div class="feedback-layout">
      <div class="card pad">
        <div class="card-head"><div><div class="card-kicker">WRITE FEEDBACK</div><h2 class="card-title">写一条人工反馈</h2><p class="card-sub">越具体越有用：指出哪个维度、哪条规则、哪个数据或哪个阈值不对。</p></div></div>
        <form id="feedback-form" class="form-grid" autocomplete="off">
          <div class="form-row-2">
            <div><label class="field-label" for="fb-type">对象类型</label><select class="input" id="fb-type" name="target_type">
              <option value="prediction">预测记录</option><option value="dimension">维度</option><option value="trigger">触发器</option><option value="rule">规则</option><option value="stock">标的</option>
            </select></div>
            <div><label class="field-label" for="fb-target">对象 ID</label><input class="input" id="fb-target" name="target_id" list="feedback-targets" placeholder="预测编号或 D1 / D6…" required /><datalist id="feedback-targets">${targetOptions}</datalist></div>
          </div>
          <div><span class="field-label">你的评价</span>
            <div class="rating-group">
              <label class="rating-option"><input type="radio" name="rating" value="agree" checked /><span>同意</span></label>
              <label class="rating-option"><input type="radio" name="rating" value="partial" /><span>部分同意</span></label>
              <label class="rating-option"><input type="radio" name="rating" value="disagree" /><span>不同意</span></label>
            </div>
          </div>
          <div class="form-row-2">
            <div><label class="field-label" for="fb-error">问题类型</label><select class="input" id="fb-error" name="error_type"><option>逻辑问题</option><option>数据问题</option><option>权重问题</option><option>校准问题</option><option>市场状态变化</option><option>其他</option></select></div>
            <div><label class="field-label" for="fb-reviewer">反馈人</label><input class="input" id="fb-reviewer" name="reviewer" value="研究负责人" /></div>
          </div>
          <div><label class="field-label" for="fb-comment">说明</label><textarea class="input" id="fb-comment" name="comment" placeholder="例如：D6 的主力资金口径在这只票上失真；我认为 20D 的资金权重应下调…"></textarea></div>
          <div><label class="field-label" for="fb-suggest">建议修改</label><input class="input" id="fb-suggest" name="suggested_change" placeholder="可选：建议增加 / 删除 / 调整什么" /></div>
          <div class="field-hint">提交后会进入待处理列表。采纳 = 进入下一轮回测与版本更新；不会直接改变当前这条预测。</div>
          <div style="display:flex;gap:9px;flex-wrap:wrap"><button class="btn btn-primary" type="submit" id="fb-submit">提交反馈</button><button class="btn" type="reset">清空</button></div>
          <div id="fb-form-msg" class="field-hint"></div>
        </form>
        <div class="code-note" style="margin-top:17px"><b>反馈闭环：</b> 提交 → 分类（数据 / 逻辑 / 权重 / 校准 / 状态 / 运气）→ 回测验证 → 人工审核 → 新版本。<br>未采纳也会留档并记录原因；单次结果不好，不会因此改写规则。</div>
      </div>

      <div class="card pad">
        <div class="card-head"><div><div class="card-kicker">FEEDBACK HISTORY</div><h2 class="card-title">反馈记录</h2><p class="card-sub">每条反馈都保留目标、评价、问题类型与处理状态。</p></div></div>
        <div class="feedback-flow">
          <div class="flow-step"><b>01</b><span>提交</span></div><div class="flow-step"><b>02</b><span>归类</span></div><div class="flow-step"><b>03</b><span>验证</span></div><div class="flow-step"><b>04</b><span>审核</span></div><div class="flow-step"><b>05</b><span>生效</span></div>
        </div>
        <div id="feedback-list">${items.length ? items.map(feedbackItem).join('') : `<div class="empty-state"><div class="empty-mark">✎</div><b>还没有人工反馈</b>从左边写下第一条。它会成为技能卡与权重校准的原始经验，而不是被直接塞进模型。</div>`}</div>
      </div>
    </div>
    <p class="footer-note">本页是本地研究记录，没有登录与权限控制；请勿在其中填写个人敏感信息或交易凭证。</p>
  `;

  // 预填：从个股 / 预测抽屉带来的 target
  try {
    const raw = sessionStorage.getItem('mdw_feedback_prefill');
    if (raw) {
      const pre = JSON.parse(raw);
      if (pre.target_type) document.getElementById('fb-type').value = pre.target_type;
      if (pre.target_id) document.getElementById('fb-target').value = pre.target_id;
      sessionStorage.removeItem('mdw_feedback_prefill');
      const msg = document.getElementById('fb-form-msg');
      if (msg) msg.textContent = '已带入对象：' + pre.target_id + '。请补充你的评价。';
    }
  } catch (e) {}

  const form = document.getElementById('feedback-form');
  form.addEventListener('submit', async (ev) => {
    ev.preventDefault();
    const msg = document.getElementById('fb-form-msg');
    const btn = document.getElementById('fb-submit');
    const payload = {
      target_type: document.getElementById('fb-type').value,
      target_id: document.getElementById('fb-target').value.trim(),
      rating: form.querySelector('input[name="rating"]:checked')?.value || 'agree',
      error_type: document.getElementById('fb-error').value,
      comment: document.getElementById('fb-comment').value.trim(),
      suggested_change: document.getElementById('fb-suggest').value.trim(),
      reviewer: document.getElementById('fb-reviewer').value.trim() || '研究负责人',
    };
    if (!payload.target_id) { msg.textContent = '请填写对象 ID。'; return; }
    if (!payload.comment && !payload.suggested_change) { msg.textContent = '请至少填写说明或建议修改。'; return; }
    btn.disabled = true; btn.textContent = '提交中…';
    try {
      await apiPost('/api/feedback', payload);
      toast('反馈已记录，进入待处理列表');
      await render(el);
    } catch (e) {
      msg.textContent = e.message;
      btn.disabled = false; btn.textContent = '提交反馈';
    }
  });

  document.getElementById('feedback-list')?.addEventListener('click', async (ev) => {
    const b = ev.target.closest('[data-resolve]');
    if (!b) return;
    const id = b.dataset.resolve; const status = b.dataset.status;
    b.disabled = true;
    try {
      await apiPost(`/api/feedback/${id}/resolve`, { status, resolution: status === 'adopted' ? '经人工复核采纳；待进入下一轮回测与版本更新。' : '经人工复核未采纳。' });
      toast(status === 'adopted' ? '已标记为采纳（待下一轮校准）' : '已标记为拒绝');
      await render(el);
    } catch (e) {
      toast(e.message, 'error'); b.disabled = false;
    }
  });
}
