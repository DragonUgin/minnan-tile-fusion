/* 清洗流水线舞台：把后端发布的真实阶段事件，变成一段连续运动的画面。
   画面上的每个点、每条线、每个数字都来自事件本身（归一化坐标 0..1），没有装饰性假动画。 */

export const STAGE_DEFS = [
  { key: "precheck", title: "图片初检", hint: "清晰度与文件大小" },
  { key: "vlm_locate", title: "VLM 四角选点", hint: "视觉模型采样定位整砖" },
  { key: "cv_snap", title: "四边算法吸附", hint: "逐边贴合真实砖缝" },
  { key: "warp", title: "裁切 · 透视矫正", hint: "整砖拉正为方图" },
  { key: "qc", title: "质检", hint: "边缘支持度与缝隙残留" },
  { key: "recognize", title: "识别层仲裁", hint: "与花砖库比对，只返回一张" },
];

const TAU = Math.PI * 2;
const easeInOut = (t) => (t < 0.5 ? 2 * t * t : 1 - Math.pow(-2 * t + 2, 2) / 2);
const lerp = (a, b, t) => a + (b - a) * t;
const lerpPoint = (p, q, t) => [lerp(p[0], q[0], t), lerp(p[1], q[1], t)];
const lerpQuad = (p, q, t) => p.map((point, index) => lerpPoint(point, q[index], t));
const clamp01 = (v) => Math.max(0, Math.min(1, v));

/* ---------- 单应矩阵（四点法） ---------- */
function solveLinear(matrix, vector) {
  const n = vector.length;
  const a = matrix.map((row, i) => [...row, vector[i]]);
  for (let col = 0; col < n; col += 1) {
    let pivot = col;
    for (let r = col + 1; r < n; r += 1) if (Math.abs(a[r][col]) > Math.abs(a[pivot][col])) pivot = r;
    if (Math.abs(a[pivot][col]) < 1e-12) return null;
    [a[col], a[pivot]] = [a[pivot], a[col]];
    for (let r = 0; r < n; r += 1) {
      if (r === col) continue;
      const factor = a[r][col] / a[col][col];
      for (let c = col; c <= n; c += 1) a[r][c] -= factor * a[col][c];
    }
  }
  return a.map((row, i) => row[n] / row[i]);
}

/** 求把 src 四点映到 dst 四点的 3×3 单应矩阵。 */
export function homography(src, dst) {
  const matrix = [];
  const vector = [];
  for (let i = 0; i < 4; i += 1) {
    const [x, y] = src[i];
    const [u, v] = dst[i];
    matrix.push([x, y, 1, 0, 0, 0, -u * x, -u * y]);
    vector.push(u);
    matrix.push([0, 0, 0, x, y, 1, -v * x, -v * y]);
    vector.push(v);
  }
  const h = solveLinear(matrix, vector);
  if (!h) return null;
  return [h[0], h[1], h[2], h[3], h[4], h[5], h[6], h[7], 1];
}

export function applyH(H, x, y) {
  const w = H[6] * x + H[7] * y + H[8];
  if (Math.abs(w) < 1e-12) return null;
  return [(H[0] * x + H[1] * y + H[2]) / w, (H[3] * x + H[4] * y + H[5]) / w];
}

/** 三点仿射：求把 src 三角形映到 dst 三角形的 canvas 变换参数（m11,m12,m21,m22,dx,dy）。 */
function affine(src, dst) {
  const matrix = src.map(([x, y]) => [x, y, 1]);
  const u = solveLinear(matrix, dst.map((p) => p[0]));
  const v = solveLinear(matrix, dst.map((p) => p[1]));
  if (!u || !v) return null;
  return [u[0], v[0], u[1], v[1], u[2], v[2]];
}

