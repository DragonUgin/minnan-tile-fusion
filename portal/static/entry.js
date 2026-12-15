import { api, currentUser, landingFor, describeError, ApiError } from "./core/api.js";
import { h, clear, toast } from "./core/ui.js";
import { rosette, brandMark } from "./core/motifs.js";
import { AGREEMENT_SECTIONS, AGREEMENT_VERSION, readConsent, saveConsent } from "./core/agreement.js";

const app = document.getElementById("app");
const query = new URLSearchParams(location.search);
const mode = query.get("mode") === "register" ? "register" : "login";

/* ---------- 页面骨架 ---------- */
const brand = h("div.brand", {}, brandMark(), h("span", {}, "花砖识闽南", h("small", {}, "MINNAN TILE ATLAS")));
const gate = h(
  "div.gate",
  {},
  h(
    "aside.gate-poster",
    {},
    h("div", {}, brand, h("div.sub", { style: { marginTop: "18px" } }, "闽南花砖纹样识别 · 社群共筑样本库")),
    h("div", { style: { display: "flex", justifyContent: "center" } }, rosette()),
    h("div", {}, h("h1", {}, "拍一块砖，", h("br"), "认一段南洋。"), h("p", { style: { maxWidth: "34em", opacity: 0.9 } }, "上传一张花砖照片，看它从原始画面被定位、吸附、矫正，再与花砖库里的基准图逐一对上。你的每一次标记，都在替这座库补上一块砖。")),
  ),
  h("main.gate-panel", {}, h("div.gate-card", { id: "card" })),
);
clear(app);
app.append(gate);
const card = document.getElementById("card");

/* ---------- 登录 / 注册切换 ---------- */
const tabLogin = h("button", { type: "button", role: "tab" }, "登录");
const tabRegister = h("button", { type: "button", role: "tab" }, "注册");
const switcher = h("div.gate-switch", { role: "tablist", "aria-label": "登录或注册" }, tabLogin, tabRegister);
tabLogin.addEventListener("click", () => render("login"));
tabRegister.addEventListener("click", () => render("register"));
card.append(switcher, h("div", { id: "form-host" }));
const host = card.querySelector("#form-host");

function field(labelText, input, hint) {
  const wrap = h("label.field", {}, h("span", {}, labelText), input);
  if (hint) wrap.append(h("div.hint", {}, hint));
  return wrap;
}

function textInput(props) {
  return h("input.input", { autocomplete: "off", ...props });
}

function render(next) {
  host.replaceChildren();
  tabLogin.setAttribute("aria-selected", String(next === "login"));
  tabRegister.setAttribute("aria-selected", String(next === "register"));
  if (next === "login") renderLogin(host);
  else renderRegister(host);
}

function renderLogin(target) {
  const username = textInput({ name: "username", required: true, minlength: 3, maxlength: 64, placeholder: "用户名" });
  const password = h("input.input", { type: "password", name: "password", required: true, placeholder: "密码" });
  const error = h("div.field-error", { role: "alert" });
  const submit = h("button.btn.primary.lg", { type: "submit", style: { width: "100%" } }, "登录");
  const form = h(
    "form",
    { novalidate: "" },
    h("h2", { style: { marginBottom: "6px" } }, "进入花砖库"),
    h("p.muted", {}, "管理员账号进入管理后台，普通账号进入识别端。"),
    field("用户名", username),
    field("密码", password),
    error,
    submit,
    h("p.hint", {}, "管理员账号由系统初始化创建，不开放注册。"),
  );
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    error.textContent = "";
    if (username.value.trim().length < 3) {
      error.textContent = "用户名至少 3 个字符";
      username.focus();
      return;
    }
    submit.disabled = true;
    submit.textContent = "核对中…";
    try {
      const user = await api.post("/auth/login", { username: username.value.trim(), password: password.value });
      await enter(user);
    } catch (err) {
      error.textContent = err instanceof ApiError && err.status === 401 ? "用户名或密码不对，再试一次" : describeError(err);
      password.value = "";
      password.focus();
    } finally {
      submit.disabled = false;
      submit.textContent = "登录";
    }
  });
  target.append(form);
  username.focus();
}

