import { api, describeError } from "../core/api.js";
import { h, icon, toast, modal, fmtTime, initials } from "../core/ui.js";

const ROLE_TEXT = { admin: "管理员", reviewer: "复核员", user: "普通用户" };

export function mountUsers(host) {
  const table = h("div.table-wrap");
  const filter = h("div.tool-row", {}, ["", "admin", "user", "reviewer"].map((role, i) => h("button.tool", { type: "button", dataset: { role }, "aria-pressed": String(i === 0) }, role ? ROLE_TEXT[role] : "全部")));
  const createBtn = h("button.btn.primary", { type: "button" }, icon("plus", 18), "新建账号");
  host.append(h("section.card", {}, h("div.card-head", {}, h("h2", {}, "账号"), h("div.btn-row", {}, filter, createBtn)), h("p.muted", {}, "管理员账号不能自助注册，只能在这里或由系统初始化创建。"), table));
  let role = "";
  filter.addEventListener("click", (event) => {
    const button = event.target.closest("button[data-role]");
    if (!button) return;
    role = button.dataset.role;
    filter.querySelectorAll("button").forEach((b) => b.setAttribute("aria-pressed", String(b === button)));
    load();
  });

  async function load() {
    table.replaceChildren(h("div.skeleton", { style: { height: "120px" } }));
    try {
      const data = await api.get(`/users?page=1&page_size=100${role ? `&role=${role}` : ""}`);
      const rows = (data.items || []).map((u) => {
        const roleSel = h("select.input", {}, ["admin", "reviewer", "user"].map((r) => h("option", { value: r, selected: r === u.role ? "" : null }, ROLE_TEXT[r])));
        roleSel.addEventListener("change", () => patch(u, { role: roleSel.value }));
        const toggle = h("button.btn.sm", { type: "button" }, u.status === "active" ? "停用" : "启用");
        toggle.addEventListener("click", () => patch(u, { status: u.status === "active" ? "disabled" : "active" }));
        const reset = h("button.btn.sm", { type: "button" }, "重置密码");
        reset.addEventListener("click", () => resetPassword(u));
        const revoke = h("button.btn.sm.ghost", { type: "button" }, "踢下线");
        revoke.addEventListener("click", async () => {
          try {
            await api.post(`/users/${u.id}/sessions/revoke`);
            toast("已撤销该账号全部会话", "glaze");
          } catch (error) {
            toast(describeError(error), "brick");
          }
        });
        return h("tr", {},
          h("td.user-cell", {}, h("div", { style: { display: "flex", gap: "10px", alignItems: "center" } }, h("span.avatar", { style: { width: "32px", height: "32px", fontSize: "13px", background: u.role === "admin" ? "#b5442e" : "#27427c" } }, initials(u.display_name || u.username)), h("div", {}, h("div", { style: { fontWeight: 700, whiteSpace: "nowrap" } }, u.display_name), h("div.sub", {}, u.username)))),
          h("td.role-cell", {}, roleSel),
          h("td", {}, h("span.tag", { class: u.status === "active" ? "glaze" : "brick" }, u.status === "active" ? "正常" : "已停用")),
          h("td", { style: { whiteSpace: "nowrap" } }, h("span.muted", {}, fmtTime(u.last_login_at))),
          h("td.actions-cell", {}, h("div.btn-row", {}, toggle, reset, revoke)),
        );
      });
      table.replaceChildren(h("table.table", {}, h("thead", {}, h("tr", {}, ["账号", "角色", "状态", "最近登录", "操作"].map((t) => h("th", {}, t)))), h("tbody", {}, rows.length ? rows : h("tr", {}, h("td", { colspan: "5" }, "没有账号")))));
    } catch (error) {
      table.replaceChildren(h("div.empty", {}, describeError(error)));
    }
  }

  async function patch(user, changes) {
    try {
      await api.patch(`/users/${user.id}`, changes);
      toast("已更新", "glaze");
      load();
    } catch (error) {
      toast(describeError(error), "brick");
    }
  }

  function resetPassword(user) {
    const input = h("input.input", { type: "text", placeholder: "临时密码（至少 6 位）", autocomplete: "off" });
    modal({
      title: `给 ${user.username} 重置密码`,
      body: h("div", {}, h("p", {}, "重置后该账号的现有登录会全部失效，下次登录需要改密码。"), h("label.field", {}, h("span", {}, "临时密码"), input)),
      foot: [h("button.btn.ghost", { type: "button", onclick: () => document.querySelector(".modal-backdrop")?.remove() }, "取消"), h("button.btn.primary", {
        type: "button",
        onclick: async () => {
          try {
            await api.post(`/users/${user.id}/password-reset`, { temporary_password: input.value });
            document.querySelector(".modal-backdrop")?.remove();
            toast("密码已重置", "glaze");
          } catch (error) {
            toast(describeError(error), "brick");
          }
        },
      }, "重置")],
    });
  }

  createBtn.addEventListener("click", () => {
    const f = {
      username: h("input.input", { type: "text", autocomplete: "off", placeholder: "3–64 位" }),
      display_name: h("input.input", { type: "text", placeholder: "显示用称呼" }),
      password: h("input.input", { type: "text", autocomplete: "off", placeholder: "初始密码（至少 6 位）" }),
      role: h("select.input", {}, ["user", "reviewer", "admin"].map((r) => h("option", { value: r }, ROLE_TEXT[r]))),
      must_change_password: h("input", { type: "checkbox", checked: "" }),
    };
    const error = h("div.field-error", { role: "alert" });
    const dialog = modal({
      title: "新建账号",
      body: h("div", {}, h("label.field", {}, h("span", {}, "用户名"), f.username), h("label.field", {}, h("span", {}, "称呼"), f.display_name), h("label.field", {}, h("span", {}, "初始密码"), f.password), h("label.field", {}, h("span", {}, "角色"), f.role), h("label.check", {}, f.must_change_password, h("span", {}, "首次登录必须改密码")), error),
      foot: [h("button.btn.ghost", { type: "button", onclick: () => dialog.close() }, "取消"), h("button.btn.primary", {
        type: "button",
        onclick: async () => {
          try {
            await api.post("/users", { username: f.username.value.trim(), display_name: f.display_name.value.trim(), password: f.password.value, role: f.role.value, must_change_password: f.must_change_password.checked });
            dialog.close();
            toast("账号已创建", "glaze");
            load();
          } catch (err) {
            error.textContent = describeError(err);
          }
        },
      }, "创建")],
    });
  });
  load();
}
