"use strict";

const $ = selector => document.querySelector(selector);
const planned = $("#planned"), dialog = $("dialog"), detail = $("#detail");
const project = $("#project"), adsProject = "amazon_official_ads";
const clock = new Intl.DateTimeFormat("sv-SE", {timeZone: "Asia/Shanghai", dateStyle: "short", timeStyle: "medium"});
let snapshot, selectedTask, selectedOperation, selectedInventoryId, activeSession, workspace;
let overviewVersion = 0, taskVersion = 0, cycleVersion = 0;
let pinnedDay = "", selectedProject = "";
let retryDeadline = Infinity;
const visibleTasks = new Map();
const localActions = new Map();

function node(tag, style, ...children) {
  const el = document.createElement(tag);
  el.className = style;
  el.append(...children.map(item => item ?? "—"));
  return el;
}
function icon(id) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  const use = document.createElementNS(svg.namespaceURI, "use");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("aria-hidden", "true");
  use.setAttribute("href", "#" + id);
  svg.append(use);
  return svg;
}
function instant(time) {
  if (typeof time !== "string") return NaN;
  return Date.parse(time.replace(/(T| )(\d\d:\d\d(:\d\d(\.\d+)?)?)$/, "T$2+08:00"));
}
function stamp(time) {
  const date = instant(time);
  return Number.isFinite(date) ? clock.format(date) : "—";
}
function status(label) {
  const tone = /中断|失败|冲突|异常|未通过|未触发/.test(label) ? "bad"
    : /缺口|重试|待核实|未知|未注册|旧名称|部分|不足|限流|停发/.test(label) ? "warn"
    : /运行中|待发送|已排队/.test(label) ? "blue"
    : /^(完整|已补齐|已送达|通过|启用|成功)$/.test(label) ? "ok" : "";
  return node("span", tone, label);
}
const names = {US: "美国站", UK: "英国站"};
const morning = task => task.kind === "morning";
const title = task => morning(task) ? "跨站晨检" : names[task.country] + "同步";
const taskName = task => task.product + " · " + title(task) + (morning(task) ? "（美英共用）" : "");
const schedule = task => (morning(task) ? "次日 " : "每日 ") + task.schedule;
const plan = task => task.enabled == null ? "未知" : task.enabled ? "启用" : "暂停";
const running = task => /运行中|仍在运行/.test(task.execution);
const owners = {windows: "Windows 定时", portal: "Portal 定时", frozen: "已冻结", unknown: "归属待核实"};
const modes = {shadow: "对照观察", managed: "单项管理", offline: "调度进程离线"};
const progress = ({country, control, enabled}) => country === "UK" ? (enabled === false ? "仅核对暂停状态" : "同步计划只读")
  : "对照 " + control.matched_days + " / " + control.required_days + " 天";
const fresh = time => Math.abs(Date.now() - instant(time)) <= 180000;

function unavailable() {
  const c = snapshot.control;
  if (snapshot.refreshFailed) return "刷新失败";
  if (!["shadow", "managed"].includes(c.mode)) return modes.offline;
  if (!c.heartbeat) return "未收到心跳";
  if (c.stale !== false || !fresh(c.heartbeat)) return "心跳已过期";
  if (!snapshot.available) return "未能采集 Windows 任务";
  if (snapshot.stale !== false || !fresh(snapshot.collected_at)) return "采集结果已过期";
  if (!c.csrf) return "会话不可用";
  return "";
}

function timing(task) {
  const c = snapshot.control && task.control;
  const suspension = c?.suspended !== true ? ""
    : snapshot.control.mode === "managed" ? "接管授权已到期" : "观察进程无权派发";
  const enabled = task.enabled === true && c?.owner !== "frozen";
  // A pending native retry belongs to the previous launch. Never replace it with a later calendar slot.
  if (c && (c.retry_at != null || task.execution === "等待重试")) {
    const valid = enabled && !unavailable() && typeof c.retry_at === "string"
      && /(?:Z|[+-]\d\d:\d\d)$/.test(c.retry_at) && instant(c.retry_at) > Date.now();
    return {suspension, next: valid ? c.retry_at : null, retry: valid ? "等待 Windows 自身重试" : "重试时间待核实"};
  }
  const next = c?.owner === "portal" ? (unavailable() ? null : c.forecast[0]?.at) : task.next_run;
  return {suspension, next: enabled && !suspension ? next : null, retry: ""};
}

function renderMonitor() {
  const c = snapshot.control;
  const monitor = $("#monitor");
  if (!c) {
    $("#mode").textContent = "只读";
    monitor.replaceChildren();
    return;
  }
  const issue = unavailable();
  const shadow = c.mode === "shadow";
  $("#mode").textContent = issue || shadow || $("#ads").hidden ? "只读" : "单项管理";
  const heading = modes[c.mode] ?? modes.offline;
  const banner = node("div", "row", icon("running"), node("strong", "", heading),
    node("span", "", "最近心跳 " + stamp(c.heartbeat)));
  const text = shadow ? "只比对计划，不下发任务。"
    : c.mode === "managed" && !issue ? "仅可逐项预览并确认。" : "";
  monitor.className = issue ? "degraded" : "";
  monitor.replaceChildren(banner, node("p", "", c.note || text));
  if (issue && issue !== heading) monitor.append(node("p", "warn", issue + "，当前状态待核实。"));
}

async function request(path, body) {
  const session = activeSession;
  const timeout = path === "repairs/preview" ? 110000 : 20000;
  const options = {cache: "no-store", redirect: "error", signal: AbortSignal.timeout(timeout)};
  if (body) {
    options.method = "POST";
    options.headers = {"Content-Type": "application/json", "X-Scheduler-CSRF": snapshot.control.csrf};
    options.body = JSON.stringify(body);
  }
  const response = await fetch("../api/scheduler/" + path, options);
  // Overview checks its own request generation before clearing a session.
  if ([401, 403].includes(response.status) && session === activeSession && !path.startsWith("overview")) {
    clearAccess(response.status);
  }
  if (!response.ok) {
    const error = Object.assign(new Error("请求失败"), {status: response.status});
    if (path.startsWith("repairs/") && [409, 422, 503].includes(response.status)) {
      const info = await response.json().catch(() => null);
      if (typeof info?.detail === "string" && info.detail.length <= 240) error.detail = info.detail;
    }
    throw error;
  }
  return response.json();
}

// The task, execution and delivery are shared. Only the data evidence is site-specific.
const finalData = ["完整", "已补齐", "有缺口"];
const dataLabel = site => site ? names[site] + "数据" : "数据";
function cycleData(cycle, site) {
  if (!site) return cycle.data;
  return cycle.countries?.[site] ?? (finalData.includes(cycle.data) ? "待核验" : cycle.data);
}

function siteNotes(notes, site) {
  return (notes ?? []).filter(text => !site || !/^(US|UK) /.test(text) || text.startsWith(site + " "));
}

function groupData(tasks, country) {
  const check = tasks.find(morning);
  const result = check && cycleData(check.cycle, country);
  if (finalData.includes(result)) return result;
  const sync = tasks.filter(t => t.kind === "sync").map(t => t.cycle.data);
  if (sync.includes("有缺口")) return "有缺口";
  return sync.length && sync.every(s => ["完整", "已补齐", "已暂停", "已跳过"].includes(s)) ? "无缺口" : "待核验";
}

