const API = '/api/v1';
const $ = selector => document.querySelector(selector);
const STEP_ORDER = ['input', 'precheck', 'cleaning', 'recognizing', 'result'];
const TERMINAL_STATUS = new Set(['REVIEW_QUEUED', 'REVIEWING', 'COMPLETED', 'FAILED', 'CANCELLED']);
const MAX_FILE_BYTES = 10 * 1024 * 1024;
const MAX_IMAGE_PIXELS = 20_000_000;

const state = {
  layout: document.body.dataset.layout || 'pc',
  file: null,
  image: null,
  previewUrl: '',
  outputUrl: '',
  taskId: null,
  pollTimer: null,
  zoom: 100,
  rotation: 0,
  crop: 'full',
  busy: false,
  phase: 'input'
};

function toast(message) {
  const el = $('#toast');
  el.textContent = message;
  el.hidden = false;
  clearTimeout(el._timer);
  el._timer = setTimeout(() => { el.hidden = true; }, 2800);
}

function escapeHtml(value) {
  return String(value == null ? '' : value)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

async function api(path, options = {}) {
  const response = await fetch(API + path, {
    credentials: 'same-origin',
    ...options
  });
  const body = await response.json().catch(() => ({}));
  if (!response.ok) {
    const message = (body.error && body.error.message) || body.detail || `请求失败（${response.status}）`;
    throw new Error(message);
  }
  return body;
}

function setPhase(phase) {
  state.phase = phase;
  const current = STEP_ORDER.indexOf(phase);
  document.querySelectorAll('#stepList .step').forEach(el => {
    const index = STEP_ORDER.indexOf(el.dataset.step);
    el.classList.toggle('active', index === current);
    el.classList.toggle('done', index >= 0 && index < current);
  });
  const text = {
    input: '等待拍摄或选择图片',
    precheck: '初检通过，可开始识别',
    cleaning: '正在清洗：定位、吸附、透视',
    recognizing: '清洗完成，正在识别',
    result: '识别完成'
  }[phase] || phase;
  $('#statusText').textContent = text;
  $('#animText').textContent = text;
}

function showWorkspace() {
  $('#loginCard').hidden = true;
  $('#app').hidden = false;
  if ($('#bottomBar')) $('#bottomBar').hidden = false;
}

async function checkLogin() {
  try {
    const me = await api('/auth/me');
    $('#userLabel').textContent = `${me.data.display_name || me.data.username} · ${me.data.role}`;
    $('#logoutBtn').hidden = false;
    showWorkspace();
  } catch (error) {
    $('#loginCard').hidden = false;
    $('#app').hidden = true;
    if ($('#bottomBar')) $('#bottomBar').hidden = true;
  }
}

function initConsent() {
  if (localStorage.getItem('fused_consent') === 'yes') {
    $('#consent').hidden = true;
  }
  $('#consentCheck').addEventListener('change', event => {
    $('#consentAgree').disabled = !event.target.checked;
  });
  $('#consentAgree').addEventListener('click', () => {
    localStorage.setItem('fused_consent', 'yes');
    $('#consent').hidden = true;
  });
  $('#consentDeny').addEventListener('click', () => {
    document.body.innerHTML = '<div class="wrap"><section class="card"><h1>已停止</h1><p class="muted">未同意协议，无法继续使用。</p></section></div>';
  });
}

function initLogin() {
  $('#loginForm').addEventListener('submit', async event => {
    event.preventDefault();
    try {
      await api('/auth/login', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ username: $('#username').value, password: $('#password').value })
      });
      await checkLogin();
    } catch (error) {
      toast(error.message);
    }
  });
  $('#logoutBtn').addEventListener('click', async () => {
    await api('/auth/logout', { method: 'POST' }).catch(() => {});
    location.reload();
  });
}

function readImage(url) {
  return new Promise((resolve, reject) => {
    const image = new Image();
    image.onload = () => resolve(image);
    image.onerror = () => reject(new Error('图片无法解码，请换一张'));
    image.src = url;
  });
}

