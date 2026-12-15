const $ = selector => document.querySelector(selector);
const canvas = $('#canvas');
const ctx = canvas.getContext('2d');
const stage = $('#stage');

const state = {
  imageId: null,
  imageName: '',
  img: null,
  points: [],
  bricks: [],
  selectedBrick: null,
  view: { scale: 1, ox: 0, oy: 0 },
  previewBricks: null,
  hiddenBricks: new Set(),
  difficulty: '',
  activePattern: { type: 'A', color: '#e5484d' },
  history: []
};

const PATTERN_PALETTE = [
  { type: 'A', color: '#e5484d' },
  { type: 'B', color: '#2f6fed' },
  { type: 'C', color: '#2e9d63' },
  { type: 'D', color: '#e08a1e' },
  { type: 'E', color: '#7c4dff' },
  { type: 'F', color: '#16a3a3' }
];
let saveTimer = null;
let lastPatternIndex = 0;
let pointerDown = null;
let toastTimer = null;

function round2(value) {
  return Math.round(Number(value) * 100) / 100;
}

function orderQuad(points) {
  const cx = points.reduce((sum, point) => sum + point[0], 0) / points.length;
  const cy = points.reduce((sum, point) => sum + point[1], 0) / points.length;
  const ordered = [...points].sort(
    (a, b) => Math.atan2(a[1] - cy, a[0] - cx) - Math.atan2(b[1] - cy, b[0] - cx)
  );
  let start = 0;
  for (let index = 1; index < ordered.length; index += 1) {
    if (ordered[index][0] + ordered[index][1] < ordered[start][0] + ordered[start][1]) start = index;
  }
  return ordered.slice(start).concat(ordered.slice(0, start)).map(point => [round2(point[0]), round2(point[1])]);
}

function groupPointQuads(points) {
  const quads = [];
  for (let start = 0; start + 4 <= points.length; start += 4) {
    quads.push(orderQuad(points.slice(start, start + 4)));
  }
  return quads;
}

function rebuildBricks() {
  const old = new Map(state.bricks.map(brick => [brick.brick_id, brick]));
  const bricks = [];
  groupPointQuads(state.points).forEach((quad, index) => {
    const brickId = `B${String(index + 1).padStart(3, '0')}`;
    if (state.hiddenBricks.has(brickId)) return;
    const previous = old.get(brickId) || {};
    bricks.push({
      brick_id: brickId,
      point_indices: [index * 4, index * 4 + 1, index * 4 + 2, index * 4 + 3],
      quad,
      worth_cleaning: Boolean(previous.worth_cleaning),
      pattern_type: previous.pattern_type || '',
      pattern_color: previous.pattern_color || '',
      click_count: previous.click_count || 0,
      final_shape: previous.final_shape || 'auto',
      review_status: previous.review_status || 'draft',
      notes: previous.notes || ''
    });
  });
  state.bricks = bricks;
  if (!bricks.some(brick => brick.brick_id === state.selectedBrick)) {
    state.selectedBrick = bricks.length ? bricks[bricks.length - 1].brick_id : null;
  }
}

function selectedBrick() {
  return state.bricks.find(brick => brick.brick_id === state.selectedBrick) || null;
}

function setToast(message, duration = 1800) {
  const toast = $('#toast');
  toast.textContent = message;
  toast.hidden = false;
  clearTimeout(toastTimer);
  if (duration > 0) {
    toastTimer = setTimeout(() => { toast.hidden = true; }, duration);
  }
}

