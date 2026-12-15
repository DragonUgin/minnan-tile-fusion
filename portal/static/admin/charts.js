/* 轻量 SVG 图表基件：折线/面积、柱状（可堆叠、可横向）、热力图、直方图、箱线、环图、径向仪表。
   全部按容器宽度实时排版，不依赖任何图表库。 */
import { palette, fmtNum, fmtMs } from "../core/ui.js";

const NS = "http://www.w3.org/2000/svg";

function svgEl(width, height) {
  const svg = document.createElementNS(NS, "svg");
  svg.setAttribute("class", "chart");
  svg.setAttribute("viewBox", `0 0 ${width} ${height}`);
  svg.setAttribute("width", width);
  svg.setAttribute("height", height);
  svg.setAttribute("role", "img");
  return svg;
}
function add(svg, tag, attrs, text) {
  const node = document.createElementNS(NS, tag);
  for (const [key, value] of Object.entries(attrs)) node.setAttribute(key, value);
  if (text != null) node.textContent = text;
  svg.append(node);
  return node;
}
const niceMax = (value) => {
  if (!value || value <= 0) return 1;
  const power = Math.pow(10, Math.floor(Math.log10(value)));
  const unit = value / power;
  const step = unit <= 1 ? 1 : unit <= 2 ? 2 : unit <= 5 ? 5 : 10;
  return step * power;
};
const short = (key) => (key && key.length >= 10 ? key.slice(5) : key || "");

/** 容器宽度自适应：按父元素宽度决定画布宽（元素尚未挂载时退到父元素宽度）。 */
export function fitWidth(el, minHeight = 220) {
  const measured = el.clientWidth || (el.parentElement && el.parentElement.clientWidth) || 0;
  const width = Math.max(280, Math.min(1400, measured || 600));
  return { width, height: minHeight };
}

/** 跨度太大（如有 6735 s 的离群值）时用对数刻度，避免正常样本被压成一条线。 */
function scaler(values) {
  const lo = Math.min(...values);
  const hi = Math.max(...values);
  const useLog = hi > 0 && hi / Math.max(1, lo) > 40;
  const f = useLog ? (v) => Math.log(Math.max(1, v) + 1) : (v) => Math.max(0, v);
  const a = f(lo);
  const b = f(hi);
  return { lo, hi, useLog, t: (v) => (b > a ? (f(v) - a) / (b - a) : 0.5) };
}

export function lineChart(el, { labels, series, height = 220, area = true, yFormat = (v) => fmtNum(v), title = "" }) {
  const { width } = fitWidth(el, height);
  const pad = { l: 44, r: 16, t: 14, b: 30 };
  const svg = svgEl(width, height);
  const w = width - pad.l - pad.r;
  const h = height - pad.t - pad.b;
  const stacked = series.length > 1 && series.every((s) => s.stack);
  const totals = labels.map((_, i) => (stacked ? series.reduce((sum, s) => sum + (s.values[i] || 0), 0) : Math.max(...series.map((s) => s.values[i] || 0))));
  const max = niceMax(Math.max(1, ...totals));
  const x = (i) => pad.l + (labels.length > 1 ? (i / (labels.length - 1)) * w : w / 2);
  const y = (v) => pad.t + h - (v / max) * h;
  for (let tick = 0; tick <= 4; tick += 1) {
    const value = (max / 4) * tick;
    add(svg, "line", { x1: pad.l, x2: width - pad.r, y1: y(value), y2: y(value), class: "gridline" });
    add(svg, "text", { x: pad.l - 6, y: y(value) + 4, "text-anchor": "end" }, yFormat(value));
  }
  const labelEvery = Math.ceil(labels.length / 8);
  labels.forEach((label, i) => {
    if (i % labelEvery) return;
    add(svg, "text", { x: x(i), y: height - 8, "text-anchor": "middle" }, short(label));
  });
  let base = new Array(labels.length).fill(0);
  series.forEach((s, index) => {
    const color = s.color || palette(index);
    const values = s.values.map((v) => v || 0);
    const top = values.map((v, i) => (stacked ? base[i] + v : v));
    const bottom = stacked ? [...base] : values.map(() => 0);
    if (area) {
      const d = top.map((v, i) => `${i ? "L" : "M"}${x(i)},${y(v)}`).join(" ") + [...bottom].reverse().map((v, r) => `L${x(bottom.length - 1 - r)},${y(v)}`).join(" ") + "Z";
      add(svg, "path", { d, fill: color, opacity: stacked ? 0.7 : 0.18 });
    }
    add(svg, "path", { d: top.map((v, i) => `${i ? "L" : "M"}${x(i)},${y(v)}`).join(" "), fill: "none", stroke: color, "stroke-width": 2.4, "stroke-linejoin": "round" });
    if (labels.length <= 16) top.forEach((v, i) => add(svg, "circle", { cx: x(i), cy: y(v), r: 3, fill: color, stroke: "#2a211b", "stroke-width": 1 }));
    base = top;
  });
  add(svg, "line", { x1: pad.l, x2: width - pad.r, y1: pad.t + h, y2: pad.t + h, class: "axis" });
  if (title) add(svg, "text", { x: pad.l, y: 10, class: "label-strong" }, title);
  el.replaceChildren(svg);
  return svg;
}