function updatePreviewTransform() {
  const image = $('#sourceImage');
  image.style.transform = `rotate(${state.rotation}deg) scale(${state.zoom / 100})`;
  $('#zoomValue').textContent = `${state.zoom}%`;
}

function resetEditor() {
  state.zoom = 100;
  state.rotation = 0;
  state.crop = 'full';
  $('#zoomRange').value = '100';
  $('#cropSelect').value = 'full';
  updatePreviewTransform();
}

async function selectFile(file) {
  if (!file) return;
  if (!file.type.startsWith('image/')) {
    toast('请选择图片文件');
    return;
  }
  if (file.size > MAX_FILE_BYTES) {
    toast('图片超过 10MiB，请压缩后重试');
    return;
  }
  const url = URL.createObjectURL(file);
  let image;
  try {
    image = await readImage(url);
  } catch (error) {
    URL.revokeObjectURL(url);
    toast(error.message);
    return;
  }
  if (image.naturalWidth * image.naturalHeight > MAX_IMAGE_PIXELS) {
    URL.revokeObjectURL(url);
    toast('图片像素超过 2000 万，请缩小后重试');
    return;
  }
  if (state.previewUrl) URL.revokeObjectURL(state.previewUrl);
  state.file = file;
  state.image = image;
  state.previewUrl = url;
  resetEditor();
  $('#dropZone').hidden = true;
  $('#sourceImage').src = url;
  $('#sourceImage').hidden = false;
  $('#compare').hidden = true;
  $('#editorPanel').hidden = false;
  $('#resultCard').hidden = true;
  $('#submitBtn').disabled = false;
  $('#resetBtn').hidden = false;
  setPhase('precheck');
}

function cropRect(image, mode) {
  const width = image.naturalWidth;
  const height = image.naturalHeight;
  if (mode === 'center80') {
    return { x: width * 0.1, y: height * 0.1, w: width * 0.8, h: height * 0.8 };
  }
  if (mode === 'square') {
    const side = Math.min(width, height) * 0.8;
    return { x: (width - side) / 2, y: (height - side) / 2, w: side, h: side };
  }
  return { x: 0, y: 0, w: width, h: height };
}

function buildOutputBlob() {
  const rect = cropRect(state.image, state.crop);
  const rotation = state.rotation % 360;
  const scale = Math.min(1, 4096 / Math.max(rect.w, rect.h));
  const drawWidth = Math.max(1, Math.round(rect.w * scale));
  const drawHeight = Math.max(1, Math.round(rect.h * scale));
  const swapped = rotation === 90 || rotation === 270;
  const canvas = document.createElement('canvas');
  canvas.width = swapped ? drawHeight : drawWidth;
  canvas.height = swapped ? drawWidth : drawHeight;
  const context = canvas.getContext('2d');
  context.fillStyle = '#ffffff';
  context.fillRect(0, 0, canvas.width, canvas.height);
  context.translate(canvas.width / 2, canvas.height / 2);
  context.rotate(rotation * Math.PI / 180);
  context.drawImage(
    state.image,
    rect.x, rect.y, rect.w, rect.h,
    -drawWidth / 2, -drawHeight / 2, drawWidth, drawHeight
  );
  return new Promise(resolve => canvas.toBlob(resolve, 'image/png'));
}

async function startRecognition() {
  if (state.busy || !state.file) return;
  state.busy = true;
  $('#submitBtn').disabled = true;
  $('#animOverlay').hidden = false;
  setPhase('cleaning');
  try {
    const blob = await buildOutputBlob();
    if (state.outputUrl) URL.revokeObjectURL(state.outputUrl);
    state.outputUrl = URL.createObjectURL(blob);
    const form = new FormData();
    form.append('file', blob, 'tile.png');
    form.append('clean_mode', 'auto');
    const created = await api('/tasks', {
      method: 'POST',
      headers: { 'Idempotency-Key': crypto.randomUUID() },
      body: form
    });
    state.taskId = created.data.task_id;
    setPhase('recognizing');
    startPolling(state.taskId);
  } catch (error) {
    state.busy = false;
    $('#animOverlay').hidden = true;
    $('#submitBtn').disabled = false;
    setPhase('input');
    toast(error.message);
  }
}