function metrics(tasks, gaps) {
  const count = test => tasks.filter(test).length;
  const live = test => snapshot.available ? count(test) : "—";
  const items = [
    ["enabled", "当前启用", live(t => t.enabled === true)],
    ["paused", "当前暂停", live(t => t.enabled === false)],
    ["running", "运行中", live(running)],
    ["gap", "缺口组数", gaps],
    ["notice", "发送失败", count(t => t.cycle.delivery === "发送失败")],
  ];
  return items.map(([key, label, value]) =>
    node("div", key, icon(key), node("div", "", label, node("b", "", value))));
}

function taskRow(task, country) {
  const cycle = task.cycle;
  const site = morning(task) ? country : "";
  const {suspension, next, retry} = timing(task);
  const badge = status(task.registration !== "正常" ? task.registration : suspension ? "已停发" : plan(task));
  badge.classList.add("tag");
  const name = node("span", "name", node("strong", "", title(task)));
  if (morning(task)) name.append(node("small", "shared", "美英共用"));
  name.append(node("small", "", schedule(task)));
  const data = status(cycleData(cycle, site));
  data.dataset.label = dataLabel(country);
  const row = node("button", "task", name,
    badge, status(cycle.execution), data, status(cycle.delivery), icon("chevron"));
  if (morning(task) && !site && Object.keys(cycle.countries ?? {}).length) {
    row.append(node("small", "source", ...Object.keys(names).map(code =>
      node("span", "", names[code] + " ", status(cycleData(cycle, code))))));
  }
  const c = task.control, alerts = [];
  if (snapshot.control && c) {
    const source = node("small", "source",
      node("span", c.owner === "frozen" ? "warn" : "", owners[c.owner] || "归属待核实"),
      node("span", "", progress(task)));
    if (suspension) source.append(node("span", "warn", suspension));
    if (!retry || running(task)) source.append(node("span", "", "当前 ", status(task.execution)));
    row.append(source);
    if (retry) {
      const notice = node("small", "issue retry", node("span", "", retry));
      if (next) {
        const time = node("time", "", stamp(next));
        time.dateTime = next;
        notice.append(time);
        retryDeadline = Math.min(retryDeadline, instant(next));
      }
      row.append(notice);
    }
  }
  if (!c && task.execution !== cycle.execution && (running(task) || task.execution === "等待重试")) {
    alerts.push("当前 " + task.execution);
  }
  const issue = siteNotes(cycle.issues, site)[0];
  if (issue) alerts.push(issue);
  if (alerts.length) row.append(node("small", "issue", alerts.join(" · ")));
  row.onclick = () => openTask(task, site);
  return row;
}

function resetFilters() {
  $("#country").value = "";
  for (const btn of $("#products").children) btn.setAttribute("aria-pressed", !btn.value);
}

// A gap query has its own window and lifetime. Neither daily metrics nor the
// overview refresh should run this query or reuse an earlier session's result.
const gapToggle = $("#gap-toggle"), gapPanel = $("#gap-report"), gapQuery = $("#gap-query");
const gapStatus = $("#gap-status"), gapList = $("#gap-list");
let gapVersion = 0, gapReport, gapScope;

function closeGaps() {
  gapVersion++;
  gapReport = null;
  gapPanel.hidden = true;
  gapToggle.setAttribute("aria-expanded", "false");
  gapStatus.replaceChildren();
  gapList.replaceChildren();
}

function validGapReport(data) {
  const day = value => typeof value === "string" && /^\d{4}-\d{2}-\d{2}$/.test(value);
  return typeof data?.available === "boolean" && typeof data.partial === "boolean" &&
    day(data.from) && day(data.through) && data.from <= data.through &&
    Number.isInteger(data.expected) && data.expected > 0 &&
    Number.isInteger(data.reviewed) && data.reviewed >= 0 && data.reviewed <= data.expected &&
    Array.isArray(data.gaps) && data.gaps.every(g => day(g?.planned) && g.planned >= data.from &&
      g.planned <= data.through && ["SP", "SB"].includes(g.product) && Object.hasOwn(names, g.country) &&
      ["", "D-1", "D-8"].includes(g.role) && (g.date === "" || day(g.date)) &&
      ["stage", "layer", "reason", "advice"].every(key => typeof g[key] === "string") &&
      typeof g.archived === "boolean");
}

function gapRow(gap) {
  const source = node("div", "", node("strong", "", gap.product + " · " + names[gap.country]),
    node("small", "", "计划日 " + gap.planned));
  const stage = node("div", "", [gap.stage, gap.layer].filter(Boolean).join(" · "),
    node("small", "", [gap.role, gap.date].filter(Boolean).join(" · ") || "整批核验"));
  if (gap.archived) stage.append(node("small", "warn", "仅归档，待核实"));
  const reason = node("div", "", "原因 · " + gap.reason, node("small", "", "建议 · " + gap.advice));
  workspace?.addRepair(reason, gap);
  return node("li", "", source, stage, reason);
}

function renderGaps() {
  if (!gapReport) return;
  const product = $('#products [aria-pressed="true"]').value, country = $("#country").value;
  const scope = (product || "全部任务组") + " · " + (names[country] || "全部站点");
  if (scope === gapScope) return;
  gapScope = scope;
  const {from, through, available, partial, reviewed, expected, gaps} = gapReport;
  const rows = gaps.filter(g => (!product || g.product === product) && (!country || g.country === country));
  const incomplete = !available || partial || reviewed < expected;
  const coverage = !available ? "记录暂不可用" : incomplete ? "覆盖不完整" : "覆盖完整";
  const result = rows.length ? "可见 " + rows.length + " 条" :
    incomplete ? "记录不足，无法确认是否有缺口" : "未发现遗留缺口";
  gapStatus.replaceChildren(node("strong", "", scope + " · " + result),
    node("small", "", from + " 至 " + through + " · 全部到期晨检批次 " + reviewed + " / " + expected + " · ",
      node("span", incomplete ? "warn" : "", coverage)),
    node("small", "", "按站点和任务组筛选，不受上方计划日影响。"));
  gapList.replaceChildren(...rows.map(gapRow));
}

async function loadGaps() {
  if ($("#gaps").hidden || !activeSession) return;
  const version = ++gapVersion;
  gapReport = gapScope = null;
  gapPanel.hidden = false;
  gapToggle.setAttribute("aria-expanded", "true");
  gapQuery.disabled = true;
  gapList.replaceChildren();
  gapStatus.textContent = "正在读取遗留缺口…";
  try {
    const data = await request("gaps");
    if (version !== gapVersion) return;
    if (!validGapReport(data)) throw new Error();
    gapReport = data;
    renderGaps();
  } catch (error) {
    if (version !== gapVersion) return;
    gapStatus.textContent = error.status === 404 ? "当前服务暂不支持查询遗留缺口。" : "遗留缺口读取失败，请稍后重试。";
  } finally {
    if (version === gapVersion) gapQuery.disabled = false;
  }
}

gapToggle.onclick = () => gapPanel.hidden ? loadGaps() : closeGaps();
gapQuery.onclick = loadGaps;