function escapeHtml(value) {
  return String(value == null ? '' : value)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

function fmtMetric(value, digits = 3) {
  if (value === null || value === undefined || value === '') return '—';
  const number = Number(value);
  return Number.isFinite(number) ? number.toFixed(digits) : escapeHtml(value);
}

function fmtPercent(value) {
  if (value === null || value === undefined || value === '') return '—';
  const number = Number(value);
  return Number.isFinite(number) ? `${Math.round(number * 100)}%` : escapeHtml(value);
}

function shapeCell(run) {
  if (!run.final_shape_pred) return '—';
  const mark = run.shape_correct === true ? '✓' : run.shape_correct === false ? '✗' : '';
  const pred = escapeHtml(run.final_shape_pred);
  const truth = escapeHtml(run.final_shape_truth || '—');
  return `${pred} / ${truth} ${mark}`;
}

function difficultyCell(run) {
  if (!run.difficulty_pred) return '—';
  const mark = run.difficulty_correct === true ? '✓' : run.difficulty_correct === false ? '✗' : '';
  const pred = escapeHtml(run.difficulty_pred);
  const truth = escapeHtml(run.difficulty_truth || '—');
  return `${pred} / ${truth} ${mark}`;
}

function selectionCell(run) {
  const values = [run.selection_precision, run.selection_recall, run.selection_f1];
  if (values.every(value => value === undefined || value === null)) return '—';
  return values.map(value => fmtMetric(value, 2)).join(' / ');
}

const RUN_MATRIX_ROWS = [
  { label: '模型', get: run => escapeHtml(run.model || '未标') },
  { label: 'thinking', get: run => (run.thinking_enabled === true ? 'on' : run.thinking_enabled === false ? 'off' : '—') },
  { label: '角点误差 px (VLM)', get: run => fmtMetric(run.corner_error_px, 2) },
  { label: 'VLM IoU', get: run => fmtMetric(run.iou_vlm, 3) },
  { label: '吸附误差 px', get: run => fmtMetric(run.corner_error_snap_px, 2) },
  { label: '吸附 IoU', get: run => fmtMetric(run.iou_snap, 3) },
  { label: '形状 pred / truth', get: shapeCell },
  { label: '宽高比误差', get: run => fmtMetric(run.aspect_error, 3) },
  { label: '难度 pred / truth', get: difficultyCell },
  { label: '选砖 P / R / F1', get: selectionCell },
  { label: 'QC 复核', get: run => (run.needs_review === true ? '需要' : run.needs_review === false ? '通过' : '—') }
];

function runModelLine(run) {
  const thinking = run.thinking_enabled === true ? 'on' : run.thinking_enabled === false ? 'off' : '-';
  return `${escapeHtml(run.model || '未标模型')} · thinking=${thinking} · 批次 ${escapeHtml(run.run_batch_id || '未分批')}`;
}

async function loadRuns() {
  if (!state.imageId) return;
  const box = $('#runList');
  if (!box) return;
  try {
    const response = await fetch(`/annotate/api/runs?image_id=${encodeURIComponent(state.imageId)}`);
    const payload = await response.json();
    const runs = payload.runs || [];
    if (!runs.length) {
      box.innerHTML = '<p class="muted">暂无运行记录</p>';
      return;
    }
    box.innerHTML = runs.map(run => `
      <div class="run-row">
        <div><code>${escapeHtml(run.run_id || 'RUN')}</code></div>
        <div class="muted">${runModelLine(run)}</div>
        <div class="muted">${(run.stages && Object.keys(run.stages).length) || 0} stages</div>
        <button type="button" class="btn btn-compare" data-run-id="${escapeHtml(run.run_id || '')}">对照</button>
      </div>`).join('');
    box.querySelectorAll('button[data-run-id]').forEach(button => {
      button.addEventListener('click', async () => {
        const brick = encodeURIComponent(state.selectedBrick || '');
        const compareUrl = `/annotate/api/runs/compare?image_id=${encodeURIComponent(state.imageId)}&brick_id=${brick}`;
        const result = await fetch(compareUrl).then(r => r.json());
        const target = $('#runCompare');
        target.textContent = JSON.stringify(result, null, 2);
        target.hidden = false;
      });
    });
  } catch (error) {
    box.innerHTML = `<p class="muted">运行记录读取失败：${escapeHtml(error.message)}</p>`;
  }
}

async function loadRunMatrix() {
  if (!state.imageId) return;
  const wrap = $('#runMatrix');
  if (!wrap) return;
  wrap.innerHTML = '<p class="muted">矩阵计算中…</p>';
  try {
    const brick = encodeURIComponent(state.selectedBrick || '');
    const url = `/annotate/api/runs/matrix?image_id=${encodeURIComponent(state.imageId)}&brick_id=${brick}`;
    const response = await fetch(url);
    const matrix = await response.json();
    const groups = matrix.groups || [];
    if (!groups.length) {
      wrap.innerHTML = '<p class="muted">暂无运行记录，先接收一次预测运行。</p>';
      return;
    }
    wrap.innerHTML = groups.map(group => {
      const summary = group.summary || {};
      const head = group.runs.map(run => `
        <th><code>${escapeHtml(run.run_id || 'RUN')}</code>
        <div class="muted">${escapeHtml(run.model || '未标')}</div></th>`).join('');
      const body = RUN_MATRIX_ROWS.map(row => `
        <tr><th>${row.label}</th>${group.runs.map(run => `<td>${row.get(run)}</td>`).join('')}</tr>`
      ).join('');
      const batch = escapeHtml(group.run_batch_id || '未分批');
      const summaryLine = [
        `吸附 IoU 均值 ${fmtMetric(summary.mean_iou_snap, 3)}`,
        `形状准确率 ${fmtPercent(summary.shape_accuracy)}`,
        `难度准确率 ${fmtPercent(summary.difficulty_accuracy)}`,
        `选砖 F1 均值 ${fmtMetric(summary.mean_selection_f1, 3)}`
      ].join(' · ');
      return `
        <div class="run-group">
          <div class="run-group-title">批次 <code>${batch}</code> · ${group.runs.length} 次运行</div>
          <div class="run-summary">${summaryLine}</div>
          <div class="run-matrix-scroll"><table class="run-matrix">
            <thead><tr><th>指标</th>${head}</tr></thead>
            <tbody>${body}</tbody>
          </table></div>
        </div>`;
    }).join('');
  } catch (error) {
    wrap.innerHTML = `<p class="muted">矩阵读取失败：${escapeHtml(error.message)}</p>`;
  }
}

function refreshRuns() {
  loadRuns();
  loadRunMatrix();
}

function setSaveStatus(text, saved = false) {
  const node = $('#saveStatus');
  node.textContent = text;
  node.classList.toggle('saved', saved);
}

function snapshot() {
  return {
    points: JSON.parse(JSON.stringify(state.points)),
    bricks: JSON.parse(JSON.stringify(state.bricks)),
    difficulty: state.difficulty,
    hiddenBricks: [...state.hiddenBricks]
  };
}

function pushHistory() {
  state.history.push(snapshot());
  if (state.history.length > 50) state.history.shift();
}

function undoHistory() {
  if (!state.history.length) {
    setToast('没有可撤销的操作');
    return;
  }
  const previous = state.history.pop();
  state.points = previous.points;
  state.bricks = previous.bricks;
  state.difficulty = previous.difficulty;
  state.hiddenBricks = new Set(previous.hiddenBricks);
  state.selectedBrick = null;
  rebuildBricks();
  invalidateReview();
  updateUI();
  draw();
  scheduleSave();
}

function scheduleSave() {
  if (!state.imageId) return;
  setSaveStatus('草稿待保存…');
  clearTimeout(saveTimer);
  saveTimer = setTimeout(saveDraft, 450);
}

async function saveDraft() {
  if (!state.imageId) return;
  try {
    const response = await fetch('/annotate/api/draft', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        image_id: state.imageId,
        points: state.points,
        bricks: state.bricks,
        difficulty: state.difficulty
      })
    });
    if (!response.ok) throw new Error('保存失败');
    setSaveStatus('草稿已自动保存', true);
  } catch (error) {
    setSaveStatus('草稿保存失败', false);
  }
}