function startPolling(taskId) {
  clearInterval(state.pollTimer);
  state.pollTimer = setInterval(async () => {
    try {
      const payload = await api(`/tasks/${taskId}`);
      const data = payload.data || {};
      const status = data.status || '';
      if (data.clean_status) {
        $('#statusText').textContent = `当前状态：${status} / 清洗：${data.clean_status}`;
      }
      if (data.clean_status === 'needs_review' || data.clean_status === 'failed') {
        clearInterval(state.pollTimer);
        state.busy = false;
        $('#animOverlay').hidden = true;
        renderCleaningFailure(data);
        return;
      }
      if (TERMINAL_STATUS.has(status)) {
        clearInterval(state.pollTimer);
        state.busy = false;
        $('#animOverlay').hidden = true;
        setPhase('result');
        renderResult(data);
      } else if (data.clean_status === 'succeeded') {
        setPhase('recognizing');
      }
    } catch (error) {
      toast(error.message);
    }
  }, 1200);
}

function renderCleaningFailure(data) {
  $('#resultCard').hidden = false;
  $('#resultTop').innerHTML = `
    <div class="result-top">
      <div class="code">自动清洗未完成</div>
      <div class="meta">错误码：${escapeHtml(data.last_error_code || data.clean_status || '未知')}</div>
    </div>`;
  $('#alternatives').hidden = true;
  $('#feedback').innerHTML = '<button class="btn secondary" id="retryCleanBtn">重新自动清洗</button>';
  $('#retryCleanBtn').addEventListener('click', async () => {
    try {
      const form = new FormData();
      form.append('clean_mode', 'auto');
      await api(`/tasks/${state.taskId}/cleaning/retry`, { method: 'POST', body: form });
      $('#resultCard').hidden = true;
      $('#animOverlay').hidden = false;
      state.busy = true;
      setPhase('cleaning');
      startPolling(state.taskId);
    } catch (error) {
      toast(error.message);
    }
  });
  $('#submitBtn').disabled = false;
}

function candidateCard(candidate, ambiguous) {
  if (!candidate) {
    return '<div class="result-top"><div class="code">未收录</div><div class="meta">库中暂无匹配纹样，可标记为新品进入 PR 池。</div></div>';
  }
  const code = candidate.pattern_code || candidate.pattern_id || '未知款号';
  const confidence = candidate.confidence == null ? '-' : candidate.confidence;
  const level = candidate.match_level || '';
  return `
    <div class="result-top">
      <div class="code">${escapeHtml(code)}${ambiguous ? '<span class="badge">可能不是这张</span>' : ''}</div>
      <div class="meta">置信度 ${escapeHtml(confidence)}${level ? ` · ${escapeHtml(level)}` : ''}</div>
    </div>`;
}

function renderResult(data) {
  const candidates = data.candidates || (data.attempt && data.attempt.candidates) || [];
  const top = candidates[0] || null;
  const decision = data.match_decision || (data.attempt && data.attempt.match_decision) || {};
  const arbitration = data.arbitration || (data.attempt && data.attempt.arbitration) || {};
  const ambiguous = arbitration.ambiguous === true || decision.decision === 'ambiguous';
  $('#resultCard').hidden = false;
  $('#resultTop').innerHTML = candidateCard(top, ambiguous);
  const alternatives = candidates.slice(1, 6).map(item => {
    const code = item.pattern_code || item.pattern_id || '候选';
    const confidence = item.confidence == null ? '-' : item.confidence;
    return `<div class="alt"><strong>${escapeHtml(code)}</strong><div class="muted">置信度 ${escapeHtml(confidence)}</div></div>`;
  }).join('');
  $('#alternatives').innerHTML = alternatives || '<p class="muted">没有更多候选。</p>';
  $('#alternatives').hidden = true;
  const feedback = $('#feedback');
  feedback.innerHTML = `
    <button class="btn secondary" data-label="correct">就是这个</button>
    <button class="btn secondary" data-label="wrong">不是这张</button>
    <button class="btn secondary" data-label="not_in_library">库里没有</button>`;
  feedback.querySelectorAll('button').forEach(button => {
    button.addEventListener('click', () => sendFeedback(button.dataset.label, top, decision));
  });
  const before = state.outputUrl || state.previewUrl;
  if (before) $('#beforeImage').src = before;
  const cleanedId = data.current_asset_id || (data.current_asset && data.current_asset.id);
  if (cleanedId) {
    $('#afterImage').src = `${API}/assets/${cleanedId}/content`;
    $('#compare').hidden = false;
  }
  $('#resetBtn').hidden = false;
}

