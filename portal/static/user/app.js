import { api, requireRole, logout, describeError, assetUrl } from "../core/api.js";
import { h, icon, fmtTime, initials, palette, TASK_LABEL, MATCH_LABEL } from "../core/ui.js";
import { brandMark, ridge, tilePlaceholder } from "../core/motifs.js";
import { AGREEMENT_VERSION, readConsent, saveConsent } from "../core/agreement.js";
import { mountRecognize } from "./recognize.js";
import { mountUserLibrary } from "./library.js";

// 管理员也可以进入识别端（并能在两端之间来回切换）；普通用户只停留在识别端
const user = await requireRole("user", "admin");
const isAdmin = user.role === "admin";

const app = document.getElementById("app");
const tabs = [
  { key: "recognize", title: "识砖", icon: "camera" },
  { key: "library", title: "花砖库", icon: "tile" },
  { key: "mine", title: "我的记录", icon: "check" },
];
const tabButtons = tabs.map((tab) => h("button.tab", { type: "button", role: "tab", dataset: { key: tab.key }, "aria-selected": "false" }, icon(tab.icon, 18), tab.title));
const tabPanel = h("main.wrap", { role: "tabpanel" });
const logoutBtn = h("button.btn.ghost.sm", { type: "button", title: "退出登录" }, icon("logout", 18), "退出");
logoutBtn.addEventListener("click", logout);

app.append(
  h(
    "header.topbar",
    {},
    h(
      "div.topbar-inner",
      {},
      h("a.brand", { href: "/user" }, brandMark(), h("span", {}, "花砖识闽南", h("small", {}, "识别端"))),
      h("div.spacer"),
      isAdmin ? h("nav.switch-role", { "aria-label": "切换端" }, h("a", { href: "/admin" }, "← 回管理后台"), h("a", { href: "/user", "aria-current": "page" }, "识别端")) : null,
      h("div.tabs", { role: "tablist", "aria-label": "功能" }, tabButtons),
      h("div.user-chip", {}, h("span.avatar", {}, initials(user.display_name)), h("span", {}, user.display_name), logoutBtn),
    ),
  ),
  ridge("100%", 30),
  tabPanel,
  h("div.tile-band", { style: { position: "fixed", bottom: 0, left: 0, right: 0, zIndex: 0 } }),
);

let active = null;
let recognizer = null;
async function select(key) {
  tabButtons.forEach((button) => button.setAttribute("aria-selected", String(button.dataset.key === key)));
  if (recognizer) {
    recognizer.destroy();
    recognizer = null;
  }
  tabPanel.replaceChildren();
  active = key;
  if (key === "recognize") {
    const consent = await ensureConsent();
    if (!consent) return;
    const host = h("div", {});
    tabPanel.append(host);
    recognizer = mountRecognize(host, { user, consent });
  } else if (key === "library") {
    await renderLibrary();
  } else {
    await renderMine();
  }
}

/* ---------- 协议：首次使用先确认；之后可在“我的记录”里改授权 ---------- */
function ensureConsent() {
  const saved = readConsent(user.id);
  if (saved && saved.accepted) return Promise.resolve(saved);
  return new Promise((resolve) => {
    const geo = h("input", { type: "checkbox" });
    const share = h("input", { type: "checkbox" });
    const panel = h(
      "section.card.arch.tint-turmeric",
      { style: { maxWidth: "760px", margin: "0 auto" } },
      h("h2", {}, "使用识别前，先确认协议"),
      h("p", {}, "完整协议在入口端首次登录时已展示（版本 ", AGREEMENT_VERSION, "）。两项授权都是可选的："),
      h("div.consent-box", {}, h("label.switch", {}, geo, h("span", {}, h("strong", {}, "同意同时上传地理元数据"), "，用于辅助识别")), h("label.switch", {}, share, h("span", {}, h("strong", {}, "同意把识别上传的图片纳入社群共享库")))),
      h("div.btn-row", { style: { marginTop: "12px" } }, h("a.btn.ghost", { href: "/?stay=1" }, "重读完整协议"), h("button.btn.primary", { type: "button", id: "agree" }, "同意并继续"), h("button.btn.ghost", { type: "button", id: "decline" }, "不同意")),
    );
    tabPanel.append(panel);
    panel.querySelector("#agree").addEventListener("click", () => {
      const record = saveConsent(user.id, { accepted: true, geo: geo.checked, share: share.checked });
      tabPanel.replaceChildren();
      resolve(record);
    });
    panel.querySelector("#decline").addEventListener("click", () => {
      saveConsent(user.id, { accepted: false, geo: false, share: false });
      tabPanel.replaceChildren(h("section.card", { style: { maxWidth: "560px", margin: "0 auto", textAlign: "center" } }, h("div.seal", { style: { fontSize: "20px" } }, "服务已终止"), h("p", { style: { marginTop: "12px" } }, "你不同意协议，识别服务到此为止，不会上传或处理你的图片。"), logoutBtn.cloneNode(true)));
      tabPanel.querySelector("button").addEventListener("click", logout);
      resolve(null);
    });
  });
}