async function loadDraft() {
  if (!state.imageId) return;
  try {
    const response = await fetch(`/annotate/api/draft?image_id=${encodeURIComponent(state.imageId)}`);
    const payload = await response.json();
    const draft = payload.draft;
    if (!draft || !Array.isArray(draft.points) || !draft.points.length) return;
    state.points = draft.points;
    state.bricks = Array.isArray(draft.bricks) ? draft.bricks : [];
    state.difficulty = draft.difficulty || '';
    state.history = [];
    rebuildBricks();
    draw();
    updateUI();
    setToast('已恢复上次草稿');
  } catch (error) {
    // 没有草稿属于正常情况
  }
}

function invalidateReview() {
  state.previewBricks = null;
  state.bricks.forEach(brick => { brick.review_status = 'draft'; });
}

function updateUI() {
  const points = state.points.length;
  const remainder = points % 4;
  const bricks = state.bricks.length;
  const worth = state.bricks.filter(brick => brick.worth_cleaning).length;
  $('#pointCount').textContent = `${points} 个点`;
  $('#brickCount').textContent = `${bricks} 块砖`;
  $('#worthSummary').textContent = bricks ? `（值得 ${worth} / 共 ${bricks}）` : '';
  $('#remainderHint').textContent = points
    ? (remainder === 0 ? '已达到 4 的倍数，可以生成预览' : `还差 ${4 - remainder} 个点完成当前砖（总点数必须为 4 的倍数）`)
    : '';

  const list = $('#brickList');
  list.innerHTML = '';
  if (!state.bricks.length) {
    list.innerHTML = '<p class="muted">还没有砖块</p>';
  } else {
    state.bricks.forEach(brick => {
      const row = document.createElement('div');
      row.className = `brick-row${brick.brick_id === state.selectedBrick ? ' selected' : ''}`;
      row.dataset.id = brick.brick_id;
      row.innerHTML = `<span class="pattern-dot" style="background:${brick.pattern_color || '#94a3b8'}"></span>
        <span class="id">${brick.brick_id}</span>
        <span class="badge ${brick.worth_cleaning ? 'worth' : 'notworth'}">${brick.worth_cleaning ? (brick.pattern_type || '值得') : '不值得'}</span>
        <span class="muted">点击 ${brick.click_count || 0} 次</span>`;
      row.addEventListener('click', () => selectBrick(brick.brick_id));
      list.appendChild(row);
    });
  }

  const current = selectedBrick();
  $('#selectedInfo').textContent = current
    ? `${current.brick_id} · 建议 ${shapeLabel(suggestShape(current.quad))} · 纹样 ${current.pattern_type || '未分类'} · 点击 ${current.click_count || 0} 次`
    : '点击砖或列表选中';
  $('#shapeSelect').value = current ? current.final_shape : 'auto';
  $('#difficultySelect').value = state.difficulty || '';
  $('#previewBtn').disabled = !(state.img && points > 0 && remainder === 0 && bricks > 0);
  const reviewed = state.bricks.length > 0 && state.bricks.every(
    brick => brick.review_status === 'approved' || brick.review_status === 'rejected'
  );
  const approved = state.bricks.filter(brick => brick.review_status === 'approved').length;
  const draftCount = state.bricks.filter(brick => brick.review_status === 'draft').length;
  $('#exportBtn').disabled = !(reviewed && approved > 0 && state.difficulty);
  let exportHint = '';
  if (!state.img) exportHint = '请先上传一张图片';
  else if (!state.bricks.length) exportHint = '请先点角点生成砖';
  else if (draftCount) exportHint = `还有 ${draftCount} 块砖未在预览里「通过/驳回」`;
  else if (!approved) exportHint = '没有复核通过的砖，至少通过 1 块才能导出';
  else if (!state.difficulty) exportHint = '请先选择图片难度 L1 / L2 / L3';
  else exportHint = '可以正式导出';
  $('#exportHint').textContent = exportHint;
  $('#exportBtn').title = exportHint;
  $('#reviewStatus').textContent = state.previewBricks
    ? `复核进度：已处理 ${state.bricks.filter(brick => brick.review_status !== 'draft').length} / ${bricks}，通过 ${approved} 块`
    : '先生成预览，再逐块通过/驳回。';
  renderPalette();
}

function renderPalette() {
  const box = $('#patternPalette');
  if (!box) return;
  box.innerHTML = '';
  PATTERN_PALETTE.forEach((pattern, index) => {
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'pattern-chip';
    button.style.setProperty('--chip', pattern.color);
    button.textContent = `${index + 1} · ${pattern.type}`;
    button.title = `点击 ${index + 1} 次 = 纹样 ${pattern.type}`;
    box.appendChild(button);
  });
}

