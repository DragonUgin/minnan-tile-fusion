/* 花砖库（管理端）：复用「花砖登记工具 · 库查看」的布局——面包屑 全部款 → 款 → 色 → 图 的卡片网格，
   搜索 / 筛选 / 设基准 / 删除 / 修改；修改弹窗只有登记字段（没有款级描述和款状态）。 */

import { api, describeError } from "../core/api.js";
import { h, icon, modal, toast } from "../core/ui.js";

const JIAO = { "0": "0 未判", "1": "1 心", "2": "2 边", "3": "3 角" };
const FILTERS = [
  ["all", "全部"],
  ["pending", "待填"],
  ["done", "已填"],
  ["base", "有基准"],
];

function field(label, input, hint) {
  return h("label.field", {}, h("span", {}, label), input, hint ? h("div.hint", {}, hint) : null);
}

function card({ thumb, title, meta, onClick, actions, badge }) {
  const img = h("img", { alt: "", loading: "lazy" });
  if (thumb) img.src = thumb;
  else img.style.background = "var(--paper-3)";
  const node = h(
    "div.lib-card",
    { tabindex: "0", role: "button" },
    h("div.lib-thumb", {}, img, badge ? h("span.lib-badge", {}, badge) : null),
    h("div.lib-title", {}, title),
    meta ? h("div.lib-meta", {}, meta) : null,
    actions ? h("div.lib-actions", {}, actions) : null,
  );
  if (onClick) {
    node.addEventListener("click", onClick);
    node.addEventListener("keydown", (event) => {
      if (event.key === "Enter") onClick(event);
    });
  }
  return node;
}

function editModal(item, onSaved) {
  const input = (key, placeholder) => h("input.input", { value: item[key] || "", placeholder, dataset: { key }, style: { fontWeight: 700 } });
  const jiaoBtns = Object.entries(JIAO).map(([value, label]) => h("button.btn.sm", { type: "button", dataset: { jiao: value } }, label));
  const jiaoInput = h("input", { type: "hidden", dataset: { key: "jiao", value: item.jiao || "0" } });
  const syncJiao = () => jiaoBtns.forEach((b) => b.classList.toggle("primary", b.dataset.jiao === (jiaoInput.dataset.value || "0")));
  jiaoBtns.forEach((b) =>
    b.addEventListener("click", () => {
      jiaoInput.dataset.value = b.dataset.jiao;
      syncJiao();
    }),
  );
  syncJiao();
  const codeEl = h("code", {}, item.code || "未填");
  const note = h("textarea.input", { dataset: { key: "note" } });
  note.value = item.note || "";
  const body = h(
    "div",
    {},
    h("div.lib-edit-code", {}, "档号预览：", codeEl),
    h("div.lib-edit-grid", {}, field("款（3 位）", input("kuan", "003")), field("色（1 位）", input("se", "1")), field("地（3 位）", input("di", "001")), field("位（2 位）", input("wei", "00")), h("label.field", {}, h("span", {}, "角（末位）"), h("div.btn-row", {}, jiaoBtns))),
    field("地点名", input("place_name", "鼓浪屿·内厝澳路57-3")),
    h("div.lib-edit-grid", {}, field("来源", input("source", "自采 / 导入 / 外部参照")), field("来源编号", input("source_no", "")), field("等级", input("grade", "A / B")), field("权利", input("rights", "可公开 / 仅内部"))),
    field("备注", note),
    jiaoInput,
  );
  const preview = () => {
    const get = (key) => (body.querySelector(`[data-key="${key}"]`)?.value || "").trim();
    const k = get("kuan");
    codeEl.textContent = k ? `${k.padStart(3, "0")}-${get("se") || "1"}-${(get("di") || "000").padStart(3, "0")}-${(get("wei") || "00").padStart(2, "0")}-${jiaoInput.dataset.value || "0"}` : "未填";
  };
  body.addEventListener("input", preview);
  preview();
  const save = h("button.btn.primary", { type: "button" }, "保存修改");
  const dialog = modal({ title: `修改登记 · ${item.code || "未填款"}`, body, foot: [save] });
  save.addEventListener("click", async () => {
    const payload = { jiao: jiaoInput.dataset.value };
    body.querySelectorAll("[data-key]").forEach((el) => {
      if (el !== jiaoInput) payload[el.dataset.key] = el.value;
    });
    save.setAttribute("aria-busy", "true");
    try {
      const updated = await api.patch(`/library/items/${item.id}`, payload);
      dialog.close();
      toast(`已保存：${updated.code || "未填款"}`, "glaze");
      onSaved(updated);
    } catch (error) {
      toast(describeError(error), "brick");
    } finally {
      save.removeAttribute("aria-busy");
    }
  });
}