export function barChart(el, { labels, series, height = 220, horizontal = false, stacked = false, yFormat = (v) => fmtNum(v), valueFormat = (v) => fmtNum(v) }) {
  const { width } = fitWidth(el, height);
  const svg = svgEl(width, height);
  const totals = labels.map((_, i) => (stacked ? series.reduce((sum, s) => sum + (s.values[i] || 0), 0) : Math.max(...series.map((s) => s.values[i] || 0))));
  const max = niceMax(Math.max(1, ...totals));
  if (horizontal) {
    const pad = { l: 130, r: 46, t: 8, b: 8 };
    const rowH = (height - pad.t - pad.b) / Math.max(1, labels.length);
    const w = width - pad.l - pad.r;
    labels.forEach((label, i) => {
      const cy = pad.t + rowH * i + rowH / 2;
      add(svg, "text", { x: pad.l - 8, y: cy + 4, "text-anchor": "end", class: "label-strong" }, label.length > 14 ? `${label.slice(0, 13)}…` : label);
      let left = 0;
      series.forEach((s, index) => {
        const v = s.values[i] || 0;
        if (!v) return;
        const bw = (v / max) * w;
        add(svg, "rect", { x: pad.l + left, y: cy - Math.min(12, rowH / 2 - 2), width: bw, height: Math.min(24, rowH - 4), fill: s.color || palette(index), stroke: "#2a211b", "stroke-width": 1.2 });
        left += bw;
      });
      if (totals[i]) add(svg, "text", { x: pad.l + left + 6, y: cy + 4, class: "label-strong" }, valueFormat(totals[i]));
    });
  } else {
    const pad = { l: 44, r: 12, t: 14, b: 30 };
    const w = width - pad.l - pad.r;
    const h = height - pad.t - pad.b;
    const slot = w / Math.max(1, labels.length);
    const bw = Math.max(4, slot * 0.62);
    for (let tick = 0; tick <= 4; tick += 1) {
      const value = (max / 4) * tick;
      add(svg, "line", { x1: pad.l, x2: width - pad.r, y1: pad.t + h - (value / max) * h, y2: pad.t + h - (value / max) * h, class: "gridline" });
      add(svg, "text", { x: pad.l - 6, y: pad.t + h - (value / max) * h + 4, "text-anchor": "end" }, yFormat(value));
    }
    labels.forEach((label, i) => {
      const cx = pad.l + slot * i + slot / 2;
      let bottom = 0;
      series.forEach((s, index) => {
        const v = s.values[i] || 0;
        if (!v) return;
        const bh = (v / max) * h;
        add(svg, "rect", { x: cx - bw / 2, y: pad.t + h - bottom - bh, width: bw, height: bh, fill: s.color || palette(index), stroke: "#2a211b", "stroke-width": 1.2 });
        bottom += bh;
      });
      if (labels.length <= 16 || i % Math.ceil(labels.length / 10) === 0) add(svg, "text", { x: cx, y: height - 8, "text-anchor": "middle" }, short(label));
    });
    add(svg, "line", { x1: pad.l, x2: width - pad.r, y1: pad.t + h, y2: pad.t + h, class: "axis" });
  }
  el.replaceChildren(svg);
  return svg;
}