/* ---------- 花砖库 ---------- */
async function renderLibrary() {
  mountUserLibrary(tabPanel);
}

/* ---------- 我的记录 ---------- */
async function renderMine() {
  const panel = h("section", {}, h("div.card-head", {}, h("h2", {}, "我的记录")), h("div.grid.cols-2", {}, h("div.card.flat", {}, h("h3", {}, "识别过的砖"), h("div", { id: "tasks" }, h("div.skeleton", { style: { height: "120px" } }))), h("div.card.flat", {}, h("h3", {}, "我提交的标记"), h("div", { id: "prs" }, h("div.skeleton", { style: { height: "120px" } })))));
  tabPanel.append(panel);
  api
    .get("/tasks?page=1&page_size=12")
    .then((data) => {
      const host = panel.querySelector("#tasks");
      host.replaceChildren();
      if (!data.items || !data.items.length) {
        host.append(h("div.empty", {}, h("strong", {}, "还没识别过"), "去“识砖”拍第一块"));
        return;
      }
      data.items.forEach((task) => {
        const img = task.original_asset_id ? h("img", { src: assetUrl(task.original_asset_id), alt: "", loading: "lazy", style: { width: "56px", height: "56px", objectFit: "cover", border: "2px solid var(--ink)", borderRadius: "3px" } }) : h("span", { style: { width: "56px", height: "56px", display: "inline-block", background: "var(--paper-3)", border: "2px solid var(--ink)", borderRadius: "3px" } });
        host.append(h("div.pr-item", { style: { marginBottom: "8px" } }, img, h("div", {}, h("div.t", {}, task.matched_pattern ? `${task.matched_pattern.code} · ${task.matched_pattern.name}` : MATCH_LABEL[task.match_level] || "识别中"), h("div.s", {}, `${TASK_LABEL[task.status] || task.status} · ${fmtTime(task.created_at)}`))));
      });
    })
    .catch((error) => panel.querySelector("#tasks").replaceChildren(h("div.empty", {}, describeError(error))));
  api
    .get("/pr-pool/mine?page=1&page_size=12")
    .then((data) => {
      const host = panel.querySelector("#prs");
      host.replaceChildren();
      if (!data.items || !data.items.length) {
        host.append(h("div.empty", {}, h("strong", {}, "还没有标记"), "识别结果下方点一下就是一次提交"));
        return;
      }
      const LABEL = { correct: "就是它", wrong: "不对", same_parent: "同款不同色", not_in_library: "库里没有" };
      const STATUS = { pending: "待复核", accepted: "已通过", rejected: "未通过" };
      data.items.forEach((item) => {
        host.append(h("div.pr-item", { style: { marginBottom: "8px" } }, h("span.tag", { class: item.status === "accepted" ? "glaze" : item.status === "rejected" ? "brick" : "sun" }, STATUS[item.status] || item.status), h("div", {}, h("div.t", {}, LABEL[item.user_label] || item.user_label), h("div.s", {}, `${fmtTime(item.created_at)}${item.note ? ` · ${item.note.slice(0, 30)}` : ""}`))));
      });
    })
    .catch((error) => panel.querySelector("#prs").replaceChildren(h("div.empty", {}, describeError(error))));
}

tabButtons.forEach((button) => button.addEventListener("click", () => select(button.dataset.key)));
const initial = new URLSearchParams(location.search).get("tab");
select(tabs.some((tab) => tab.key === initial) ? initial : "recognize");