export function mountLibrary(host) {
  const state = { level: "kuan", kuan: "", se: "", q: "", filter: "all", overview: null, kuanList: [], kuanData: null, pendingItems: [] };
  const grid = h("div.lib-grid");
  const crumb = h("div.lib-crumb");
  const stat = h("span.lib-stat", {}, "加载中…");
  const search = h("input.input", { type: "search", placeholder: "在当前层搜索：款号 / 档号 / 地点 / 文件名", "aria-label": "搜索花砖库" });
  const filter = h("select.input", { "aria-label": "筛选" }, FILTERS.map(([value, label]) => h("option", { value }, label)));
  const back = h("button.btn.sm.ghost", { type: "button" }, "← 返回上一层");
  const refresh = h("button.btn.sm", { type: "button" }, icon("refresh", 16), "刷新");
  const exportBtn = h("a.btn.sm", { href: "/api/v1/library/export.csv", download: "档号登记表.csv" }, "导出登记表");
  const importBtn = h("button.btn.sm.sun", { type: "button" }, "导入登记表包");
  host.append(
    h("div.lib-head", {}, h("p.muted", { style: { margin: 0 } }, "一张图一行登记，档号 = 款-色-地-位-角。点卡片逐层进入：全部款 → 款 → 配色 → 图。"), h("div.btn-row", {}, importBtn, exportBtn, refresh)),
    h("div.lib-tools", {}, crumb, h("div.spacer"), search, filter, back),
    stat,
    grid,
  );

  const matchesQuery = (text) => !state.q || text.toLowerCase().includes(state.q);

  function imageCard(item) {
    const baseBtn = h("button.btn.sm", { type: "button", class: item.is_base ? "sun" : "" }, item.is_base ? "★ 基准图" : "☆ 设为基准");
    const editBtn = h("button.btn.sm", { type: "button" }, "修改");
    const delBtn = h("button.btn.sm.ghost", { type: "button", style: { color: "var(--brick-deep)" } }, "删除");
    baseBtn.addEventListener("click", async (event) => {
      event.stopPropagation();
      try {
        await api.post(`/library/items/${item.id}/base`, { clear: item.is_base });
        toast(item.is_base ? "已取消基准" : `已设为 ${item.pattern_code || "该款色"} 的基准图`);
        await reload();
      } catch (error) {
        toast(describeError(error), "brick");
      }
    });
    editBtn.addEventListener("click", (event) => {
      event.stopPropagation();
      editModal(item, reload);
    });
    delBtn.addEventListener("click", async (event) => {
      event.stopPropagation();
      if (!confirm(`从登记表删除这一行？\n${item.code || "未填款"} · ${item.filename}\n（只删登记行，不删磁盘上的图片）`)) return;
      try {
        await api.del(`/library/items/${item.id}`);
        toast("已从登记表删除");
        await reload();
      } catch (error) {
        toast(describeError(error), "brick");
      }
    });
    return card({
      thumb: item.thumb_url,
      badge: item.is_base ? "★ 基准" : null,
      title: item.code || "未填款",
      meta: `${item.di || "000"} ${item.place_name || ""} · ${item.jiao_text}`.trim(),
      onClick: () => window.open(item.image_url, "_blank"),
      actions: h("div.btn-row", {}, baseBtn, editBtn, delBtn),
    });
  }

  function render() {
    grid.replaceChildren();
    crumb.replaceChildren();
    const crumbItem = (label, level) => {
      const node = h("button.lib-crumb-item", { type: "button" }, label);
      node.addEventListener("click", () => {
        state.level = level;
        if (level === "kuan") state.kuan = "";
        render();
      });
      return node;
    };
    crumb.append(crumbItem("全部款", "kuan"));
    back.style.visibility = state.level === "kuan" ? "hidden" : "visible";

    if (state.level === "kuan") {
      const list = state.kuanList.filter((k) => {
        if (!matchesQuery(`款${k.kuan} ${k.kuan} ${k.colorways.map((c) => c.title).join(" ")}`)) return false;
        return state.filter !== "base" || k.colorways.some((c) => c.has_base);
      });
      list.forEach((k) => {
        const baseCount = k.colorways.filter((c) => c.has_base).length;
        grid.append(card({
          thumb: k.cover_thumb_url,
          badge: baseCount === k.colorway_count ? "★ 全色有基准" : baseCount ? `△ ${baseCount}/${k.colorway_count} 色有基准` : null,
          title: k.title,
          meta: `${k.colorway_count} 色 · ${k.item_count} 张`,
            onClick: async () => {
              state.kuan = k.kuan;
              stat.textContent = "加载中…";
              try {
                state.kuanData = await api.get(`/library/kuan/${k.kuan}`);
                state.level = "se";
                render();
              } catch (error) {
                stat.textContent = describeError(error);
              }
            },
        }));
      });
      const pending = state.pendingItems.filter((item) => matchesQuery(`${item.filename} ${item.place_name} ${item.note}`));
      if (pending.length && state.filter !== "base") {
        grid.append(card({ thumb: pending[0].thumb_url, title: "未填款", meta: `${pending.length} 张待登记`, onClick: () => {
          state.level = "imgs";
          state.kuan = "";
          state.se = "";
          render();
        } }));
      }
      const o = state.overview || {};
      stat.textContent = `${o.kuan_total || 0} 款 · ${o.colorway_total || 0} 色 · ${o.items_total || 0} 张 · 基准 ${o.base_total || 0}${o.items_pending ? ` · 待填 ${o.items_pending}` : ""}`;
    } else if (state.level === "se") {
      crumb.append(h("span", {}, " / "), h("b", {}, `款 ${state.kuan}`));
      const data = state.kuanData;
      if (!data) return;
      data.colorways
        .filter((c) => (state.filter !== "base" || c.has_base) && matchesQuery(`${c.title} ${c.code} ${c.items.map((i) => `${i.code} ${i.place_name} ${i.filename}`).join(" ")}`))
        .forEach((c) => {
          grid.append(card({
            thumb: c.thumb_url,
            badge: c.has_base ? "★ 有基准" : null,
            title: c.title,
            meta: `档号前缀 ${c.code}-地-位-角 · ${c.count} 张`,
            onClick: () => {
              state.level = "imgs";
              state.se = c.se;
              render();
            },
          }));
        });
      stat.textContent = `款 ${state.kuan} · ${data.colorway_count} 色 · ${data.item_count} 张${data.places.length ? ` · 出现于 ${data.places.slice(0, 4).join("、")}${data.places.length > 4 ? " 等" : ""}` : ""}`;
    } else {
      if (state.kuan) crumb.append(h("span", {}, " / "), crumbItem(`款 ${state.kuan}`, "se"), h("span", {}, " / "), h("b", {}, `色 ${state.se}`));
      else crumb.append(h("span", {}, " / "), h("b", {}, "未填款"));
      const group = state.kuanData?.colorways.find((c) => c.se === state.se);
      const items = state.kuan ? group?.items || [] : state.pendingItems;
      const shown = items.filter((item) => (state.filter !== "base" || item.is_base) && matchesQuery(`${item.code} ${item.place_name} ${item.filename} ${item.note}`));
      shown.forEach((item) => grid.append(imageCard(item)));
      stat.textContent = `${state.kuan ? `款 ${state.kuan} 色 ${state.se}` : "未填款"} · ${shown.length} 张`;
    }
    if (!grid.children.length) grid.append(h("div.empty", { style: { gridColumn: "1 / -1" } }, h("strong", {}, "这一层没有匹配的记录"), "换个搜索词或筛选条件"));
  }

  async function reload() {
    stat.textContent = "加载中…";
    try {
      const [overview, kuan, pending] = await Promise.all([
        api.get("/library/overview"),
        api.get("/library/kuan"),
        api.get("/library/items?pending=1&limit=500"),
      ]);
      state.overview = overview;
      state.kuanList = kuan.items;
      state.pendingItems = pending.items;
      if (state.level !== "kuan" && state.kuan) {
        try {
          state.kuanData = await api.get(`/library/kuan/${state.kuan}`);
        } catch (_) {
          state.level = "kuan";
          state.kuan = "";
        }
      }
      render();
    } catch (error) {
      grid.replaceChildren(h("div.empty", { style: { gridColumn: "1 / -1" } }, h("strong", {}, "花砖库打不开"), describeError(error)));
    }
  }

  search.addEventListener("input", () => {
    state.q = search.value.trim();
    render();
  });
  filter.addEventListener("change", () => {
    state.filter = filter.value;
    render();
  });
  back.addEventListener("click", () => {
    state.level = state.level === "imgs" && state.kuan ? "se" : "kuan";
    render();
  });
  refresh.addEventListener("click", reload);

  importBtn.addEventListener("click", async () => {
    let candidates = [];
    try {
      candidates = (await api.get("/library/import-candidates")).items || [];
    } catch (error) {
      toast(describeError(error), "brick");
      return;
    }
    const select = h("select.input", {}, candidates.map((c) => h("option", { value: c.path }, c.name)));
    const info = h("p.muted", {}, candidates.length ? "重复导入不会重复建行，也不会覆盖后台已修改的行。" : "没有找到可导入的登记表包（目录里需要有 档号登记表.csv）。");
    const go = h("button.btn.primary", { type: "button" }, "开始导入");
    const dialog = modal({ title: "导入登记表包", body: h("div", {}, h("p", {}, "选择「花砖库_日期」目录："), candidates.length ? select : null, info), foot: candidates.length ? [go] : [] });
    go.addEventListener("click", async () => {
      go.setAttribute("aria-busy", "true");
      try {
        const result = await api.post("/library/import-package", { path: select.value });
        dialog.close();
        toast(`导入完成：新增 ${result.added} 行，跳过 ${result.skipped} 行`, "glaze");
        await reload();
      } catch (error) {
        toast(describeError(error), "brick");
      } finally {
        go.removeAttribute("aria-busy");
      }
    });
  });

  reload();
  return { destroy() {} };
}