// During a rolling upgrade the previous Portal still exposes the same cached,
// admin-only Windows snapshot separately. Never merge two different readings.
let temporaryId = 0;
// Keep only observed runs while this authenticated page is open, never browser storage.
const temporaryRuns = new Map();
const temporaryLabels = new Map([
  ["ads/amazonreportweekly-us", ["美国站广告周报", "Windows 定期唤醒程序检查周报是否到期。唤醒成功不代表周报已刷新。"]],
  ["ads/amazonreportweekly-uk", ["英国站广告周报", "每周五汇总上周英国站 SP、SB 广告数据。缺日时先重试，仍不完整就不发布。每 5 分钟检查一次到期任务。"]],
  ["amazon_official_sp/amazoninfluencerorderdailysync", ["达人订单同步", "同一任务处理 Amazon 美国站和 TikTok 达人订单，Windows 仅记录整体退出结果。"]],
  ["amazon_official_sp/amazonpromotiondailysync", ["促销数据同步", "请按上次实际执行时间核对促销数据。"]],
  ["tiktok/tiktok market collect", ["市场数据采集", "任务结果不代表所有市场榜单都已更新。"]],
  ["selection/selectionplatformweeklyinspiration", ["选品灵感周刊", "周刊发布和找货源结果请在选品开发中核实。"]],
  [adsProject + "/amazonadsapi-web", ["广告 API 网页服务", "此处记录 Windows 启动任务，网页服务的在线状态请在控制台查看。"]]
]);

function observedTask(group, task, identity, previous, collected, manual, issue) {
  const key = group.id + "/" + task.name.toLowerCase();
  const [purpose, note] = temporaryLabels.get(key) || [task.purpose === "其他任务" ? task.name : task.purpose, ""];
  const execution = task.state === "Running" ? "运行中" : task.state === "Queued" ? "已排队"
    : task.state === "Unknown" ? "待核实" : !task.enabled ? "已暂停"
    : task.info_available && task.state === "Ready" ? "空闲" : "待核实";
  const never = task.last_outcome === "never";
  const at = !never && task.info_available && instant(task.last_run) <= collected ? task.last_run : null;
  const results = {success: "成功", failed: "失败", interrupted: "中断"};
  const result = execution === "运行中" ? execution : results[task.last_outcome] || "待核实";
  const code = execution === "运行中" && task.last_outcome !== "running" ? null : task.last_code;
  const entries = new Map((never ? [] : previous?.history ?? []).map(run => [instant(run.at), run]));
  const last = entries.get(instant(at));
  const pending = text => ["运行中", "待核实"].includes(text);
  if (at && (!last || pending(last.result) || !pending(result))) entries.set(instant(at), {at, result, code});
  const history = [...entries.values()].sort((a, b) => instant(b.at) - instant(a.at)).slice(0, 7)
    .map((run, i) => run.result === "运行中" && (i || !at) ? {at: run.at, result: "待核实", code: null} : run);
  return {
    id: previous?.id || "windows-" + ++temporaryId, identity, project: group.id,
    project_name: group.id === adsProject ? "Amazon Ads API" : group.id === "amazon_official_sp" ? "Amazon SP API" : group.name,
    name: task.name, purpose, note: issue ? "广告任务登记" + issue + "，此处仅展示 Windows 实际登记。" : note,
    country: task.country || ({"ads/amazonreportweekly-us": "US", "ads/amazonreportweekly-uk": "UK"})[key] || null,
    kind: manual ? "on_demand" : "scheduled", schedule: task.schedule, enabled: task.enabled, execution,
    retry: task.retry_count ? (task.retry_interval || "间隔未知") + " × " + task.retry_count : "—",
    last_run: at, last_result: at ? result : never ? "未运行" : "待核实", last_code: at ? code : null, history,
    next_run: !manual && task.enabled && execution !== "待核实" && Number.isFinite(instant(task.next_run)) ? task.next_run : null
  };
}

async function separateInventory(data) {
  const response = await fetch("../api/schedules", {cache: "no-store", redirect: "error", signal: AbortSignal.timeout(20000)});
  if (!response.ok) throw Object.assign(new Error("清单不可用"), {status: response.status});
  const windows = await response.json(), collected = instant(windows.collected_at);
  if (!windows.available || collected !== instant(data.collected_at)) throw new Error("采集时间不符");
  const pilots = new Map(data.groups.flatMap(g => g.tasks).map(t => [t.key, t]));
  const old = activeSession === data.control.csrf ? temporaryRuns : null;
  const seen = new Set(), projects = new Set(), tasks = [];
  let scheduled = 0, enabled = 0, active = 0, unknown = false;
  for (const group of windows.groups) {
    for (const task of group.tasks) {
      const path = task.id.toLowerCase();
      if (seen.has(path)) continue;
      seen.add(path);
      projects.add(group.id);
      const binding = group.id === adsProject && task.id === "\\" + task.name && pilots.get(task.ads_key);
      const matched = binding && ["正常", "旧名称"].includes(binding.registration);
      const manual = task.schedule.length === 1 && task.schedule[0] === "按需触发";
      if (!matched) {
        const identity = group.id + "\0" + path;
        tasks.push(observedTask(group, task, identity, old?.get(identity), collected, manual, binding?.registration));
      }
      if (manual) continue;
      scheduled++;
      if (task.enabled) enabled++;
      if (task.running || (matched && running(binding))) active++;
      if (!["Disabled", "Ready", "Running", "Queued"].includes(task.state)) unknown = true;
    }
  }
  return {scheduled, enabled, paused: scheduled - enabled, running: unknown ? null : active,
    project_count: projects.size, on_demand: seen.size - scheduled, tasks, partial: windows.partial, temporary: true};
}

function projectSummary() {
  const inventory = snapshot.inventory;
  project.hidden = $("#ads-title").hidden = !inventory;
  $("#day-prefix").textContent = inventory ? "广告" : "";
  if (!inventory) {
    selectedProject = "";
    $("#headline").textContent = "Amazon Ads API";
    $("#totals").replaceChildren();
    project.replaceChildren();
    return;
  }
  const projects = new Map([[adsProject, "Amazon Ads API"]]);
  for (const task of inventory.tasks) projects.set(task.project, task.project_name);
  if (selectedProject && !projects.has(selectedProject)) {
    selectedProject = "";
    resetFilters();
  }
  project.replaceChildren(new Option("全部项目", ""), ...Array.from(projects, ([id, name]) => new Option(name, id)));
  project.value = selectedProject;
  const count = value => value == null ? "未知" : value + " 项";
  $("#headline").replaceChildren("全部定时任务 " + count(inventory.scheduled),
    node("small", "", (inventory.scheduled == null ? "项目数未知" : (inventory.project_count ?? projects.size) + " 个项目") +
      " · 按需 " + count(inventory.on_demand)));
  $("#totals").replaceChildren(...[["启用", inventory.enabled], ["暂停", inventory.paused],
    ["运行中", inventory.running]].map(([label, value]) => node("span", "", label + " ", node("b", "", value ?? "未知"))));
}

function triggers(task) {
  if (task.kind === "on_demand") return "按需启动";
  if (!task.schedule?.length) return "待核实";
  return node("span", "trigger-rules", ...task.schedule.map(rule => node("span", "", rule)));
}

function inventoryNext(task) {
  if (task.enabled === false) return "已暂停";
  if (!task.enabled || snapshot.stale || !snapshot.available || snapshot.refreshFailed) return "待核实";
  return task.next_run ? stamp(task.next_run) : "待核实";
}

function inventoryRow(task) {
  const state = status(plan(task));
  state.classList.add("tag");
  const row = node("button", "inventory-row",
    node("span", "identity", node("strong", "", task.purpose), node("small", "", task.name)),
    node("span", "project", task.project_name, task.country ? node("small", "", names[task.country]) : ""),
    node("span", "trigger", triggers(task)),
    node("span", "state", state, status(task.execution || "待核实")),
    node("span", "last", status(task.last_result || "待核实"), node("small", "", stamp(task.last_run))));
  if (task.kind === "scheduled") row.append(node("span", "next", inventoryNext(task)));
  row.append(icon("chevron"));
  row.dataset.inventoryId = task.id;
  row.onclick = () => openInventory(task);
  return row;
}

