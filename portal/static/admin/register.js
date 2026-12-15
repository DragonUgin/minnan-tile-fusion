import { api, describeError } from "../core/api.js";
import { h, toast } from "../core/ui.js";

/* 登记入库：沿用「花砖登记工具」登记模式的布局——左边大图，右边 ① 选款 / ② 色位角，档号自动拼好。 */
const JIAO = [["1", "心砖"], ["2", "边砖"], ["3", "角砖"], ["0", "未判"]];
const SHAPE_TEXT = { auto: "自动", square: "正方", rect_2_1: "2:1 长条", rect_1_2: "1:2 长条", rect_custom: "原比例" };

export function mountRegister(host) {
  let meta = { kuan: [], places: [], next_kuan: "001" };
  let queue = [];
  let current = null;
  let index = 0;
  const form = { kuan: "", se: "1", di: "900", place_name: "未知／无标注", wei: "00", jiao: "0", note: "" };

  const listEl = h("div", { style: { display: "flex", flexDirection: "column", gap: "8px" } });
  const bigImage = h("img", { alt: "成品图", style: { width: "100%", height: "auto", maxWidth: "520px", border: "3px solid var(--ink)", boxShadow: "6px 6px 0 var(--ink)", background: "#fffdf6", display: "block" } });
  const codeEl = h("div.code-preview", {}, "— - — - — - — - —");
  const kuanSearch = h("input.input", { type: "search", placeholder: "搜款号，例如 031", style: { marginBottom: "10px" } });
  const kuanList = h("div", { style: { display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(150px, 1fr))", gap: "8px", maxHeight: "260px", overflow: "auto", paddingRight: "4px" } });
  const colorRow = h("div.tool-row", {});
  const posSel = h("select.input", { "aria-label": "位" }, Array.from({ length: 21 }, (_, i) => h("option", { value: String(i).padStart(2, "0") }, `${String(i).padStart(2, "0")}${i === 0 ? "（不知）" : ""}`)));
  const jiaoRow = h("div.tool-row", {}, JIAO.map(([v, l]) => h("button.tool", { type: "button", dataset: { jiao: v }, "aria-pressed": String(v === "0"), title: l }, `${v} · ${l}`)));
  const placeSel = h("select.input", { "aria-label": "地" });
  const placeName = h("input.input", { type: "text", placeholder: "地点名", maxlength: "128" });
  const noteIn = h("textarea.input", { placeholder: "备注（可选）", maxlength: "2000", rows: 2 });
  const metaLine = h("p.muted", { style: { margin: "6px 0 0" } });
  const counter = h("span.tag.ghost", {}, "0 块待登记");
  const submitBtn = h("button.btn.glaze", { type: "button" }, "登记入库并下一块");
  const skipBtn = h("button.btn.ghost", { type: "button" }, "跳过这块");

  host.append(
    h("div.bench-layout", { style: { gridTemplateColumns: "300px minmax(0, 1fr) 400px" } },
      h("aside.card.flat", {}, h("h3", { style: { marginBottom: "10px" } }, "待登记"), counter, h("div", { style: { height: "8px" } }), listEl),
      h("section", {},
        h("div.card-head", {}, h("h3", {}, "登记 · 成品图"), h("span.muted", {}, "来自多砖标注工作台的透视成品")),
        h("div", { style: { display: "flex", flexDirection: "column", alignItems: "center", padding: "12px", background: "var(--paper-2)", border: "var(--line)", boxShadow: "var(--shadow)" } }, bigImage, metaLine),
      ),
      h("aside.card.flat", {},
        h("h3", { style: { marginBottom: "10px" } }, "① 选款"),
        kuanSearch,
        h("div.tool-row", {}, h("button.tool", { type: "button", id: "btnNewKuan" }, `新款（下一个款号 ${meta.next_kuan}）`)),
        kuanList,
        h("hr", { style: { border: 0, borderTop: "2px solid var(--ink)", margin: "14px 0" } }),
        h("h3", { style: { marginBottom: "10px" } }, "② 色位角"),
        h("div.field", {}, h("span", {}, "色"), colorRow),
        h("div", { style: { display: "grid", gridTemplateColumns: "1fr 1fr", gap: "10px" } }, h("label.field", {}, h("span", {}, "地"), placeSel), h("label.field", {}, h("span", {}, "地点名"), placeName)),
        h("label.field", {}, h("span", {}, "位"), posSel),
        h("div.field", {}, h("span", {}, "角"), jiaoRow),
        h("label.field", {}, h("span", {}, "备注"), noteIn),
        h("div", { style: { margin: "14px 0" } }, h("div.muted", { style: { fontSize: "12px" } }, "档号预览"), codeEl),
        h("div.btn-row", {}, submitBtn, skipBtn),
      ),
    ),
  );

  function renderCode() {
    const k = form.kuan ? form.kuan.padStart(3, "0") : "???";
    codeEl.textContent = `${k}-${form.se}-${form.di}-${form.wei}-${form.jiao}`;
  }

  function renderPlaces() {
    placeSel.replaceChildren(h("option", { value: "900" }, "900 · 未知／无标注"), ...meta.places.filter((p) => p.di !== "900").map((p) => h("option", { value: p.di }, `${p.di} · ${p.name || "（无地点名）"}`)));
    placeSel.value = form.di;
  }

  function renderKuan() {
    const q = kuanSearch.value.trim().replace(/^款/, "").toLowerCase();
    kuanList.replaceChildren();
    meta.kuan.filter((k) => !q || k.kuan.includes(q)).slice(0, 60).forEach((k) => {
      const on = form.kuan === k.kuan;
      const node = h("button.tile-kuan", { type: "button", "aria-pressed": String(on), title: `${k.title} · ${k.colorway_count || k.colorways.length} 个配色` },
        k.cover_thumb_url ? h("img", { src: k.cover_thumb_url, alt: "", loading: "lazy" }) : h("div.ph", {}, k.kuan),
        h("span", {}, k.title, h("small", {}, `${k.colorways.length} 色 · ${k.count} 张`)));
      node.addEventListener("click", () => {
        form.kuan = k.kuan;
        const colorways = k.colorways.map((c) => c.se);
        if (!colorways.includes(form.se)) form.se = colorways[0] || "1";
        renderKuan();
        renderColors();
        renderCode();
      });
      kuanList.append(node);
    });
    if (!kuanList.childElementCount) kuanList.append(h("div.empty", { style: { padding: "12px" } }, "没有匹配的款；要建新款就点上面的按钮"));
  }

  function renderColors() {
    const entry = meta.kuan.find((k) => k.kuan === form.kuan);
    const colorways = entry ? entry.colorways : [];
    const nums = new Set(colorways.map((c) => c.se));
    for (let i = 1; i <= 4; i += 1) nums.add(String(i));
    colorRow.replaceChildren(
      ...[...nums].sort().map((se) => {
        const c = colorways.find((x) => x.se === se);
        const btn = h("button.tool", { type: "button", dataset: { se }, "aria-pressed": String(form.se === se) }, `色 ${se}`, c && c.count ? h("small", { style: { opacity: 0.7, marginLeft: "4px" } }, `${c.count}`) : null);
        btn.addEventListener("click", () => {
          form.se = se;
          renderColors();
          renderCode();
        });
        return btn;
      }),
      (() => {
        const max = Math.max(0, ...[...nums].map(Number));
        const btn = h("button.tool", { type: "button", title: "新建配色" }, "＋ 新配色");
        btn.addEventListener("click", () => {
          form.se = String(max + 1);
          renderColors();
          renderCode();
        });
        return btn;
      })(),
    );
  }

  host.querySelector("#btnNewKuan").addEventListener("click", () => {
    form.kuan = meta.next_kuan;
    form.se = "1";
    renderKuan();
    renderColors();
    renderCode();
    toast(`已选新款 款${meta.next_kuan}`, "glaze");
  });
  kuanSearch.addEventListener("input", renderKuan);
  placeSel.addEventListener("change", () => {
    form.di = placeSel.value;
    const place = meta.places.find((p) => p.di === form.di);
    placeName.value = place?.name || "";
    form.place_name = placeName.value;
    renderCode();
  });
  placeName.addEventListener("input", () => (form.place_name = placeName.value));
  posSel.addEventListener("change", () => {
    form.wei = posSel.value;
    renderCode();
  });
  jiaoRow.addEventListener("click", (event) => {
    const button = event.target.closest("button[data-jiao]");
    if (!button) return;
    form.jiao = button.dataset.jiao;
    jiaoRow.querySelectorAll("button").forEach((b) => b.setAttribute("aria-pressed", String(b === button)));
    renderCode();
  });
  noteIn.addEventListener("input", () => (form.note = noteIn.value));
  submitBtn.addEventListener("click", () => submit(false));
  skipBtn.addEventListener("click", () => submit(true));

  async function loadQueue() {
    try {
      const data = await api.get("/pipeline/registration-tasks?status=pending");
      queue = data.items || [];
      counter.textContent = `${queue.length} 块待登记`;
      listEl.replaceChildren();
      if (!queue.length) {
        listEl.append(h("div.empty", {}, h("strong", {}, "清空了"), "没有待登记的砖。多砖标注工作台「正式导出」后会出现在这里。"));
        current = null;
        bigImage.removeAttribute("src");
        metaLine.textContent = "";
        return;
      }
      queue.forEach((row, i) => {
        const node = h("div.pr-item", { dataset: { id: row.id }, tabindex: "0", role: "button" }, h("img", { src: row.image_url, alt: "", loading: "lazy" }), h("div", {}, h("div.t", {}, `${row.brick_id} · ${SHAPE_TEXT[row.final_shape] || row.final_shape || "—"}`), h("div.s", {}, `${row.width}×${row.height}${row.worth_cleaning ? "" : " · 不值得清洗"}`)));
        node.addEventListener("click", () => show(i));
        node.addEventListener("keydown", (event) => {
          if (event.key === "Enter") show(i);
        });
        listEl.append(node);
      });
      if (index >= queue.length) index = 0;
      show(index);
    } catch (error) {
      listEl.replaceChildren(h("div.empty", {}, describeError(error)));
    }
  }

  function show(i) {
    index = i;
    current = queue[i];
    listEl.querySelectorAll(".pr-item").forEach((n) => n.setAttribute("data-active", String(n.dataset.id === current.id)));
    bigImage.src = current.image_url;
    metaLine.textContent = `${current.brick_id} · ${SHAPE_TEXT[current.final_shape] || current.final_shape} · ${current.width}×${current.height}${current.pattern_type ? ` · 纹样 ${current.pattern_type} 类` : ""}${current.worth_cleaning ? "" : " · 标注时判为不值得清洗"}`;
    // 换一块就清掉上一块的款/色，地/位/角沿用（同一张图的砖通常同地同位）
    form.kuan = "";
    form.se = "1";
    form.note = "";
    noteIn.value = "";
    renderKuan();
    renderColors();
    renderCode();
    submitBtn.disabled = false;
    skipBtn.disabled = false;
  }

  async function submit(skip) {
    if (!current) return;
    if (!skip && !/^\d{1,3}$/.test(form.kuan)) {
      toast("先选款：点一个款，或点「新款」", "brick");
      return;
    }
    submitBtn.disabled = true;
    skipBtn.disabled = true;
    try {
      const url = `/pipeline/registration-tasks/${current.id}/${skip ? "skip" : "register"}`;
      await api.post(url, skip ? { note: noteIn.value.trim() } : { ...form, kuan: form.kuan.padStart(3, "0") });
      toast(skip ? "已跳过这块" : `已入库：${codeEl.textContent}`, skip ? "brick" : "glaze");
      await loadQueue();
    } catch (error) {
      toast(describeError(error), "brick");
      submitBtn.disabled = false;
      skipBtn.disabled = false;
    }
  }

  (async () => {
    try {
      meta = await api.get("/pipeline/registration-meta");
      host.querySelector("#btnNewKuan").textContent = `新款（下一个款号 ${meta.next_kuan}）`;
    } catch (error) {
      toast(describeError(error), "brick");
    }
    renderPlaces();
    placeName.value = form.place_name;
    renderCode();
    posSel.value = form.wei;
    await loadQueue();
  })();

  return { destroy: () => {} };
}