export function heatmap(el, { matrix, rowLabels, colLabels, height = 200, color = "#b5442e" }) {
  const { width } = fitWidth(el, height);
  const svg = svgEl(width, height);
  const pad = { l: 40, r: 8, t: 22, b: 22 };
  const w = width - pad.l - pad.r;
  const h = height - pad.t - pad.b;
  const max = Math.max(1, ...matrix.flat());
  const cw = w / colLabels.length;
  const ch = h / rowLabels.length;
  matrix.forEach((row, r) => {
    row.forEach((value, c) => {
      const ratio = value / max;
      add(svg, "rect", { x: pad.l + c * cw + 1, y: pad.t + r * ch + 1, width: cw - 2, height: ch - 2, rx: 2, fill: ratio ? color : "#eadfc8", opacity: ratio ? 0.18 + ratio * 0.82 : 1, stroke: "#2a211b", "stroke-width": 0.6 });
      if (ratio >= 0.55) add(svg, "text", { x: pad.l + c * cw + cw / 2, y: pad.t + r * ch + ch / 2 + 4, "text-anchor": "middle", fill: "#fff8ea", "font-weight": "700" }, value);
    });
    add(svg, "text", { x: pad.l - 6, y: pad.t + r * ch + ch / 2 + 4, "text-anchor": "end", class: "label-strong" }, rowLabels[r]);
  });
  colLabels.forEach((label, c) => {
    if (c % 3) return;
    add(svg, "text", { x: pad.l + c * cw + cw / 2, y: pad.t - 6, "text-anchor": "middle" }, label);
  });
  el.replaceChildren(svg);
  return svg;
}

export function histogram(el, { values, bins = 18, height = 200, color = "#1e6e6a", unit = "ms", format = fmtMs }) {
  const { width } = fitWidth(el, height);
  const svg = svgEl(width, height);
  const pad = { l: 44, r: 12, t: 14, b: 30 };
  const w = width - pad.l - pad.r;
  const h = height - pad.t - pad.b;
  el.replaceChildren(svg);
  if (!values || values.length < 2) {
    add(svg, "text", { x: width / 2, y: height / 2, "text-anchor": "middle" }, "还没有样本");
    return svg;
  }
  const sc = scaler(values);
  const lo = sc.lo;
  const hi = sc.hi;
  const counts = new Array(bins).fill(0);
  values.forEach((v) => {
    const idx = Math.min(bins - 1, Math.floor(sc.t(v) * bins));
    counts[idx] += 1;
  });
  const max = Math.max(1, ...counts);
  const bw = w / bins;
  const q = (p) => values[Math.min(values.length - 1, Math.floor(p * values.length))];
  counts.forEach((count, i) => {
    const bh = (count / max) * h;
    add(svg, "rect", { x: pad.l + i * bw + 1, y: pad.t + h - bh, width: bw - 2, height: bh, fill: color, stroke: "#2a211b", "stroke-width": 0.8 });
  });
  const px = [0.5, 0.95].map((p) => pad.l + sc.t(q(p)) * w);
  const rows = Math.abs(px[0] - px[1]) < 110 ? [0, 1] : [0, 0];
  [0.5, 0.95].forEach((p, i) => {
    const x = px[i];
    add(svg, "line", { x1: x, x2: x, y1: pad.t, y2: pad.t + h, stroke: i ? "#b5442e" : "#e0a23a", "stroke-width": 2, "stroke-dasharray": "4 3" });
    const anchor = x > width - 110 ? "end" : "start";
    const tx = anchor === "end" ? x - 4 : x + 4;
    add(svg, "text", { x: tx, y: pad.t + 14 + rows[i] * 18, "text-anchor": anchor, class: "label-strong", fill: i ? "#b5442e" : "#2a211b" }, `P${i ? 95 : 50} ${format(q(p))}`);
  });
  // 中位数与 P95 之间再放几个对数刻度点，让读者看懂横轴
  const ticks = sc.useLog ? [0.25, 0.5, 0.75].map((r) => Math.exp(Math.log(lo + 1) + (Math.log(hi + 1) - Math.log(lo + 1)) * r) - 1) : [];
  ticks.forEach((v) => {
    const x = pad.l + sc.t(v) * w;
    add(svg, "text", { x, y: height - 8, "text-anchor": "middle" }, format(v));
    add(svg, "line", { x1: x, x2: x, y1: pad.t + h, y2: pad.t + h + 4, class: "axis" });
  });
  add(svg, "text", { x: pad.l, y: height - 8 }, format(lo));
  add(svg, "text", { x: width - pad.r, y: height - 8, "text-anchor": "end" }, format(hi));
  if (sc.useLog) add(svg, "text", { x: width - pad.r, y: pad.t + 12, "text-anchor": "end" }, "横轴为对数刻度");
  add(svg, "line", { x1: pad.l, x2: width - pad.r, y1: pad.t + h, y2: pad.t + h, class: "axis" });
  return svg;
}

