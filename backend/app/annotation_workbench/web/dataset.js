/* 导出数据管理：以图片为单位管理 annotation_dataset 的正式导出。
   所有修改直接写回 annotations/{image_id}.json；删除为物理删除。 */
const $ = selector => document.querySelector(selector);
const canvas = $('#dsCanvas');
const ctx = canvas.getContext('2d');

const PATTERN_PALETTE = {
  A: '#e5484d', B: '#2f6fed', C: '#2e9d63', D: '#e08a1e', E: '#7c4dff', F: '#16a3a3'
};

const state = {
  images: [],
  current: null,
  selectedBrickId: null,
  pickMode: false,
  pickPoints: [],
  img: null,
  view: {scale: 1, panX: 0, panY: 0},
  dragging: null,
  panning: null,
  hoverHandle: null
};

let toastTimer = null;

function toast(message) {
  const el = $('#toast');
  el.textContent = message;
  el.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { el.hidden = true; }, 2400);
}

async function api(path, options = {}) {
  const response = await fetch(path, options);
  let body = {};
  try { body = await response.json(); } catch (error) { body = {}; }
  if (!response.ok) throw new Error(body.error || '请求失败');
  return body;
}

function selectedBrick() {
  if (!state.current || !state.selectedBrickId) return null;
  return (state.current.bricks || []).find(brick => brick.brick_id === state.selectedBrickId) || null;
}

function brickQuad(brick) {
  if (!brick) return [];
  if (Array.isArray(brick.quad) && brick.quad.length === 4) return brick.quad;
  const raw = brick.quad_truth || brick.quad_raw || brick.selected_quad || [];
  return Array.isArray(raw) && raw.length === 4 ? raw : [];
}

function displayName(item) {
  return item.source_name || item.image_id;
}

function assetCache(url) {
  return `${url}&t=${encodeURIComponent((state.current && state.current.updated_at) || '')}`;
}

/* ------------------------------------------------------------------ 列表 */
async function loadImages() {
  const keyword = $('#searchInput').value.trim();
  const difficulty = $('#difficultyFilter').value;
  try {
    const result = await api(`/annotate/api/dataset/images?keyword=${encodeURIComponent(keyword)}&difficulty=${encodeURIComponent(difficulty)}`);
    state.images = result.images || [];
    renderImageList();
    $('#datasetSummary').textContent = `共 ${result.total} 张正式导出图片`;
  } catch (error) {
    $('#imageList').innerHTML = `<p class="muted">${escapeHtml(error.message)}</p>`;
  }
}

function renderImageList() {
  const list = $('#imageList');
  $('#imageCount').textContent = `(${state.images.length})`;
  if (!state.images.length) {
    list.innerHTML = '<p class="muted">暂无正式导出数据</p>';
    return;
  }
  list.innerHTML = state.images.map(item => {
    const active = state.current && state.current.image.image_id === item.image_id ? ' active' : '';
    const thumb = item.has_image
      ? `<img src="${item.thumb_url}&t=${encodeURIComponent(item.exported_at || '')}" alt="">`
      : '<i>无图</i>';
    return `<button class="ds-image-item${active}" data-id="${escapeAttr(item.image_id)}" type="button">
      <span class="ds-thumb">${thumb}</span>
      <span class="ds-image-copy">
        <strong>${escapeHtml(displayName(item))}</strong>
        <small>${item.brick_count} 砖 · ${escapeHtml(item.difficulty || '未标')} · ${escapeHtml(item.exported_at || '-')}</small>
      </span>
    </button>`;
  }).join('');
  list.querySelectorAll('.ds-image-item').forEach(button => {
    button.addEventListener('click', () => openImage(button.dataset.id));
  });
}