function renderInventory(product, country) {
  const section = $("#inventory"), inventory = snapshot.inventory;
  const focused = document.activeElement.dataset.inventoryId;
  section.replaceChildren();
  $("#jump").hidden = true;
  if (!inventory || product) return;
  const rows = inventory.tasks.filter(t =>
    (!selectedProject || t.project === selectedProject) && (!country || t.country === country));
  if (!rows.length && !$("#ads").hidden) return;
  $("#jump").hidden = $("#ads").hidden;
  section.append(node("div", "row section-head", node("h2", "", "只读任务"),
    node("small", "", "Windows 最近采集结果 · 不受广告计划日影响")));
  if (!rows.length) {
    section.append(node("p", "", "暂无符合条件的任务，请切换站点或项目。"));
    return;
  }
  for (const kind of ["scheduled", "on_demand"]) {
    const tasks = rows.filter(t => t.kind === kind);
    if (!tasks.length) continue;
    const scheduled = kind === "scheduled";
    const labels = ["功能 / Windows 任务名", "所属项目", "触发规则", "计划 / 当前", "上次结果"];
    if (scheduled) labels.push("下次执行");
    const group = node("div", "inventory-list" + (scheduled ? "" : " manual"),
      node("h3", "", (scheduled ? "定时任务" : "按需启动") + " · " + tasks.length + " 项",
        scheduled ? "" : node("small", "", "不计入定时")),
      node("div", "inventory-columns", ...labels.map(label => node("span", "", label))),
      ...tasks.map(inventoryRow));
    section.append(group);
  }
  if (focused) focusInventory(focused);
}

function focusInventory(id) {
  Array.from($("#inventory").querySelectorAll("button"))
    .find(btn => btn.dataset.inventoryId === id)?.focus({preventScroll: true});
}

function openInventory(task) {
  // This view has no Ads key or cycle. Use only the evidence bundled with this snapshot.
  clearTask();
  selectedInventoryId = task.id;
  $("#panel > h3").hidden = $("#history").hidden = $("#management").hidden = true;
  inventoryDetail(task);
  dialog.showModal();
  dialog.scrollTop = 0;
}

function inventoryDetail(task) {
  const windows = $("#windows");
  windows.replaceChildren();
  detail.replaceChildren();
  if (!task) {
    $("#task-title").textContent = "任务暂不可用";
    windows.append(node("p", "issue", "最新清单中未找到此任务，请关闭详情后核实。"));
    return;
  }
  $("#task-title").textContent = task.purpose;
  const entries = [["所属项目", task.project_name], ["Windows 任务", task.name]];
  if (task.country) entries.push(["站点", names[task.country]]);
  entries.push(["计划状态", status(plan(task))], ["触发规则", triggers(task)],
    ["当前执行", status(task.execution || "待核实")], ["上次结果", status(task.last_result || "待核实")],
    ["上次执行", stamp(task.last_run)], ["上次退出码", task.last_code]);
  if (task.kind === "scheduled") entries.push(["下次执行", inventoryNext(task)]);
  entries.push(["重试策略", task.retry]);
  windows.append(node("h3", "", "Windows 任务 · 只读"), fields(entries));
  if (task.note) windows.append(node("p", "", task.note));
  if (!snapshot.available || snapshot.stale || snapshot.refreshFailed) {
    windows.append(node("p", "warn", "当前状态待核实，请刷新后查看。"));
  }
  const source = snapshot.inventory?.temporary ? "本页打开期间最多保留 7 次启动记录，重新打开页面后重置。" :
    "仅列出最近 7 次观察到的 Windows 启动。";
  detail.append(node("h3", "", "最近观察记录"),
    node("small", "", source + "业务是否完成需查看项目记录。"));
  const missingHistory = snapshot.inventory.history_available === false;
  if (missingHistory) detail.append(node("p", "warn", "本地历史暂不可用，当前读取不受影响。"));
  if (task.history?.length) {
    const history = node("table", "forecast",
      node("thead", "", node("tr", "", ...["启动时间（北京）", "结果", "退出码"].map(text => node("th", "", text)))),
      node("tbody", "", ...task.history.slice(0, 7).map(run => node("tr", "",
        node("td", "", stamp(run.at)), node("td", "", status(run.result || "待核实")), node("td", "", run.code)))));
    history.setAttribute("aria-label", "最近观察记录");
    detail.append(history);
  } else if (!missingHistory) detail.append(node("p", "", "暂无观察记录"));
}

function render() {
  if (!snapshot) return;
  retryDeadline = Infinity;
  visibleTasks.clear();
  const ads = !selectedProject || selectedProject === adsProject;
  $("#ads").hidden = $("#products").hidden = $("label[for=planned]").hidden = planned.hidden = !ads;
  if (!ads) planned.value = snapshot.planned;
  const site = $("#country");
  site.hidden = !ads && !snapshot.inventory.tasks.some(t => t.project === selectedProject && t.country);
  if (site.hidden) site.value = "";
  const product = $('#products [aria-pressed="true"]').value, country = site.value;
  const groups = [], results = [];
  for (const group of ads ? snapshot.groups : []) {
    if (product && product !== group.product) continue;
    const tasks = group.tasks.filter(t => !country || t.country === country || morning(t));
    for (const task of tasks) visibleTasks.set(task.key, task);
    if (!tasks.length) continue;
    results.push(groupData(tasks, country));
    const code = group.product;
    const heading = node("h3", "", icon(code), code + (code === "SP" ? " 商品推广" : " 品牌推广"),
      node("small", "", tasks.length + " 项任务"));
    const labels = ["任务 / 计划时间", "计划状态", "批次执行", dataLabel(country), "飞书"];
    groups.push(node("section", "card " + code, heading,
      node("div", "columns", ...labels.map(label => node("span", "", label))), ...tasks.map(t => taskRow(t, country))));
  }
  const gaps = results.filter(s => s === "有缺口").length;
  const pending = results.filter(s => s === "待核验").length;
  $("#metrics").replaceChildren(...(visibleTasks.size ? metrics([...visibleTasks.values()], pending && !gaps ? "—" : gaps) : []));
  $("#scope").textContent = snapshot.planned + " 计划 · 晨检于次日执行" + (country ? " · 仅显示" + dataLabel(country) : "");
  if (pending) $("#scope").append(node("span", "warn", " · " + pending + " 组待核验"));
  $("#groups").replaceChildren(...(groups.length || !ads ? groups : ["暂无符合条件的任务"]));
  $("#gaps").hidden = !ads || !activeSession;
  if ($("#gaps").hidden) closeGaps();
  else renderGaps();
  renderInventory(product, country);
  if (dialog.open && selectedInventoryId) {
    inventoryDetail(snapshot.inventory?.tasks.find(task => task.id === selectedInventoryId));
  }
  renderMonitor();
  renderAudit();
}

function clearDashboard() {
  workspace?.suspend();
  snapshot = null;
  $("#gaps").hidden = true;
  closeGaps();
  visibleTasks.clear();
  $("#mode").textContent = "只读";
  project.hidden = $("#jump").hidden = $("#ads-title").hidden = true;
  for (const id of ["groups", "metrics", "stamp", "scope", "monitor", "audit", "headline", "totals", "project", "inventory", "day-prefix"]) {
    $("#" + id).replaceChildren();
  }
}

