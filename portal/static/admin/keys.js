import { api, describeError } from "../core/api.js";
import { h, icon, toast, modal, fmtTime, fmtMs } from "../core/ui.js";

export function mountKeys(host) {
  const status = h("div", { role: "status" });
  const keyInput = h("input.input", { type: "password", autocomplete: "off", placeholder: "留空则保持现有密钥不变", spellcheck: "false" });
  const reveal = h("button.btn.sm", { type: "button" }, "显示");
  reveal.addEventListener("click", () => {
    const show = keyInput.type === "password";
    keyInput.type = show ? "text" : "password";
    reveal.textContent = show ? "隐藏" : "显示";
  });
  const form = {
    base_url: h("input.input", { type: "url", placeholder: "https://…/v1", spellcheck: "false" }),
    model: h("input.input", { type: "text", placeholder: "模型名", spellcheck: "false" }),
    api_key: keyInput,
    thinking_enabled: h("input", { type: "checkbox" }),
  };
  const summary = h("div", {});
  const testBox = h("div", {});
  const history = h("div.table-wrap");
  const saveBtn = h("button.btn.primary", { type: "button" }, "保存配置");
  const testBtn = h("button.btn.glaze", { type: "button" }, "测试连接");
  const refreshBtn = h("button.btn.ghost.sm", { type: "button" }, icon("refresh", 16), "重新读取");

  const panel = h(
    "section.card",
    {},
    h("div.card-head", {}, h("h2", {}, "识别用的视觉模型接口"), refreshBtn),
    h("p", { style: { maxWidth: "48em" } }, "清洗层的四角选点由这里配置的视觉模型完成。接口需兼容 OpenAI 的 chat/completions 格式；密钥只保存在服务端，页面永远只显示末四位。"),
    h("div.grid.cols-2", {},
      h("div", {},
        h("label.field", {}, h("span", {}, "接口地址 Base URL"), form.base_url),
        h("label.field", {}, h("span", {}, "模型名"), form.model),
        h("label.field", {}, h("span", {}, "API Key"), h("div", { style: { display: "flex", gap: "8px" } }, keyInput, reveal)),
        h("label.switch", {}, form.thinking_enabled, h("span", {}, "开启思考模式（thinking）", h("small", { style: { display: "block" } }, "慢但更稳；关闭时请求会带 reasoning_effort: none"))),
        h("div.btn-row", { style: { marginTop: "16px" } }, saveBtn, testBtn),
        status,
      ),
      h("div", {}, summary, h("h4", { style: { margin: "14px 0 6px" } }, "连接测试"), testBox),
    ),
    h("h3", { style: { margin: "22px 0 10px" } }, "变更记录"),
    history,
  );
  host.append(panel);

  function renderSummary(data) {
    const editKey = h("button.btn.sm", { type: "button", disabled: data.configured ? null : "" }, icon("edit", 14), "修改密钥");
    const delKey = h("button.btn.sm.ghost", { type: "button", disabled: data.key_last4 ? null : "" }, icon("trash", 14), "删除密钥");
    editKey.addEventListener("click", () => editKeyDialog());
    delKey.addEventListener("click", () => deleteKeyDialog());
    summary.replaceChildren(
      h("div.card.flat.tint-indigo", {},
        h("div.card-head", {}, h("h4", {}, "当前生效"), h("span.tag.indigo", {}, data.model || "未配置")),
        h("dl", { style: { display: "grid", gridTemplateColumns: "auto 1fr", gap: "4px 12px", margin: 0 } },
          h("dt", {}, "接口"), h("dd", { style: { margin: 0, wordBreak: "break-all" } }, h("code", {}, data.base_url || "—")),
          h("dt", {}, "密钥"), h("dd", { style: { margin: 0 } }, h("code", {}, data.configured ? `••••••${data.key_last4 || ""}` : "未设置"), h("span.btn-row", { style: { display: "inline-flex", marginLeft: "10px", gap: "6px" } }, editKey, delKey)),
          h("dt", {}, "思考模式"), h("dd", { style: { margin: 0 } }, data.thinking_enabled ? "开" : "关"),
          h("dt", {}, "更新时间"), h("dd", { style: { margin: 0 } }, data.updated_at ? fmtTime(data.updated_at) : "—"),
        ),
        h("p.hint", { style: { margin: "10px 0 0" } }, "「修改密钥」只换密钥，接口地址和模型不变；「删除密钥」会清空已保存的密钥，识别清洗在重新设置前不可用。"),
      ),
    );
  }

  function editKeyDialog() {
    const input = h("input.input", { type: "password", autocomplete: "new-password", spellcheck: "false", placeholder: "输入新的 API Key" });
    const show = h("button.btn.sm", { type: "button" }, "显示");
    show.addEventListener("click", () => {
      const reveal = input.type === "password";
      input.type = reveal ? "text" : "password";
      show.textContent = reveal ? "隐藏" : "显示";
    });
    const dialog = modal({
      title: "修改密钥",
      body: h("div", {}, h("p.muted", {}, "只替换 API Key，接口地址与模型名保持不变。"), h("label.field", {}, h("span", {}, "新的 API Key"), h("div", { style: { display: "flex", gap: "8px" } }, input, show))),
      foot: [h("button.btn.ghost", { type: "button", onclick: () => dialog.close() }, "取消"), h("button.btn.primary", { type: "button", onclick: save }, "保存新密钥")],
    });
    async function save() {
      const key = input.value.trim();
      if (!key) return toast("请输入新的密钥", "brick");
      try {
        const data = await api.put("/settings/cleaning-provider/api-key", { api_key: key });
        renderSummary(data);
        dialog.close();
        toast("密钥已更新", "glaze");
        load();
      } catch (error) {
        toast(describeError(error), "brick");
      }
    }
  }

  function deleteKeyDialog() {
    const dialog = modal({
      title: "删除已保存的密钥",
      body: h("p", {}, "删除后接口地址和模型名会保留，但在重新设置密钥之前，识别清洗无法调用视觉模型。确定删除？"),
      foot: [h("button.btn.ghost", { type: "button", onclick: () => dialog.close() }, "取消"), h("button.btn.brick", { type: "button", onclick: remove }, "删除密钥")],
    });
    async function remove() {
      try {
        const data = await api.del("/settings/cleaning-provider/api-key");
        renderSummary(data);
        dialog.close();
        toast("密钥已删除", "brick");
        load();
      } catch (error) {
        toast(describeError(error), "brick");
      }
    }
  }

  async function load() {
    status.textContent = "";
    try {
      const data = await api.get("/settings/cleaning-provider");
      form.base_url.value = data.base_url || "";
      form.model.value = data.model || "";
      form.thinking_enabled.checked = !!data.thinking_enabled;
      keyInput.value = "";
      keyInput.placeholder = data.configured ? `已保存 ••••${data.key_last4 || ""}（留空不改）` : "尚未设置密钥";
      renderSummary(data);
    } catch (error) {
      status.textContent = describeError(error);
    }
    try {
      const logs = await api.get("/audit-logs?page=1&page_size=20&action=settings.cleaning_provider_update");
      const rows = (logs.items || []).map((item) => h("tr", {}, h("td", {}, fmtTime(item.occurred_at)), h("td", {}, item.details?.model || "—"), h("td", {}, item.details?.key_last4 ? `••••${item.details.key_last4}` : "—"), h("td", {}, item.details?.thinking_enabled ? "开" : "关"), h("td", {}, item.result === "success" ? "成功" : item.result)));
      history.replaceChildren(h("table.table", {}, h("thead", {}, h("tr", {}, ["时间", "模型", "密钥末四位", "思考模式", "结果"].map((t) => h("th", {}, t)))), h("tbody", {}, rows.length ? rows : h("tr", {}, h("td", { colspan: "5" }, "还没有变更记录")))));
    } catch (error) {
      history.replaceChildren(h("div.empty", {}, describeError(error)));
    }
  }

  function payload() {
    return { base_url: form.base_url.value.trim(), model: form.model.value.trim(), api_key: keyInput.value.trim() || null, thinking_enabled: form.thinking_enabled.checked };
  }

  saveBtn.addEventListener("click", async () => {
    saveBtn.disabled = true;
    status.textContent = "保存中…";
    try {
      const data = await api.put("/settings/cleaning-provider", payload());
      renderSummary(data);
      toast("配置已保存", "glaze");
      status.textContent = "";
      load();
    } catch (error) {
      status.textContent = describeError(error);
    } finally {
      saveBtn.disabled = false;
    }
  });
  testBtn.addEventListener("click", async () => {
    testBtn.disabled = true;
    testBtn.textContent = "测试中…";
    testBox.replaceChildren(h("div.skeleton", { style: { height: "60px" } }));
    try {
      const result = await api.post("/settings/cleaning-provider/test", payload());
      const ok = result.ok ?? result.success ?? result.status === "ok";
      testBox.replaceChildren(h("div.card.flat", { class: ok ? "tint-glaze" : "tint-brick" }, h("div.card-head", {}, h("h4", {}, ok ? "连接成功" : "连接失败"), h("span.tag", { class: ok ? "glaze" : "brick" }, ok ? "可用" : "不可用")), h("p", { style: { margin: 0 } }, result.message || result.error || `模型 ${result.model || form.model.value}`), result.duration_ms != null ? h("p.muted", {}, `耗时 ${fmtMs(result.duration_ms)}`) : null));
    } catch (error) {
      testBox.replaceChildren(h("div.card.flat.tint-brick", {}, h("h4", {}, "连接失败"), h("p", { style: { margin: 0 } }, describeError(error))));
    } finally {
      testBtn.disabled = false;
      testBtn.textContent = "测试连接";
    }
  });
  refreshBtn.addEventListener("click", load);
  load();
}