async function openImage(imageId) {
  try {
    const detail = await api(`/annotate/api/dataset/image?image_id=${encodeURIComponent(imageId)}`);
    state.current = detail;
    state.selectedBrickId = (detail.bricks[0] || {}).brick_id || null;
    state.pickMode = false;
    state.pickPoints = [];
    state.view = {scale: 1, panX: 0, panY: 0};
    state.img = null;
    $('#addBrickBtn').disabled = false;
    $('#deleteImageBtn').disabled = false;
    $('#dsEmpty').hidden = true;
    renderImageList();
    renderImageMeta();
    loadCanvasImage();
    renderBrickList();
    renderBrickEditor();
  } catch (error) {
    toast(error.message);
  }
}

function renderImageMeta() {
  const detail = state.current;
  if (!detail) return;
  const image = detail.image || {};
  $('#imageTitle').textContent = displayName(image);
  $('#imageMeta').textContent = `${image.image_id} · ${image.width || '?'}×${image.height || '?'} · 难度 ${image.difficulty || '未标'} · ${detail.bricks.length} 砖 · 导出于 ${detail.exported_at || '-'}`;
  $('#imageEditor').hidden = false;
  $('#imageEditorEmpty').hidden = true;
  $('#sourceNameInput').value = image.source_path || '';
  $('#difficultySelect').value = image.difficulty || '';
}

/* ------------------------------------------------------------------ 画布 */
function loadCanvasImage() {
  const image = state.current && state.current.image;
  if (!image || !image.has_image) {
    state.img = null;
    draw();
    return;
  }
  const img = new Image();
  img.onload = () => { state.img = img; draw(); };
  img.onerror = () => { state.img = null; toast('原图加载失败'); draw(); };
  img.src = `${image.image_url}&t=${encodeURIComponent(state.current.updated_at || '')}`;
}

function resizeCanvas() {
  const rect = canvas.parentElement.getBoundingClientRect();
  const dpr = window.devicePixelRatio || 1;
  canvas.width = Math.max(1, Math.floor(rect.width * dpr));
  canvas.height = Math.max(1, Math.floor(rect.height * dpr));
  canvas.style.width = `${rect.width}px`;
  canvas.style.height = `${rect.height}px`;
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
}

function baseScale() {
  const img = state.img;
  if (!img) return 1;
  const rect = canvas.parentElement.getBoundingClientRect();
  return Math.min(rect.width / img.width, rect.height / img.height) * 0.96;
}

function imageToScreen(point) {
  const rect = canvas.parentElement.getBoundingClientRect();
  const scale = baseScale() * state.view.scale;
  const drawW = state.img ? state.img.width * scale : 0;
  const drawH = state.img ? state.img.height * scale : 0;
  const ox = (rect.width - drawW) / 2 + state.view.panX;
  const oy = (rect.height - drawH) / 2 + state.view.panY;
  return [point[0] * scale + ox, point[1] * scale + oy];
}

function screenToImage(clientX, clientY) {
  const img = state.img;
  if (!img) return null;
  const rect = canvas.parentElement.getBoundingClientRect();
  const scale = baseScale() * state.view.scale;
  const drawW = img.width * scale;
  const drawH = img.height * scale;
  const ox = (rect.width - drawW) / 2 + state.view.panX;
  const oy = (rect.height - drawH) / 2 + state.view.panY;
  const x = (clientX - rect.left - ox) / scale;
  const y = (clientY - rect.top - oy) / scale;
  return [Math.max(0, Math.min(img.width, round2(x))), Math.max(0, Math.min(img.height, round2(y)))];
}

function round2(value) { return Math.round(Number(value) * 100) / 100; }

