const API = '/api/v1';
const $ = selector => document.querySelector(selector);
const PAGE_TITLES = {
  dashboard: '工作台',
  tasks: '任务中心',
  review: '复核中心',
  pr: 'PR 池',
  patterns: '纹样库',
  cleaning: '清洗管理',
  recognition: '识别管理'
};
let currentPage = 'dashboard';

function escapeHtml(value) {
  return String(value == null ? '' : value)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

async function api(path, options = {}) {
  const response = await fetch(API + path, { credentials: 'same-origin', ...options });
  const body = await response.json().catch(() => ({}));
  if (!response.ok) {
    throw new Error((body.error && body.error.message) || body.detail || `请求失败（${response.status}）`);
  }
  return body;
}

function toast(message) {
  const el = $('#toast');
  el.textContent = message;
  el.hidden = false;
  clearTimeout(el._timer);
  el._timer = setTimeout(() => { el.hidden = true; }, 2400);
}

function statusTag(status) {
  const value = status || '-';
  const cls = value === 'COMPLETED' || value === 'succeeded' || value === 'confirmed'
    ? 'ok'
    : value === 'FAILED' || value === 'CANCELLED' || value === 'failed'
      ? 'bad'
      : value === 'REVIEW_QUEUED' || value === 'REVIEWING' || value === 'pending'
        ? 'warn'
        : '';
  return `<span class="tag ${cls}">${escapeHtml(value)}</span>`;
}

function taskRow(task) {
  return `<tr data-id="${escapeHtml(task.task_id)}">
    <td><code>${escapeHtml((task.task_id || '').slice(0, 8))}</code><div class="muted">${escapeHtml(task.owner?.display_name || '')}</div></td>
    <td>${statusTag(task.status)}</td>
    <td>${statusTag(task.clean_status)}</td>
    <td>${escapeHtml(task.match_level || '-')}</td>
    <td>${escapeHtml(task.created_at || '')}</td>
  </tr>`;
}

function emptyRow(columns, text) {
  return `<tr><td colspan="${columns}" class="muted">${text}</td></tr>`;
}

async function login() {
  try {
    const me = await api('/auth/me');
    $('#userLabel').textContent = `${me.data.display_name || me.data.username} · ${me.data.role}`;
    $('#loginOverlay').hidden = true;
    $('#logoutBtn').hidden = false;
    await go('dashboard');
  } catch (error) {
    $('#loginOverlay').hidden = false;
  }
}

$('#loginForm').addEventListener('submit', async event => {
  event.preventDefault();
  try {
    await api('/auth/login', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ username: $('#username').value, password: $('#password').value })
    });
    await login();
  } catch (error) {
    toast(error.message);
  }
});

$('#logoutBtn').addEventListener('click', async () => {
  await api('/auth/logout', { method: 'POST' }).catch(() => {});
  location.reload();
});

$('#nav').addEventListener('click', event => {
  const button = event.target.closest('button[data-page]');
  if (button) go(button.dataset.page);
});

async function go(page) {
  currentPage = page;
  document.querySelectorAll('.page').forEach(el => { el.hidden = true; });
  document.querySelectorAll('#nav button').forEach(el => {
    el.classList.toggle('active', el.dataset.page === page);
  });
  $(`#${page}`).hidden = false;
  $('#pageTitle').textContent = PAGE_TITLES[page] || page;
  $('#alert').textContent = '';
  try {
    if (page === 'dashboard') await renderDashboard();
    if (page === 'tasks') await renderTasks('tasks');
    if (page === 'review') await renderTasks('review', 'REVIEW_QUEUED');
    if (page === 'pr') await renderPR();
    if (page === 'patterns') await renderPatterns();
    if (page === 'cleaning') await renderCleaning();
    if (page === 'recognition') await renderRecognition();
  } catch (error) {
    $('#alert').textContent = error.message;
    toast(error.message);
  }
}