async function sendFeedback(label, top, decision) {
  try {
    await api('/pr-pool', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        task_id: state.taskId,
        candidate_pattern_id: top ? top.pattern_id : null,
        match_level: decision.match_level || (top && top.match_level) || null,
        user_label: label
      })
    });
    if (label === 'wrong') {
      $('#alternatives').hidden = false;
      toast('已记录，下面展开其他可能');
    } else if (label === 'not_in_library') {
      toast('已记录为未收录，进入 PR 池');
    } else {
      toast('已记录反馈，感谢');
    }
  } catch (error) {
    toast(error.message);
  }
}

function resetFlow() {
  clearInterval(state.pollTimer);
  if (state.previewUrl) URL.revokeObjectURL(state.previewUrl);
  if (state.outputUrl) URL.revokeObjectURL(state.outputUrl);
  Object.assign(state, {
    file: null,
    image: null,
    previewUrl: '',
    outputUrl: '',
    taskId: null,
    pollTimer: null,
    zoom: 100,
    rotation: 0,
    crop: 'full',
    busy: false,
    phase: 'input'
  });
  $('#fileInput').value = '';
  $('#dropZone').hidden = false;
  $('#sourceImage').hidden = true;
  $('#editorPanel').hidden = true;
  $('#compare').hidden = true;
  $('#animOverlay').hidden = true;
  $('#resultCard').hidden = true;
  $('#submitBtn').disabled = true;
  $('#resetBtn').hidden = true;
  setPhase('input');
}

function initFilePicker() {
  const dropZone = $('#dropZone');
  const input = $('#fileInput');
  dropZone.addEventListener('click', () => input.click());
  dropZone.addEventListener('keydown', event => {
    if (event.key === 'Enter' || event.key === ' ') {
      event.preventDefault();
      input.click();
    }
  });
  input.addEventListener('change', event => selectFile(event.target.files[0]));
  ['dragenter', 'dragover'].forEach(name => dropZone.addEventListener(name, event => {
    event.preventDefault();
    dropZone.classList.add('drag');
  }));
  ['dragleave', 'drop'].forEach(name => dropZone.addEventListener(name, event => {
    event.preventDefault();
    dropZone.classList.remove('drag');
  }));
  dropZone.addEventListener('drop', event => selectFile(event.dataTransfer.files[0]));
}

function initEditor() {
  $('#zoomRange').addEventListener('input', event => {
    state.zoom = Number(event.target.value);
    updatePreviewTransform();
  });
  $('#rotateBtn').addEventListener('click', () => {
    state.rotation = (state.rotation + 90) % 360;
    updatePreviewTransform();
  });
  $('#cropSelect').addEventListener('change', event => {
    state.crop = event.target.value;
  });
  $('#resetEditBtn').addEventListener('click', resetEditor);
  $('#submitBtn').addEventListener('click', startRecognition);
  $('#resetBtn').addEventListener('click', resetFlow);
  if (state.layout === 'pc') {
    document.addEventListener('keydown', event => {
      if (event.key === 'Enter' && !$('#submitBtn').disabled) startRecognition();
      if (event.key.toLowerCase() === 'r' && state.image) {
        state.rotation = (state.rotation + 90) % 360;
        updatePreviewTransform();
      }
      if (event.key === 'Escape') resetFlow();
    });
  }
}

initConsent();
initLogin();
initFilePicker();
initEditor();
setPhase('input');
checkLogin();