export class PipelineStage {
  constructor(canvas, { onCaption, onStage } = {}) {
    this.canvas = canvas;
    canvas.__stage = this;
    this.ctx = canvas.getContext("2d");
    this.onCaption = onCaption || (() => {});
    this.onStage = onStage || (() => {});
    this.reduced = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    this.image = null;
    this.queue = [];
    this.current = null;
    this.state = {
      samples: [],
      selected: null,
      snap: null,
      mask: 0,
      warp: null,
      warpImage: null,
      swap: 0,
      qc: null,
      focus: 0,
    };
    this.caption = { title: "", detail: "" };
    this.resize = this.resize.bind(this);
    this.observer = new ResizeObserver(this.resize);
    this.observer.observe(canvas.parentElement);
    this.resize();
    this.raf = null;
    this.lastFrame = 0;
  }

  destroy() {
    this.observer.disconnect();
    if (this.raf) cancelAnimationFrame(this.raf);
  }

  resize() {
    const host = this.canvas.parentElement;
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    const width = Math.max(1, host.clientWidth);
    const height = Math.max(1, host.clientHeight);
    this.canvas.width = Math.round(width * dpr);
    this.canvas.height = Math.round(height * dpr);
    this.dpr = dpr;
    this.w = width;
    this.h = height;
    this.layout();
    this.requestFrame();
  }

  setImage(image) {
    this.image = image;
    this.layout();
    this.requestFrame();
  }

  layout() {
    if (!this.image || !this.w) return;
    this.iw = this.image.naturalWidth || this.image.width;
    this.ih = this.image.naturalHeight || this.image.height;
    const scale = Math.min(this.w / this.iw, this.h / this.ih);
    this.scale = scale;
    this.ox = (this.w - this.iw * scale) / 2;
    this.oy = (this.h - this.ih * scale) / 2;
    const side = Math.min(this.w, this.h) * 0.84;
    this.square = { x: (this.w - side) / 2, y: (this.h - side) / 2, side };
  }

  /** 归一化坐标 → 画布像素 */
  pt(point) {
    return [this.ox + point[0] * this.iw * this.scale, this.oy + point[1] * this.ih * this.scale];
  }

  quadPx(quad) {
    return (quad || []).map((p) => this.pt(p));
  }

  setCaption(title, detail) {
    this.caption = { title, detail };
    this.onCaption(title, detail);
  }

  requestFrame() {
    if (this.raf) return;
    this.raf = requestAnimationFrame((time) => {
      this.raf = null;
      this.frame(time);
    });
  }

  /** 入队一段动画：run(t) 只负责推进状态；绘制统一由 render 完成。 */
  enqueue(anim) {
    this.queue.push(anim);
    if (!this.current) this.next();
  }

  next() {
    this.current = this.queue.shift() || null;
    if (!this.current) {
      this.requestFrame();
      return;
    }
    const speed = this.queue.length >= 2 ? 0.55 : this.queue.length === 1 ? 0.8 : 1;
    this.current.duration = Math.max(80, (this.current.duration || 900) * speed * (this.reduced ? 0.15 : 1));
    this.current.started = performance.now();
    if (this.current.onStart) this.current.onStart(this);
    this.requestFrame();
  }

  frame(time) {
    if (this.current) {
      const anim = this.current;
      const t = clamp01((time - anim.started) / anim.duration);
      anim.run(t, this, anim);
      if (t >= 1) {
        if (anim.onEnd) anim.onEnd(this, anim);
        this.current = null;
        this.next();
      }
    }
    this.render();
    if (this.current) this.requestFrame();
  }