async function renderDashboard() {
  const [tasks, review, pr, patterns, overview] = await Promise.all([
    api('/tasks?page=1&page_size=1'),
    api('/tasks?status=REVIEW_QUEUED&page=1&page_size=1'),
    api('/intake-drafts?status=pending&page=1&page_size=1'),
    api('/patterns?page=1&page_size=1'),
    api('/monitoring/overview').catch(() => ({ data: {} }))
  ]);
  $('#metricTasks').textContent = tasks.data.total ?? 0;
  $('#metricReview').textContent = review.data.total ?? 0;
  $('#metricPR').textContent = pr.data.total ?? 0;
  $('#metricPatterns').textContent = patterns.data.total ?? 0;
  $('#overviewBox').innerHTML = `<pre>${escapeHtml(JSON.stringify(overview.data, null, 2))}</pre>`;
}

async function renderTasks(page, status) {
  const query = status ? `&status=${status}` : '';
  const payload = await api(`/tasks?page=1&page_size=50${query}`);
  const rows = (payload.data.items || []).map(taskRow).join('');
  $(`#${page}`).innerHTML = `
    <div class="split">
      <div class="panel" style="padding:0;overflow:auto">
        <table class="table"><thead><tr><th>任务</th><th>状态</th><th>清洗</th><th>层级</th><th>创建时间</th></tr></thead>
        <tbody>${rows || emptyRow(5, '暂无任务')}</tbody></table>
      </div>
      <div id="taskDetail" class="panel detail"><p class="muted">选择任务查看详情</p></div>
    </div>`;
  $(`#${page}`).addEventListener('click', event => {
    const row = event.target.closest('tr[data-id]');
    if (row) showTask(row.dataset.id);
  });
  $('#pageHint').textContent = status ? '待复核任务，点击查看并处理' : '点击任务查看详情与清洗操作';
}

async function renderPR() {
  const payload = await api('/pr-pool?status=pending&page=1&page_size=50');
  const rows = (payload.data.items || []).map(item => `<tr>
    <td><code>${escapeHtml((item.task_id || '').slice(0, 8))}</code></td>
    <td>${escapeHtml(item.user_label)}</td>
    <td>${escapeHtml(item.match_level || '-')}</td>
    <td>${escapeHtml(item.candidate_pattern_id || '-')}</td>
    <td>${statusTag(item.status)}</td>
    <td>
      <button class="btn small" data-review="accepted" data-id="${escapeHtml(item.id)}">采纳</button>
      <button class="btn small secondary" data-review="rejected" data-id="${escapeHtml(item.id)}">驳回</button>
    </td>
  </tr>`).join('');
  $('#pr').innerHTML = `<div class="panel" style="padding:0;overflow:auto">
    <table class="table"><thead><tr><th>任务</th><th>用户标记</th><th>层级</th><th>候选款</th><th>状态</th><th>操作</th></tr></thead>
    <tbody>${rows || emptyRow(6, '暂无 PR 池条目')}</tbody></table></div>`;
  $('#pr').addEventListener('click', async event => {
    const button = event.target.closest('button[data-review]');
    if (!button) return;
    try {
      await api(`/pr-pool/${button.dataset.id}/review`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ status: button.dataset.review })
      });
      toast('已处理 PR 条目');
      await renderPR();
    } catch (error) {
      toast(error.message);
    }
  });
  $('#pageHint').textContent = '用户反馈进入 PR 池，采纳/驳回都会留下审计记录';
}

async function renderPatterns() {
  const payload = await api('/patterns?page=1&page_size=50');
  const rows = (payload.data.items || []).map(pattern => `<tr>
    <td><code>${escapeHtml(pattern.code)}</code></td>
    <td>${escapeHtml(pattern.name)}</td>
    <td>${escapeHtml(pattern.parent_pattern_id || '-')}</td>
    <td>${escapeHtml(pattern.color_variant || '-')}</td>
    <td>${statusTag(pattern.status)}</td>
  </tr>`).join('');
  $('#patterns').innerHTML = `<div class="panel" style="padding:0;overflow:auto">
    <table class="table"><thead><tr><th>款号</th><th>名称</th><th>父系列</th><th>颜色变体</th><th>状态</th></tr></thead>
    <tbody>${rows || emptyRow(5, '暂无纹样')}</tbody></table></div>`;
  $('#pageHint').textContent = '纹样库与父子目录关系';
}