function draw() {
  resizeCanvas();
  const rect = canvas.parentElement.getBoundingClientRect();
  ctx.clearRect(0, 0, rect.width, rect.height);
  if (!state.img) {
    if (state.current && !state.current.image.has_image) {
      ctx.fillStyle = '#9ca3af';
      ctx.font = '13px "Microsoft YaHei"';
      ctx.textAlign = 'center';
      ctx.fillText('原图缺失（data/uploads），仍可修改图片属性和文字信息', rect.width / 2, rect.height / 2);
    }
    return;
  }
  const scale = baseScale() * state.view.scale;
  const drawW = state.img.width * scale;
  const drawH = state.img.height * scale;
  const ox = (rect.width - drawW) / 2 + state.view.panX;
  const oy = (rect.height - drawH) / 2 + state.view.panY;
  ctx.drawImage(state.img, ox, oy, drawW, drawH);
  ctx.lineJoin = 'round';
  (state.current.bricks || []).forEach(brick => {
    const quad = brickQuad(brick);
    if (quad.length !== 4) return;
    const points = quad.map(imageToScreen);
    const selected = brick.brick_id === state.selectedBrickId;
    ctx.beginPath();
    points.forEach((point, index) => index ? ctx.lineTo(point[0], point[1]) : ctx.moveTo(point[0], point[1]));
    ctx.closePath();
    ctx.fillStyle = hexToRgba(brick.pattern_color || '#2f6fed', selected ? 0.30 : 0.16);
    ctx.fill();
    ctx.strokeStyle = selected ? '#e5484d' : (brick.pattern_color || '#2f6fed');
    ctx.lineWidth = selected ? 3 : 2;
    ctx.stroke();
    if (selected) {
      points.forEach(point => {
        ctx.beginPath();
        ctx.arc(point[0], point[1], 6, 0, Math.PI * 2);
        ctx.fillStyle = '#fff';
        ctx.fill();
        ctx.strokeStyle = '#e5484d';
        ctx.lineWidth = 2;
        ctx.stroke();
      });
    }
  });
  if (state.pickMode && state.pickPoints.length) {
    const points = state.pickPoints.map(imageToScreen);
    ctx.beginPath();
    points.forEach((point, index) => index ? ctx.lineTo(point[0], point[1]) : ctx.moveTo(point[0], point[1]));
    ctx.strokeStyle = '#f5a623';
    ctx.lineWidth = 2;
    ctx.setLineDash([6, 4]);
    ctx.stroke();
    ctx.setLineDash([]);
    points.forEach(point => {
      ctx.beginPath();
      ctx.arc(point[0], point[1], 5, 0, Math.PI * 2);
      ctx.fillStyle = '#f5a623';
      ctx.fill();
    });
  }
}

function hexToRgba(hex, alpha) {
  const match = /^#?([0-9a-f]{6})$/i.exec(hex || '');
  if (!match) return `rgba(47,111,237,${alpha})`;
  const value = match[1];
  return `rgba(${parseInt(value.slice(0, 2), 16)},${parseInt(value.slice(2, 4), 16)},${parseInt(value.slice(4, 6), 16)},${alpha})`;
}

function pointInPolygon(point, polygon) {
  let inside = false;
  for (let i = 0, j = polygon.length - 1; i < polygon.length; j = i, i += 1) {
    const xi = polygon[i][0], yi = polygon[i][1], xj = polygon[j][0], yj = polygon[j][1];
    const intersect = ((yi > point[1]) !== (yj > point[1])) && (point[0] < ((xj - xi) * (point[1] - yi)) / ((yj - yi) || 1e-6) + xi);
    if (intersect) inside = !inside;
  }
  return inside;
}

function brickAt(imagePoint) {
  const bricks = (state.current && state.current.bricks) || [];
  for (let index = bricks.length - 1; index >= 0; index -= 1) {
    const quad = brickQuad(bricks[index]);
    if (quad.length === 4 && pointInPolygon(imagePoint, quad)) return bricks[index];
  }
  return null;
}

function handleAt(clientX, clientY) {
  const brick = selectedBrick();
  if (!brick) return null;
  const quad = brickQuad(brick);
  const rect = canvas.parentElement.getBoundingClientRect();
  for (let index = 0; index < quad.length; index += 1) {
    const point = imageToScreen(quad[index]);
    const dx = clientX - rect.left - point[0];
    const dy = clientY - rect.top - point[1];
    if (Math.hypot(dx, dy) <= 11) return index;
  }
  return null;
}