function clearTask() {
  taskVersion++;
  cycleVersion++;
  selectedTask = null;
  selectedOperation = null;
  selectedInventoryId = null;
  for (const id of ["task-title", "windows", "projection", "management", "history", "detail"]) {
    $("#" + id).replaceChildren();
  }
  $("#panel > h3").hidden = $("#history").hidden = $("#management").hidden = false;
}

function clearAccess(code) {
  overviewVersion++;
  disconnectWorkspace();
  activeSession = null;
  temporaryRuns.clear();
  localActions.clear();
  selectedProject = "";
  resetFilters();
  clearDashboard();
  clearTask();
  pinnedDay = planned.value = "";
  $("#current").hidden = true;
  planned.disabled = $("#current").disabled = $("#refresh").disabled = false;
  $("#message").textContent = errors[code];
  if (dialog.open) {
    $("#task-title").textContent = "访问受限";
    $("#windows").append(node("div", "issue", errors[code]));
    $("#panel > h3").hidden = true;
    $("#close").focus();
  }
}

function disconnectWorkspace() {
  if (!workspace) return;
  workspace?.dispose();
  workspace = null;
  closeGaps();
}

// During a rolling deployment old Portal versions must keep their own read-only inventory.
async function connectWorkspace(data, version) {
  const supported = data.workspace_version === 1 && data.control?.csrf &&
    data.inventory && !data.inventory.temporary && !data.legacyInventory;
  if (activeSession !== data.control?.csrf || !supported) {
    disconnectWorkspace();
  }
  if (workspace || !supported) return;
  try {
    const {createWorkspace} = await import("./workspace.js");
    if (version !== overviewVersion) return;
    workspace = createWorkspace({node, icon, stamp, instant, names, request,
      updateGaps() { gapScope = null; renderGaps(); },
      fallback() {
        disconnectWorkspace();
        $("#message").textContent = "全量任务暂不可用，当前保留原调度页面。请刷新重试。";
      }});
    selectedProject = "";
  } catch {
    data.workspaceError = true;
  }
}

async function load(background = false) {
  const version = ++overviewVersion;
  if (!background) {
    clearDashboard();
    $("#current").hidden = !pinnedDay;
    planned.disabled = $("#current").disabled = $("#refresh").disabled = true;
    $("#message").textContent = "正在读取调度信息…";
  }
  try {
    const data = await request("overview" + (pinnedDay ? "?planned=" + encodeURIComponent(pinnedDay) : ""));
    if (version !== overviewVersion) return;
    if (!("inventory" in data) && data.control?.csrf && data.available && !data.stale) {
      try {
        data.inventory = await separateInventory(data);
      } catch (error) {
        if ([401, 403].includes(error.status)) throw error;
        data.inventoryFailed = true;
      }
      if (version !== overviewVersion) return;
    }
    // A running Portal may already list the new Windows task without its site.
    for (const task of data.inventory?.tasks || []) {
      if (task.project === "ads" && task.name === "AmazonReportWeekly-UK" && !task.country) {
        data.legacyInventory = true;
        task.country = "UK";
        [task.purpose, task.note] = temporaryLabels.get("ads/amazonreportweekly-uk");
      }
    }
    if (dialog.open) {
      if (activeSession !== data.control?.csrf) return clearAccess(401);
      if (!selectedInventoryId) return;
    }
    if (data.workspace_version === 1 || workspace) {
      await connectWorkspace(data, version);
      if (version !== overviewVersion) return;
    }
    if (activeSession !== data.control?.csrf || snapshot?.today !== data.today) closeGaps();
    snapshot = data;
    if (activeSession !== data.control?.csrf) {
      if (activeSession) {
        selectedProject = "";
        resetFilters();
      }
      activeSession = data.control?.csrf;
      temporaryRuns.clear();
      localActions.clear();
    }
    if (data.inventory) {
      temporaryRuns.clear();
      if (data.inventory.temporary) {
        for (const {identity, id, history} of data.inventory.tasks) temporaryRuns.set(identity, {id, history});
      }
    }
    for (const [id, record] of localActions) {
      if (["rejected", "succeeded"].includes(record.status) ||
          snapshot.control?.history.some(row => row.id === id)) localActions.delete(id);
    }
    planned.min = snapshot.earliest || "";
    planned.max = snapshot.today;
    planned.value = snapshot.planned;
    projectSummary();
    render();
    workspace?.update();
    $("#stamp").textContent = "Windows 采集时间 " + stamp(snapshot.collected_at) + " · 北京时间";
    $("#message").textContent = snapshot.workspaceError ? "全量任务暂不可用，当前保留原调度页面。请刷新重试。"
      : !snapshot.available ? "未能采集 Windows 任务，当前状态待核实"
      : snapshot.stale ? "采集结果已过期，当前状态待核实"
      : snapshot.inventoryFailed ? "Windows 清单暂不可用，目前仅显示广告任务，请刷新核实。"
      : snapshot.inventory?.partial ? "部分任务状态未知，请刷新核实。" : "";
  } catch (error) {
    if (version !== overviewVersion) return;
    if ([401, 403].includes(error.status)) return clearAccess(error.status);
    if (dialog.open && !selectedInventoryId) return;
    if (background && (snapshot?.control || snapshot?.inventory)) {
      workspace?.suspend();
      snapshot.refreshFailed = true;
      render();
      $("#message").textContent = "更新失败，保留上次采集结果。请刷新核实。";
      return;
    }
    clearDashboard();
    $("#message").textContent = "调度信息读取失败，请刷新重试";
  } finally {
    if (version === overviewVersion) planned.disabled = $("#current").disabled = $("#refresh").disabled = false;
  }
}

function fields(entries) {
  return node("dl", "", ...entries.flatMap(([k, v]) => [node("dt", "", k), node("dd", "", v)]));
}
function projection(t, scheduleInfo) {
  const c = t.control;
  const items = [node("h3", "", owners[c.owner] || "归属待核实", node("small", "", progress(t))),
    node("p", "", c.comparison || "暂无对照结果")];
  if (c.last_decision && c.retry_at == null && (c.comparison_planned || c.last_decision !== c.comparison)) {
    const day = c.comparison_planned ? "（计划日 " + c.comparison_planned + "）" : "";
    items.push(node("p", "", "最近判断" + day + " · " + c.last_decision));
  }
  if (c.forecast.length) {
    const table = node("table", "forecast",
      node("caption", "", "未来三次计划 · 首发预测，不含重试"),
      node("thead", "", node("tr", "", ...["北京时间", "计划日", "基准日"].map(s => node("th", "", s)))),
      node("tbody", "", ...c.forecast.slice(0, 3).map(f => node("tr", "",
        node("td", "", stamp(f.at).slice(0, 16)), node("td", "", f.planned), node("td", "", f.anchor)))));
    items.push(table);
    if (!t.enabled || scheduleInfo.suspension || !["windows", "portal"].includes(c.owner) || unavailable()) {
      items.push(node("small", "warn", "以上时间仅供对照，不能作为实际执行时间。"));
    }
  } else items.push(node("p", "", "暂无可核实的未来计划"));
  return items;
}

const actions = {pause: "暂停后续执行", resume: "恢复原计划", takeover: "接管定时", rollback: "回退到 Windows"};
const results = {queued: "已排队", executing: "处理中", succeeded: "操作成功", rejected: "已拒绝", uncertain: "待核实"};
const errors = {
  401: "会话已过期，请重新登录。", 403: "当前会话无权操作，请刷新或重新登录。",
  404: "未找到该任务或操作。", 409: "状态冲突，请刷新后核实当前计划。",
  422: "请检查操作原因和预览信息。", 503: "调度服务暂不可用。"
};
const validId = id => typeof id === "string" && /^[0-9a-f]{32}$/.test(id);
const sameOperation = (a, b) => a.id === b.id && a.key === b.key && a.action === b.action
  && (!a.planned || a.planned === b.planned) && Object.hasOwn(results, b.status);
