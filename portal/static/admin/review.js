import { api, assetUrl, referenceUrl, describeError } from "../core/api.js";
import { MATCH_LABEL, TASK_LABEL, fmtTime } from "../core/ui.js";
import { h, toast, modal } from "../core/ui.js";
import { tilePlaceholder } from "../core/motifs.js";

const LABEL_TEXT = { correct: "就是它", wrong: "不对", same_parent: "同款不同色", not_in_library: "库里没有" };
const STATUS_TEXT = { pending: "待复核", accepted: "标注中", processed: "已入库", rejected: "未通过" };
const STEPS = [["review", "① 复核"], ["annotate", "② 多砖标注"], ["register", "③ 登记"], ["library", "④ 写入花砖库"]];

/* 生产线看板：PR 池 → 多砖标注工作台（独立整页）→ 登记入库 → 花砖库 */
export function mountReview(host) {
  let items = [];
  let active = null;
  let timeline = null;

  const listEl = h("div", { style: { display: "flex", flexDirection: "column", gap: "8px" } });
  const filter = h("div.tool-row", {}, ["pending", "accepted", "processed", "rejected"].map((status, i) => h("button.tool", { type: "button", dataset: { status }, "aria-pressed": String(i === 0) }, STATUS_TEXT[status])));
  const detail = h("div", {});
  const tracker = h("ol.pipe-steps", {});
  const annotList = h("div", { style: { display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(220px, 1fr))", gap: "10px" } });

  host.append(
    h("div.bench-layout", { style: { gridTemplateColumns: "300px minmax(0, 1fr)" } },
      h("aside.card.flat", {}, h("h3", { style: { marginBottom: "10px" } }, "修订池"), filter, listEl),
      h("section", {},
        h("div.card-head", {}, h("h3", {}, "生产线 · 从用户反馈到花砖库"), h("span.muted", {}, "复核 → 标注 → 登记 → 入库")),
        tracker,
        detail,
        h("div.card-head", { style: { marginTop: "18px" } }, h("h3", {}, "标注任务"), h("span.muted", {}, "在多砖标注工作台（独立页面）里完成；点一条重新打开")),
        annotList,
      ),
    ),
  );

  filter.addEventListener("click", (event) => {
    const button = event.target.closest("button[data-status]");
    if (!button) return;
    filter.querySelectorAll("button").forEach((b) => b.setAttribute("aria-pressed", String(b === button)));
    loadList(button.dataset.status);
  });

  const taskCache = new Map();
  function getTask(taskId) {
    if (!taskCache.has(taskId)) taskCache.set(taskId, api.get(`/tasks/${taskId}`));
    return taskCache.get(taskId);
  }
  function thumbUrl(task) {
    return assetUrl(task?.current_version?.preview_asset_id || task?.original_asset_id);
  }

  async function loadList(status) {
    listEl.replaceChildren(h("div.skeleton", { style: { height: "80px" } }));
    try {
      const data = await api.get(`/pr-pool?status=${status}&page=1&page_size=50`);
      items = data.items || [];
      listEl.replaceChildren();
      if (!items.length) {
        listEl.append(h("div.empty", {}, h("strong", {}, "空的"), "这个状态下没有条目"));
        active = null;
        detail.replaceChildren(h("div.empty", {}, "左边选一条"));
        tracker.replaceChildren();
        return;
      }
      for (const item of items) {
        const thumb = h("img", { alt: "", loading: "lazy", onerror: (e) => (e.target.style.visibility = "hidden") });
        const node = h("div.pr-item", { dataset: { id: item.id }, tabindex: "0", role: "button" }, thumb, h("div", {}, h("div.t", {}, `${LABEL_TEXT[item.user_label] || item.user_label} · ${MATCH_LABEL[item.match_level] || item.match_level || "—"}`), h("div.s", {}, `${fmtTime(item.created_at)} · ${STATUS_TEXT[item.status] || item.status}`)));
        node.addEventListener("click", () => open(item));
        node.addEventListener("keydown", (event) => {
          if (event.key === "Enter") open(item);
        });
        listEl.append(node);
        getTask(item.task_id).then((t) => {
          const url = thumbUrl(t);
          if (url) thumb.src = url;
        }).catch(() => {});
      }
      open(items[0]);
    } catch (error) {
      listEl.replaceChildren(h("div.empty", {}, describeError(error)));
    }
  }

  async function loadAnnotations() {
    try {
      const data = await api.get("/pipeline/annotation-tasks");
      const rows = data.items || [];
      annotList.replaceChildren();
      if (!rows.length) annotList.append(h("div.empty", { style: { padding: "12px" } }, "还没有标注任务"));
      for (const row of rows.slice(0, 12)) {
        const node = h("button.pr-item", { type: "button", style: { cursor: "pointer", font: "inherit", textAlign: "left" } }, h("div", { style: { gridColumn: "1 / span 2" } }, h("div.t", {}, row.status === "completed" ? `已导出 ${row.brick_count} 块` : row.status === "annotating" ? "标注中" : "待标注"), h("div.s", {}, `${fmtTime(row.created_at)} · 点击打开工作台`)));
        node.addEventListener("click", () => window.open(row.url, "_blank"));
        annotList.append(node);
      }
    } catch (_) {
      /* 标注任务列表失败不影响主流程 */
    }
  }

  async function open(item) {
    listEl.querySelectorAll(".pr-item").forEach((node) => node.setAttribute("data-active", String(node.dataset.id === item.id)));
    active = item;
    detail.replaceChildren(h("div.skeleton", { style: { height: "160px" } }));
    tracker.replaceChildren();
    try {
      const [task, tl] = await Promise.all([getTask(item.task_id), api.get(`/pipeline/pr-pool/${item.id}/timeline`).catch(() => null)]);
      if (active !== item) return;
      timeline = tl;
      renderTracker();
      renderDetail(task);
    } catch (error) {
      detail.replaceChildren(h("div.empty", {}, describeError(error)));
    }
  }

  function stepState(key) {
    if (!active) return "todo";
    const s = active.status;
    if (key === "review") return s === "pending" ? "doing" : s === "rejected" ? "failed" : "done";
    if (key === "annotate") {
      const ann = timeline?.annotations || [];
      return ann.some((a) => a.status === "completed") ? "done" : s === "accepted" || s === "processed" ? (ann.length ? "doing" : "todo") : "todo";
    }
    if (key === "register") {
      const regs = timeline?.registrations || [];
      if (!regs.length) return "todo";
      return regs.every((r) => r.status !== "pending") ? "done" : "doing";
    }
    return s === "processed" ? "done" : "todo";
  }

  function renderTracker() {
    tracker.replaceChildren(...STEPS.map(([key, label]) => {
      const state = stepState(key);
      const regs = timeline?.registrations || [];
      let extra = "";
      if (key === "annotate" && timeline?.annotations?.length) extra = `${timeline.annotations[0].brick_count || 0} 块`;
      if (key === "register" && regs.length) extra = `${regs.filter((r) => r.status !== "pending").length}/${regs.length}`;
      return h("li.pipe-step", { "data-state": state }, h("span.n", {}, label.slice(0, 1)), h("span", {}, label.slice(2), extra ? h("small", {}, extra) : null));
    }));
  }

  function renderDetail(task) {
    const claimed = task.candidates?.find((c) => c.gate_passed)?.pattern || task.matched_pattern || null;
    const regs = timeline?.registrations || [];
    const ann = timeline?.annotations || [];
    const openBtn = h("button.btn.glaze", { type: "button" }, "通过并进入标注");
    const rejectBtn = h("button.btn.ghost", { type: "button" }, "退回这条标记");
    openBtn.addEventListener("click", () => enterAnnotation(openBtn));
    rejectBtn.addEventListener("click", reject);
    const actions = [];
    if (active.status === "pending" || active.status === "accepted") {
      actions.push(openBtn);
      openBtn.textContent = active.status === "pending" ? "通过并进入标注" : "继续标注（打开工作台）";
      if (active.status === "pending") actions.push(rejectBtn);
    }
    if (regs.length) {
      const pending = regs.filter((r) => r.status === "pending").length;
      actions.push(h("a.btn", { href: "/admin?tab=register" }, pending ? `去登记（${pending} 块待办）` : "查看登记结果"));
    }
    detail.replaceChildren(...[
      h("div", { style: { display: "grid", gridTemplateColumns: "120px 1fr", gap: "16px", alignItems: "start" } },
        h("img", { src: thumbUrl(task), alt: "", style: { width: "120px", height: "120px", objectFit: "cover", border: "2px solid var(--ink)", borderRadius: "4px", background: "var(--paper-3)" }, onerror: (e) => e.target.replaceWith(h("div", { style: { width: "120px", height: "120px", overflow: "hidden", display: "grid", placeItems: "center", border: "2px solid var(--ink)", borderRadius: "4px", background: "var(--paper-3)" } }, tilePlaceholder(claimed?.code || active?.candidate_pattern_id || ""))) }),
        h("div", {},
          h("p", {}, h("strong", {}, "用户说："), LABEL_TEXT[active.user_label] || active.user_label, h("br"), h("strong", {}, "系统判："), MATCH_LABEL[task.match_level] || task.match_level || "—", h("br"), h("strong", {}, "状态："), STATUS_TEXT[active.status] || active.status),
          active.note ? h("p.muted", {}, `用户备注：${active.note}`) : null,
          claimed
            ? h("div", { style: { display: "flex", gap: "10px", alignItems: "center", margin: "8px 0" } }, h("img", { src: referenceUrl(claimed.id || claimed.pattern_id), alt: "", style: { width: "48px", height: "48px", objectFit: "cover", border: "2px solid var(--ink)", borderRadius: "3px" }, onerror: (e) => e.target.replaceWith(tilePlaceholder(claimed.code)) }), h("span", {}, h("strong", {}, claimed.code), " · ", claimed.name))
            : null,
          h("div.btn-row", { style: { marginTop: "12px" } }, ...actions),
        ),
      ),
      regs.length
        ? h("div", { style: { marginTop: "16px" } }, h("h4", {}, "登记结果"), h("div", { style: { display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(140px, 1fr))", gap: "10px" } }, regs.map((r) => h("div", { style: { border: "2px solid var(--ink)", borderRadius: "4px", padding: "8px", background: "#fffdf6", boxShadow: "3px 3px 0 var(--ink)" } }, h("img", { src: r.image_url, alt: "", style: { width: "100%", aspectRatio: "1", objectFit: "cover", border: "1px solid var(--ink)" } }), h("div", { style: { fontWeight: 700 } }, r.brick_id), h("div.muted", { style: { fontSize: "12px" } }, r.status === "registered" ? `档号 ${r.code}` : r.status === "skipped" ? "已跳过" : "待登记")))))
        : null,
      ann.length && ann[0].status !== "completed"
        ? h("p.hint", { style: { marginTop: "12px" } }, "标注在独立的多砖标注工作台里完成：点 4 下成一块砖，选值得/不值得、纹样类别、最终形状，生成预览逐块通过后「正式导出」，导出的砖会自动出现在「登记入库」。")
        : null,
    ].filter(Boolean));
  }

  async function enterAnnotation(openBtn) {
    openBtn.disabled = true;
    // 先同步开窗保住用户手势，再异步换成工作台地址（await 之后再 window.open 会被浏览器拦）
    const win = window.open("", "_blank");
    try {
      const data = await api.post(`/pipeline/pr-pool/${active.id}/annotate`, {});
      toast("已打开多砖标注工作台（新页面）", "glaze");
      if (win) win.location.href = data.url;
      else toast("浏览器拦截了新页面，请允许弹窗后重试", "brick");
      await loadList(filter.querySelector('[aria-pressed="true"]').dataset.status);
      loadAnnotations();
    } catch (error) {
      if (win) win.close();
      toast(describeError(error), "brick");
    } finally {
      openBtn.disabled = false;
    }
  }

  function reject() {
    const note = h("textarea.input", { placeholder: "退回原因（可选）", maxlength: "2000" });
    const dialog = modal({
      title: "退回这条标记",
      body: h("div", {}, h("p", {}, "退回后这条 PR 不再进入生产线。"), note),
      foot: [h("button.btn.ghost", { type: "button", onclick: () => dialog.close() }, "取消"), h("button.btn.brick", { type: "button", onclick: finish }, "确认退回")],
    });
    async function finish() {
      try {
        await api.post(`/pr-pool/${active.id}/review`, { status: "rejected", note: note.value.trim() || undefined });
        dialog.close();
        toast("已退回", "brick");
        loadList(filter.querySelector('[aria-pressed="true"]').dataset.status);
      } catch (error) {
        toast(describeError(error), "brick");
      }
    }
  }

  loadList("pending");
  loadAnnotations();
  return {
    destroy: () => {},
  };
}
