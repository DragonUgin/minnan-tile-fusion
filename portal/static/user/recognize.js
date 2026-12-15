import { api, assetUrl, describeError } from "../core/api.js";
import { h, icon, toast, fmtMs, fmtBytes, MATCH_LABEL, ERROR_LABEL } from "../core/ui.js";
import { tilePlaceholder } from "../core/motifs.js";
import { PipelineStage, STAGE_DEFS } from "./pipeline.js";
import { loadLibrary, familyOf, tileCard } from "./library.js";

const MAX_UPLOAD = 10 * 1024 * 1024;
const RESUME_KEY = "hz.resume-task";

/** 把图片按最长边缩到 maxSide 后做拉普拉斯方差：值越低越模糊（真实测量，不是估算）。 */
function sharpness(image) {
  const canvas = document.createElement("canvas");
  const scale = Math.min(1, 512 / Math.max(image.width, image.height));
  canvas.width = Math.max(1, Math.round(image.width * scale));
  canvas.height = Math.max(1, Math.round(image.height * scale));
  const ctx = canvas.getContext("2d", { willReadFrequently: true });
  ctx.drawImage(image, 0, 0, canvas.width, canvas.height);
  const { data, width, height } = ctx.getImageData(0, 0, canvas.width, canvas.height);
  const gray = new Float32Array(width * height);
  for (let i = 0; i < gray.length; i += 1) gray[i] = 0.299 * data[i * 4] + 0.587 * data[i * 4 + 1] + 0.114 * data[i * 4 + 2];
  let sum = 0;
  let sumSq = 0;
  let count = 0;
  for (let y = 1; y < height - 1; y += 1) {
    for (let x = 1; x < width - 1; x += 1) {
      const i = y * width + x;
      const lap = gray[i - width] + gray[i + width] + gray[i - 1] + gray[i + 1] - 4 * gray[i];
      sum += lap;
      sumSq += lap * lap;
      count += 1;
    }
  }
  const mean = sum / count;
  return sumSq / count - mean * mean;
}

function fileToImage(file) {
  return new Promise((resolve, reject) => {
    const url = URL.createObjectURL(file);
    const img = new Image();
    img.onload = () => {
      resolve({ img, url });
    };
    img.onerror = () => {
      URL.revokeObjectURL(url);
      reject(new Error("这张图打不开，换一张试试"));
    };
    img.src = url;
  });
}