const switchLabel = value => value === true ? "启用" : value === false ? "暂停" : "待核实";

function records() {
  const history = snapshot.control.history.filter(r => !localActions.has(r.id)
    && validId(r.id) && Object.hasOwn(actions, r.action) && Object.hasOwn(results, r.status));
  return [...Array.from(localActions.values()).reverse(), ...history].filter(record =>
    record.planned ? record.planned === snapshot.planned : !pinnedDay);
}

function renderAudit() {
  const panel = $("#audit");
  if (!snapshot.control || $("#ads").hidden) return panel.replaceChildren();
  const cards = records().filter(r => visibleTasks.has(r.key)).slice(0, 30).map(r => {
    const t = visibleTasks.get(r.key);
    return operation(r, taskName(t) + " · ");
  });
  panel.replaceChildren(node("h3", "", "操作记录",
    node("small", "", snapshot.planned + " 登记 · 按任务组和站点筛选 · 最近 30 条")),
    cards.length ? node("div", "records", ...cards) : node("small", "", "暂无相关操作记录"));
}

// Keep an in-flight operation visible even if the original dialog is closed.
function publish(record, session) {
  if (session !== activeSession) return;
  localActions.set(record.id, record);
  if (!snapshot?.control) return;
  renderAudit();
  if (dialog.open && selectedTask?.key === record.key && selectedOperation === record.id) {
    $("#management").replaceChildren(...management(selectedTask));
  }
}

async function lookup(record) {
  const session = activeSession;
  const result = await request("actions/" + record.id);
  if (!sameOperation(record, result)) throw new Error();
  publish(result, session);
}

function auditEvidence(record) {
  const owner = value => Object.hasOwn(owners, value) ? owners[value] : "待核实";
  const version = value => Number.isInteger(value) ? value : "待核实";
  const change = (before, after, label) => before == null && after == null
    ? "暂无回读" : label(before) + " → " + label(after);
  // A preview describes intent. Only the audit response provides actual before/after evidence.
  return fields([
    ["确认时间", stamp(record.confirmed_at)],
    ["更新时间", stamp(record.updated_at)],
    ["开关", change(record.before_enabled, record.after_enabled, switchLabel)],
    ["定时归属", change(record.before_owner, record.after_owner, owner)],
    ["版本", change(record.version, record.after_version, version)]
  ]);
}

function operation(record, prefix = "") {
  const query = node("button", "", "查询结果");
  query.disabled = record.submitting === true;
  const notice = node("small", "warn");
  const card = node("article", "operation");
  const registered = stamp(record.created_at);
  const dateLabel = !record.planned ? "计划日待核实"
    : registered.startsWith(record.planned) ? "" : "计划日 " + record.planned;
  const tone = record.status === "succeeded" ? "ok" : record.status === "rejected" ? "bad"
    : record.status === "uncertain" ? "warn" : "blue";
  card.append(node("div", "row", node("strong", "", prefix + actions[record.action]),
    node("span", tone, record.submitting ? "正在提交" : results[record.status]), query),
    node("small", "", [record.actor, record.created_at ? "登记 " + registered : "", dateLabel].filter(Boolean).join(" · ")));
  if (record.reason) card.append(node("p", "", "原因 · " + record.reason));
  if ("updated_at" in record) card.append(auditEvidence(record));
  if (record.message) card.append(node("p", "", record.message));
  card.append(node("small", "", "操作号 " + record.id), notice);
  query.onclick = async () => {
    query.disabled = true;
    notice.textContent = "正在查询…";
    try {
      await lookup(record);
    } catch (error) {
      query.disabled = false;
      notice.textContent = (errors[error.status] || "查询失败。") + "请按操作号核实，勿重复提交。";
    }
  };
  return card;
}

async function confirmAction(preview) {
  const {id, token, version, key, action, reason, planned} = preview;
  const session = activeSession;
  selectedOperation = id;
  const local = {id, key, action, reason, planned, status: "uncertain"};
  publish({...local, submitting: true, message: "等待确认回执，请勿重复提交。"}, session);
  try {
    const result = await request("actions/confirm", {id, token, version});
    if (!sameOperation(preview, result)) throw new Error();
    publish(result, session);
  } catch (error) {
    if (session !== activeSession) return;
    if ([404, 409, 422].includes(error.status)) {
      publish({...local, status: "rejected", message: errors[error.status]}, session);
      return;
    }
    // A dropped response may follow a committed intent. Only a lookup is safe.
    try {
      await lookup(local);
    } catch {
      publish({...local, message: "未收到有效回执，请按操作号查询，勿重复提交。"}, session);
    }
  }
}

function previewDetails(data, task) {
  const owner = task.control.owner;
  const target = {takeover: "portal", rollback: "windows"}[data.action] || owner;
  return [
    node("strong", "", actions[data.action] + " · 影响预览（未执行）"),
    fields([
      ...(morning(task) ? [["影响站点", node("span", "warn", "美国站和英国站")]] : []),
      ["登记日期", data.planned || "待核实"],
      ["开关", switchLabel(data.before_enabled) + " → " + switchLabel(data.after_enabled)],
      ["定时归属", owner === target ? owners[owner] + "（不变）" : owners[owner] + " → " + owners[target]],
      ["变更后首发", data.after_enabled ? stamp(data.next_run) : "—"],
      ["预览有效至", stamp(data.expires_at)]]),
    ...data.impacts.map(text => node("p", "", morning(task) && text === "影响本组跨站核验、美国站补拉和飞书早报。"
      ? "影响本组跨站核验、两站自动补拉和飞书早报。" : text)),
    ...data.blockers.map(text => node("p", "warn", text))
  ];
}

function previewIssue(t, data, input) {
  if (data.key !== input.key || data.action !== input.action || data.reason !== input.reason || !validId(data.id)) {
    return "预览信息与请求不符。";
  }
  if (data.version !== t.control.version || (data.allowed && data.before_enabled !== t.enabled)) {
    return "计划已变化，请刷新后核实。";
  }
  if (!(instant(data.expires_at) > Date.now())) return "预览已过期，请重新预览。";
  if (data.allowed && snapshot.control.mode === "managed") {
    if (data.after_enabled !== (input.action !== "pause") || typeof data.before_enabled !== "boolean") {
      return "预览开关与操作不符。";
    }
  }
  return unavailable();
}