  /* ---------- 事件 → 动画 ---------- */
  feed(event, index = 0) {
    const s = this.state;
    switch (event.stage) {
      case "manual_quad":
      case "vlm_sample": {
        const sample = { quad: event.quad, appear: 0, alpha: 1, color: event.stage === "manual_quad" ? "#f8ebcf" : ["#e0a23a", "#8fd3c8", "#f3a58f", "#c9b6f2"][index % 4], label: event };
        s.samples.forEach((other) => {
          other.targetAlpha = 0.28;
        });
        s.samples.push(sample);
        const total = event.total || 1;
        const conf = event.confidence != null ? ` · 置信度 ${Number(event.confidence).toFixed(2)}` : "";
        this.enqueue({
          duration: event.stage === "manual_quad" ? 600 : 950,
          onStart: () =>
            this.setCaption(
              event.stage === "manual_quad" ? "人工四角" : `视觉模型采样 ${event.index + 1}/${total}`,
              `${event.prompt ? `提示词「${event.prompt}」` : ""}${conf}${event.note ? ` · ${String(event.note).slice(0, 40)}` : ""}`,
            ),
          run: (t) => {
            sample.appear = t;
            s.samples.forEach((other) => {
              other.alpha = lerp(other.alpha, other.targetAlpha ?? 1, 0.18);
            });
          },
        });
        break;
      }
      case "vlm_selected": {
        const selected = { quad: event.quad_raw, target: event.quad_presnapped || event.quad_raw, move: 0, pulse: 0 };
        s.selected = selected;
        this.enqueue({
          duration: 1100,
          onStart: () =>
            this.setCaption(
              "几何评分选优",
              `${event.candidate_count || 1} 个候选 · 采用分 ${Number(event.select_score || 0).toFixed(3)} · 长宽比 ${Number(event.aspect || 0).toFixed(2)}`,
            ),
          run: (t) => {
            s.samples.forEach((other) => {
              other.targetAlpha = 0;
              other.alpha = lerp(other.alpha, 0, 0.2);
            });
            selected.move = easeInOut(t);
            selected.pulse = t > 0.8 ? (t - 0.8) / 0.2 : 0;
          },
        });
        break;
      }
      case "snap": {
        const edges = (event.edges || []).map((edge) => ({ ...edge, progress: 0 }));
        s.snap = { quadSource: event.quad_source, quadSnapped: event.quad_snapped || event.quad_source, edges, corners: 0 };
        const edgeLabels = ["上边", "右边", "下边", "左边"];
        edges.forEach((edge, i) => {
          this.enqueue({
            duration: 760,
            onStart: () => {
              const offset = edge.offset != null ? `位移 ${Number(edge.offset).toFixed(1)} px` : "";
              const angle = edge.angle_deg != null ? `转角 ${Number(edge.angle_deg).toFixed(2)}°` : "";
              const score = edge.score != null ? `梯度 ${Number(edge.score).toFixed(3)}` : "";
              this.setCaption(`吸附 · ${edgeLabels[i] || `边 ${i + 1}（${i + 1}/4）`}`, [offset, angle, score].filter(Boolean).join(" · "));
            },
            run: (t) => {
              edge.progress = easeInOut(t);
            },
          });
        });
        this.enqueue({
          duration: 520,
          onStart: () => this.setCaption("四角重建", "四条吸附线的交点即为矫正用四角"),
          run: (t) => {
            s.snap.corners = easeInOut(t);
            s.selected = null;
          },
        });
        break;
      }
      case "warp": {
        s.warp = { t: 0, quadFinal: event.quad_final, hold: 0 };
        this.enqueue({
          duration: 1900,
          onStart: () =>
            this.setCaption(
              "裁切 · 透视矫正",
              `输出 ${event.output_size.width}×${event.output_size.height} px · ${event.shape === "long" ? "长条形" : "正方形"} · 长宽比 ${Number(event.aspect).toFixed(2)}`,
            ),
          run: (t, stage) => {
            s.mask = Math.min(1, s.mask + t * 0.02);
            s.warp.t = easeInOut(clamp01(t / 0.78));
            s.focus = easeInOut(clamp01((t - 0.55) / 0.45));
            if (t >= 1 && stage.onWarpDone) stage.onWarpDone();
          },
        });
        break;
      }
      case "qc": {
        const supports = (s.snap?.edges || []).map((edge) => edge.score);
        const mean = supports.length ? supports.reduce((a, b) => a + b, 0) / supports.length : 1;
        s.qc = { t: 0, supports: supports.map((v) => (v == null ? 0.5 : Math.min(1, v / (mean || 1) * 0.75 + 0.25))), residue: event.border_residue, needsReview: event.needs_review };
        this.enqueue({
          duration: 1300,
          onStart: () =>
            this.setCaption(
              "质检",
              `边缘支持度均值 ${Number(event.edge_support ?? 0).toFixed(3)} · 缝隙残留 ${Number(event.border_residue ?? 0).toFixed(3)}${event.needs_review ? " · 建议人工看一眼" : ""}`,
            ),
          run: (t) => {
            s.qc.t = easeInOut(t);
          },
        });
        break;
      }
      default:
        break;
    }
  }