/* ------------------------------------------------------------------ 鼠标 */
canvas.addEventListener('pointerdown', event => {
  if (!state.current || !state.img) return;
  const handle = handleAt(event.clientX, event.clientY);
  if (handle !== null) {
    state.dragging = {index: handle};
    canvas.setPointerCapture(event.pointerId);
    return;
  }
  const imagePoint = screenToImage(event.clientX, event.clientY);
  if (!imagePoint) return;
  const brick = brickAt(imagePoint);
  if (brick && !state.pickMode) {
    selectBrick(brick.brick_id);
    return;
  }
  state.panning = {startX: event.clientX, startY: event.clientY, panX: state.view.panX, panY: state.view.panY};
  canvas.setPointerCapture(event.pointerId);
});

canvas.addEventListener('pointermove', event => {
  if (state.dragging) {
    const imagePoint = screenToImage(event.clientX, event.clientY);
    const brick = selectedBrick();
    if (!imagePoint || !brick) return;
    const quad = brickQuad(brick).map(point => [point[0], point[1]]);
    quad[state.dragging.index] = imagePoint;
    brick.quad = quad;
    brick.quad_truth = quad;
    draw();
    return;
  }
  if (state.panning) {
    state.view.panX = state.panning.panX + (event.clientX - state.panning.startX);
    state.view.panY = state.panning.panY + (event.clientY - state.panning.startY);
    draw();
    return;
  }
  if (!state.pickMode) {
    canvas.style.cursor = handleAt(event.clientX, event.clientY) !== null ? 'grab' : 'default';
  }
});

async function finishPointer(event) {
  if (state.dragging) {
    const brick = selectedBrick();
    state.dragging = null;
    if (brick) await saveBrickPoints(brick);
    return;
  }
  if (state.panning) {
    state.panning = null;
    canvas.releasePointerCapture?.(event.pointerId);
  }
}
canvas.addEventListener('pointerup', finishPointer);
canvas.addEventListener('pointercancel', finishPointer);

canvas.addEventListener('click', event => {
  if (!state.pickMode || !state.img) return;
  const imagePoint = screenToImage(event.clientX, event.clientY);
  if (!imagePoint) return;
  state.pickPoints.push(imagePoint);
  if (state.pickPoints.length >= 4) {
    submitNewBrick();
  } else {
    draw();
  }
});

canvas.addEventListener('wheel', event => {
  if (!state.current || !state.img) return;
  event.preventDefault();
  const before = state.view.scale;
  state.view.scale = Math.max(0.35, Math.min(5, state.view.scale * (event.deltaY < 0 ? 1.1 : 0.9)));
  const factor = state.view.scale / before;
  state.view.panX *= factor;
  state.view.panY *= factor;
  draw();
}, {passive: false});

/* ------------------------------------------------------------------ 砖列表/编辑 */
function selectBrick(brickId) {
  state.selectedBrickId = brickId;
  renderBrickList();
  renderBrickEditor();
  draw();
}

function renderBrickList() {
  const detail = state.current;
  const list = $('#brickList');
  if (!detail || !detail.bricks.length) {
    $('#brickCount').textContent = '';
    list.innerHTML = '<p class="muted">暂无砖</p>';
    return;
  }
  $('#brickCount').textContent = `(${detail.bricks.length})`;
  list.innerHTML = detail.bricks.map(brick => {
    const active = brick.brick_id === state.selectedBrickId ? ' selected' : '';
    const color = brick.pattern_color || PATTERN_PALETTE[brick.pattern_type] || '#94a3b8';
    return `<button class="brick-row${active}" data-id="${escapeAttr(brick.brick_id)}" type="button">
      <span class="pattern-dot" style="background:${escapeAttr(color)}"></span>
      <strong>${escapeHtml(brick.brick_id)} · ${escapeHtml(brick.pattern_type || '未分类')}</strong>
      <small>${brick.worth_cleaning ? '值得' : '不值得'} · ${escapeHtml(brick.final_shape || '-')}</small>
    </button>`;
  }).join('');
  list.querySelectorAll('.brick-row').forEach(button => button.addEventListener('click', () => selectBrick(button.dataset.id)));
}

