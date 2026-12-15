import { api, describeError } from "../core/api.js";
import { h, fmtNum, fmtBytes, palette } from "../core/ui.js";
import { lineChart, barChart, heatmap, histogram, boxPlot, donut, gauge, legend } from "./charts.js";

const DAY_COLORS = { created: "#27427c", completed: "#1e6e6a", failed: "#b5442e" };
const LABEL_TEXT = { correct: "就是它", wrong: "不对", same_parent: "同款不同色", not_in_library: "库里没有" };
const TRIGGER_TEXT = { initial: "首次识别", explicit_reidentify: "人工重识", retry: "重试" };
const CLEAN_STATUS_TEXT = { succeeded: "成功", failed: "失败", needs_review: "需人工", skipped: "跳过", running: "进行中", pending: "排队中" };
const OUTCOME_TEXT = { confirmed: "已确认", unable_to_determine: "无法判定", REVIEW_QUEUED: "待复核", COMPLETED: "已完成" };
const ROLE_TEXT = { admin: "管理员", reviewer: "复核员", user: "用户" };
const sum = (values) => values.reduce((a, b) => a + (b || 0), 0);

export function mountDashboard(host) {
  let days = 30;
  let running = false;
  const stamp = h("span.kicker", {}, "加载中…");
  const toggle = h(
    "div.btn-row",
    {},
    [7, 30, 90].map((d) => h("button.btn.sm", { type: "button", dataset: { days: String(d) }, "aria-pressed": String(d === days) }, `近 ${d} 天`)),
  );
  const refreshBtn = h("button.btn.sm", { type: "button" }, "刷新");
  const head = h("div.card-head", {}, h("h2", {}, "全景仪表盘"), h("div.btn-row", {}, toggle, refreshBtn, stamp));
  const grid = h("div.grid", { style: { marginTop: "16px" } });
  host.append(head, grid);

  toggle.addEventListener("click", (event) => {
    const button = event.target.closest("button[data-days]");
    if (!button) return;
    days = Number(button.dataset.days);
    toggle.querySelectorAll("button").forEach((b) => b.setAttribute("aria-pressed", String(b === button)));
    refresh();
  });
  refreshBtn.addEventListener("click", refresh);

  function section(title, kicker, ...body) {
    return h("section.card.flat", { class: "enter" }, h("div.card-head", {}, h("h3", {}, title), kicker ? h("span.kicker", {}, kicker) : null), ...body);
  }

  function kpi(label, value, sub, sparkValues, color) {
    const spark = h("div", { style: { height: "44px", marginTop: "8px" } });
    lineChart(spark, { labels: sparkValues.map((_, i) => String(i)), series: [{ values: sparkValues, color }], height: 44, area: false, yFormat: () => "" });
    return h("div.card.flat", {}, h("div.kpi", {}, h("span.v", {}, value), h("span.l", {}, label)), h("div.muted", { style: { fontSize: "12px" } }, sub), spark);
  }

  async function refresh() {
    if (running) return;
    running = true;
    stamp.textContent = "刷新中…";
    let overview;
    let series;
    try {
      [overview, series] = await Promise.all([api.get("/monitoring/overview"), api.get(`/monitoring/series?days=${days}`)]);
    } catch (error) {
      stamp.textContent = describeError(error);
      running = false;
      return;
    }
    running = false;
    stamp.textContent = `更新于 ${new Date().toLocaleTimeString("zh-CN")}`;

    const keys = series.day_keys;
    const byDay = (obj) => keys.map((k) => obj[k] || 0);
    const created = byDay(series.tasks.created);
    const completed = byDay(series.tasks.completed);
    const failed = byDay(series.tasks.failed);
    const prCreated = byDay(series.pr_pool.created);
    const pendingPr = series.pr_pool.status.pending || 0;
    const prTotal = sum(Object.values(series.pr_pool.status));
    const prLabels = series.pr_pool.labels;
    const prLabelTotal = sum(Object.values(prLabels));
    const labelOrder = ["correct", "wrong", "same_parent", "not_in_library"];

    /* —— 刻度尺一排：每个数字都带自己的走势 —— */
    const kpis = h("div.grid.cols-4.enter",
      kpi("识别任务总数", fmtNum(sum(Object.values(overview.tasks || {}))), `近 ${days} 天新增 ${fmtNum(sum(created))}`, created, DAY_COLORS.created),
      kpi("已出结果", fmtNum(sum(completed)), `近 ${days} 天完成`, completed, DAY_COLORS.completed),
      kpi("失败", fmtNum(sum(failed)), `近 ${days} 天`, failed, DAY_COLORS.failed),
      kpi("待复核标记", fmtNum(pendingPr), `用户提交 · 共 ${fmtNum(prTotal)} 条`, prCreated, "#e0a23a"),
    );

    /* —— 任务走势 —— */
    const trend = h("div");
    const trendLegend = h("div");

    /* —— 拍砖时段热力 —— */
    const heat = h("div");

    /* —— 识别耗时 —— */
    const hist = h("div");
    const boxes = h("div");

    /* —— 清洗 —— */
    const cleanHist = h("div");
    const cleanBars = h("div");

    /* —— 结果去向 / 错误码 —— */
    const outcomeEl = h("div");
    const outcomes = Object.entries(series.tasks.outcomes || {});
    const errBars = h("div");
    const errorCodes = Object.entries(series.tasks.error_codes || {});
    if (!errorCodes.length) errBars.append(h("p.muted", {}, "没有失败记录"));

    /* —— 社群修订池 —— */
    const prSeries = labelOrder.filter((k) => prLabels[k]).map((k) => ({ name: LABEL_TEXT[k], color: palette(labelOrder.indexOf(k)), values: prCreated.map((n) => (prLabelTotal ? (n * prLabels[k]) / prLabelTotal : 0)) }));
    const prBars = h("div");
    const prLegend = h("div");
    const prGauge = h("div");

    /* —— 用户 —— */
    const signupEl = h("div");
    const roleEl = h("div");
    const roles = Object.entries(series.users.roles || {});

    /* —— 审计 —— */
    const actionBars = h("div");
    const actions = Object.entries(series.audit.actions || {});
    const auditArea = h("div");
    const auditLegend = h("div");

    /* —— 花砖库 —— */
    const hits = h("div");
    const families = h("div");
    const patternStatusEl = h("div");
    const patternStatus = Object.entries(series.patterns.status || {});

    /* —— 实时 —— */
    const queue = overview.queue?.recognition || {};
    const queueGauge = h("div");
    const storageGauge = h("div");
    const storage = overview.storage || {};
    // app_bytes = 本系统存储目录的占用；used/total 是整块磁盘，只用来报剩余空间
    const appBytes = storage.app_bytes ?? 0;
    const diskTotal = storage.total_bytes ?? storage.total ?? 0;
    const diskFree = storage.free_bytes ?? 0;
    const diskUsed = diskTotal - diskFree;
    const diskLine = `所在磁盘剩余 ${fmtBytes(diskFree)} / 共 ${fmtBytes(diskTotal)}${diskTotal ? `（已用 ${Math.round((diskUsed / diskTotal) * 100)}%）` : ""}`;
    const queueStats = h("p.muted", {}, `内存 backlog ${queue.in_memory_backlog ?? 0} · 排队 ${queue.queued_attempts ?? 0} · 进行中 ${queue.running_attempts ?? 0} · 排队等待 P95 ${overview.attempt_timing?.queued?.p95 != null ? `${Math.round(overview.attempt_timing.queued.p95)} ms` : "—"}`);


    /* 图表在挂载后按真实容器宽度绘制 */
    function drawCharts() {
      lineChart(trend, {
        labels: keys,
        series: [
          { values: created, color: DAY_COLORS.created },
          { values: completed, color: DAY_COLORS.completed },
          { values: failed, color: DAY_COLORS.failed },
        ],
        height: 240,
      });
      legend(trendLegend, [{ name: "新增任务", color: DAY_COLORS.created }, { name: "出结果", color: DAY_COLORS.completed }, { name: "失败", color: DAY_COLORS.failed }]);
      heatmap(heat, { matrix: series.tasks.hour_weekday, rowLabels: ["周一", "周二", "周三", "周四", "周五", "周六", "周日"], colLabels: Array.from({ length: 24 }, (_, i) => `${i}时`), height: 250 });
      histogram(hist, { values: series.attempts.durations_ms, height: 190, color: "#1e6e6a" });
      boxPlot(boxes, { groups: Object.entries(series.attempts.by_trigger_ms).map(([name, values]) => ({ name: TRIGGER_TEXT[name] || name, values })), height: 170 });
      histogram(cleanHist, { values: series.cleaning.durations_ms, height: 190, color: "#27427c" });
      barChart(cleanBars, { labels: Object.keys(series.cleaning.status).map((k) => CLEAN_STATUS_TEXT[k] || k), series: [{ values: Object.values(series.cleaning.status), color: "#27427c" }], height: 170, horizontal: true });
      donut(outcomeEl, { items: outcomes.map(([name, value]) => ({ name: OUTCOME_TEXT[name] || name, value })), height: 200, centerValue: fmtNum(sum(outcomes.map(([, v]) => v))), centerLabel: "结果" });
      barChart(prBars, { labels: keys, series: prSeries.length ? prSeries : [{ values: keys.map(() => 0) }], height: 190, stacked: true, valueFormat: (v) => fmtNum(v) });
      legend(prLegend, prSeries.length ? prSeries : [{ name: "暂无提交" }]);
      gauge(prGauge, { value: pendingPr, max: Math.max(1, prTotal), label: "待复核 / 全部标记", color: "#e0a23a", height: 150 });
      lineChart(signupEl, { labels: keys, series: [{ values: byDay(series.users.signups), color: "#4c8c6a" }], height: 180 });
      donut(roleEl, { items: roles.map(([name, value]) => ({ name: ROLE_TEXT[name] || name, value })), height: 180, centerValue: fmtNum(sum(roles.map(([, v]) => v))), centerLabel: "账号" });
      barChart(actionBars, { labels: actions.map(([k]) => k), series: [{ values: actions.map(([, v]) => v), color: "#4c8c6a" }], height: 270, horizontal: true });
      lineChart(auditArea, {
        labels: keys,
        series: [
          { values: byDay(series.audit.result_daily.success), color: "#1e6e6a", stack: true },
          { values: byDay(series.audit.result_daily.denied), color: "#e0a23a", stack: true },
          { values: byDay(series.audit.result_daily.failure), color: "#b5442e", stack: true },
        ],
        height: 190,
      });
      legend(auditLegend, [{ name: "成功", color: "#1e6e6a" }, { name: "被拒", color: "#e0a23a" }, { name: "失败", color: "#b5442e" }]);
      if (errorCodes.length) barChart(errBars, { labels: errorCodes.map(([k]) => k), series: [{ values: errorCodes.map(([, v]) => v), color: "#b5442e" }], height: 200, horizontal: true });
      barChart(hits, { labels: series.patterns.top_hits.map((item) => item.code), series: [{ values: series.patterns.top_hits.map((item) => item.count), color: "#b5442e" }], height: 270, horizontal: true });
      barChart(families, { labels: series.patterns.families.map((item) => item.name), series: [{ values: series.patterns.families.map((item) => item.count), color: "#27427c" }], height: 270, horizontal: true });
      donut(patternStatusEl, { items: patternStatus.map(([name, value]) => ({ name: name === "active" ? "启用" : "停用", value })), height: 180, centerValue: fmtNum(sum(patternStatus.map(([, v]) => v))), centerLabel: "纹样" });
      gauge(queueGauge, { value: queue.active_attempts || 0, max: 16, label: "识别队列（排队 + 进行中）", color: "#27427c", height: 150 });
      gauge(storageGauge, { value: appBytes, max: diskTotal || 1, label: "素材占用（本系统存储目录）", color: "#1e6e6a", format: (v) => fmtBytes(v), height: 150 });
    }
    grid.replaceChildren(
      kpis,
      h("div.grid.cols-2.dash-grid",
        section("任务走势", `近 ${days} 天 · 按日`, trend, trendLegend),
        section("什么时候有人拍砖", "星期 × 小时", heat, h("p.muted", {}, "颜色越深，那个时段拍砖越多。")),
        section("识别耗时分布", "直方图 + 按触发类型分位", hist, boxes),
        section("清洗耗时与状态", "视觉模型定位 + 吸附 + 矫正", cleanHist, cleanBars),
        section("结果去向与失败原因", "任务的最终去向", h("div.grid.cols-2.start", {}, h("div", {}, h("h4", { style: { marginBottom: "6px" } }, "结果去向"), outcomeEl), h("div", {}, h("h4", { style: { marginBottom: "6px" } }, "失败错误码"), errBars))),
        section("社群修订池", "用户一下点击提交的标记", prBars, prLegend, h("div.grid.cols-2.start", {}, h("div", {}, h("h4", {}, "处理进度"), prGauge), h("div", {}, h("h4", {}, "小结"), h("ul", { style: { margin: "0 0 0 1.1em", padding: 0 } }, h("li", {}, `近 ${days} 天共 ${fmtNum(sum(prCreated))} 条标记`), h("li", {}, `待复核 ${pendingPr} 条`), h("li", {}, `通过 ${series.pr_pool.status.accepted || 0} · 未通过 ${series.pr_pool.status.rejected || 0}`))))),
        section("用户", "注册走势与角色构成", h("div.grid.cols-2.start", {}, signupEl, roleEl)),
        section("审计日趋势", "成功 / 被拒 / 失败", auditArea, auditLegend),
        section("操作审计 Top", "动作次数", actions.length ? actionBars : h("p.muted", {}, "还没有审计记录")),
        section("花砖库命中 Top", "通过门槛的 Top-1 命中", series.patterns.top_hits.length ? hits : h("p.muted", {}, "还没有命中记录")),
        section("纹样家族分布", "同纹样父目录下的配色数", series.patterns.families.length ? families : h("p.muted", {}, "花砖库还是空的"), patternStatusEl),
        section("实时队列与存储", "每次刷新更新", h("div.grid.cols-2.start", {}, queueGauge, storageGauge), h("p.muted", {}, diskLine), queueStats),
      ),
    );
    requestAnimationFrame(drawCharts);
  }

  refresh();
  const timer = setInterval(refresh, 8000);
  return { destroy: () => clearInterval(timer) };
}