async function renderCleaning() {
  const payload = await api('/tasks?page=1&page_size=50');
  const rows = (payload.data.items || []).map(task => `<tr data-id="${escapeHtml(task.task_id)}">
    <td><code>${escapeHtml(task.task_id.slice(0, 8))}</code></td>
    <td>${statusTag(task.status)}</td>
    <td>${statusTag(task.clean_status)}</td>
    <td><code>${escapeHtml((task.current_cleaning_job_id || '').slice(0, 8) || '-')}</code></td>
    <td><button class="btn small secondary" data-retry="${escapeHtml(task.task_id)}">重新清洗</button></td>
  </tr>`).join('');
  $('#cleaning').innerHTML = `<div class="panel" style="padding:0;overflow:auto">
    <table class="table"><thead><tr><th>任务</th><th>任务状态</th><th>清洗状态</th><th>CleaningJob</th><th>操作</th></tr></thead>
    <tbody>${rows || emptyRow(5, '暂无任务')}</tbody></table></div>`;
  $('#cleaning').addEventListener('click', async event => {
    const button = event.target.closest('button[data-retry]');
    if (!button) return;
    await retryCleaning(button.dataset.retry);
  });
  $('#pageHint').textContent = '清洗子状态与 CleaningJob；可重新触发自动清洗';
}

async function renderRecognition() {
  const [overview, metrics] = await Promise.all([
    api('/monitoring/overview').catch(() => ({ data: {} })),
    api('/monitoring/metrics').catch(() => ({ data: {} }))
  ]);
  $('#recognition').innerHTML = `<div class="panel"><h3>识别与系统监控</h3><p class="muted">A/B 通道、队列、耗时与版本状态。</p><pre>${escapeHtml(JSON.stringify({ overview: overview.data, metrics: metrics.data }, null, 2))}</pre></div>`;
  $('#pageHint').textContent = '识别与系统状态';
}

async function retryCleaning(taskId) {
  try {
    const form = new FormData();
    form.append('clean_mode', 'auto');
    await api(`/tasks/${taskId}/cleaning/retry`, { method: 'POST', body: form });
    toast('已重新发起清洗');
    await renderCleaning();
  } catch (error) {
    toast(error.message);
  }
}

async function showTask(taskId) {
  const panel = $('#taskDetail');
  if (!panel) {
    toast('请先打开任务中心');
    return;
  }
  panel.innerHTML = '<p class="muted">加载中…</p>';
  try {
    const payload = await api(`/tasks/${taskId}`);
    const data = payload.data || {};
    const attempt = data.attempt || {};
    const candidates = data.candidates || attempt.candidates || [];
    const rows = candidates.slice(0, 6).map(candidate => `<tr>
      <td>${escapeHtml(candidate.pattern_code || candidate.pattern_id || '')}</td>
      <td>${escapeHtml(candidate.confidence ?? '-')}</td>
      <td>${escapeHtml(candidate.match_level || '')}</td>
    </tr>`).join('');
    panel.innerHTML = `
      <h3>任务 ${escapeHtml(data.task_id.slice(0, 8))}</h3>
      <p>${statusTag(data.status)} ${statusTag(data.clean_status)}</p>
      <p class="muted">层级：${escapeHtml(data.match_level || attempt.match_level || '-')} · 模式：${escapeHtml(data.clean_mode || '-')}</p>
      <div class="form-row"><button class="btn small secondary" id="detailRetry">重新清洗</button></div>
      <table class="table"><thead><tr><th>候选款</th><th>置信度</th><th>层级</th></tr></thead>
      <tbody>${rows || emptyRow(3, '无候选')}</tbody></table>
      <h4>仲裁</h4><pre>${escapeHtml(JSON.stringify(data.arbitration || attempt.arbitration || {}, null, 2))}</pre>
      <h4>完整数据</h4><pre>${escapeHtml(JSON.stringify(data, null, 2))}</pre>`;
    $('#detailRetry').addEventListener('click', () => retryCleaning(taskId));
  } catch (error) {
    panel.innerHTML = `<p class="error">${escapeHtml(error.message)}</p>`;
  }
}

login();