function shapeLabel(shape) {
  return ({ auto: '自动', square: '正方形', rect_2_1: '2:1 长条', rect_1_2: '1:2 长条', rect_custom: '按原比例' })[shape] || shape;
}

function suggestShape(quad) {
  const width = (distance(quad[0], quad[1]) + distance(quad[2], quad[3])) / 2;
  const height = (distance(quad[1], quad[2]) + distance(quad[3], quad[0])) / 2;
  const ratio = width / Math.max(height, 0.0001);
  if (ratio >= 0.85 && ratio <= 1.15) return 'square';
  if (ratio >= 1.7 && ratio <= 2.3) return 'rect_2_1';
  if (ratio >= 0.43 && ratio <= 0.59) return 'rect_1_2';
  return 'rect_custom';
}

function distance(a, b) {
  return Math.hypot(a[0] - b[0], a[1] - b[1]);
}

function selectBrick(brickId) {
  state.selectedBrick = brickId;
  updateUI();
  draw();
}

function cycleBrick(brick) {
  if (!brick) return;
  pushHistory();
  const current = Number(brick.click_count) || 0;
  const next = (current + 1) % (PATTERN_PALETTE.length + 1);
  if (next === 0) {
    brick.worth_cleaning = false;
    brick.pattern_type = '';
    brick.pattern_color = '';
    brick.click_count = 0;
  } else {
    const pattern = PATTERN_PALETTE[next - 1];
    brick.worth_cleaning = true;
    brick.click_count = next;
    brick.pattern_type = pattern.type;
    brick.pattern_color = pattern.color;
  }
  brick.review_status = 'draft';
  state.selectedBrick = brick.brick_id;
  state.previewBricks = null;
  updateUI();
  draw();
  scheduleSave();
}

function toggleWorth(brick) {
  cycleBrick(brick);
}


function resizeCanvas() {
  const rect = stage.getBoundingClientRect();
  canvas.width = Math.max(1, Math.floor(rect.width));
  canvas.height = Math.max(1, Math.floor(rect.height));
  draw();
}

function fitView() {
  if (!state.img) return;
  resizeCanvas();
  const rect = stage.getBoundingClientRect();
  const scale = Math.min(
    (rect.width - 48) / state.img.naturalWidth,
    (rect.height - 48) / state.img.naturalHeight,
    1.5
  );
  state.view.scale = Math.max(0.05, scale);
  state.view.ox = (rect.width - state.img.naturalWidth * state.view.scale) / 2;
  state.view.oy = (rect.height - state.img.naturalHeight * state.view.scale) / 2;
  updateZoomLabel();
  draw();
}

function updateZoomLabel() {
  $('#zoomLabel').textContent = `${Math.round(state.view.scale * 100)}%`;
}

function toScreen(point) {
  return [state.view.ox + point[0] * state.view.scale, state.view.oy + point[1] * state.view.scale];
}

function toImage(clientX, clientY) {
  const rect = canvas.getBoundingClientRect();
  return [
    (clientX - rect.left - state.view.ox) / state.view.scale,
    (clientY - rect.top - state.view.oy) / state.view.scale
  ];
}

function draw() {
  ctx.clearRect(0, 0, canvas.width, canvas.height);
  if (!state.img) return;
  ctx.drawImage(
    state.img,
    state.view.ox,
    state.view.oy,
    state.img.naturalWidth * state.view.scale,
    state.img.naturalHeight * state.view.scale
  );

  const orderedBricks = [...state.bricks].sort((a, b) => {
    const aSelected = a.brick_id === state.selectedBrick ? 1 : 0;
    const bSelected = b.brick_id === state.selectedBrick ? 1 : 0;
    return aSelected - bSelected;
  });
  orderedBricks.forEach(brick => {
    const screen = brick.quad.map(toScreen);
    ctx.beginPath();
    screen.forEach((point, index) => {
      if (index === 0) ctx.moveTo(point[0], point[1]);
      else ctx.lineTo(point[0], point[1]);
    });
    ctx.closePath();
    if (brick.worth_cleaning) {
      ctx.save();
      ctx.globalAlpha = 0.28;
      ctx.fillStyle = brick.pattern_color || '#2f6fed';
      ctx.fill();
      ctx.restore();
    }
    const isSelected = brick.brick_id === state.selectedBrick;
    // 选中框红色；其他框蓝色。选中框最后绘制，叠在旧框上时以红色覆盖。
    ctx.strokeStyle = isSelected ? '#e5484d' : '#2f6fed';
    ctx.lineWidth = isSelected ? 3 : 1.8;
    ctx.stroke();

    const cx = screen.reduce((sum, point) => sum + point[0], 0) / 4;
    const cy = screen.reduce((sum, point) => sum + point[1], 0) / 4;
    ctx.font = 'bold 12px "Microsoft YaHei", sans-serif';
    ctx.textAlign = 'center';
    ctx.textBaseline = 'middle';
    ctx.lineWidth = 4;
    ctx.strokeStyle = 'rgba(15, 23, 42, 0.85)';
    const label = brick.worth_cleaning ? `${brick.brick_id} ${brick.pattern_type || ''}` : brick.brick_id;
    ctx.strokeText(label, cx, cy);
    ctx.fillStyle = brick.worth_cleaning ? '#ffffff' : '#e2e8f0';
    ctx.fillText(label, cx, cy);
  });

  // 先画旧/非选中角点（蓝），再画选中砖的角点（红）；重合点会被红色覆盖。
  const pointOrder = [...Array(state.points.length).keys()].sort((a, b) => {
    const ownerA = state.bricks[Math.floor(a / 4)];
    const ownerB = state.bricks[Math.floor(b / 4)];
    const selectedA = ownerA && ownerA.brick_id === state.selectedBrick ? 1 : 0;
    const selectedB = ownerB && ownerB.brick_id === state.selectedBrick ? 1 : 0;
    return selectedA - selectedB;
  });
  pointOrder.forEach(index => {
    const point = state.points[index];
    const owner = state.bricks[Math.floor(index / 4)];
    const isSelected = owner && owner.brick_id === state.selectedBrick;
    const [x, y] = toScreen(point);
    ctx.beginPath();
    ctx.arc(x, y, isSelected ? 7 : 6, 0, Math.PI * 2);
    ctx.fillStyle = isSelected ? '#e5484d' : owner ? '#2f6fed' : '#f5a623';
    ctx.fill();
    ctx.strokeStyle = '#ffffff';
    ctx.lineWidth = 2;
    ctx.stroke();
    ctx.fillStyle = '#ffffff';
    ctx.font = 'bold 9px Consolas, monospace';
    ctx.textAlign = 'center';
    ctx.textBaseline = 'middle';
    ctx.fillText(String(index + 1), x, y);
  });
}