  /** 把后端保存的 trace 还原成事件序列（刷新页面或人工四角时使用）。 */
  replay(trace, imagePixels) {
    const stages = (trace && trace.stages) || {};
    const norm = (quad) => {
      if (!quad || !imagePixels) return quad;
      const maxX = Math.max(...quad.map((p) => p[0]));
      return maxX <= 1.001 ? quad : quad.map(([x, y]) => [x / imagePixels[0], y / imagePixels[1]]);
    };
    const events = [];
    if (stages.vlm_locate?.quad_raw_pred) events.push({ stage: "vlm_sample", quad: norm(stages.vlm_locate.quad_raw_pred), confidence: stages.vlm_locate.confidence, index: 0, total: 1 });
    if (stages.cv_snap) events.push({ stage: "snap", quad_source: norm(stages.cv_snap.source_quad), quad_snapped: norm(stages.cv_snap.quad_snapped_pred), edges: (trace.progress || []).find((e) => e.stage === "snap")?.edges || [] });
    if (stages.warp) events.push({ stage: "warp", quad_final: norm(stages.warp.quad_final_pred), output_size: stages.warp.final_rect_pred, aspect: stages.warp.final_rect_pred?.aspect, shape: stages.warp.final_shape_pred });
    if (stages.qc) events.push({ stage: "qc", edge_support: stages.qc.edge_support, border_residue: stages.qc.border_residue, needs_review: stages.qc.needs_review });
    events.forEach((event) => this.feed(event));
  }

  /** 用真实清洗成品替换本地重绘（几何一致，像素以后端为准）。 */
  setRectifiedImage(image) {
    this.state.warpImage = image;
    this.enqueue({
      duration: 700,
      onStart: () => {},
      run: (t) => {
        this.state.swap = easeInOut(t);
      },
    });
    this.requestFrame();
  }

  /* ---------- 绘制 ---------- */
  polygon(quad, { stroke, width, fill, dash, progress = 1, alpha = 1 }) {
    const ctx = this.ctx;
    if (!quad || quad.length < 4) return;
    ctx.save();
    ctx.globalAlpha = alpha;
    ctx.lineJoin = "round";
    ctx.lineWidth = width;
    ctx.strokeStyle = stroke;
    if (fill) {
      ctx.beginPath();
      quad.forEach((p, i) => (i ? ctx.lineTo(p[0], p[1]) : ctx.moveTo(p[0], p[1])));
      ctx.closePath();
      ctx.fillStyle = fill;
      ctx.fill();
    }
    if (progress < 1) {
      let total = 0;
      const lengths = quad.map((p, i) => {
        const q = quad[(i + 1) % 4];
        const len = Math.hypot(q[0] - p[0], q[1] - p[1]);
        total += len;
        return len;
      });
      let remaining = total * progress;
      ctx.beginPath();
      quad.forEach((p, i) => {
        const q = quad[(i + 1) % 4];
        if (remaining <= 0) return;
        const seg = Math.min(1, remaining / lengths[i]);
        ctx.moveTo(p[0], p[1]);
        ctx.lineTo(lerp(p[0], q[0], seg), lerp(p[1], q[1], seg));
        remaining -= lengths[i];
      });
      ctx.stroke();
    } else {
      if (dash) ctx.setLineDash(dash);
      ctx.beginPath();
      quad.forEach((p, i) => (i ? ctx.lineTo(p[0], p[1]) : ctx.moveTo(p[0], p[1])));
      ctx.closePath();
      ctx.stroke();
    }
    ctx.restore();
  }