function actionForm(t, options) {
  const shadow = snapshot.control.mode === "shadow";
  const reason = node("input", "");
  reason.placeholder = "请勿填写链接、账号或凭证";
  reason.maxLength = 120;
  reason.autocomplete = "off";
  const warning = node("small", "warn");
  warning.id = "reason-warning";
  reason.setAttribute("aria-describedby", warning.id);
  const label = node("label", "reason", shadow ? "操作原因（选填）" : "操作原因（2–120 字）", reason);
  const buttons = node("div", "row choices");
  const preview = node("div", "preview");
  preview.setAttribute("aria-live", "polite");
  const form = node("div", "action-form", label, warning, buttons, preview);
  let serial = 0;

  function reset() {
    serial++;
    preview.replaceChildren();
    const text = reason.value.trim();
    const sensitive = /:\/\/|www\.|[a-z]:[\\/]|[0-9]{10,}|[a-z0-9_-]{32,}|password|secret|token|密码|密钥|\p{C}/iu;
    const invalid = (!shadow && Array.from(text).length < 2) || sensitive.test(text);
    warning.textContent = !text || !invalid ? "" : "请输入简短原因，勿包含链接、路径、编号或凭证。";
    for (const btn of buttons.children) btn.disabled = !!invalid || !!unavailable();
  }
  async function inspect(action) {
    const current = ++serial;
    const input = {key: t.key, action, reason: reason.value.trim()};
    for (const btn of buttons.children) btn.disabled = true;
    preview.textContent = "正在核对影响…";
    try {
      const data = await request("actions/preview", input);
      if (current !== serial || !form.isConnected) return;
      const problem = previewIssue(t, data, input);
      if (problem) {
        preview.replaceChildren(node("p", "warn", problem));
        return;
      }
      preview.replaceChildren(...previewDetails(data, t));
      if (shadow || data.allowed !== true || data.blockers.length || !data.token) return;
      const unresolved = t.execution === "待核实" && !(action === "rollback" && data.rollback_verified === true);
      if (running(t) || timing(t).retry || t.execution === "已排队" || unresolved || t.control.blockers.length) {
        preview.append(node("p", "warn", "运行状态需重新核实，请刷新后再预览。"));
        return;
      }
      const expiry = () => preview.replaceChildren(node("p", "warn", "预览已过期，请重新预览。"));
      setTimeout(() => {
        if (current === serial && form.isConnected) expiry();
      }, instant(data.expires_at) - Date.now());
      const confirm = node("button", "confirm", "确认" + actions[action] + (morning(t) ? "（美英两站）" : ""));
      confirm.onclick = () => {
        if (current !== serial || !form.isConnected || !dialog.open) return;
        if (instant(data.expires_at) <= Date.now()) return expiry();
        const issue = unavailable();
        if (issue) {
          preview.replaceChildren(node("p", "warn", issue));
          return;
        }
        serial++;
        confirmAction(data);
      };
      const cancel = node("button", "", "取消");
      cancel.onclick = reset;
      preview.append(node("div", "row choices", confirm, cancel));
    } catch (error) {
      if (current === serial) preview.replaceChildren(node("p", "warn", errors[error.status] || "预览失败，请刷新后核实。"));
    } finally {
      if (current === serial && form.isConnected && dialog.open) {
        for (const btn of buttons.children) btn.disabled = !!unavailable();
        const block = preview.offsetHeight > dialog.clientHeight / 2 ? "start" : "nearest";
        preview.scrollIntoView({block, inline: "nearest"});
      }
    }
  }
  for (const action of options) {
    const btn = node("button", "", "预览" + actions[action]);
    btn.onclick = () => inspect(action);
    buttons.append(btn);
  }
  reason.oninput = reset;
  reset();
  return form;
}

function management(t) {
  const c = t.control;
  const items = [node("h3", "", "单项操作", node("small", "", "管理当前任务，历史批次不变"))];
  const options = c.actions.filter(action => Object.hasOwn(actions, action) && (!c.suspended || action === "rollback"));
  const reason = unavailable() || (c.owner === "frozen" ? "定时归属已冻结"
    : !["windows", "portal"].includes(c.owner) ? "归属待核实"
    : t.country === "UK" ? "英国站同步只读" : t.registration !== "正常" ? "任务登记异常" : "");
  if (reason) items.push(node("p", "warn", reason + "，暂不可操作。"));
  else if (snapshot.control.mode === "shadow") items.push(node("p", "", "对照观察期间仅预览，不会更改计划。"));
  for (const text of c.blockers) {
    // Previous workers returned their UK policy as if it were the current switch state.
    if (t.country === "UK" && t.enabled !== false && text === "英国站保持暂停") continue;
    if (text !== reason) items.push(node("p", "warn", text));
  }
  // This dialog can submit a current action while the dashboard is browsing a past day.
  const current = localActions.get(selectedOperation) || records().find(r =>
    r.key === t.key && (!r.planned || r.planned === snapshot.today) &&
    ["queued", "executing", "uncertain"].includes(r.status));
  if (current) {
    selectedOperation = current.id;
    items.push(operation(current));
  }
  else if (!reason && options.length) items.push(actionForm(t, options));
  else if (!reason && !c.blockers.length) items.push(node("p", "warn", "暂无可预览的操作。"));
  return items;
}
function stageView(stage) {
  const count = stage.total == null ? "" : " " + (stage.passed ?? "—") + "/" + stage.total;
  const extra = Number.isSafeInteger(stage.unresolved) && stage.unresolved > 0
    ? "另有 " + stage.unresolved + " 条事件归属未确认，未计入 SB" : "";
  const summary = [node("span", "", stage.label), count, status(stage.status),
    [stage.reason, extra].filter(Boolean).join(" · ")];
  if (!stage.layers?.length) return node("div", "stage", ...summary);
  return node("details", "", node("summary", "stage", ...summary), ...stage.layers.map(layer =>
    node("div", "layer", node("span", "", layer.label), status(layer.status), layer.reason || "",
      node("small", "", "源 " + (layer.source ?? "—") + " · 写入 " + (layer.saved ?? "—") + " · 持久化 " + (layer.durable ?? "—")))));
}
function dayView(day, product) {
  const section = node("section", "day", node("strong", "", names[day.country], " · ", day.role, "  ", day.date, status(day.status)),
    ...(day.stages ?? []).map(stageView));
  if (product && workspace) {
    for (const stage of day.stages ?? []) {
      if (!["有缺口", "未通过"].includes(stage.status)) continue;
      workspace.addRepair(section, {product, country: day.country, date: day.date, stage: stage.label}, dialog);
    }
  }
  return section;
}
function cycleView(c, site) {
  const entries = [["执行", status(c.execution)]];
  const business = selectedTask.kind === "sync" && c.progress;
  if (business) {
    // last_code belongs to the current Windows plan, not the selected cycle.
    const outer = c.execution === "外层中断，业务仍在运行" ? "中断"
      : c.attempts?.at(-1)?.finished ? "日志显示已结束" : "结束时间未知";
    const live = business.state === "运行中";
    const updated = node("time", live ? "live-beat" : "", stamp(business.updated_at));
    if (business.updated_at) updated.dateTime = business.updated_at;
    entries.push(["Windows 外层", status(outer)], ["业务进程", status(business.state)],
      ["业务阶段", business.role || "—"], [live || business.stale ? "最近心跳" : "最后更新", updated]);
    if (Number.isInteger(business.code)) entries.push(["业务退出码", business.code]);
  }
  entries.push([dataLabel(site), status(cycleData(c, site))], ["飞书", status(c.delivery)]);
  const items = [node("h3", "", c.planned + " 计划批次"), fields(entries)];
  if (business?.stale) items.push(node("p", "issue", "业务心跳已过期，进度待核实。请勿重复启动。"));
  for (const issue of siteNotes(c.issues, site)) items.push(node("p", "issue", issue));
  if (c.observation) {
    const {verdict, archived_attempts, changes} = c.observation;
    // Older Portal processes rendered a fixed UK pause verdict even for verified active runs.
    const oldPause = /^ads-(sp|sb)-uk\./.test(c.id) && c.attempts?.length &&
      ["仅核对暂停状态", "暂停状态或采集待核实"].includes(verdict);
    items.push(node("p", "", oldPause ? "已记录英国站同步，完整对照状态待核实" : verdict));
    if (archived_attempts > (c.attempts?.length || 0)) {
      items.push(node("p", "warn", "归档曾记录 " + archived_attempts + " 次执行，当前源记录不足，仅供追溯。"));
    }
    if (changes?.length) items.push(node("details", "audit-trail",
      node("summary", "", "查看对照记录（最近 " + changes.length + " 次变化）"),
      ...changes.map(r => node("div", "attempt",
        stamp(r.at), " · ", r.code, node("small", "", r.comparison, " · ", r.decision)))));
  }
  if (c.attempts?.length) items.push(node("h3", "", "执行记录"), ...c.attempts.map((a, index) =>
    node("p", "attempt", index ? "第 " + index + " 次重试" : "首次执行", " · 退出码 ", a.code,
      node("small", "", stamp(a.started), " → ", stamp(a.finished)))));
  const matches = day => !site || day.country === site;
  let previousLabel;
  for (const day of c.before ?? []) {
    if (!matches(day)) continue;
    const label = c.before_labels?.[day.country] || c.before_label || "补拉前记录";
    if (label !== previousLabel) items.push(node("h3", "", label));
    items.push(dayView(day));
    previousLabel = label;
  }
  const days = c.days?.filter(matches);
  const recovery = siteNotes(c.recovery, site);
  // Old responses include UK stage outcomes but only US repair details.
  if (!c.before_labels && !recovery.some(text => text.startsWith("UK "))) {
    for (const day of days ?? []) {
      if (day.country !== "UK") continue;
      for (const stage of day.stages ?? []) {
        if (stage.status === "已补齐") recovery.push("UK " + day.role + " " + stage.label + " · 已补齐");
      }
    }
  }
  if (recovery.length) items.push(node("h3", "", "补拉记录"), ...recovery.map(text => node("p", "", text)));
  items.push(node("h3", "", "数据核验"));
  const countries = Object.entries(c.countries ?? {});
  if (!site && countries.length) items.push(fields(countries.map(([code, value]) => [names[code], status(value)])));
  if (days?.length) items.push(...days.map(day => dayView(day, selectedTask.product)));
  else items.push(node("p", "", "暂无分日核验记录"));
  items.push(node("h3", "", "飞书回执"), fields([["通知", status(c.delivery)], ["送达时间", stamp(c.delivered_at)]]));
  return items;
}