function findPointIndex(imageX, imageY) {
  const threshold = 12 / state.view.scale;
  for (let index = state.points.length - 1; index >= 0; index -= 1) {
    if (distance(state.points[index], [imageX, imageY]) <= threshold) return index;
  }
  return -1;
}

function pointInPolygon(point, polygon) {
  let inside = false;
  for (let i = 0, j = polygon.length - 1; i < polygon.length; j = i, i += 1) {
    const [xi, yi] = polygon[i];
    const [xj, yj] = polygon[j];
    const intersect = ((yi > point[1]) !== (yj > point[1]))
      && (point[0] < ((xj - xi) * (point[1] - yi)) / (yj - yi) + xi);
    if (intersect) inside = !inside;
  }
  return inside;
}

function brickAt(imageX, imageY) {
  for (let index = state.bricks.length - 1; index >= 0; index -= 1) {
    if (pointInPolygon([imageX, imageY], state.bricks[index].quad)) return state.bricks[index];
  }
  return null;
}

function snapPoint(imageX, imageY) {
  if (!state.img || !$('#snapToggle').checked) return [imageX, imageY];
  const radius = 12;
  const x0 = Math.max(0, Math.floor(imageX - radius));
  const y0 = Math.max(0, Math.floor(imageY - radius));
  const width = Math.min(state.img.naturalWidth - x0, radius * 2 + 1);
  const height = Math.min(state.img.naturalHeight - y0, radius * 2 + 1);
  if (width < 3 || height < 3) return [imageX, imageY];
  const off = document.createElement('canvas');
  off.width = width; off.height = height;
  const octx = off.getContext('2d');
  octx.drawImage(state.img, x0, y0, width, height, 0, 0, width, height);
  const data = octx.getImageData(0, 0, width, height).data;
  const gray = (x, y) => {
    const index = (y * width + x) * 4;
    return (data[index] + data[index + 1] + data[index + 2]) / 3;
  };
  let best = { score: -1, x: imageX, y: imageY };
  for (let y = 1; y < height - 1; y += 1) {
    for (let x = 1; x < width - 1; x += 1) {
      const gradient = Math.abs(gray(x + 1, y) - gray(x - 1, y)) + Math.abs(gray(x, y + 1) - gray(x, y - 1));
      const distance = Math.hypot(x0 + x - imageX, y0 + y - imageY);
      const score = gradient * (1 - 0.35 * distance / radius);
      if (score > best.score) best = { score, x: x0 + x + 0.5, y: y0 + y + 0.5 };
    }
  }
  return best.score > 0 ? [best.x, best.y] : [imageX, imageY];
}

function addPoint(imageX, imageY) {
  if (!state.img) return;
  if (imageX < 0 || imageY < 0 || imageX > state.img.naturalWidth || imageY > state.img.naturalHeight) {
    setToast('点在图片范围内才有效');
    return;
  }
  pushHistory();
  [imageX, imageY] = snapPoint(imageX, imageY);
  state.points.push([round2(imageX), round2(imageY)]);
  rebuildBricks();
  invalidateReview();
  if (state.points.length % 4 === 0) {
    const latest = state.bricks[state.bricks.length - 1];
    state.selectedBrick = latest ? latest.brick_id : null;
    setToast(`已自动生成 ${latest ? latest.brick_id : '新砖'}`);
  }
  updateUI();
  draw();
  scheduleSave();
}

function undoPoint() {
  undoHistory();
}

function clearAll() {
  if (state.points.length && !window.confirm('清空当前图片上的所有点与砖？')) return;
  pushHistory();
  state.points = [];
  state.bricks = [];
  state.selectedBrick = null;
  state.previewBricks = null;
  state.hiddenBricks = new Set();
  updateUI();
  draw();
  scheduleSave();
}

function markBrickAt(imageX, imageY) {
  const brick = brickAt(imageX, imageY);
  if (!brick) return;
  pushHistory();
  brick.worth_cleaning = true;
  brick.click_count = 1;
  brick.pattern_type = PATTERN_PALETTE[0].type;
  brick.pattern_color = PATTERN_PALETTE[0].color;
  brick.review_status = 'draft';
  state.selectedBrick = brick.brick_id;
  state.previewBricks = null;
  updateUI();
  draw();
  scheduleSave();
}