  handle(point, { radius = 7, fill = "#f8ebcf", stroke = "#2a211b", scale = 1, alpha = 1 }) {
    const ctx = this.ctx;
    ctx.save();
    ctx.globalAlpha = alpha;
    ctx.translate(point[0], point[1]);
    ctx.scale(Math.max(0.001, scale), Math.max(0.001, scale));
    ctx.beginPath();
    ctx.arc(0, 0, radius, 0, TAU);
    ctx.fillStyle = fill;
    ctx.fill();
    ctx.lineWidth = 2.5;
    ctx.strokeStyle = stroke;
    ctx.stroke();
    ctx.restore();
  }

  line(a, b, { stroke, width, alpha = 1, dash }) {
    const ctx = this.ctx;
    ctx.save();
    ctx.globalAlpha = alpha;
    ctx.strokeStyle = stroke;
    ctx.lineWidth = width;
    ctx.lineCap = "round";
    if (dash) ctx.setLineDash(dash);
    ctx.beginPath();
    ctx.moveTo(a[0], a[1]);
    ctx.lineTo(b[0], b[1]);
    ctx.stroke();
    ctx.restore();
  }

  drawWarped(quadNorm, t) {
    const { ctx, image, iw, ih, square } = this;
    const srcQuad = quadNorm.map(([x, y]) => [x * iw, y * ih]);
    const dstSquare = [
      [square.x, square.y],
      [square.x + square.side, square.y],
      [square.x + square.side, square.y + square.side],
      [square.x, square.y + square.side],
    ];
    // 目标方形按进度 t 从照片中的四角位置“长”到舞台中央
    const dstQuad = lerpQuad(this.quadPx(quadNorm), dstSquare, t);
    const H = homography(dstQuad, srcQuad);
    if (!H) return;
    const n = 12;
    const grid = [];
    for (let j = 0; j <= n; j += 1) {
      grid.push([]);
      for (let i = 0; i <= n; i += 1) {
        const u = i / n;
        const v = j / n;
        const dx = lerp(dstQuad[0][0], dstQuad[1][0], u) + (lerp(dstQuad[3][0], dstQuad[2][0], u) - lerp(dstQuad[0][0], dstQuad[1][0], u)) * v;
        const dy = lerp(dstQuad[0][1], dstQuad[1][1], u) + (lerp(dstQuad[3][1], dstQuad[2][1], u) - lerp(dstQuad[0][1], dstQuad[1][1], u)) * v;
        grid[j].push({ dst: [dx, dy], src: applyH(H, dx, dy) });
      }
    }
    ctx.save();
    const paper = "#f8ebcf";
    ctx.beginPath();
    dstQuad.forEach((p, i) => (i ? ctx.lineTo(p[0], p[1]) : ctx.moveTo(p[0], p[1])));
    ctx.closePath();
    ctx.fillStyle = paper;
    ctx.fill();
    ctx.clip();
    const drawTri = (a, b, c) => {
      if (!a.src || !b.src || !c.src) return;
      const m = affine([a.src, b.src, c.src], [a.dst, b.dst, c.dst]);
      if (!m) return;
      ctx.save();
      ctx.beginPath();
      ctx.moveTo(a.dst[0], a.dst[1]);
      ctx.lineTo(b.dst[0], b.dst[1]);
      ctx.lineTo(c.dst[0], c.dst[1]);
      ctx.closePath();
      ctx.clip();
      ctx.transform(m[0], m[1], m[2], m[3], m[4], m[5]);
      ctx.drawImage(image, 0, 0);
      ctx.restore();
    };
    for (let j = 0; j < n; j += 1) {
      for (let i = 0; i < n; i += 1) {
        const a = grid[j][i];
        const b = grid[j][i + 1];
        const c = grid[j + 1][i + 1];
        const d = grid[j + 1][i];
        drawTri(a, b, c);
        drawTri(a, c, d);
      }
    }
    ctx.restore();
  }