function renderRegister(target) {
  const username = textInput({ name: "new-username", required: true, minlength: 3, maxlength: 64, placeholder: "3–64 位，字母、数字、下划线" });
  const displayName = textInput({ name: "display-name", maxlength: 128, placeholder: "想被怎么称呼（可留空）" });
  const password = h("input.input", { type: "password", name: "new-password", required: true, minlength: 6, placeholder: "至少 6 位" });
  const confirm = h("input.input", { type: "password", name: "confirm-password", required: true, placeholder: "再输一次" });
  const error = h("div.field-error", { role: "alert" });
  const submit = h("button.btn.glaze.lg", { type: "submit", style: { width: "100%" } }, "创建账号");
  const form = h(
    "form",
    { novalidate: "" },
    h("h2", { style: { marginBottom: "6px" } }, "注册普通账号"),
    field("用户名", username),
    field("称呼", displayName),
    field("密码", password),
    field("确认密码", confirm),
    error,
    submit,
  );
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    error.textContent = "";
    if (username.value.trim().length < 3) return void (error.textContent = "用户名至少 3 个字符");
    if (password.value.length < 6) return void (error.textContent = "密码至少 6 位");
    if (password.value !== confirm.value) return void (error.textContent = "两次密码不一致");
    submit.disabled = true;
    submit.textContent = "创建中…";
    try {
      const user = await api.post("/auth/register", {
        username: username.value.trim(),
        password: password.value,
        display_name: displayName.value.trim() || null,
      });
      toast(`欢迎，${user.display_name}`, "glaze");
      await enter(user);
    } catch (err) {
      error.textContent = describeError(err);
    } finally {
      submit.disabled = false;
      submit.textContent = "创建账号";
    }
  });
  target.append(form);
  username.focus();
}

/* ---------- 首次使用：协议确认 ---------- */
function agreementSheet(consent) {
  const geo = h("input", { type: "checkbox", ...(consent && consent.geo ? { checked: "" } : {}) });
  const share = h("input", { type: "checkbox", ...(consent && consent.share ? { checked: "" } : {}) });
  const body = h(
    "div.agreement-sheet",
    {},
    h("p.muted", {}, `生效日期：2026-12-14 · 版本：${AGREEMENT_VERSION}`),
    AGREEMENT_SECTIONS.map((section) =>
      h(
        "section",
        {},
        h("h4", {}, section.title),
        (section.paragraphs || []).map((text) => h("p", {}, text)),
        section.items ? h("ul", {}, section.items.map((item) => h("li", {}, item))) : null,
        section.geo
          ? h("div.consent-box", {}, h("label.switch", {}, geo, h("span", {}, h("strong", {}, "同意同时上传地理元数据"), "，用于辅助识别与归档")))
          : null,
        section.share
          ? h("div.consent-box", {}, h("label.switch", {}, share, h("span", {}, h("strong", {}, "同意将识别上传的图片纳入社群共享库"), "，供其他用户浏览")))
          : null,
      ),
    ),
  );
  return { body, geo, share };
}

async function enter(user) {
  if (user.role === "admin" || readConsent(user.id)?.accepted) {
    location.replace(landingFor(user));
    return;
  }
  card.replaceChildren();
  const { body, geo, share } = agreementSheet(null);
  const accept = h("button.btn.primary.lg", { type: "button" }, "同意并继续");
  const decline = h("button.btn.ghost", { type: "button" }, "不同意");
  const sheet = h(
    "div",
    {},
    h("h2", {}, "第一次来，先读这份协议"),
    h("p.muted", {}, "使用识别前需要确认用户协议。两项授权都是可选的，关着也能识别。"),
    h("div", { style: { maxHeight: "46vh", overflow: "auto", paddingRight: "6px" } }, body),
    h("div.btn-row", { style: { marginTop: "16px" } }, accept, decline),
  );
  accept.addEventListener("click", () => {
    saveConsent(user.id, { accepted: true, geo: geo.checked, share: share.checked });
    location.replace(landingFor(user));
  });
  decline.addEventListener("click", () => {
    saveConsent(user.id, { accepted: false, geo: false, share: false });
    card.replaceChildren(
      h(
        "div",
        { style: { textAlign: "center" } },
        h("div.seal", { style: { fontSize: "22px", marginBottom: "18px" } }, "服务已终止"),
        h("p", {}, "你选择了不同意协议，本次识别服务到此为止。我们不会上传或处理你的任何图片。"),
        h("p.muted", {}, "如果只是暂时不想授权，可以随时回来重新登录；协议里的两项可选授权默认都是关闭的。"),
        h("div.btn-row", { style: { justifyContent: "center" } }, h("button.btn", { type: "button", onclick: () => api.post("/auth/logout").finally(() => location.replace("/")) }, "返回入口")),
      ),
    );
  });
  card.append(sheet);
  sheet.scrollIntoView({ block: "start" });
}

/* ---------- 已登录直接分流 ---------- */
(async () => {
  render(mode);
  try {
    const user = await currentUser();
    if (user && !query.has("stay")) location.replace(landingFor(user));
  } catch (_) {
    /* 后端不可达时停留在入口，提交时会给出提示 */
  }
})();