canvas.addEventListener('pointerdown', event => {
  if (!state.img) return;
  if (event.button === 1 || event.button === 2) {
    event.preventDefault();
    pointerDown = {
      type: 'pan',
      startX: event.clientX,
      startY: event.clientY,
      startOx: state.view.ox,
      startOy: state.view.oy,
      moved: false
    };
    canvas.setPointerCapture(event.pointerId);
    return;
  }
  const [imageX, imageY] = toImage(event.clientX, event.clientY);
  if (event.altKey) {
    addPoint(imageX, imageY);
    return;
  }
  if (event.shiftKey) {
    pointerDown = { type: 'paint', startX: event.clientX, startY: event.clientY, moved: false };
    canvas.setPointerCapture(event.pointerId);
    markBrickAt(imageX, imageY);
    return;
  }
  const pointIndex = findPointIndex(imageX, imageY);
  if (pointIndex >= 0) {
    pointerDown = {
      type: 'point',
      index: pointIndex,
      startX: event.clientX,
      startY: event.clientY,
      startImage: [imageX, imageY],
      moved: false
    };
    canvas.setPointerCapture(event.pointerId);
    return;
  }
  const brick = brickAt(imageX, imageY);
  if (brick) {
    pointerDown = {
      type: 'brick',
      brick,
      startX: event.clientX,
      startY: event.clientY,
      startOx: state.view.ox,
      startOy: state.view.oy,
      moved: false
    };
    canvas.setPointerCapture(event.pointerId);
    return;
  }
  pointerDown = {
    type: 'canvas',
    startX: event.clientX,
    startY: event.clientY,
    startImage: [imageX, imageY],
    startOx: state.view.ox,
    startOy: state.view.oy,
    moved: false
  };
  canvas.setPointerCapture(event.pointerId);
});

canvas.addEventListener('pointermove', event => {
  if (!state.img || !pointerDown) return;
  const dx = event.clientX - pointerDown.startX;
  const dy = event.clientY - pointerDown.startY;
  const moved = Math.hypot(dx, dy) > 4;
  if (pointerDown.type === 'point' && moved) {
    if (!pointerDown.historyPushed) {
      pushHistory();
      pointerDown.historyPushed = true;
    }
    pointerDown.moved = true;
    const [imageX, imageY] = toImage(event.clientX, event.clientY);
    state.points[pointerDown.index] = [
      round2(Math.max(0, Math.min(imageX, state.img.naturalWidth))),
      round2(Math.max(0, Math.min(imageY, state.img.naturalHeight)))
    ];
    rebuildBricks();
    invalidateReview();
    updateUI();
    draw();
    scheduleSave();
    return;
  }
  if ((pointerDown.type === 'canvas' || pointerDown.type === 'brick' || pointerDown.type === 'pan') && moved) {
    pointerDown.type = 'pan';
    pointerDown.moved = true;
    state.view.ox = pointerDown.startOx + dx;
    state.view.oy = pointerDown.startOy + dy;
    draw();
    return;
  }
  if (pointerDown.type === 'pan' && !moved) {
    return;
  }
  if (pointerDown.type === 'paint') {
    const [imageX, imageY] = toImage(event.clientX, event.clientY);
    markBrickAt(imageX, imageY);
  }
});

window.addEventListener('pointerup', () => {
  if (!pointerDown) return;
  const action = pointerDown;
  pointerDown = null;
  if (action.type === 'point' && !action.moved) {
    addPoint(action.startImage[0], action.startImage[1]);
  } else if (action.type === 'brick' && !action.moved) {
    toggleWorth(action.brick);
  } else if (action.type === 'canvas' && !action.moved) {
    addPoint(action.startImage[0], action.startImage[1]);
  }
});

canvas.addEventListener('contextmenu', event => event.preventDefault());

canvas.addEventListener('wheel', event => {
  if (!state.img) return;
  event.preventDefault();
  const rect = canvas.getBoundingClientRect();
  const mouseX = event.clientX - rect.left;
  const mouseY = event.clientY - rect.top;
  const oldScale = state.view.scale;
  const nextScale = Math.max(0.05, Math.min(8, oldScale * (event.deltaY < 0 ? 1.12 : 0.89)));
  state.view.ox = mouseX - (mouseX - state.view.ox) * (nextScale / oldScale);
  state.view.oy = mouseY - (mouseY - state.view.oy) * (nextScale / oldScale);
  state.view.scale = nextScale;
  updateZoomLabel();
  draw();
}, { passive: false });

$('#refreshRunsBtn').addEventListener('click', refreshRuns);
$('#matrixBtn').addEventListener('click', loadRunMatrix);
$('#fitBtn').addEventListener('click', fitView);
$('#undoBtn').addEventListener('click', undoPoint);
$('#clearBtn').addEventListener('click', clearAll);

$('#applyWorthBtn').addEventListener('click', () => {
  toggleWorth(selectedBrick());
});

$('#deleteBrickBtn').addEventListener('click', () => {
  const current = selectedBrick();
  if (!current) return;
  pushHistory();
  state.hiddenBricks.add(current.brick_id);
  rebuildBricks();
  invalidateReview();
  updateUI();
  draw();
  scheduleSave();
});

$('#shapeSelect').addEventListener('change', event => {
  const current = selectedBrick();
  if (!current) return;
  pushHistory();
  current.final_shape = event.target.value;
  current.review_status = 'draft';
  updateUI();
  scheduleSave();
});