  render() {
    const { ctx, w, h, dpr } = this;
    if (!w) return;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, w, h);
    const s = this.state;
    ctx.fillStyle = s.focus > 0 ? `rgba(243,234,216,${s.focus})` : "#2a211b";
    ctx.fillRect(0, 0, w, h);
    if (!this.image) return;

    // 原图（矫正过程中逐渐淡出到纸面）
    const baseAlpha = 1 - s.focus * 0.92;
    ctx.save();
    ctx.globalAlpha = baseAlpha;
    ctx.drawImage(this.image, this.ox, this.oy, this.iw * this.scale, this.ih * this.scale);
    ctx.restore();

    // 四角外遮罩
    if (s.mask > 0 || s.focus > 0) {
      const quad = s.snap ? this.quadPx(s.snap.quadSnapped) : s.selected ? this.quadPx(s.selected.quad) : null;
      if (quad) {
        ctx.save();
        ctx.beginPath();
        ctx.rect(0, 0, w, h);
        quad.forEach((p, i) => (i ? ctx.lineTo(p[0], p[1]) : ctx.moveTo(p[0], p[1])));
        ctx.closePath();
        ctx.fillStyle = `rgba(42,33,27,${0.55 * Math.max(s.mask, s.focus)})`;
        ctx.fill("evenodd");
        ctx.restore();
      }
    }

    // VLM 采样框
    s.samples.forEach((sample) => {
      if (sample.alpha <= 0.01) return;
      const quad = this.quadPx(sample.quad);
      this.polygon(quad, { stroke: sample.color, width: 2, fill: hexA(sample.color, 0.08), alpha: sample.alpha * sample.appear, progress: sample.appear });
      quad.forEach((p, i) => {
        const local = clamp01((sample.appear - i * 0.12) / 0.4);
        if (local > 0) this.handle(p, { radius: 5, fill: sample.color, scale: local, alpha: sample.alpha });
      });
    });

    // 选中候选：从原始四角滑向预吸附四角
    if (s.selected) {
      const quad = this.quadPx(lerpQuad(s.selected.quad, s.selected.target, s.selected.move));
      this.polygon(quad, { stroke: "#f8ebcf", width: 2.5, progress: 1, alpha: 0.95 });
      quad.forEach((p) => this.handle(p, { radius: 7, scale: 1 + s.selected.pulse * 0.25 }));
      if (s.selected.pulse > 0) {
        ctx.save();
        ctx.globalAlpha = 1 - s.selected.pulse;
        this.polygon(quad, { stroke: "#e0a23a", width: 8, alpha: 1 - s.selected.pulse, progress: s.selected.pulse });
        ctx.restore();
      }
    }

    // 吸附：探针带 + 滑动线 + 交点
    if (s.snap) {
      const src = this.quadPx(s.snap.quadSource);
      const dst = this.quadPx(s.snap.quadSnapped);
      s.snap.edges.forEach((edge, i) => {
        if (edge.progress <= 0) return;
        const p1 = src[i];
        const p2 = src[(i + 1) % 4];
        const q1 = dst[i];
        const q2 = dst[(i + 1) % 4];
        const a = lerpPoint(p1, q1, edge.progress);
        const b = lerpPoint(p2, q2, edge.progress);
        const nx = -(p2[1] - p1[1]);
        const ny = p2[0] - p1[0];
        const len = Math.hypot(nx, ny) || 1;
        const band = 26;
        const ux = (nx / len) * band;
        const uy = (ny / len) * band;
        ctx.save();
        ctx.globalAlpha = 0.22 * Math.min(1, edge.progress * 2);
        ctx.beginPath();
        ctx.moveTo(p1[0] - ux, p1[1] - uy);
        ctx.lineTo(p2[0] - ux, p2[1] - uy);
        ctx.lineTo(p2[0] + ux, p2[1] + uy);
        ctx.lineTo(p1[0] + ux, p1[1] + uy);
        ctx.closePath();
        ctx.fillStyle = "#e0a23a";
        ctx.fill();
        ctx.restore();
        // 采样站位刻度
        ctx.save();
        ctx.strokeStyle = "rgba(248,235,207,0.7)";
        ctx.lineWidth = 1;
        for (let k = 1; k < 12; k += 1) {
          const t = k / 12;
          const cx = lerp(a[0], b[0], t);
          const cy = lerp(a[1], b[1], t);
          ctx.beginPath();
          ctx.moveTo(cx - ux * 0.5, cy - uy * 0.5);
          ctx.lineTo(cx + ux * 0.5, cy + uy * 0.5);
          ctx.stroke();
        }
        ctx.restore();
        this.line(a, b, { stroke: "#1e6e6a", width: 3.5 });
        this.handle(a, { radius: 4, fill: "#8fd3c8" });
        this.handle(b, { radius: 4, fill: "#8fd3c8" });
      });
      if (s.snap.corners > 0) {
        const quad = lerpQuad(src, dst, s.snap.corners);
        this.polygon(quad, { stroke: "#f8ebcf", width: 2.5, dash: [6, 5], alpha: 0.9 });
        quad.forEach((p, i) => this.handle(p, { radius: 6, fill: "#1e6e6a", scale: s.snap.corners }));
      }
    }