export function mountRecognize(host, { user, consent }) {
  const view = h("div", { "data-view": "recognize" });
  host.append(view);
  const stage = {
    user,
    consent,
    image: null,
    imageUrl: null,
    source: "album",
    task: null,
    pipeline: null,
    timers: [],
  };

  const stopTimers = () => {
    stage.timers.forEach((timer) => clearInterval(timer));
    stage.timers = [];
  };
  const later = (fn, every) => {
    const timer = setInterval(fn, every);
    stage.timers.push(timer);
    return timer;
  };

  function show(node, { keep } = {}) {
    if (stage.pipeline && !keep) {
      stage.pipeline.destroy();
      stage.pipeline = null;
    }
    view.replaceChildren(node);
  }

  /* ================= 预输入 ================= */
  function renderChoose() {
    stopTimers();
    sessionStorage.removeItem(RESUME_KEY);
    const shoot = h(
      "button.choice",
      { type: "button" },
      icon("camera", 48),
      h("span", {}, h("strong", {}, "直接拍摄"), h("small", {}, "打开镜头，用定位框对准一块完整的砖")),
    );
    const pick = h(
      "button.choice",
      { type: "button" },
      icon("album", 48),
      h("span", {}, h("strong", {}, "从相册导入"), h("small", {}, "选一张已有的花砖照片")),
    );
    const file = h("input", { type: "file", accept: "image/*", class: "sr-only", tabindex: "-1" });
    shoot.addEventListener("click", () => openViewfinder());
    pick.addEventListener("click", () => file.click());
    file.addEventListener("change", async () => {
      const picked = file.files && file.files[0];
      if (!picked) return;
      try {
        await acceptFile(picked, "album");
      } catch (error) {
        toast(describeError(error), "brick");
      }
    });
    show(
      h(
        "section.card.arch.tint-turmeric",
        {},
        h("div.card-head", {}, h("h2", {}, "拍一块砖"), h("span.kicker", {}, "预输入")),
        h("p", { style: { maxWidth: "46em" } }, "镜头或相册都可以。拍的时候尽量让整块砖完整入画，后面的定位、吸附、矫正会替你把歪的拉正。"),
        h("div.capture-choice", { style: { marginTop: "8px" } }, shoot, pick),
        file,
      ),
    );
  }

  function openViewfinder() {
    const video = h("video", { playsinline: "", muted: "", autoplay: "" });
    const canvas = h("canvas");
    const frame = h(
      "div.guide-frame",
      {},
      h("div.frame"),
      h("div.corner.tl"),
      h("div.corner.tr"),
      h("div.corner.bl"),
      h("div.corner.br"),
      h("div.diag"),
      h("div.diag.h"),
      h("div.cross"),
    );
    const hint = h("div.hintbar", {}, "把整块砖放进框里，四角贴近黄色角标，再按快门");
    const shootBtn = h("button.btn.sun.lg", { type: "button", disabled: "" }, icon("camera"), "快门");
    const closeBtn = h("button.btn.ghost", { type: "button" }, "退出镜头");
    const status = h("p.hint", { role: "status" });
    const box = h(
      "section.card",
      {},
      h("div.card-head", {}, h("h2", {}, "镜头 · 定位框"), closeBtn),
      h("div.viewfinder", {}, video, canvas, frame, hint),
      h("div.btn-row", { style: { marginTop: "14px" } }, shootBtn, status),
    );
    show(box);
    let stream = null;
    const cleanup = () => {
      if (stream) stream.getTracks().forEach((track) => track.stop());
    };
    closeBtn.addEventListener("click", () => {
      cleanup();
      renderChoose();
    });
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      status.textContent = "这个浏览器不支持直接调用镜头，请改用相册导入。";
      return;
    }
    navigator.mediaDevices
      .getUserMedia({ video: { facingMode: "environment", width: { ideal: 1920 }, height: { ideal: 1440 } }, audio: false })
      .then((media) => {
        stream = media;
        video.srcObject = media;
        shootBtn.disabled = false;
        status.textContent = "镜头已就绪。";
      })
      .catch(() => {
        status.textContent = "没能打开镜头（可能被浏览器拦下了），请改用相册导入。";
      });
    shootBtn.addEventListener("click", () => {
      if (!video.videoWidth) return;
      const w = video.videoWidth;
      const ht = video.videoHeight;
      canvas.width = w;
      canvas.height = ht;
      canvas.getContext("2d").drawImage(video, 0, 0, w, ht);
      cleanup();
      canvas.toBlob(
        (blob) => {
          if (!blob) {
            toast("拍照保存失败，再按一次快门", "brick");
            return;
          }
          acceptFile(new File([blob], `capture-${Date.now()}.jpg`, { type: "image/jpeg" }), "camera").catch((error) => toast(describeError(error), "brick"));
        },
        "image/jpeg",
        0.95,
      );
    });
  }

  async function acceptFile(file, source) {
    if (file.size > MAX_UPLOAD) {
      toast(`文件 ${fmtBytes(file.size)} 超过 ${fmtBytes(MAX_UPLOAD)} 上限，请换一张`, "brick");
      return;
    }
    const { img, url } = await fileToImage(file);
    stage.image = img;
    stage.imageUrl = url;
    stage.source = source;
    stage.fileName = file.name || "capture.jpg";
    stage.blob = file;
    renderCandidate();
  }

  /* ================= 候选图：整图干净显示 · 左键拖矩形即裁切 · 右侧图片初检 ================= */
  function candidateChecks() {
    const lap = sharpness(stage.image);
    const size = stage.blob.size;
    const minSide = Math.min(stage.image.width, stage.image.height);
    return [
      { label: "总体清晰度", ok: lap >= 40, display: lap.toFixed(1), ratio: Math.min(1, lap / 400), why: "太模糊：镜头再稳一点、离近一点" },
      { label: "文件大小", ok: size <= MAX_UPLOAD, display: fmtBytes(size), ratio: Math.min(1, size / MAX_UPLOAD), why: `超过 ${fmtBytes(MAX_UPLOAD)} 上限` },
      { label: "最短边", ok: minSide >= 320, display: `${minSide} px`, ratio: Math.min(1, minSide / 1200), why: "图片太小：至少 320 px" },
    ];
  }

  function renderCandidate() {
    const canvas = h("canvas", { "aria-label": "候选图：左键按住拖出矩形，松开即裁切；滚轮缩放" });
    const zoomBadge = h("div.zoom-badge", {}, "100%");
    const sizeBadge = h("div.zoom-badge", { style: { left: "auto", right: "10px" } }, `${stage.image.width} × ${stage.image.height}`);
    const wrap = h("div.zoom-stage.candidate-stage", {}, canvas, zoomBadge, sizeBadge);
    const view = { scale: 1, x: 0, y: 0 };
    const ctx = canvas.getContext("2d");
    const pointers = new Map();
    let pinchStart = null;
    let drag = null; // { x0, y0, x1, y1 } 画布像素；按住左键从起点拖到当前点，两点对角成矩形
    let pan = null;
    const MIN_CROP_PX = 14;

    const fit = () => {
      const dpr = Math.min(window.devicePixelRatio || 1, 2);
      const w = wrap.clientWidth;
      const ht = wrap.clientHeight;
      canvas.width = Math.round(w * dpr);
      canvas.height = Math.round(ht * dpr);
      view.base = Math.min(w / stage.image.width, ht / stage.image.height);
      view.w = w;
      view.h = ht;
      view.dpr = dpr;
      view.scale = 1;
      view.x = 0;
      view.y = 0;
      draw();
    };

    const imageRect = () => {
      const dw = stage.image.width * view.base * view.scale;
      const dh = stage.image.height * view.base * view.scale;
      return { dx: (view.w - dw) / 2 + view.x, dy: (view.h - dh) / 2 + view.y, dw, dh };
    };

    const draw = () => {
      const { w, h: ht, dpr } = view;
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.fillStyle = "#2a211b";
      ctx.fillRect(0, 0, w, ht);
      const { dx, dy, dw, dh } = imageRect();
      ctx.drawImage(stage.image, dx, dy, dw, dh);
      // 只有正在拖矩形时才出现裁切框；平时就是一张干净的整图
      if (drag) {
        const rx = Math.min(drag.x0, drag.x1);
        const ry = Math.min(drag.y0, drag.y1);
        const rw = Math.abs(drag.x1 - drag.x0);
        const rh = Math.abs(drag.y1 - drag.y0);
        ctx.save();
        ctx.fillStyle = "rgba(42,33,27,0.5)";
        ctx.fillRect(0, 0, w, ht);
        ctx.clearRect(rx, ry, rw, rh);
        ctx.beginPath();
        ctx.rect(rx, ry, rw, rh);
        ctx.clip();
        ctx.drawImage(stage.image, dx, dy, dw, dh);
        ctx.restore();
        ctx.strokeStyle = "#2a211b";
        ctx.lineWidth = 5;
        ctx.strokeRect(rx, ry, rw, rh);
        ctx.strokeStyle = "#e0a23a";
        ctx.lineWidth = 2;
        ctx.strokeRect(rx, ry, rw, rh);
        const iw = Math.round((rw / dw) * stage.image.width);
        const ih = Math.round((rh / dh) * stage.image.height);
        const label = `${iw} × ${ih}`;
        ctx.font = "700 12px Georgia, serif";
        const tw = ctx.measureText(label).width + 12;
        const lx = Math.max(4, Math.min(rx + rw - tw, w - tw - 4));
        const ly = ry - 24 < 0 ? ry + rh + 4 : ry - 24;
        ctx.fillStyle = "#2a211b";
        ctx.fillRect(lx, ly, tw, 20);
        ctx.fillStyle = "#f8ebcf";
        ctx.textBaseline = "middle";
        ctx.fillText(label, lx + 6, ly + 10);
      }
      zoomBadge.textContent = `${Math.round(view.scale * 100)}%`;
      sizeBadge.textContent = `${stage.image.width} × ${stage.image.height}`;
    };

    const clampView = () => {
      const { dw, dh } = imageRect();
      view.x = Math.max(Math.min(view.x, (dw - view.w) / 2 + 40), -(dw - view.w) / 2 - 40);
      view.y = Math.max(Math.min(view.y, (dh - view.h) / 2 + 40), -(dh - view.h) / 2 - 40);
    };

    canvas.addEventListener("contextmenu", (event) => event.preventDefault());
    canvas.addEventListener("pointerdown", (event) => {
      canvas.setPointerCapture(event.pointerId);
      const p = { x: event.offsetX, y: event.offsetY };
      pointers.set(event.pointerId, p);
      if (pointers.size === 2) {
        const [a, b] = [...pointers.values()];
        pinchStart = { dist: Math.hypot(a.x - b.x, a.y - b.y), scale: view.scale };
        drag = null;
        pan = null;
        return;
      }
      if (event.button === 0) drag = { x0: p.x, y0: p.y, x1: p.x, y1: p.y };
      else pan = p;
    });
    canvas.addEventListener("pointermove", (event) => {
      if (!pointers.has(event.pointerId)) return;
      const p = { x: event.offsetX, y: event.offsetY };
      pointers.set(event.pointerId, p);
      if (pointers.size === 2 && pinchStart) {
        const [a, b] = [...pointers.values()];
        view.scale = Math.max(1, Math.min(6, pinchStart.scale * (Math.hypot(a.x - b.x, a.y - b.y) / pinchStart.dist)));
        clampView();
      } else if (drag) {
        drag.x1 = Math.max(0, Math.min(view.w, p.x));
        drag.y1 = Math.max(0, Math.min(view.h, p.y));
      } else if (pan) {
        view.x += p.x - pan.x;
        view.y += p.y - pan.y;
        pan = p;
        clampView();
      }
      draw();
    });
    const release = (event) => {
      pointers.delete(event.pointerId);
      pinchStart = null;
      pan = null;
      if (drag && event.type === "pointerup") {
        const rx = Math.min(drag.x0, drag.x1);
        const ry = Math.min(drag.y0, drag.y1);
        const rw = Math.abs(drag.x1 - drag.x0);
        const rh = Math.abs(drag.y1 - drag.y0);
        drag = null;
        if (rw >= MIN_CROP_PX && rh >= MIN_CROP_PX) cropTo({ x: rx, y: ry, w: rw, h: rh });
        else draw();
      } else if (drag) {
        drag = null;
        draw();
      }
    };
    canvas.addEventListener("pointerup", release);
    canvas.addEventListener("pointercancel", release);
    canvas.addEventListener("wheel", (event) => {
      event.preventDefault();
      const before = imageRect();
      const ix = (event.offsetX - before.dx) / before.dw;
      const iy = (event.offsetY - before.dy) / before.dh;
      view.scale = Math.max(1, Math.min(6, view.scale * (event.deltaY < 0 ? 1.12 : 0.9)));
      const after = imageRect();
      view.x += event.offsetX - (after.dx + ix * after.dw);
      view.y += event.offsetY - (after.dy + iy * after.dh);
      if (view.scale === 1) {
        view.x = 0;
        view.y = 0;
      }
      clampView();
      draw();
    }, { passive: false });

    /* 纯裁切：只取矩形内的原始像素，不做透视矫正 */
    function cropTo(rect) {
      const { dx, dy, dw, dh } = imageRect();
      const sx = Math.max(0, ((rect.x - dx) / dw) * stage.image.width);
      const sy = Math.max(0, ((rect.y - dy) / dh) * stage.image.height);
      const sw = Math.min(stage.image.width - sx, (rect.w / dw) * stage.image.width);
      const sh = Math.min(stage.image.height - sy, (rect.h / dh) * stage.image.height);
      if (sw < 8 || sh < 8) return;
      const out = document.createElement("canvas");
      out.width = Math.round(sw);
      out.height = Math.round(sh);
      out.getContext("2d").drawImage(stage.image, sx, sy, sw, sh, 0, 0, out.width, out.height);
      const url = out.toDataURL("image/jpeg", 0.94);
      const cropped = new Image();
      cropped.onload = () => {
        stage.cropHistory.push({ image: stage.image, blob: stage.blob });
        stage.image = cropped;
        stage.blob = dataUrlToBlob(url);
        fit();
        renderChecks();
        undoBtn.disabled = false;
        toast(`已裁切 ${out.width} × ${out.height}，不裁切也可以直接识别`, "glaze");
      };
      cropped.src = url;
    }

    function undoCrop() {
      const prev = stage.cropHistory.pop();
      if (!prev) return;
      stage.image = prev.image;
      stage.blob = prev.blob;
      fit();
      renderChecks();
      undoBtn.disabled = !stage.cropHistory.length;
    }

    const metersHost = h("div", { style: { display: "flex", flexDirection: "column", gap: "10px" } });
    const verdict = h("p", { style: { margin: "10px 0 0" } });
    function renderChecks() {
      const checks = candidateChecks();
      const passed = checks.every((check) => check.ok);
      metersHost.replaceChildren(...checks.map((check) =>
        h("div.meter", { class: check.ok ? "" : "bad" },
          h("div", {}, h("strong", {}, check.label), h("span.tag", { class: check.ok ? "glaze" : "brick", style: { float: "right" } }, check.ok ? "通过" : "不符")),
          h("div.bar", {}, h("i", { style: { width: `${Math.round(check.ratio * 100)}%` } })),
          h("div.v", {}, check.display),
          check.ok ? null : h("div.hint", {}, check.why),
        )));
      verdict.textContent = passed ? "三项都符合，可以送识别。" : "有不符的地方：换一张，或拖矩形裁掉模糊/过小的部分。";
      verdict.className = passed ? "hint" : "hint";
      useBtn.disabled = !passed;
      useBtn.textContent = passed ? "就用这张，开始识别" : "初检未通过"; useBtn.style.whiteSpace = "nowrap"; useBtn.style.flex = "2";
      if (passed) useBtn.append(icon("play"));
    }

    const undoBtn = h("button.btn.ghost", { type: "button", disabled: "" }, "撤销裁切");
    const resetBtn = h("button.btn.ghost", { type: "button" }, "重置视图");
    const retake = h("button.btn.ghost", { type: "button" }, "换一张");
    const useBtn = h("button.btn.primary.lg", { type: "button" }, "就用这张，开始识别", icon("play"));
    undoBtn.addEventListener("click", undoCrop);
    resetBtn.addEventListener("click", () => {
      view.scale = 1;
      view.x = 0;
      view.y = 0;
      draw();
    });
    retake.addEventListener("click", () => {
      URL.revokeObjectURL(stage.imageUrl);
      renderChoose();
    });
    useBtn.addEventListener("click", () => startAuto());

    show(
      h("section.card",
        {},
        h("div.card-head", {}, h("h2", {}, "候选图 · 图片初检"), h("span.kicker", {}, "左键按住拖出矩形，松开即裁切（可选）· 滚轮缩放 · 右键拖动平移")),
        h("div.candidate-layout", {},
          wrap,
          h("aside.candidate-side", {},
            h("div", {},
              h("h3", { style: { margin: "0 0 8px" } }, "图片初检"),
              metersHost,
              verdict,
            ),
            h("div", {},
              h("h3", { style: { margin: "0 0 6px" } }, "手工裁切（可选）"),
              h("p.hint", { style: { margin: 0 } }, "在图上按住左键拖一个矩形，松开就只保留矩形里的原图，不做透视矫正。不裁切的话，整张图原样送去识别。"),
              h("div.btn-row", { style: { marginTop: "10px" } }, undoBtn, resetBtn),
            ),
            h("div.btn-row", { style: { marginTop: "auto", justifyContent: "space-between" } }, retake, useBtn),
          ),
        ),
      ),
    );
    stage.cropHistory = [];
    renderChecks();
    requestAnimationFrame(fit);
  }

  function dataUrlToBlob(dataUrl) {
    const [head, body] = dataUrl.split(",");
    const mime = /data:(.*?);/.exec(head)?.[1] || "image/jpeg";
    const bin = atob(body);
    const bytes = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i += 1) bytes[i] = bin.charCodeAt(i);
    return new Blob([bytes], { type: mime });
  }

  /* ================= 清洗 + 识别 ================= */
  function renderPipeline() {
    const canvas = h("canvas", { "aria-label": "清洗流水线实时画面" });
    const captionTitle = h("b", {}, "准备中");
    const captionDetail = h("span", {}, "正在上传图片…");
    const stageEl = h("div.pipeline-stage", {}, canvas, h("div.stage-caption", {}, captionTitle, captionDetail));
    const list = h(
      "ol.stages",
      {},
      STAGE_DEFS.map((def) => h("li", { dataset: { key: def.key, state: "todo" } }, h("span.dot", {}, ""), h("div", {}, h("div.stage-title", {}, def.title), h("div.stage-meta", {}, def.hint)))),
    );
    const bottom = h("div", {});
    const layout = h(
      "div.pipeline-layout",
      {},
      h("section", {}, stageEl, h("div", { style: { marginTop: "14px" } }, bottom)),
      h("aside.card.flat", {}, h("div.card-head", {}, h("h3", {}, "处理进程")), list),
    );
    show(layout, { keep: true });
    stage.pipeline = new PipelineStage(canvas, {
      onCaption: (title, detail) => {
        captionTitle.textContent = title;
        captionDetail.textContent = detail || "";
      },
    });
    stage.pipeline.setImage(stage.image);
    stage.stageList = list;
  }

  function setStageState(key, state, meta) {
    const li = stage.stageList?.querySelector(`li[data-key="${key}"]`);
    if (!li) return;
    li.dataset.state = state;
    if (meta != null) li.querySelector(".stage-meta").textContent = meta;
  }

  function clearLaterStates(fromKey) {
    const keys = STAGE_DEFS.map((d) => d.key);
    keys.slice(keys.indexOf(fromKey) + 1).forEach((key) => setStageState(key, "todo", STAGE_DEFS.find((d) => d.key === key).hint));
  }

  async function startAuto() {
    renderPipeline();
    setStageState("precheck", "done", "三项通过");
    setStageState("vlm_locate", "active");
    let taskId;
    try {
      taskId = await upload({ clean_mode: "auto" });
    } catch (error) {
      showFailure("上传失败", describeError(error), null);
      return;
    }
    sessionStorage.setItem(RESUME_KEY, taskId);
    followTask(taskId, 0);
  }

  async function upload(extra) {
    const form = new FormData();
    form.append("file", stage.blob, stage.fileName || "candidate.jpg");
    form.append("clean_mode", extra.clean_mode);
    if (extra.quad) form.append("quad", JSON.stringify(extra.quad));
    form.append("description", `来源：${stage.source === "camera" ? "直接拍摄" : "相册导入"}`);
    form.append(
      "client_metadata",
      JSON.stringify({ source: stage.source, geo_consent: !!stage.consent.geo, share_consent: !!stage.consent.share, agreement: stage.consent.version }),
    );
    const key = `web-${Date.now()}-${Math.random().toString(16).slice(2)}`;
    const task = await api.upload("/tasks", form, { "Idempotency-Key": key });
    stage.task = task;
    return task.task_id || task.id;
  }

  async function followTask(taskId, fedCount) {
    let fed = fedCount;
    let lastStatus = null;
    const finish = () => {
      stopTimers();
      sessionStorage.removeItem(RESUME_KEY);
    };
    // 1) 清洗进度：逐条把真实事件喂给舞台
    later(async () => {
      try {
        const job = await api.get(`/tasks/${taskId}/cleaning`);
        const events = (job.trace && job.trace.progress) || [];
        let warpLabel = "";
        for (; fed < events.length; fed += 1) {
          const event = events[fed];
          if (event.stage === "vlm_sample") setStageState("vlm_locate", "active", `采样 ${event.index + 1}/${event.total}`);
          if (event.stage === "vlm_selected") setStageState("vlm_locate", "done", `采用分 ${Number(event.select_score || 0).toFixed(3)}`);
          if (event.stage === "manual_quad") setStageState("vlm_locate", "done", "人工给定四角");
          if (event.stage === "snap") setStageState("cv_snap", "active");
          if (event.stage === "warp") {
            setStageState("cv_snap", "done", "四边吸附完成");
            warpLabel = `输出 ${event.output_size.width}×${event.output_size.height} px`;
            setStageState("warp", "active", warpLabel);
          }
          if (event.stage === "qc") setStageState("warp", "done", warpLabel || undefined);
          stage.pipeline.feed(event, event.index || 0);
        }
        if (job.status === "succeeded" && job.output_asset_id && !stage.rectifiedLoaded) {
          stage.rectifiedLoaded = true;
          const img = new Image();
          img.onload = () => stage.pipeline && stage.pipeline.setRectifiedImage(img);
          img.src = assetUrl(job.output_asset_id);
          setStageState("qc", "done", `边缘支持度 ${Number(job.qc?.edge_support_mean ?? 0).toFixed(3)}`);
          setStageState("recognize", "active");
        }
        if (job.status === "failed" || job.status === "needs_review") {
          const code = job.error_code || (job.status === "needs_review" ? "CLEANING_VLM_UNAVAILABLE" : "CLEANING_FAILED");
          setStageState("vlm_locate", "failed", ERROR_LABEL[code] || code);
          showFailure("清洗没有完成", `${ERROR_LABEL[code] || code}。你可以手动框出四角，走同一条吸附与矫正链路。`, taskId, { manual: true });
          finish();
          return;
        }
        if (job.status === "succeeded" && !(job.trace && job.trace.progress && job.trace.progress.length) && !stage.replayed) {
          // 旧记录没有逐阶段事件：用保存的 trace 回放
          stage.replayed = true;
          stage.pipeline.replay(job.trace, [stage.image.width, stage.image.height]);
        }
      } catch (error) {
        if (error && error.status === 404) return; // 清洗记录尚未创建
      }
    }, 500);
    // 2) 任务状态：识别完成后出结果
    later(async () => {
      try {
        const task = await api.get(`/tasks/${taskId}`);
        stage.task = task;
        if (task.status === lastStatus) return;
        lastStatus = task.status;
        if (task.status === "COMPLETED" || task.status === "REVIEW_QUEUED") {
          finish();
          setStageState("recognize", "done", task.match_level ? MATCH_LABEL[task.match_level] || task.match_level : "已出结果");
          renderResult(task);
          return;
        }
        if (task.status === "FAILED") {
          finish();
          setStageState("recognize", "failed", ERROR_LABEL[task.error_code] || task.error_code || "识别失败");
          showFailure("识别没有完成", ERROR_LABEL[task.error_code] || task.error_code || "识别失败", taskId, { retry: true });
        }
      } catch (_) {
        /* 网络抖动时下一轮再试 */
      }
    }, 900);
  }

  /* ================= 失败 / 手动四角 ================= */
  function showFailure(title, message, taskId, options = {}) {
    const row = h("div.btn-row", {});
    if (options.manual) row.append(h("button.btn.primary", { type: "button", onclick: () => renderManualCorners(taskId) }, "手动框四角"));
    if (options.retry) row.append(h("button.btn.glaze", { type: "button", onclick: () => retryCleaning(taskId) }, "重新清洗"));
    row.append(h("button.btn.ghost", { type: "button", onclick: renderChoose }, "从头再来"));
    const node = h("section.card.tint-brick", { style: { marginTop: "14px" } }, h("div.card-head", {}, h("h3", {}, title)), h("p", {}, message), row);
    view.querySelector(".pipeline-layout > section > div:last-child")?.replaceChildren(node);
  }

  async function retryCleaning(taskId) {
    try {
      await api.upload(`/tasks/${taskId}/cleaning/retry`, new FormData());
      renderPipeline();
      stage.rectifiedLoaded = false;
      stage.replayed = false;
      followTask(taskId, 0);
    } catch (error) {
      toast(describeError(error), "brick");
    }
  }

  function renderManualCorners(taskId) {
    const canvas = h("canvas", { "aria-label": "手动框选整砖四角" });
    const wrap = h("div.zoom-stage", {}, canvas);
    const ctx = canvas.getContext("2d");
    const corners = [
      [0.12, 0.12],
      [0.88, 0.12],
      [0.88, 0.88],
      [0.12, 0.88],
    ];
    let active = -1;
    let dpr = 1;
    const layout = () => {
      dpr = Math.min(window.devicePixelRatio || 1, 2);
      canvas.width = wrap.clientWidth * dpr;
      canvas.height = wrap.clientHeight * dpr;
      const base = Math.min(wrap.clientWidth / stage.image.width, wrap.clientHeight / stage.image.height);
      const dw = stage.image.width * base;
      const dh = stage.image.height * base;
      view2.dx = (wrap.clientWidth - dw) / 2;
      view2.dy = (wrap.clientHeight - dh) / 2;
      view2.dw = dw;
      view2.dh = dh;
    };
    const view2 = {};
    const draw = () => {
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.fillStyle = "#2a211b";
      ctx.fillRect(0, 0, wrap.clientWidth, wrap.clientHeight);
      ctx.drawImage(stage.image, view2.dx, view2.dy, view2.dw, view2.dh);
      const pts = corners.map(([x, y]) => [view2.dx + x * view2.dw, view2.dy + y * view2.dh]);
      ctx.strokeStyle = "#e0a23a";
      ctx.lineWidth = 3;
      ctx.setLineDash([10, 6]);
      ctx.beginPath();
      pts.forEach((p, i) => (i ? ctx.lineTo(p[0], p[1]) : ctx.moveTo(p[0], p[1])));
      ctx.closePath();
      ctx.stroke();
      ctx.setLineDash([]);
      pts.forEach((p, i) => {
        ctx.beginPath();
        ctx.arc(p[0], p[1], 12, 0, Math.PI * 2);
        ctx.fillStyle = i === active ? "#f8ebcf" : "#b5442e";
        ctx.fill();
        ctx.strokeStyle = "#2a211b";
        ctx.lineWidth = 3;
        ctx.stroke();
      });
    };
    const pos = (event) => ({ x: event.offsetX, y: event.offsetY });
    const toNorm = (p) => [(p.x - view2.dx) / view2.dw, (p.y - view2.dy) / view2.dh];
    canvas.addEventListener("pointerdown", (event) => {
      canvas.setPointerCapture(event.pointerId);
      const p = pos(event);
      const pts = corners.map(([x, y]) => [view2.dx + x * view2.dw, view2.dy + y * view2.dh]);
      active = pts.findIndex((pt) => Math.hypot(pt[0] - p.x, pt[1] - p.y) < 22);
      draw();
    });
    canvas.addEventListener("pointermove", (event) => {
      if (active < 0) return;
      const [x, y] = toNorm(pos(event));
      corners[active] = [Math.max(0, Math.min(1, x)), Math.max(0, Math.min(1, y))];
      draw();
    });
    const up = () => {
      active = -1;
      draw();
    };
    canvas.addEventListener("pointerup", up);
    canvas.addEventListener("pointercancel", up);
    const submit = h("button.btn.primary.lg", { type: "button" }, "按这四角清洗并识别");
    submit.addEventListener("click", async () => {
      submit.disabled = true;
      try {
        const newTaskId = await upload({ clean_mode: "manual", quad: corners });
        renderPipeline();
        stage.rectifiedLoaded = false;
        stage.replayed = false;
        setStageState("precheck", "done", "三项通过");
        // 人工四角为同步清洗：先取回清洗记录回放，再等识别结果
        const job = await api.get(`/tasks/${newTaskId}/cleaning`);
        stage.pipeline.replay(job.trace, [stage.image.width, stage.image.height]);
        ["precheck", "vlm_locate", "cv_snap", "warp", "qc"].forEach((key, i) => setStageState(key, "done", ["三项通过", "人工给定四角", "四边吸附完成", `${job.qc?.output_size?.width || ""}`.trim() || "已矫正", `边缘支持度 ${Number(job.qc?.edge_support_mean ?? 0).toFixed(3)}`][i]));
        setStageState("recognize", "active");
        if (job.output_asset_id) {
          const img = new Image();
          img.onload = () => stage.pipeline && stage.pipeline.setRectifiedImage(img);
          img.src = assetUrl(job.output_asset_id);
        }
        followTask(newTaskId, 999);
      } catch (error) {
        toast(describeError(error), "brick");
        submit.disabled = false;
      }
    });
    show(
      h(
        "section.card",
        {},
        h("div.card-head", {}, h("h2", {}, "手动框四角"), h("span.kicker", {}, "拖动四个红点对齐整砖的四个角")),
        wrap,
        h("div.btn-row", { style: { marginTop: "14px" } }, submit, h("button.btn.ghost", { type: "button", onclick: renderChoose }, "取消")),
      ),
    );
    requestAnimationFrame(() => {
      layout();
      draw();
    });
  }

  /* ================= 结果 + 低摩擦标记 ================= */
  async function renderResult(task) {
    const host = view.querySelector(".pipeline-layout > section > div:last-child");
    if (!host) return;
    const level = task.match_level || "none";
    const matched = task.matched_pattern || (task.candidates || []).find((c) => c.gate_passed)?.pattern || null;
    let family = matched ? familyOf(matched.pattern_id || matched.id) : null;
    if (!family) {
      try {
        await loadLibrary();
        family = matched ? familyOf(matched.pattern_id || matched.id) : null;
      } catch (_) {
        family = null;
      }
    }
    const siblings = level === "same_parent_color_variant" && family ? family.variants : [];
    const cardHost = h("div.library-grid");
    const heading = h("h3", {});
    if (level === "exact" && matched) {
      heading.textContent = "完全匹配 · 这是它的基准图";
      cardHost.append(tileCard({ id: matched.pattern_id || matched.id, code: matched.code, name: matched.name, color_variant: matched.color_variant }));
    } else if (siblings.length) {
      heading.textContent = `同纹样不同色 · 该纹样下共 ${siblings.length} 个配色`;
      siblings.forEach((variant) => cardHost.append(tileCard(variant)));
    } else {
      heading.textContent = "没有匹配的砖";
      cardHost.append(
        h(
          "div.tile-card",
          {},
          h("div.img", {}, tilePlaceholder("新纹样")),
          h("div.body", {}, h("span.code", {}, "未收录"), h("span.name", {}, "花砖库里还没有这块砖"), h("small", {}, task.intake_draft_status === "pending" ? "已自动生成入库草稿，等管理员复核。" : "标记后会进入社群修订池。")),
        ),
      );
    }
    // 低摩擦标记：一下点击，不填表
    const labels = [
      { key: "correct", title: "就是它", hint: "识别对了" },
      { key: "wrong", title: "不对", hint: "认成别的砖了" },
      { key: "same_parent", title: "同款不同色", hint: "纹样对、颜色不同" },
      { key: "not_in_library", title: "库里没有", hint: "这是块新砖" },
    ];
    const noteToggle = h("button.btn.ghost.sm", { type: "button" }, "补一句话（可选）");
    const note = h("textarea.input", { placeholder: "比如：这块在鼓浪屿某别墅门楼，颜色偏蓝", maxlength: "2000" });
    const noteBox = h("div", { style: { display: "none", marginTop: "10px" } }, note);
    noteToggle.addEventListener("click", () => {
      noteBox.style.display = noteBox.style.display === "none" ? "block" : "none";
      if (noteBox.style.display === "block") note.focus();
    });
    const markRow = h("div.mark-row", {});
    const done = h("div", { role: "status" });
    labels.forEach((label) => {
      const btn = h("button.mark", { type: "button" }, h("strong", {}, label.title), h("small", {}, label.hint));
      btn.addEventListener("click", async () => {
        markRow.querySelectorAll(".mark").forEach((b) => b.setAttribute("data-picked", "false"));
        btn.setAttribute("data-picked", "true");
        try {
          await api.post("/pr-pool", {
            task_id: task.task_id || task.id,
            candidate_pattern_id: matched ? matched.pattern_id || matched.id : null,
            match_level: level,
            user_label: label.key,
            note: note.value.trim() || null,
          });
          done.replaceChildren(h("span.tag.glaze", {}, "已记入社群修订池，等管理员复核"));
          toast("已记入社群修订池", "glaze");
        } catch (error) {
          done.replaceChildren(h("span.tag.brick", {}, describeError(error)));
        }
      });
      markRow.append(btn);
    });
    const timing = h("p.muted", {}, `清洗 + 识别共 ${fmtMs(task.current_attempt?.duration_ms)}（识别）· 置信度非概率，以门槛判定为准`);
    host.replaceChildren(
      h(
        "section.card.tint-glaze",
        { style: { marginTop: "14px" } },
        h("div.card-head", {}, h("h2", {}, "识别结果"), h("span.tag", { class: level === "exact" ? "glaze" : level === "none" ? "brick" : "sun" }, MATCH_LABEL[level] || level)),
        h("div.result-hero", {}, h("div", {}, heading, cardHost), h("div", {}, h("h3", { style: { marginBottom: "8px" } }, "这一步对吗？"), h("p.muted", {}, "一下点击就能帮库修正。"), markRow, noteToggle, noteBox, h("div", { style: { marginTop: "10px" } }, done), timing)),
      ),
    );
  }

  /* ---------- 进入时：有未完成的任务就接着看 ---------- */
  (async () => {
    const resume = sessionStorage.getItem(RESUME_KEY);
    if (!resume) {
      renderChoose();
      return;
    }
    try {
      const task = await api.get(`/tasks/${resume}`);
      if (["COMPLETED", "REVIEW_QUEUED", "FAILED", "CANCELLED", "ARCHIVED"].includes(task.status)) {
        sessionStorage.removeItem(RESUME_KEY);
        renderChoose();
        return;
      }
      const job = await api.get(`/tasks/${resume}/cleaning`);
      if (job.input_asset_id) {
        const img = new Image();
        img.src = assetUrl(job.input_asset_id);
        await new Promise((resolve) => {
          img.onload = resolve;
          img.onerror = resolve;
        });
        if (img.naturalWidth) {
          stage.image = img;
          stage.blob = new Blob();
          renderPipeline();
          const events = (job.trace && job.trace.progress) || [];
          followTask(resume, 0);
          return;
        }
      }
      renderChoose();
    } catch (_) {
      sessionStorage.removeItem(RESUME_KEY);
      renderChoose();
    }
  })();

  return {
    destroy: () => {
      stopTimers();
      if (stage.pipeline) {
        stage.pipeline.destroy();
        stage.pipeline = null;
      }
    },
  };
}
