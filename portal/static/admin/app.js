import { api, requireRole, logout } from "../core/api.js";
import { h, icon, initials } from "../core/ui.js";
import { brandMark, ridge } from "../core/motifs.js";
import { mountDashboard } from "./dashboard.js";
import { mountLibrary } from "./library.js";
import { mountReview } from "./review.js";
import { mountRegister } from "./register.js";
import { mountKeys } from "./keys.js";
import { mountUsers } from "./users.js";

const user = await requireRole("admin");
const app = document.getElementById("app");

const nav = [
  { key: "dashboard", title: "仪表盘", icon: "chart", mount: mountDashboard },
  { key: "library", title: "花砖库", icon: "tile", mount: mountLibrary },
  { key: "review", title: "复核台", icon: "check", mount: mountReview, badge: true },
  { key: "register", title: "登记入库", icon: "tile", mount: mountRegister, badge: true },
  { key: "keys", title: "接口密钥", icon: "key", mount: mountKeys },
  { key: "users", title: "账号", icon: "users", mount: mountUsers },
];
const panel = h("main", { role: "tabpanel" });
const logoutBtn = h("button.btn.ghost.sm", { type: "button", title: "退出登录" }, icon("logout", 18), "退出");
logoutBtn.addEventListener("click", logout);

const navItems = nav.map((item) => {
  const button = h("button.nav-item", { type: "button", role: "tab", dataset: { key: item.key }, "aria-current": "false" }, icon(item.icon, 20), item.title);
  if (item.badge) button.append(h("span.badge", { dataset: { badge: item.key } }));
  return button;
});
const title = h("h1");
const kicker = h("p.muted", {}, "看全貌、管花砖库、复核用户的标记。");
const header = h("div", { style: { display: "flex", justifyContent: "space-between", alignItems: "flex-end", gap: "16px", flexWrap: "wrap", marginBottom: "8px" } }, h("div", {}, title, kicker), h("div.user-chip", {}, h("span.avatar", { style: { background: "#b5442e" } }, initials(user.display_name)), h("span", {}, user.display_name, h("small", { style: { display: "block", lineHeight: 1 } }, "管理员")), logoutBtn));

app.append(
  h("header.topbar", {}, h("div.topbar-inner", {}, h("a.brand", { href: "/admin" }, brandMark(), h("span", {}, "花砖识闽南", h("small", {}, "管理后台"))), h("div.spacer"), h("nav.switch-role", { "aria-label": "切换端" }, h("a", { href: "/admin", "aria-current": "page" }, "管理后台"), h("a", { href: "/user", "data-goto": "user" }, "识别端")))),
  ridge("100%", 30),
  h("div.wrap", {}, header, h("div.rail", {}, h("nav.nav-list", { "aria-label": "后台导航" }, navItems), panel)),
  h("div.tile-band", { style: { position: "fixed", bottom: 0, left: 0, right: 0, zIndex: 0 } }),
);

const KICKERS = {
  dashboard: "任务、识别、修订池、用户、审计——全部来自真实记录，每 8 秒刷新。",
  library: "一张图一行登记，档号 = 款-色-地-位-角；全部款 → 款 → 配色 → 图，逐层点开。",
  review: "修订池 → 通过并进入多砖标注工作台（独立页面）：点 4 点成砖、选值得/纹样类别/形状，预览通过后正式导出。",
  register: "标注导出的每一块砖在这里登记：① 选款 ② 色位角，系统拼好五段档号写入花砖库，全部登记完成后 PR 自动标记已入库。",
  keys: "配置视觉模型的接口地址、模型名和密钥，可先测试再保存，也能修改和删除。",
  users: "管理员账号只能在这里创建；可改角色、停用、重置密码、踢下线。",
};
let current = null;
async function select(key) {
  navItems.forEach((button) => button.setAttribute("aria-current", String(button.dataset.key === key ? "page" : "false")));
  if (current && current.destroy) current.destroy();
  panel.replaceChildren(h("div.skeleton", { style: { height: "240px" } }));
  const item = nav.find((n) => n.key === key);
  title.textContent = item.title;
  kicker.textContent = KICKERS[key];
  panel.replaceChildren();
  current = item.mount(panel);
}
navItems.forEach((button) => button.addEventListener("click", () => select(button.dataset.key)));

async function tickBadges() {
  try {
    const [pr, reg] = await Promise.all([api.get("/pr-pool?status=pending&page=1&page_size=1"), api.get("/pipeline/registration-tasks?status=pending")]);
    for (const [key, count] of [["review", pr.total || 0], ["register", (reg.items || []).length]]) {
      const badge = app.querySelector(`[data-badge="${key}"]`);
      if (!badge) continue;
      badge.textContent = String(count);
      badge.style.display = count ? "" : "none";
    }
  } catch (_) {
    /* 轮询失败时保留上次数字 */
  }
}
select(new URLSearchParams(location.search).get("tab") || "dashboard");
tickBadges();
setInterval(tickBadges, 10000);