/** 分组箱线：每组给 {name, values(升序), color} */
export function boxPlot(el, { groups, height = 180, format = fmtMs }) {
  const { width } = fitWidth(el, height);
  const svg = svgEl(width, height);
  const pad = { l: 44, r: 12, t: 14, b: 30 };
  const w = width - pad.l - pad.r;
  const h = height - pad.t - pad.b;
  el.replaceChildren(svg);
  const all = groups.flatMap((g) => g.values).filter((v) => v != null);
  if (!all.length) {
    add(svg, "text", { x: width / 2, y: height / 2, "text-anchor": "middle" }, "还没有样本");
    return svg;
  }
  const sc = scaler(all);
  const hi = sc.hi;
  const y = (v) => pad.t + h - sc.t(v) * h;
  if (sc.useLog) {
    [0, 0.5, 1].forEach((r) => {
      const value = Math.exp(Math.log(sc.lo + 1) + (Math.log(hi + 1) - Math.log(sc.lo + 1)) * r) - 1;
      add(svg, "line", { x1: pad.l, x2: width - pad.r, y1: y(value), y2: y(value), class: "gridline" });
      add(svg, "text", { x: pad.l - 6, y: y(value) + 4, "text-anchor": "end" }, format(value));
    });
    add(svg, "text", { x: width - pad.r, y: pad.t + 12, "text-anchor": "end" }, "纵轴为对数刻度");
  } else {
    for (let tick = 0; tick <= 4; tick += 1) {
      const value = (hi / 4) * tick;
      add(svg, "line", { x1: pad.l, x2: width - pad.r, y1: y(value), y2: y(value), class: "gridline" });
      add(svg, "text", { x: pad.l - 6, y: y(value) + 4, "text-anchor": "end" }, format(value));
    }
  }
  const slot = w / Math.max(1, groups.length);
  const q = (arr, p) => arr[Math.min(arr.length - 1, Math.floor(p * arr.length))];
  groups.forEach((group, i) => {
    const cx = pad.l + slot * i + slot / 2;
    const v = group.values;
    if (!v.length) return;
    const color = group.color || palette(i);
    add(svg, "line", { x1: cx, x2: cx, y1: y(v[0]), y2: y(v[v.length - 1]), stroke: "#2a211b", "stroke-width": 1.4 });
    add(svg, "rect", { x: cx - slot * 0.22, y: y(q(v, 0.75)), width: slot * 0.44, height: Math.max(2, y(q(v, 0.25)) - y(q(v, 0.75))), fill: color, stroke: "#2a211b", "stroke-width": 1.4 });
    add(svg, "line", { x1: cx - slot * 0.22, x2: cx + slot * 0.22, y1: y(q(v, 0.5)), y2: y(q(v, 0.5)), stroke: "#2a211b", "stroke-width": 2.2 });
    add(svg, "text", { x: cx, y: height - 8, "text-anchor": "middle" }, group.name);
    add(svg, "text", { x: cx, y: y(q(v, 0.75)) - 6, "text-anchor": "middle", class: "label-strong" }, format(q(v, 0.5)));
  });
  return svg;
}

