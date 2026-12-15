/* 界面基件：DOM 构造、图标、弹层、提示、格式化。 */

/** h("div.card", { onClick }, child, "text") —— 类名用 "." 串接，属性直传。 */
export function h(spec, props, ...children) {
  const parts = String(spec).split(".");
  const el = document.createElement(parts.shift() || "div");
  if (parts.length) el.className = parts.join(" ");
  if (props) {
    for (const [key, value] of Object.entries(props)) {
      if (value == null || value === false) continue;
      if (key === "class") el.className = `${el.className} ${value}`.trim();
      else if (key === "style" && typeof value === "object") Object.assign(el.style, value);
      else if (key === "dataset") Object.assign(el.dataset, value);
      else if (key.startsWith("on") && typeof value === "function") el.addEventListener(key.slice(2).toLowerCase(), value);
      else if (key === "html") el.innerHTML = value;
      else if (value === true) el.setAttribute(key, "");
      else el.setAttribute(key, value);
    }
  }
  append(el, children);
  return el;
}

export function append(el, children) {
  for (const child of children.flat(Infinity)) {
    if (child == null || child === false) continue;
    el.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return el;
}

export function clear(el) {
  while (el.firstChild) el.removeChild(el.firstChild);
  return el;
}

const ICONS = {
  camera: '<path d="M4 8h3l2-3h6l2 3h3v11H4z" fill="none" stroke="currentColor" stroke-width="2"/><circle cx="12" cy="13" r="3.5" fill="none" stroke="currentColor" stroke-width="2"/>',
  album: '<rect x="3" y="5" width="18" height="14" rx="1" fill="none" stroke="currentColor" stroke-width="2"/><path d="M3 15l5-5 4 4 3-3 6 6" fill="none" stroke="currentColor" stroke-width="2"/><circle cx="8" cy="9" r="1.5" fill="currentColor"/>',
  tile: '<rect x="3" y="3" width="18" height="18" fill="none" stroke="currentColor" stroke-width="2"/><path d="M3 12h18M12 3v18M3 3l18 18M21 3L3 21" stroke="currentColor" stroke-width="1.4"/>',
  chart: '<path d="M4 20V10M10 20V4M16 20v-7M22 20H2" fill="none" stroke="currentColor" stroke-width="2.2"/>',
  check: '<rect x="3" y="3" width="18" height="18" fill="none" stroke="currentColor" stroke-width="2"/><path d="M7 12.5l3.5 3.5L17 9" fill="none" stroke="currentColor" stroke-width="2.4"/>',
  key: '<circle cx="8" cy="15" r="4" fill="none" stroke="currentColor" stroke-width="2.2"/><path d="M11 12l9-9M16 4l3 3M13 7l2.5 2.5" fill="none" stroke="currentColor" stroke-width="2.2"/>',
  users: '<circle cx="9" cy="8" r="3.2" fill="none" stroke="currentColor" stroke-width="2"/><path d="M3 20c0-3.3 2.7-6 6-6s6 2.7 6 6" fill="none" stroke="currentColor" stroke-width="2"/><circle cx="17" cy="9" r="2.4" fill="none" stroke="currentColor" stroke-width="2"/><path d="M16 14c2.8 0 5 2.2 5 5" fill="none" stroke="currentColor" stroke-width="2"/>',
  logout: '<path d="M10 4H5v16h5M14 8l4 4-4 4M18 12H9" fill="none" stroke="currentColor" stroke-width="2.2"/>',
  x: '<path d="M6 6l12 12M18 6L6 18" fill="none" stroke="currentColor" stroke-width="2.4"/>',
  plus: '<path d="M12 5v14M5 12h14" fill="none" stroke="currentColor" stroke-width="2.4"/>',
  edit: '<path d="M4 20l4-1 11-11-3-3L5 16z" fill="none" stroke="currentColor" stroke-width="2"/>',
  trash: '<path d="M5 7h14M9 7V4h6v3M7 7l1 13h8l1-13" fill="none" stroke="currentColor" stroke-width="2"/>',
  search: '<circle cx="10.5" cy="10.5" r="6" fill="none" stroke="currentColor" stroke-width="2.2"/><path d="M15 15l5 5" stroke="currentColor" stroke-width="2.4"/>',
  play: '<path d="M7 4l12 8-12 8z" fill="currentColor"/>',
  refresh: '<path d="M20 12a8 8 0 1 1-2.3-5.6M20 4v5h-5" fill="none" stroke="currentColor" stroke-width="2.2"/>',
  pin: '<path d="M12 21s-6-5.3-6-10a6 6 0 1 1 12 0c0 4.7-6 10-6 10z" fill="none" stroke="currentColor" stroke-width="2"/><circle cx="12" cy="11" r="2.2" fill="currentColor"/>',
  bolt: '<path d="M13 2L4 14h7l-1 8 9-12h-7z" fill="currentColor"/>',
};

export function icon(name, size = 20) {
  const span = h("span.icon");
  span.style.cssText = `display:inline-flex;width:${size}px;height:${size}px;align-items:center;justify-content:center;flex:none`;
  span.innerHTML = `<svg viewBox="0 0 24 24" width="${size}" height="${size}" aria-hidden="true">${ICONS[name] || ""}</svg>`;
  return span;
}

let toastStack = null;
export function toast(message, tone) {
  if (!toastStack) {
    toastStack = h("div.toast-stack", { role: "status", "aria-live": "polite" });
    document.body.append(toastStack);
  }
  const node = h("div.toast", { class: tone || "" }, message);
  toastStack.append(node);
  setTimeout(() => {
    node.style.opacity = "0";
    node.style.transition = "opacity 300ms";
    setTimeout(() => node.remove(), 320);
  }, 3200);
}

export function modal({ title, body, foot, wide, onClose }) {
  const closer = h("button.btn.icon.ghost", { type: "button", "aria-label": "关闭" }, icon("x"));
  const box = h(
    "div.modal",
    { class: wide ? "wide" : "", role: "dialog", "aria-modal": "true", "aria-label": title },
    h("div.modal-head", {}, h("h3", {}, title), closer),
    h("div.modal-body", {}, body),
    foot ? h("div.modal-foot", {}, foot) : null,
  );
  const backdrop = h("div.modal-backdrop", {}, box);
  const close = () => {
    backdrop.remove();
    document.removeEventListener("keydown", onKey);
    if (onClose) onClose();
  };
  const onKey = (event) => {
    if (event.key === "Escape") close();
  };
  closer.addEventListener("click", close);
  backdrop.addEventListener("click", (event) => {
    if (event.target === backdrop) close();
  });
  document.addEventListener("keydown", onKey);
  document.body.append(backdrop);
  const focusable = box.querySelector("input, select, textarea, button:not(.icon)");
  if (focusable) focusable.focus();
  return { close, box };
}

export function drawer(content) {
  const node = h("div.drawer", { role: "dialog", "aria-modal": "true" }, content);
  const backdrop = h("div.drawer-backdrop");
  const close = () => {
    node.remove();
    backdrop.remove();
  };
  backdrop.addEventListener("click", close);
  document.body.append(backdrop, node);
  return { close, node };
}

/* ---------- 格式化 ---------- */
const DATE_FMT = new Intl.DateTimeFormat("zh-CN", { month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit" });
export function fmtTime(value) {
  if (!value) return "—";
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? String(value) : DATE_FMT.format(date);
}
export function fmtNum(value, digits = 0) {
  if (value == null || Number.isNaN(Number(value))) return "—";
  return Number(value).toLocaleString("zh-CN", { maximumFractionDigits: digits, minimumFractionDigits: digits });
}
export function fmtMs(value) {
  if (value == null) return "—";
  const num = Number(value);
  return num >= 1000 ? `${(num / 1000).toFixed(2)} s` : `${Math.round(num)} ms`;
}
export function fmtBytes(bytes) {
  if (bytes == null) return "—";
  if (bytes >= 1024 * 1024) return `${(bytes / 1024 / 1024).toFixed(2)} MB`;
  if (bytes >= 1024) return `${(bytes / 1024).toFixed(0)} KB`;
  return `${bytes} B`;
}
export function fmtPct(value, digits = 0) {
  if (value == null || Number.isNaN(Number(value))) return "—";
  return `${(Number(value) * 100).toFixed(digits)}%`;
}
export function initials(name) {
  const text = (name || "?").trim();
  return text.length <= 2 ? text : text.slice(-2);
}

export const MATCH_LABEL = {
  exact: "完全匹配",
  same_parent_color_variant: "同纹样不同色",
  none: "没有匹配的砖",
  ambiguous: "待定",
};
export const TASK_LABEL = {
  UPLOADED: "已上传",
  RECOGNIZING: "识别中",
  REVIEW_QUEUED: "待复核",
  REVIEWING: "复核中",
  RECOGNIZING_REVISION: "重新识别中",
  COMPLETED: "已完成",
  FAILED: "失败",
  CANCELLED: "已取消",
  ARCHIVED: "已归档",
};
export const ERROR_LABEL = {
  CLEANING_VLM_UNAVAILABLE: "视觉模型未配置或调用失败",
  CLEANING_FAILED: "清洗失败",
  MODEL_NOT_PUBLISHED: "识别模型未发布",
  CLEANING_INVALID: "四角坐标无效",
  INTERNAL_ERROR: "服务内部错误",
};

/** 胎梦色板：给纹样家族/图例分配稳定的闽南南洋色。 */
const PALETTE = ["#b5442e", "#1e6e6a", "#e0a23a", "#27427c", "#4c8c6a", "#8e3220", "#144f4c", "#c47a2b", "#5b5f97", "#a34a6b"];
export function palette(index) {
  return PALETTE[((index % PALETTE.length) + PALETTE.length) % PALETTE.length];
}
export function hashIndex(text) {
  let hash = 0;
  for (const char of String(text || "")) hash = (hash * 31 + char.charCodeAt(0)) >>> 0;
  return hash;
}

/** 轮询：直到 predicate 返回 truthy 或超时；onTick 每次拿到最新值。 */
export async function poll(fetcher, { every = 600, timeout = 180000, onTick, shouldStop }) {
  const started = Date.now();
  for (;;) {
    const value = await fetcher();
    if (onTick) onTick(value);
    if (shouldStop && shouldStop(value)) return value;
    if (Date.now() - started > timeout) return value;
    await new Promise((resolve) => setTimeout(resolve, every));
  }
}