function renderBrickEditor() {
  const brick = selectedBrick();
  $('#brickEmpty').hidden = Boolean(brick);
  $('#brickEditor').hidden = !brick;
  if (!brick) return;
  $('#brickIdLabel').textContent = brick.brick_id;
  $('#worthSelect').value = brick.worth_cleaning ? 'true' : 'false';
  $('#patternSelect').value = brick.pattern_type || '';
  $('#shapeSelect').value = brick.final_shape || 'auto';
  $('#notesInput').value = brick.notes || '';
  $('#cropPreview').src = assetCache(brick.asset_urls.crop);
  $('#finalPreview').src = assetCache(brick.asset_urls.final);
}

/* ------------------------------------------------------------------ 操作 */
async function saveBrickFields() {
  const brick = selectedBrick();
  if (!brick) return;
  const patternType = $('#patternSelect').value;
  try {
    await api('/annotate/api/dataset/brick/update', {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({
        image_id: state.current.image.image_id,
        brick_id: brick.brick_id,
        worth_cleaning: $('#worthSelect').value === 'true',
        pattern_type: patternType,
        pattern_color: patternType ? PATTERN_PALETTE[patternType] : '',
        final_shape: $('#shapeSelect').value,
        notes: $('#notesInput').value
      })
    });
    await reloadCurrent(brick.brick_id);
    toast('砖已保存');
  } catch (error) { toast(error.message); }
}

async function saveBrickPoints(brick) {
  try {
    await api('/annotate/api/dataset/brick/update', {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({image_id: state.current.image.image_id, brick_id: brick.brick_id, points: brickQuad(brick)})
    });
    await reloadCurrent(brick.brick_id);
    toast('四点已保存');
  } catch (error) { toast(error.message); await reloadCurrent(brick.brick_id); }
}

async function deleteBrick() {
  const brick = selectedBrick();
  if (!brick) return;
  if (!confirm(`确定物理删除砖 ${brick.brick_id}？对应裁切/成品/分类素材将一并删除。`)) return;
  try {
    await api('/annotate/api/dataset/brick/delete', {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({image_id: state.current.image.image_id, brick_id: brick.brick_id})
    });
    state.selectedBrickId = null;
    await reloadCurrent();
    toast('砖已物理删除');
  } catch (error) { toast(error.message); }
}

function beginPick() {
  if (!state.current) return;
  state.pickMode = true;
  state.pickPoints = [];
  $('#addBrickBtn').disabled = true;
  $('#cancelPickBtn').hidden = false;
  canvas.classList.add('picking');
  toast('按顺序点击 4 个角点创建一块砖');
  draw();
}

function cancelPick(silent) {
  state.pickMode = false;
  state.pickPoints = [];
  $('#addBrickBtn').disabled = !state.current;
  $('#cancelPickBtn').hidden = true;
  canvas.classList.remove('picking');
  if (!silent) toast('已取消画砖');
  draw();
}

async function submitNewBrick() {
  const points = state.pickPoints.slice(0, 4);
  try {
    const result = await api('/annotate/api/dataset/brick/create', {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({
        image_id: state.current.image.image_id,
        points,
        worth_cleaning: true,
        final_shape: 'auto'
      })
    });
    cancelPick(true);
    await reloadCurrent(result.brick.brick_id);
    toast(`已新增砖 ${result.brick.brick_id}`);
  } catch (error) { toast(error.message); }
}

async function saveImageMeta() {
  if (!state.current) return;
  const sourceName = $('#sourceNameInput').value.trim();
  if (!sourceName) { toast('图片名不能为空'); return; }
  try {
    await api('/annotate/api/dataset/image/update', {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({
        image_id: state.current.image.image_id,
        source_name: sourceName,
        difficulty: $('#difficultySelect').value
      })
    });
    await reloadCurrent(state.selectedBrickId);
    toast('图片属性已保存');
  } catch (error) { toast(error.message); }
}