$('#difficultySelect').addEventListener('change', event => {
  pushHistory();
  state.difficulty = event.target.value;
  updateUI();
  scheduleSave();
});

function renderReviewGrid(previewBricks) {
  const grid = $('#previewGrid');
  grid.innerHTML = '';
  previewBricks.forEach(item => {
    const brick = state.bricks.find(entry => entry.brick_id === item.brick_id);
    const status = brick ? brick.review_status : 'draft';
    const card = document.createElement('div');
    card.className = `preview-card ${status === 'approved' ? 'approved' : status === 'rejected' ? 'rejected' : ''}`;
    card.innerHTML = `
      <div class="preview-images">
        <figure><img src="${item.crop_url}" alt="裁切"><figcaption>只裁切</figcaption></figure>
        <figure><img src="${item.final_url}" alt="成品"><figcaption>${shapeLabel(item.final_shape)} ${item.final_width}×${item.final_height}</figcaption></figure>
      </div>
      <div class="preview-meta">
        <strong>${item.brick_id}</strong>
        <span>${brick && brick.worth_cleaning ? '值得清洗' : '不值得清洗'}</span>
        <span>建议 ${shapeLabel(item.suggested_shape)}</span>
      </div>
      <div class="preview-actions">
        <button data-status="approved" class="${status === 'approved' ? 'active' : ''}">通过</button>
        <button data-status="rejected" class="${status === 'rejected' ? 'active' : ''}">驳回</button>
      </div>`;
    card.querySelectorAll('[data-status]').forEach(button => {
      button.addEventListener('click', () => {
        const target = state.bricks.find(entry => entry.brick_id === item.brick_id);
        if (!target) return;
        target.review_status = button.dataset.status;
        renderReviewGrid(state.previewBricks);
        updateUI();
        scheduleSave();
      });
    });
    grid.appendChild(card);
  });
  $('#reviewSummary').textContent = `已处理 ${state.bricks.filter(brick => brick.review_status !== 'draft').length} / ${state.bricks.length}`;
}

async function generatePreview() {
  const remainder = state.points.length % 4;
  if (!state.points.length || remainder !== 0) {
    setToast('总角点数必须是 4 的倍数');
    return;
  }
  try {
    const response = await fetch('/annotate/api/preview', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        image_id: state.imageId,
        points: state.points,
        difficulty: state.difficulty,
        bricks: state.bricks.map(brick => ({
          brick_id: brick.brick_id,
          worth_cleaning: brick.worth_cleaning,
          pattern_type: brick.pattern_type,
          pattern_color: brick.pattern_color,
          click_count: brick.click_count || 0,
          final_shape: brick.final_shape,
          review_status: brick.review_status,
          notes: brick.notes
        }))
      })
    });
    const payload = await response.json();
    if (!response.ok) throw new Error(payload.error || '生成预览失败');
    state.previewBricks = payload.bricks;
    payload.bricks.forEach(item => {
      const brick = state.bricks.find(entry => entry.brick_id === item.brick_id);
      if (brick) brick.final_shape = item.final_shape;
    });
    renderReviewGrid(state.previewBricks);
    $('#previewModal').hidden = false;
    updateUI();
    scheduleSave();
  } catch (error) {
    setToast(error.message || '生成预览失败');
  }
}

$('#previewBtn').addEventListener('click', generatePreview);

$('#closePreviewBtn').addEventListener('click', () => {
  $('#previewModal').hidden = true;
});

$('#approveAllBtn').addEventListener('click', () => {
  if (!state.previewBricks) return;
  state.bricks.forEach(brick => { brick.review_status = 'approved'; });
  renderReviewGrid(state.previewBricks);
  updateUI();
  scheduleSave();
});

$('#rejectAllBtn').addEventListener('click', () => {
  if (!state.previewBricks) return;
  state.bricks.forEach(brick => { brick.review_status = 'rejected'; });
  renderReviewGrid(state.previewBricks);
  updateUI();
  scheduleSave();
});

$('#exportBtn').addEventListener('click', async () => {
  if (!state.difficulty) {
    setToast('请先选择图片难度 L1 / L2 / L3', 4000);
    $('#difficultySelect').focus();
    return;
  }
  const button = $('#exportBtn');
  button.disabled = true;
  button.textContent = '正在导出…';
  $('#exportHint').textContent = '正在生成裁切图和成品，请稍候…';
  setToast('正在导出，请稍候…', 0);
  try {
    const response = await fetch('/annotate/api/export', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        image_id: state.imageId,
        points: state.points,
        difficulty: state.difficulty,
        bricks: state.bricks.map(brick => ({
          brick_id: brick.brick_id,
          worth_cleaning: brick.worth_cleaning,
          pattern_type: brick.pattern_type,
          pattern_color: brick.pattern_color,
          click_count: brick.click_count || 0,
          final_shape: brick.final_shape,
          review_status: brick.review_status,
          notes: brick.notes
        }))
      })
    });
    const payload = await response.json();
    if (!response.ok) throw new Error(payload.error || '导出失败');
    setToast(`导出完成：${payload.exported} 块砖已写入 annotation_dataset${payload.pipeline ? `，${payload.pipeline}` : ''}`, 5000);
    $('#reviewStatus').textContent = `导出完成：${payload.exported} 块通过，${payload.rejected} 块驳回`;
    $('#exportHint').textContent = `导出完成：${payload.exported} 块砖已写入 annotation_dataset`;
    button.textContent = '已导出 ✓';
    setTimeout(() => { button.textContent = '正式导出'; }, 2500);
  } catch (error) {
    setToast(error.message || '导出失败', 5000);
    $('#exportHint').textContent = `导出失败：${error.message || '未知错误'}`;
    button.textContent = '正式导出';
  } finally {
    const reviewed = state.bricks.length > 0 && state.bricks.every(
      brick => brick.review_status === 'approved' || brick.review_status === 'rejected'
    );
    const approved = state.bricks.filter(brick => brick.review_status === 'approved').length;
    button.disabled = !(reviewed && approved > 0 && state.difficulty);
  }
});

