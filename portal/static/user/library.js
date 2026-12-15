import { api, referenceUrl, describeError } from "../core/api.js";
import { h } from "../core/ui.js";
import { tilePlaceholder } from "../core/motifs.js";

/* 花砖库（只读）缓存：按父目录（同纹样）分组，子项为配色变体。 */

let cache = null;

export async function loadLibrary(force) {
  if (cache && !force) return cache;
  const items = [];
  for (let page = 1; page <= 10; page += 1) {
    const data = await api.get(`/patterns?page=${page}&page_size=100&status=active`);
    items.push(...(data.items || []));
    if (items.length >= (data.total || 0) || !(data.items || []).length) break;
  }
  const byId = new Map(items.map((item) => [item.id, item]));
  const families = new Map();
  for (const item of items) {
    // 档号口径：款-色-地-位-角。有父目录就按父目录归组；没有父目录时按编码的款号（第一段）归组。
    const kuan = String(item.code || "").split("-")[0];
    const parentId = item.parent_pattern_id && byId.has(item.parent_pattern_id) ? item.parent_pattern_id : null;
    const key = parentId || `kuan:${kuan}`;
    if (!families.has(key)) {
      families.set(key, {
        id: key,
        kuan,
        parent: parentId ? byId.get(parentId) : null,
        variants: [],
      });
    }
    families.get(key).variants.push(item);
  }
  const list = [...families.values()].sort((a, b) => String(a.kuan || a.parent?.code || "").localeCompare(String(b.kuan || b.parent?.code || ""), "zh-CN", { numeric: true }));
  // 父目录自身若也是可识别纹样（有独立编码），把它作为变体之一展示
  for (const family of list) {
    if (family.parent && !family.variants.some((v) => v.id === family.parent.id)) family.variants.unshift(family.parent);
    family.variants.sort((a, b) => a.code.localeCompare(b.code));
  }
  cache = { items, byId, families: list };
  return cache;
}

export function familyOf(patternId) {
  if (!cache) return null;
  const item = cache.byId.get(patternId);
  if (!item) return null;
  return cache.families.find((family) => family.variants.some((v) => v.id === patternId)) || null;
}

export function tileCard(pattern, { picked, onClick } = {}) {
  const card = document.createElement("article");
  card.className = "tile-card";
  card.dataset.patternId = pattern.id;
  if (picked != null) card.setAttribute("aria-pressed", String(picked));
  if (onClick) {
    card.style.cursor = "pointer";
    card.addEventListener("click", onClick);
  }
  const img = document.createElement("div");
  img.className = "img";
  const url = referenceUrl(pattern.id);
  if (url) {
    const el = new Image();
    el.alt = `${pattern.name} 基准图`;
    el.loading = "lazy";
    el.addEventListener("error", () => {
      el.replaceWith(tilePlaceholder(pattern.code));
    });
    el.src = url;
    img.append(el);
  } else img.append(tilePlaceholder(pattern.code));
  const body = document.createElement("div");
  body.className = "body";
  body.innerHTML = `<span class="code">${escape(pattern.code)}</span><span class="name">${escape(pattern.name)}</span>`;
  if (pattern.color_variant) {
    const tag = document.createElement("span");
    tag.className = "tag ghost";
    tag.style.marginTop = "4px";
    tag.textContent = `配色 · ${pattern.color_variant}`;
    body.append(tag);
  }
  card.append(img, body);
  return card;
}