async function selectCycle(c, site) {
  const version = ++cycleVersion;
  for (const btn of $("#history").children) btn.setAttribute("aria-pressed", btn.value === c.planned);
  detail.textContent = "正在读取批次…";
  try {
    const data = await request("cycles/" + encodeURIComponent(c.id));
    if (data.id !== c.id || data.planned !== c.planned) throw new Error("批次不符");
    if (version === cycleVersion) detail.replaceChildren(...cycleView(data, site));
  } catch {
    if (version === cycleVersion) detail.textContent = "批次详情读取失败，请重新选择计划日";
  }
}

function currentPlan(t, updateControls = true) {
  const control = snapshot.control && t.control;
  const scheduleInfo = timing(t);
  const {suspension, next, retry} = scheduleInfo;
  $("#windows").replaceChildren(node("h3", "", control ? "当前计划" : "Windows 当前计划"), node("p", "", t.name), fields([
    ["登记", t.registration], ["计划", (suspension ? "Portal 已停发" : plan(t)) + " · " + schedule(t)],
    ["当前执行", status(retry && !running(t) ? retry : t.execution)],
    ["上次执行", stamp(t.last_run)], ["上次退出码", t.last_code],
    ["下次执行", stamp(next)], ["重试策略", t.retry]]));
  if (morning(t)) $("#windows").append(node("p", "", "美国站和英国站共用此计划。晨检分别核验两站数据，发现缺口时按站点自动补拉。"));
  if (suspension) $("#windows").append(node("div", "issue", suspension + "，Portal 已停发。"));
  if (retry && running(t)) $("#windows").append(node("div", "issue", retry + (next ? " · " + stamp(next) : "")));
  if (t.execution === "外层中断，业务仍在运行") {
    $("#windows").append(node("div", "issue", "Windows 外层任务已中断，同轮 Python 进程仍在运行。请勿重复拉取，等待进程结束后再核对汇总。"));
  }
  $("#projection").replaceChildren(...(control ? projection(t, scheduleInfo) : []));
  if (updateControls) $("#management").replaceChildren(...(control ? management(t) : []));
}

async function openTask(t, site) {
  clearTask();
  const version = ++taskVersion;
  selectedTask = t;
  selectedOperation = null;
  $("#task-title").textContent = taskName(t);
  currentPlan(t);
  const history = $("#history");
  $("#panel > h3").textContent = "近 7 个计划日" + (site ? " · " + dataLabel(site) : "");
  history.textContent = "正在读取历史…";
  selectCycle(t.cycle, site);
  dialog.showModal();
  dialog.scrollTop = 0;
  try {
    const {cycles} = await request("tasks/" + encodeURIComponent(t.key) + "/cycles?planned=" + snapshot.planned);
    if (version !== taskVersion) return;
    if (cycles.some(c => c.id !== t.key + "." + c.planned)) throw new Error("任务不符");
    history.replaceChildren(...cycles.map(c => {
      const result = cycleData(c, site);
      const btn = node("button", "", c.planned.slice(5), status(result));
      btn.value = c.planned;
      btn.setAttribute("aria-label", c.planned + " " + result);
      btn.setAttribute("aria-pressed", c.planned === t.cycle.planned);
      btn.onclick = () => selectCycle(c, site);
      return btn;
    }));
    if (!cycles.length) history.textContent = "暂无历史记录";
  } catch {
    if (version === taskVersion) history.textContent = "历史读取失败，请重新打开详情";
  }
}

$("#close").onclick = () => dialog.close();
dialog.onclose = () => {
  if (dialog.open) return;
  if (selectedInventoryId) focusInventory(selectedInventoryId);
  clearTask();
};
$("#refresh").onclick = () => load();
$("#current").onclick = () => {
  pinnedDay = "";
  load();
};
planned.onchange = () => {
  if (!planned.reportValidity()) return;
  pinnedDay = planned.value;
  load();
};
$("#country").onchange = render;
project.onchange = () => {
  selectedProject = project.value;
  resetFilters();
  render();
};
for (const btn of $("#products").children) btn.onclick = () => {
  for (const item of $("#products").children) item.setAttribute("aria-pressed", item === btn);
  render();
};
setInterval(() => {
  // Ads dialogs are snapshots. Don't poll the task or infer that its process stopped.
  const beat = dialog.open && detail.querySelector(".live-beat");
  if (beat && Date.now() - instant(beat.dateTime) > 180000) {
    beat.classList.remove("live-beat");
    beat.after(node("p", "warn", "页面中的心跳记录已过期，请重新选择该计划日核实。请勿重复启动。"));
  }
  if (!snapshot?.control) return;
  const stale = !!unavailable() && !$("#monitor").classList.contains("degraded");
  if (!stale && Date.now() < retryDeadline) return;
  render();
  if (dialog.open && selectedTask?.control) currentPlan(selectedTask, stale);
}, 1000);
setInterval(() => {
  if ((!snapshot?.control && !snapshot?.inventory) || document.hidden) return;
  // Only the read-only Windows view can refresh in place. Leave active Ads forms intact.
  if (dialog.open && !selectedInventoryId) return;
  if (selectedInventoryId || planned.hidden || planned.value === snapshot.planned) load(true);
}, 60000);
load();