export function donut(el, { items, height = 200, centerLabel = "", centerValue = "" }) {
  const { width } = fitWidth(el, height);
  const svg = svgEl(width, height);
  const total = items.reduce((sum, item) => sum + item.value, 0);
  const r = Math.min(height / 2 - 10, width / 2 - 10);
  const cx = r + 10;
  const cy = height / 2;
  el.replaceChildren(svg);
  add(svg, "circle", { cx, cy, r, fill: "#eadfc8", stroke: "#2a211b", "stroke-width": 1.5 });
  let angle = -Math.PI / 2;
  items.forEach((item, i) => {
    if (!item.value || !total) return;
    const sweep = (item.value / total) * Math.PI * 2;
    const x1 = cx + Math.cos(angle) * r;
    const y1 = cy + Math.sin(angle) * r;
    const x2 = cx + Math.cos(angle + sweep) * r;
    const y2 = cy + Math.sin(angle + sweep) * r;
    add(svg, "path", { d: `M${cx},${cy} L${x1},${y1} A${r},${r} 0 ${sweep > Math.PI ? 1 : 0} 1 ${x2},${y2}Z`, fill: item.color || palette(i), stroke: "#2a211b", "stroke-width": 1.2 });
    angle += sweep;
  });
  add(svg, "circle", { cx, cy, r: r * 0.58, fill: "#fbf6ea", stroke: "#2a211b", "stroke-width": 1.5 });
  add(svg, "text", { x: cx, y: cy - 2, "text-anchor": "middle", class: "label-strong", style: "font-size:18px;font-family:Georgia,serif" }, centerValue);
  add(svg, "text", { x: cx, y: cy + 14, "text-anchor": "middle" }, centerLabel);
  const lx = cx + r + 16;
  items.forEach((item, i) => {
    const ly = cy - items.length * 9 + i * 18 + 6;
    add(svg, "rect", { x: lx, y: ly - 9, width: 12, height: 12, fill: item.color || palette(i), stroke: "#2a211b", "stroke-width": 1.2 });
    add(svg, "text", { x: lx + 18, y: ly + 1 }, `${item.name} ${fmtNum(item.value)}`);
  });
  return svg;
}

export function gauge(el, { value, max = 1, label = "", color = "#1e6e6a", format = (v) => fmtNum(v), height = 150 }) {
  const { width } = fitWidth(el, height);
  const svg = svgEl(width, height);
  el.replaceChildren(svg);
  const ratio = Math.max(0, Math.min(1, max ? value / max : 0));
  const r = Math.min(height - 24, width / 2 - 12);
  const cx = width / 2;
  const cy = r + 12;
  const arc = (from, to, stroke, w) => {
    const start = Math.PI + from * Math.PI;
    const end = Math.PI + to * Math.PI;
    const x1 = cx + Math.cos(start) * r;
    const y1 = cy + Math.sin(start) * r;
    const x2 = cx + Math.cos(end) * r;
    const y2 = cy + Math.sin(end) * r;
    add(svg, "path", { d: `M${x1},${y1} A${r},${r} 0 0 1 ${x2},${y2}`, fill: "none", stroke, "stroke-width": w, "stroke-linecap": "butt" });
  };
  arc(0, 1, "#dccfb2", 16);
  arc(0, ratio || 0.001, color, 16);
  add(svg, "text", { x: cx, y: cy + 6, "text-anchor": "middle", class: "label-strong", style: "font-size:24px;font-family:Georgia,serif" }, format(value));
  add(svg, "text", { x: cx, y: cy + 26, "text-anchor": "middle" }, label);
  return svg;
}

export function legend(el, items) {
  const node = document.createElement("div");
  node.className = "legend";
  items.forEach((item, i) => {
    const span = document.createElement("span");
    span.innerHTML = `<i style="background:${item.color || palette(i)}"></i>${item.name}`;
    node.append(span);
  });
  el.replaceChildren(node);
}