function escape(text) {
  return String(text ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

/* ---------- 花砖库浏览（用户端）：款*** → 款***色** → 这一款色的全部实拍 ---------- */
export function mountUserLibrary(host) {
  const state = { level: "kuan", kuan: "", data: null, q: "" };
  const grid = h("div.lib-grid");
  const crumb = h("div.lib-crumb");
  const stat = h("span.lib-stat", {}, "加载中…");
  const search = h("input.input", { type: "search", placeholder: "搜款号，例如 021", "aria-label": "搜索花砖库", style: { maxWidth: "260px" } });
  const back = h("button.btn.sm.ghost", { type: "button" }, "← 返回上一层");
  const body = h("div", {}, h("div.lib-tools", {}, crumb, h("div.spacer"), search, back), stat, grid);
  host.append(h("div.lib-head", {}, h("div", {}, h("h2", {}, "花砖库"), h("p.muted", {}, "按「款 → 配色」浏览：先挑款，点进去看这款有哪些配色，再看每一款色的实拍。"))), body);

  function photoCard(item) {
    const img = h("img", { alt: item.code, loading: "lazy" });
    img.src = item.thumb_url;
    img.addEventListener("click", () => window.open(item.image_url, "_blank"));
    return h("div.lib-card", { style: { cursor: "zoom-in" } }, h("div.lib-thumb", {}, img, item.is_base ? h("span.lib-badge", {}, "★ 基准图") : null), h("div.lib-title", { style: { fontSize: "15px" } }, item.code || "未填"), h("div.lib-meta", {}, `${item.di || "000"} ${item.place_name || ""}`));
  }

  function render() {
    crumb.replaceChildren();
    grid.replaceChildren();
    const root = h("button.lib-crumb-item", { type: "button" }, "全部款");
    root.addEventListener("click", () => {
      state.level = "kuan";
      state.kuan = "";
      render();
    });
    crumb.append(root);
    back.style.visibility = state.level === "kuan" ? "hidden" : "visible";
    if (state.level === "kuan") {
      const list = (state.data?.items || []).filter((k) => !state.q || k.kuan.includes(state.q.replace(/\D/g, "")));
      list.forEach((k) => {
        const node = h("div.lib-card", { tabindex: "0", role: "button", "aria-label": `打开${k.title}` },
          h("div.lib-thumb", {}, h("img", { alt: k.title, loading: "lazy", src: k.cover_thumb_url || null })),
          h("div.lib-title", {}, k.title),
          h("div.lib-meta", {}, `${k.colorway_count} 个配色 · ${k.item_count} 张`));
        const open = async () => {
          state.kuan = k.kuan;
          stat.textContent = "加载中…";
          try {
            state.data.detail = await api.get(`/library/kuan/${k.kuan}`);
            state.level = "se";
            render();
          } catch (error) {
            stat.textContent = describeError(error);
          }
        };
        node.addEventListener("click", open);
        node.addEventListener("keydown", (event) => {
          if (event.key === "Enter") open();
        });
        grid.append(node);
      });
      stat.textContent = `${list.length} 款${state.q ? `（含“${state.q}”）` : ""} · 共 ${state.data?.kuan_total || 0} 款`;
    } else if (state.data?.detail) {
      const kuan = state.data.detail;
      crumb.append(h("span", {}, " / "), h("b", {}, `款 ${state.kuan}`));
      kuan.colorways.forEach((c) => {
        const node = h("div.lib-card", { tabindex: "0", role: "button" },
          h("div.lib-thumb", {}, h("img", { src: c.thumb_url, alt: c.title, loading: "lazy" }), c.has_base ? h("span.lib-badge", {}, "★ 基准图") : null),
          h("div.lib-title", {}, c.title),
          h("div.lib-meta", {}, `${c.count} 张实拍`));
        const open = () => {
          state.level = "imgs";
          state.se = c.se;
          render();
        };
        node.addEventListener("click", open);
        node.addEventListener("keydown", (event) => {
          if (event.key === "Enter") open();
        });
        grid.append(node);
      });
      if (state.level === "imgs") {
        const group = kuan.colorways.find((c) => c.se === state.se);
        crumb.append(h("span", {}, " / "), h("b", {}, `色 ${state.se}`));
        const strip = h("div", { style: { gridColumn: "1 / -1" } }, h("h3", {}, `款${state.kuan}色${state.se} 的全部实拍`), h("div.lib-grid", { style: { marginTop: "10px" } }));
        group.items.forEach((item) => strip.lastChild.append(photoCard(item)));
        grid.replaceChildren(strip);
      }
      stat.textContent = `款 ${state.kuan} · ${kuan.colorway_count} 个配色 · ${kuan.item_count} 张${kuan.places?.length ? ` · 出现于 ${kuan.places.slice(0, 3).join("、")}${kuan.places.length > 3 ? " 等" : ""}` : ""}`;
    }
    if (!grid.children.length) grid.append(h("div.empty", { style: { gridColumn: "1 / -1" } }, h("strong", {}, "没有找到"), "换个款号试试"));
  }

  async function load() {
    try {
      const data = await api.get("/library/kuan");
      state.data = { ...data, detail: null };
      render();
    } catch (error) {
      grid.replaceChildren(h("div.empty", { style: { gridColumn: "1 / -1" } }, h("strong", {}, "花砖库暂时打不开"), describeError(error)));
    }
  }
  search.addEventListener("input", () => {
    state.q = search.value.trim();
    state.level = "kuan";
    render();
  });
  back.addEventListener("click", () => {
    state.level = state.level === "imgs" ? "se" : "kuan";
    if (state.level === "kuan") state.kuan = "";
    render();
  });
  load();
}