    // 透视矫正：从照片里把整砖“拉”成方图
    if (s.warp) {
      const t = s.warp.t;
      if (t > 0) this.drawWarped(s.warp.quadFinal, t);
      if (s.swap > 0 && s.warpImage) {
        const { x, y, side } = this.square;
        ctx.save();
        ctx.globalAlpha = s.swap;
        ctx.drawImage(s.warpImage, x, y, side, side);
        ctx.restore();
      }
      if (t >= 1) {
        const { x, y, side } = this.square;
        ctx.save();
        ctx.strokeStyle = "#2a211b";
        ctx.lineWidth = 3;
        ctx.strokeRect(x, y, side, side);
        ctx.restore();
      }
      // 质检：四边支持度条
      if (s.qc && s.qc.t > 0) {
        const { x, y, side } = this.square;
        const corners = [
          [x, y],
          [x + side, y],
          [x + side, y + side],
          [x, y + side],
        ];
        s.qc.supports.forEach((support, i) => {
          const a = corners[i];
          const b = corners[(i + 1) % 4];
          const grow = s.qc.t;
          const color = support >= 0.75 ? "#1e6e6a" : support >= 0.5 ? "#e0a23a" : "#b5442e";
          ctx.save();
          ctx.strokeStyle = color;
          ctx.lineWidth = 7;
          ctx.lineCap = "square";
          ctx.globalAlpha = 0.95;
          ctx.beginPath();
          ctx.moveTo(a[0], a[1]);
          ctx.lineTo(lerp(a[0], b[0], grow), lerp(a[1], b[1], grow));
          ctx.stroke();
          ctx.restore();
        });
        if (s.qc.needsReview && s.qc.t > 0.6) this.stamp("建议人工看一眼", "#b5442e");
      }
    }
  }

  stamp(text, color) {
    const ctx = this.ctx;
    const { x, y, side } = this.square;
    ctx.save();
    ctx.translate(x + side - 74, y + 34);
    ctx.rotate(-0.12);
    ctx.font = "700 15px 'Noto Serif SC','Songti SC','SimSun',serif";
    const width = ctx.measureText(text).width + 22;
    ctx.fillStyle = "rgba(251,246,234,0.92)";
    ctx.strokeStyle = color;
    ctx.lineWidth = 3;
    ctx.strokeRect(-width / 2, -16, width, 32);
    ctx.fillRect(-width / 2, -16, width, 32);
    ctx.fillStyle = color;
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    ctx.fillText(text, 0, 1);
    ctx.restore();
  }
}

function hexA(hex, alpha) {
  const value = hex.replace("#", "");
  const r = parseInt(value.slice(0, 2), 16);
  const g = parseInt(value.slice(2, 4), 16);
  const b = parseInt(value.slice(4, 6), 16);
  return `rgba(${r},${g},${b},${alpha})`;
}