function openDeleteImageDialog() {
  if (!state.current) return;
  const image = state.current.image;
  $('#deleteImageText').textContent = `将物理删除「${displayName(image)}」的正式导出（annotation + 全部素材 + 索引条目）。`;
  $('#deleteSourceCheck').checked = false;
  $('#deleteImageDialog').hidden = false;
}

async function confirmDeleteImage() {
  if (!state.current) return;
  const deleteSource = $('#deleteSourceCheck').checked;
  const name = displayName(state.current.image);
  try {
    await api('/annotate/api/dataset/image/delete', {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({image_id: state.current.image.image_id, delete_source: deleteSource})
    });
    $('#deleteImageDialog').hidden = true;
    state.current = null;
    state.selectedBrickId = null;
    state.img = null;
    $('#imageTitle').textContent = '选择一张图片';
    $('#imageMeta').textContent = '以图片为单位管理正式导出数据';
    $('#imageEditor').hidden = true;
    $('#imageEditorEmpty').hidden = false;
    $('#addBrickBtn').disabled = true;
    $('#deleteImageBtn').disabled = true;
    $('#brickList').innerHTML = '<p class="muted">暂无砖</p>';
    $('#brickEditor').hidden = true;
    $('#brickEmpty').hidden = false;
    $('#dsEmpty').hidden = false;
    draw();
    await loadImages();
    toast(`已删除 ${name}${deleteSource ? '（含原图与草稿）' : ''}`);
  } catch (error) { toast(error.message); }
}

async function reloadCurrent(selectId) {
  if (!state.current) return;
  const imageId = state.current.image.image_id;
  const detail = await api(`/annotate/api/dataset/image?image_id=${encodeURIComponent(imageId)}`);
  state.current = detail;
  if (selectId && detail.bricks.some(brick => brick.brick_id === selectId)) state.selectedBrickId = selectId;
  state.pickPoints = [];
  state.pickMode = false;
  $('#addBrickBtn').disabled = false;
  $('#cancelPickBtn').hidden = true;
  canvas.classList.remove('picking');
  renderImageList();
  renderImageMeta();
  loadCanvasImage();
  renderBrickList();
  renderBrickEditor();
}

async function reindex() {
  try {
    const result = await api('/annotate/api/dataset/reindex', {method: 'POST'});
    toast(`索引已重建：${result.images} 张图 / ${result.bricks} 块砖`);
    await loadImages();
  } catch (error) { toast(error.message); }
}

/* ------------------------------------------------------------------ 工具 */
function escapeHtml(value) {
  return String(value == null ? '' : value).replace(/[&<>"']/g, char => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
  }[char]));
}
function escapeAttr(value) { return escapeHtml(value); }

document.addEventListener('DOMContentLoaded', () => {
  $('#refreshBtn').addEventListener('click', loadImages);
  $('#searchInput').addEventListener('input', loadImages);
  $('#difficultyFilter').addEventListener('change', loadImages);
  $('#reindexBtn').addEventListener('click', reindex);
  $('#addBrickBtn').addEventListener('click', beginPick);
  $('#cancelPickBtn').addEventListener('click', () => cancelPick(false));
  $('#saveBrickBtn').addEventListener('click', saveBrickFields);
  $('#deleteBrickBtn').addEventListener('click', deleteBrick);
  $('#saveImageBtn').addEventListener('click', saveImageMeta);
  $('#deleteImageBtn').addEventListener('click', openDeleteImageDialog);
  $('#deleteImageCancel').addEventListener('click', () => { $('#deleteImageDialog').hidden = true; });
  $('#deleteImageConfirm').addEventListener('click', confirmDeleteImage);
  document.addEventListener('keydown', event => {
    if (event.key === 'Escape') {
      if (!$('#deleteImageDialog').hidden) $('#deleteImageDialog').hidden = true;
      else if (state.pickMode) cancelPick(false);
    }
    if (event.ctrlKey && event.key.toLowerCase() === 'z' && state.pickMode) {
      event.preventDefault();
      state.pickPoints.pop();
      draw();
    }
  });
  window.addEventListener('resize', draw);
  loadImages();
});