function readFileAsDataURL(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result);
    reader.onerror = () => reject(new Error('读取图片失败'));
    reader.readAsDataURL(file);
  });
}

async function uploadFile(file) {
  if (!file || !file.type.startsWith('image/')) {
    setToast('请选择图片文件');
    return;
  }
  try {
    setToast('正在读取图片…');
    const data = await readFileAsDataURL(file);
    const response = await fetch('/annotate/api/upload', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ name: file.name, data })
    });
    const payload = await response.json();
    if (!response.ok) throw new Error(payload.error || '上传失败');
    state.imageId = payload.image_id;
    state.imageName = file.name;
state.points = [];
  state.bricks = [];
  state.selectedBrick = null;
  state.previewBricks = null;
  state.hiddenBricks = new Set();
  state.history = [];
  state.difficulty = '';
  $('#imageInfo').textContent = `${file.name} · ${payload.width} × ${payload.height}`;
    $('#emptyHint').hidden = true;
    const image = new Image();
    image.onload = () => {
      state.img = image;
      $('#emptyHint').hidden = true;
      fitView();
      updateUI();
      loadDraft();
      loadRuns();
      loadRunMatrix();
    };
    image.onerror = () => {
      setToast('图片加载失败，请重新选择');
      $('#emptyHint').hidden = false;
    };
    image.src = `/annotate/api/image?id=${encodeURIComponent(payload.image_id)}`;
    setToast('图片已载入');
  } catch (error) {
    setToast(error.message || '上传失败');
  }
}

$('#fileInput').addEventListener('change', event => {
  if (event.target.files[0]) uploadFile(event.target.files[0]);
  event.target.value = '';
});

const dropZone = $('#dropZone');
['dragenter', 'dragover'].forEach(name => {
  dropZone.addEventListener(name, event => {
    event.preventDefault();
    dropZone.classList.add('over');
  });
});
['dragleave', 'drop'].forEach(name => {
  dropZone.addEventListener(name, event => {
    event.preventDefault();
    dropZone.classList.remove('over');
  });
});
dropZone.addEventListener('drop', event => {
  if (event.dataTransfer.files[0]) uploadFile(event.dataTransfer.files[0]);
});
dropZone.addEventListener('click', () => $('#fileInput').click());
stage.addEventListener('dragover', event => event.preventDefault());
stage.addEventListener('drop', event => {
  event.preventDefault();
  event.stopPropagation();
  if (event.dataTransfer.files[0]) uploadFile(event.dataTransfer.files[0]);
});
window.addEventListener('dragover', event => event.preventDefault());
window.addEventListener('drop', event => {
  if (event.defaultPrevented) return;
  event.preventDefault();
  if (event.dataTransfer.files[0]) uploadFile(event.dataTransfer.files[0]);
});

window.addEventListener('keydown', event => {
  if (event.ctrlKey && event.key.toLowerCase() === 'z') {
    event.preventDefault();
    undoPoint();
  } else if (event.key === 'Delete' && state.selectedBrick) {
    $('#deleteBrickBtn').click();
  } else if (event.key.toLowerCase() === 'w') {
    toggleWorth(selectedBrick());
  }
});

window.addEventListener('resize', resizeCanvas);
if (window.ResizeObserver) {
  new ResizeObserver(() => resizeCanvas()).observe(stage);
}
resizeCanvas();
updateUI();
/* ---------------------------------------------------------------------------
   产品接入补丁：按 ?image_id= 打开产品已登记好的原图（来自识别任务，不经过上传）
   --------------------------------------------------------------------------- */
async function openRegisteredImage(imageId) {
  try {
    const response = await fetch(`/annotate/api/image/info?image_id=${encodeURIComponent(imageId)}`);
    const payload = await response.json();
    if (!response.ok) throw new Error(payload.error || '图片不存在');
    state.imageId = payload.image_id;
    state.imageName = payload.name;
    state.points = [];
    state.bricks = [];
    state.selectedBrick = null;
    state.previewBricks = null;
    state.hiddenBricks = new Set();
    state.history = [];
    state.difficulty = '';
    $('#imageInfo').textContent = `${payload.name} · ${payload.width} × ${payload.height}`;
    $('#emptyHint').hidden = true;
    const image = new Image();
    image.onload = () => {
      state.img = image;
      fitView();
      updateUI();
      loadDraft();
      loadRuns();
      loadRunMatrix();
    };
    image.onerror = () => setToast('图片加载失败，请回管理后台重新进入标注');
    image.src = `/annotate/api/image?id=${encodeURIComponent(payload.image_id)}`;
  } catch (error) {
    setToast(error.message || '打开图片失败');
  }
}
const registeredImageId = new URLSearchParams(location.search).get('image_id');
if (registeredImageId) openRegisteredImage(registeredImageId);
