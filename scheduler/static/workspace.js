/* The desk owns only the new views. Scheduled Ads controls remain in scheduler.js. */
const $ = selector => document.querySelector(selector);
const pending = run => ["queued", "running", "waiting"].includes(run.status);
const active = t => /运行中|仍在运行/.test(t.execution);
const timed = t => t.kind !== "on_demand";
const statuses = [
  ["定时任务", timed, "calendar"], ["运行中", active, "running"],
  ["有缺口", t => t.data_state === "有缺口", "gap"],
  ["已暂停", t => timed(t) && t.enabled === false, "paused"],
  ["按需服务", t => !timed(t), "desk-server"],
  ["已启用", t => timed(t) && t.enabled === true], ["等待重试", t => t.execution === "等待重试"],
  ["失败或中断", t => /失败|中断/.test(t.last_result + t.execution)],
  ["待核实", t => [t.execution, t.last_result, t.data_state].includes("待核实")],
  ["支持补拉", t => !!t.repair && t.enabled === true],
];
const categories = ["广告日报", "广告核验", "广告周报", "促销与达人", "市场与选品", "商品与监控", "系统服务"];
const priorities = ["ads-sp-us", "ads-sp-uk", "ads-sb-us", "ads-sb-uk", "ads-sp-morning", "ads-sb-morning",
  "weekly-us", "weekly-uk", "sp-api-promotions", "sp-api-influencer-amazon", "tiktok-market", "selection-weekly",
  "product-refresh", "codex-price-us", "codex-price-uk", "codex-slip-lead", "ads-web"];
const rank = (values, key) => values.includes(key) ? values.indexOf(key) : values.length;
const familyNames = {
  "ads-sp": "SP 商品推广", "ads-sb": "SB 品牌推广", weekly: "广告周报",
  "sp-api-influencer-amazon": "Amazon 达人订单",
};
const family = key => key.replace(/-(us|uk)$/, "");
const identifiers = /^[a-f0-9]{32}$/;
const datePattern = /^\d{4}-\d{2}-\d{2}$/;
const phases = {
  ready: "待补拉", skip: "跳过", blocked: "受阻", queued: "已排队", running: "执行中", waiting: "等待中",
  succeeded: "成功", cancelled: "已取消", failed: "失败", skipped: "已跳过", needs_review: "待复核", partial: "部分成功",
};
const dayMs = 86400000;
const shift = (day, count) => new Date(Date.parse(day) + count * dayMs).toISOString().slice(0, 10);
const period = (kind, day) => day && ["weeks", "current_week"].includes(kind)
  ? day + " 至 " + shift(day, 6) : day || "当前范围";

function options(select, pairs, value = select.value) {
  select.replaceChildren(...pairs.map(([id, label]) => new Option(label, id)));
  if (pairs.some(([id]) => id === value)) select.value = value;
}

function selectionMatches(actual, expected) {
  const sameList = (a, b) => Array.isArray(a) && a.length === b.length && a.every((v, i) => v === b[i]);
  return actual?.key === expected.key && actual.country === expected.country && actual.budget === expected.budget &&
    sameList(actual.dates, expected.dates) && sameList(actual.contents, expected.contents);
}

function validPreview(plan, selection) {
  if (!selectionMatches(plan?.selection, selection) || typeof plan.can_execute !== "boolean" ||
      !Array.isArray(plan.items) || !Array.isArray(plan.disclosure) || !plan.disclosure.every(s => typeof s === "string")) return false;
  const dates = selection.dates.length ? selection.dates : [""];
  const pairs = new Set(dates.flatMap(date => selection.contents.map(c => date + "/" + c)));
  const states = {ready: 0, skip: 0, blocked: 0};
  for (const item of plan.items) {
    if (typeof item?.note !== "string" || !Object.hasOwn(states, item.state) ||
        !pairs.delete(item.date + "/" + item.content)) return false;
    states[item.state]++;
  }
  return !pairs.size && states.ready === plan.ready && states.skip === plan.skipped && states.blocked === plan.blocked &&
    (!plan.can_execute || (states.ready && !states.blocked && identifiers.test(plan.plan_id) && plan.disclosure.length));
}

if (!$("#desk-style")) {
  const style = document.createElement("link");
  style.id = "desk-style";
  style.rel = "stylesheet";
  style.href = "static/workspace.css";
  await new Promise((resolve, reject) => {
    style.onload = resolve;
    style.onerror = () => { style.remove(); reject(new Error()); };
    document.head.append(style);
  });
}

export function createWorkspace({node, icon, stamp, instant, names, request, updateGaps, fallback}) {
  const shell = $("#desk-shell").content.cloneNode(true);
  const nav = shell.querySelector("#desk-nav"), desk = shell.querySelector("#desk"), panel = shell.querySelector("dialog");
  $("#mode").before(nav);
  $("#message").after(desk);
  document.body.append(panel);
  const head = $("#desk-title"), body = $("#desk-body"), actions = $("#desk-actions");
  const list = $("#desk-tasks"), records = $("#desk-records"), source = $("#desk-source");
  const search = $("#desk-query"), category = $("#desk-category"), project = $("#desk-project");
  const country = $("#desk-country"), status = $("#desk-status");
  const title = $("#desk-count"), coverage = $("#desk-coverage"), summary = $("#desk-results");
  const gapInfo = $("#gap-toggle small"), legacyGapInfo = gapInfo.textContent;
  const manual = $("#desk-start"), again = $("#desk-new"), metrics = $("#desk-metrics");
  const filterNames = [search, category, project, country, source, status];
  let view = "tasks", table, available = false, disposed = false;
  let generation = 0, modal = 0, historyVersion = 0, activeRun = "", shownRun = "";
  let pendingTimer, expiresTimer, lastRun, cancelling = false, runs = [];
  const tasks = new Map();

  function button(label, onClick, style = "") {
    const btn = node("button", style, label);
    btn.type = "button";
    btn.onclick = onClick;
    return btn;
  }

  function badge(label) {
    const tone = /仍在运行|运行中|执行中|已排队|等待中/.test(label) ? "blue" :
      /失败|中断|异常|受阻/.test(label) ? "bad" :
      /缺口|待核实|待生成|未通过|等待重试|待复核|部分|未知/.test(label) ? "warn" :
      /^(完整|成功|唤醒成功|已更新|已启用|待补拉|已补齐)$/.test(label) ? "ok" : "";
    return node("span", "desk-badge " + tone, label);
  }

  function prompt(text) {
    return node("p", "desk-notice", text);
  }

  function suspend() {
    generation++;
    available = false;
    manual.disabled = again.disabled = true;
    gapInfo.textContent = legacyGapInfo;
    if (table) {
      summary.textContent = "需要刷新核实，暂时只读";
      renderList();
      updateGaps();
    }
    if (panel.open && !shownRun) panel.close();
  }

  function dispose() {
    disposed = true;
    generation++;
    historyVersion++;
    clearModal();
    if (panel.open) panel.close();
    tasks.clear();
    nav.remove();
    gapInfo.textContent = legacyGapInfo;
    desk.remove();
    panel.remove();
    delete document.body.dataset.desk;
    clearTimeout(pendingTimer);
  }

  function clearModal() {
    modal++;
    shownRun = "";
    cancelling = false;
    clearInterval(expiresTimer);
    actions.replaceChildren();
    body.replaceChildren();
    head.textContent = "";
  }

  function show(label, nodes, footer = []) {
    clearModal();
    head.textContent = label;
    body.append(...nodes);
    actions.append(...footer);
    if (!panel.open) panel.showModal();
    body.scrollTop = panel.scrollTop = 0;
    $("#desk-close-panel").focus({preventScroll: true});
    return modal;
  }

  function current(version) {
    return !disposed && panel.open && modal === version;
  }

  $("#desk-close-panel").onclick = () => panel.close();
  panel.onclose = () => {
    if (disposed || panel.open) return;
    clearModal();
    poll();
  };

  function switchView(next) {
    view = next;
    document.body.dataset.desk = view;
    for (const btn of nav.children) btn.setAttribute("aria-pressed", btn.value === view);
    desk.hidden = view === "ads";
    $("#desk-list-view").hidden = view !== "tasks";
    $("#desk-history").hidden = view !== "records";
    if (view === "records") loadHistory();
    else poll();
  }
  for (const btn of nav.children) btn.onclick = () => switchView(btn.value);
  switchView("tasks");

  function compatible(key) {
    const task = tasks.get(key);
    return available && task?.enabled === true && task.repair?.key === key &&
      task.countries.includes(task.repair.country) && Object.hasOwn(names, task.repair.country) ? task : null;
  }

  function target(task) {
    if (task.enabled !== true || !timed(task)) return null;
    const match = /^ads-(sp|sb)-morning$/.exec(task.key);
    if (!match) return compatible(task.key);
    for (const code of country.value ? [country.value] : ["US", "UK"]) {
      const picked = compatible("ads-" + match[1] + "-" + code.toLowerCase());
      if (picked) return picked;
    }
    return null;
  }

  function repairButton(task, style) {
    const picked = target(task);
    if (!picked) return null;
    const morning = picked !== task;
    return button(morning ? "分站补拉" : "补拉", () => {
      const latest = compatible(picked.key);
      if (latest) edit(latest, {morning});
    }, style);
  }

  function addRepair(container, gap, closePanel) {
    if (!Object.hasOwn(names, gap.country) || !["SP","SB"].includes(gap.product)) return;
    const key = "ads-" + gap.product.toLowerCase() + "-" + gap.country.toLowerCase();
    const task = compatible(key);
    const content = {"日报": "reports", "变更历史": "history"}[gap.stage];
    if (!task || !datePattern.test(gap.date) || gap.date > task.repair.latest ||
        !task.repair.contents.some(c => c.id === content)) return;
    container.append(button(closePanel ? "补拉" + gap.stage : "补拉", () => {
      const latest = compatible(key);
      if (!latest) return;
      closePanel?.close();
      edit(latest, {date: gap.date, content});
    }, "desk-repair-link"));
  }

  function taskRow(t) {
    const state = !timed(t) ? "按需" : t.enabled == null ? "待核实" : !t.enabled ? "已暂停" :
      t.execution === "空闲" ? "已启用" : t.execution === "待核实" ? "已启用 · 执行待核实" : t.execution;
    const info = node("div", "desk-task-title", button(t.title, () => taskDetail(t), "desk-anchor"),
      node("small", "desk-id", t.project_name, " · ", t.source));
    const schedule = node("div", "", node("span", "desk-rule", t.schedule), node("small", "", badge(state)));
    const result = family(t.key) === "weekly" && t.last_run ? "唤醒" + t.last_result : t.last_result;
    const last = node("div", "", badge(result), node("small", "", shortTime(t.last_run)));
    const data = node("div", "", badge(t.data_state), node("small", "", t.data_date || "—"));
    const retry = node("div", "desk-retry", node("span", "", t.retry_note), node("small", "", t.retry_policy));
    const enter = node("div", "desk-links", button("详情", () => taskDetail(t), "desk-detail"));
    const repair = repairButton(t, "desk-repair-link");
    if (repair) enter.append(repair);
    const row = node("div", "desk-grid desk-task", info, schedule, last, data, retry, enter);
    row.onclick = event => {
      if (!event.target.closest("button") && !window.getSelection()?.toString()) taskDetail(t);
    };
    row.dataset.task = t.key;
    for (const [index, column] of [schedule, last, data, retry].entries()) {
      column.dataset.label = ["执行计划", "上次执行", "最新数据", "重试情况"][index];
    }
    return row;
  }

  function shortTime(value) {
    const full = stamp(value);
    return full === "—" ? "—" : full.slice(5, 16);
  }

  function fields(entries) {
    return node("dl", "desk-fields", ...entries.flatMap(([label, value]) =>
      [node("dt", "", label), node("dd", "", value || "—")]));
  }

  function taskDetail(t) {
    const sites = t.focusSite ? "两站共用 · 当前数据为" + names[t.focusSite] :
      t.countries.map(code => names[code]).join("、") || "不限定";
    const action = repairButton(t, "desk-primary");
    const limitation = t.repair_note || (!timed(t) ? "按需服务不生成业务数据。" :
      t.enabled === false ? "任务已暂停，无法从此处启动或补拉。" :
      !available || t.enabled == null ? "任务状态待核实，暂时只读。" :
      !action ? "该任务没有可独立核验的补拉入口。" :
      t.key.endsWith("-morning") ? "分站补拉只处理对应日报和变更历史，不重发晨检通知。" : "");
    show(t.title, [
      node("p", "desk-context", t.project_name, " · ", sites, " · ", t.source, " · 北京时间"),
      node("h3", "", "任务内容"), node("p", "", t.content),
      fields([["登记名称", t.name], ["执行计划", t.schedule], ["计划状态", !timed(t) ? "按需" :
        t.enabled == null ? "待核实" : t.enabled ? "已启用" : "已暂停"], ["当前执行", badge(t.execution)],
        [family(t.key) === "weekly" ? "上次唤醒" : "上次执行", node("span", "", stamp(t.last_run), "  ", badge(t.last_result))],
        [family(t.key) === "weekly" ? "下次唤醒" : "下次计划", stamp(t.next_run)]]),
      node("h3", "", "最新数据", badge(t.data_state)), node("p", "", [t.data_date, t.data_note].filter(Boolean).join(" · ")),
      node("h3", "", "重试情况"), node("p", "", t.retry_policy), node("p", "", t.retry_note),
      node("h3", "", "执行日志", node("small", "", t.logs.length + " 条 · 北京时间")),
      t.logs.length ? node("ol", "desk-log", ...t.logs.map(entry => node("li", "",
        node("div", "", node("time", "", stamp(entry.at)), entry.source, badge(entry.result)),
        node("p", "", entry.note)))) : node("p", "desk-context", "暂无可核实的执行日志。"),
    ], [...(limitation ? [node("small", "", limitation)] : []), ...(action ? [action] : [])]);
  }

  coverage.onclick = () => {
    if (!table) return;
    show("数据来源", [node("p", "desk-context", "北京时间 · " + stamp(table.as_of)),
      ...table.sources.flatMap(item => [node("h3", "", item.name, badge(item.available ? "已核对" : "待核实")),
        node("p", "", item.note)])]);
  };

  // During a rolling update a running Portal may only supply the joint receipt.
  // Use its fixed, redacted format for display only. Never infer a repair scope from notes.
  function legacyMorning(t, site) {
    const logs = t.logs.filter(line => line.source === "Windows" ||
      (line.source === "晨检" && line.note.startsWith("投递")) ||
      (["晨检", "历史晨检"].includes(line.source) && line.note.startsWith(site + " ")));
    const unknown = {logs, data_state: "待核实", data_date: "", data_note: "单站结果待核实，请查看广告批次。"};
    const match = /^计划日 (\d{4}-\d\d-\d\d)，D-1 (\d{4}-\d\d-\d\d)、D-8 (\d{4}-\d\d-\d\d)。晨检 US (\S+)、UK (\S+)。$/.exec(t.data_note);
    if (!match || !Number.isFinite(Date.parse(match[1])) || shift(match[1], 0) !== match[1] ||
        shift(match[1], -1) !== match[2] || shift(match[1], -8) !== match[3]) return unknown;
    const outcome = match[site === "US" ? 4 : 5];
    if (!["有缺口", "完整", "已补齐", "已跳过", "未触发", "待核实"].includes(outcome)) return unknown;
    const days = logs.filter(line => line.source === "晨检" && line.note.startsWith(site + " "));
    const first = days.find(line => line.note.startsWith(site + " D-1 " + match[2] + "，"));
    const eighth = days.find(line => line.note.startsWith(site + " D-8 " + match[3] + "，"));
    const pair = first && eighth && days.length === 2 && first.at === eighth.at;
    const good = pair && days.every(day => ["完整", "已补齐"].includes(day.result));
    const state = outcome === "有缺口" ? outcome : good && ["完整", "已补齐"].includes(outcome) ? "完整" : "待核实";
    const checked = state !== "待核实" || ["未触发", "已跳过"].includes(outcome) ? outcome : "待核实";
    return {logs, data_state: state, data_date: first || eighth ? match[2] : "",
      data_note: "计划日 " + match[1] + "，D-1 " + match[2] + "、D-8 " + match[3] + "。晨检 " + site + " " + checked + "。"};
  }

  function focusCountry(t) {
    const site = country.value;
    if (!site || !/^ads-(sp|sb)-morning$/.test(t.key)) return t;
    const info = t.site_data === undefined ? legacyMorning(t, site) : t.site_data?.[site];
    return {...t, focusSite: site, data_state: info?.data_state ?? "待核实", data_date: info?.data_date ?? "",
      data_note: info?.data_note ?? "单站结果待核实，请查看广告批次。", logs: info?.logs ?? []};
  }

  function inScope(t) {
    const normalize = text => text.toLowerCase().replace(/\s+/g, "");
    const query = normalize(search.value);
    return (!category.value || t.category === category.value) &&
      (!project.value || t.project === project.value) && (!country.value || t.countries.includes(country.value)) &&
      (!source.value || t.source === source.value) &&
      (!query || [t.title, t.name, t.content, t.category, t.project_name, t.project, t.source, t.key, ...t.countries]
        .some(field => normalize(field).includes(query)));
  }

  function matchesStatus(t) {
    return !status.value || statuses.find(([k]) => k === status.value)[1](t);
  }

  function renderList() {
    if (!table) return;
    const scoped = table.tasks.filter(inScope).map(focusCountry);
    const filtered = scoped.filter(matchesStatus);
    manual.disabled = !filtered.some(target);
    manual.title = manual.disabled ? "当前范围没有可补拉任务" : "从筛选范围内选择补拉任务";
    for (const card of metrics.children) {
      card.setAttribute("aria-pressed", status.value === card.value);
      const [, filter] = statuses.find(([label]) => label === card.value);
      card.querySelector("b").textContent = scoped.filter(filter).length;
    }
    $("#desk-reset").disabled = !filterNames.some(f => f.value.length);
    if (available) summary.textContent = "显示 " + filtered.length + " / " + tasks.size + " 项";
    const groups = [];
    const byCategory = new Map();
    for (const t of filtered) {
      if (!byCategory.has(t.category)) byCategory.set(t.category, []);
      byCategory.get(t.category).push(t);
    }
    for (const [label, rows] of byCategory) {
      const title = node("h3", "desk-group-title", label, node("span", "", rows.length));
      const columns = node("div", "desk-grid desk-columns", title,
        ...["执行计划", "上次执行", "最新数据", "重试情况", "操作"].map(s => node("span", "", s)));
      groups.push(node("section", "desk-category", columns, ...rows.map(taskRow)));
    }
    list.replaceChildren(...(groups.length ? groups : [node("p", "desk-empty",
      tasks.size ? "没有符合条件的任务，请修改筛选条件。" : "未读取到任务，请核对数据来源。")]));
  }

  search.oninput = renderList;
  for (const select of [category, project, country, source, status]) select.onchange = renderList;
  $("#desk-reset").onclick = () => {
    for (const filter of filterNames) filter.value = "";
    renderList();
  };
  options(status, [["", "全部状态"], ...statuses.map(([s]) => [s, s])]);

  function renderTable(data) {
    data.tasks.sort((a, b) => rank(categories, a.category) - rank(categories, b.category) ||
      rank(priorities, a.key) - rank(priorities, b.key) || a.key.localeCompare(b.key));
    table = data;
    tasks.clear();
    for (const t of table.tasks) tasks.set(t.key, t);
    const distinct = (key, label = key) => [...new Map(table.tasks.map(t => [t[key], t[label]]))];
    const totals = distinct("source").map(([id]) =>
      (id === "Windows" ? "Windows 定时" : id) + " " + table.tasks.filter(t => t.source === id && timed(t)).length);
    title.textContent = tasks.size + " 项";
    $("#desk-sources").textContent = totals.join(" · ") + " · 按需 " + table.tasks.filter(t => !timed(t)).length;
    $("#desk-time").textContent = "更新于 " + stamp(table.as_of) + " · 北京时间";
    coverage.classList.toggle("limited", data.sources.some(s => !s.available));
    options(category, [["", "全部分类"], ...distinct("category")]);
    options(project, [["", "全部项目"], ...distinct("project", "project_name")]);
    options(source, [["", "全部来源"], ...distinct("source")]);
    metrics.replaceChildren(...statuses.slice(0, 5).map(([label, , symbol]) => {
      const metric = button(node("span", "", icon(symbol)), () => {
        status.value = status.value === label ? "" : label;
        renderList();
      }, "desk-metric");
      metric.value = label;
      metric.append(node("span", "", label, node("b", "")));
      return metric;
    }));
    available = true;
    again.disabled = !table.tasks.some(t => compatible(t.key));
    gapInfo.textContent = table.tasks.some(t => /^ads-(sp|sb)-(us|uk)$/.test(t.key) && compatible(t.key))
      ? "近 90 个计划日 · 按业务日补拉" : legacyGapInfo;
    renderList();
    updateGaps();
  }

  manual.onclick = () => {
    const row = table.tasks.find(t => inScope(t) && matchesStatus(focusCountry(t)) && target(t));
    if (row) edit(target(row), {morning: row.key.endsWith("-morning")});
  };
  again.onclick = () => {
    const row = table.tasks.find(t => compatible(t.key));
    if (row) edit(row);
  };

  async function update() {
    const version = ++generation;
    if (!table) summary.textContent = "正在汇总任务…";
    try {
      const data = await request("workspace");
      if (version !== generation || disposed) return;
      if (!Array.isArray(data?.tasks) || !Array.isArray(data.sources) ||
          new Set(data.tasks.map(t => t.key)).size !== data.tasks.length) throw new Error();
      renderTable(data);
    } catch (error) {
      if (version !== generation || disposed) return;
      if (error.status === 404) return fallback();
      suspend();
      summary.textContent = "任务信息读取失败，请刷新重试。";
    }
    if (!disposed && (view === "records" || shownRun)) loadHistory();
  }

  function field(label, control) {
    control.setAttribute("aria-label", label);
    return node("label", "desk-field", node("span", "", label), control);
  }

  function edit(task, {date, content, morning} = {}) {
    const spec = task.repair;
    const grouped = new Map();
    for (const row of tasks.values()) {
      if (!compatible(row.key)) continue;
      const key = family(row.key);
      if (!grouped.has(key)) grouped.set(key, []);
      grouped.get(key).push(row);
    }
    const key = family(task.key);
    const jobs = node("select", ""), site = node("select", "");
    options(jobs, [...grouped].map(([id, rows]) => [id, familyNames[id] || rows[0].title]), key);
    const sites = grouped.get(key);
    if (!sites?.length) return;
    options(site, sites.map(t => [t.repair.country, names[t.repair.country]]), spec.country);
    jobs.onchange = () => {
      const familyRows = grouped.get(jobs.value);
      edit(familyRows.find(t => t.repair.country === site.value) || familyRows[0]);
    };
    site.onchange = () => edit(sites.find(t => t.repair.country === site.value), {morning});
    const section = node("div", "desk-inputs",
      node("div", "desk-pair", field("补拉任务", jobs), field("补拉站点", site)));
    if (morning) section.append(prompt("仅补拉所选站点的数据，不重发晨检通知。"));
    section.append(node("p", "desk-context", spec.description));
    const dates = dateFields(spec, section, date || spec.latest);
    const choices = node("div", "desk-checks");
    for (const entry of spec.contents) {
      const input = node("input", "");
      input.type = "checkbox";
      input.value = entry.id;
      input.checked = (content || spec.contents[0].id) === entry.id;
      choices.append(node("label", "", input, entry.label));
    }
    section.append(node("h3", "", "补拉内容"), choices);
    const budget = node("input", "");
    if (spec.budget) {
      Object.assign(budget, {type: "number", min: "1", max: "5000", step: "1", placeholder: "1 至 5000"});
      section.append(field("积分上限", budget));
    }
    const alert = node("p", "desk-error");
    alert.setAttribute("role", "status");
    const submit = button("预览补拉", preview, "desk-primary");
    const hint = node("small", "", "只检查缺失内容，确认前不会执行。");
    const nodes = [section, alert];
    let version;
    function reopen() {
      section.inert = submit.disabled = false;
      alert.textContent = "";
      version = show("手动补拉", nodes, [hint, submit]);
    }
    async function preview() {
      if (submit.disabled || !current(version)) return;
      const parts = [...choices.querySelectorAll(":checked")].map(el => el.value).sort();
      const error = message => { alert.textContent = message; };
      const scope = dates();
      if (typeof scope === "string") return error(scope);
      if (!parts.length) return error("请至少选择一项补拉内容。");
      if (spec.budget && (!/^\d+$/.test(budget.value) || budget.valueAsNumber < 1 || budget.valueAsNumber > 5000)) {
        return error("请输入 1 至 5000 的整数作为积分上限。");
      }
      if (!compatible(task.key)) return error("任务信息已变化，请刷新后重新选择。");
      const selection = {key: spec.key, country: spec.country, dates: scope, contents: parts,
        budget: spec.budget ? budget.valueAsNumber : 0};
      alert.textContent = "";
      section.inert = submit.disabled = true;
      submit.textContent = "核对中…";
      try {
        const result = await request("repairs/preview", selection);
        if (!current(version)) return;
        if (!validPreview(result, selection)) return error("预览与选择范围不一致，请重新核对。");
        review(task, result, reopen);
      } catch (e) {
        if (current(version)) error(e.detail || "预览失败，请核对数据来源后重试。");
      } finally {
        section.inert = submit.disabled = false;
        submit.textContent = "预览补拉";
      }
    }
    reopen();
  }

  function dateFields(spec, section, initial) {
    const week = spec.kind === "weeks";
    if (!week && spec.kind !== "days") {
      if (spec.latest) {
        const label = spec.kind === "today" ? "今天的快照" : "本周范围";
        section.append(fields([[label, period(spec.kind, spec.latest)]]));
      }
      return () => spec.kind === "today" ? [spec.latest] : [];
    }
    const inputZone = {"America/Los_Angeles": "美国太平洋时间", "Europe/London": "英国当地时间",
      UTC: "UTC", "Asia/Shanghai": "北京时间"}[spec.timezone] || spec.timezone;
    const modes = week ? ["单周", "连续周", "指定周"] : ["单日", "连续日期", "指定日期"];
    const buttons = node("div", "desk-modes"), calendar = node("div", "desk-calendar");
    const limit = week ? "最多 " + spec.max_count + " 周" : "跨度最多 " + spec.max_count + " 天";
    section.append(node("h3", "", week ? "报告周" : "业务日期",
      node("small", "", inputZone + " · " + limit)), buttons, calendar);
    const inputs = [];
    let mode = 0;
    const step = week ? 7 : 1;
    function add(label, value) {
      const input = node("input", "");
      Object.assign(input, {type: "date", max: spec.latest, value, required: true});
      inputs.push(input);
      return field(label, input);
    }
    function draw(index, values = [inputs[0]?.value || initial]) {
      mode = index;
      inputs.length = 0;
      for (const [i, btn] of [...buttons.children].entries()) btn.setAttribute("aria-pressed", index === i);
      calendar.replaceChildren();
      if (index === 0) calendar.append(add(week ? "周一日期" : "业务日期", values[0]));
      if (index === 1) calendar.append(node("div", "desk-pair", add("开始日期", values[0]), add("结束日期", values[0])));
      if (index === 2) {
        for (const [i, value] of values.entries()) {
          const dateField = add((week ? "周一 " : "日期 ") + (i + 1), value);
          if (values.length > 1) {
            const remove = button(icon("desk-close"), () => draw(2, inputs.filter((_, j) => j !== i).map(input => input.value)));
            remove.setAttribute("aria-label", "移除第 " + (i + 1) + " 项");
            dateField.append(remove);
          }
          calendar.append(dateField);
        }
        if (values.length < spec.max_count) {
          calendar.append(button(week ? "添加周" : "添加日期", () => {
            draw(2, [...inputs.map(input => input.value), ""]);
            inputs.at(-1).focus();
          }, "desk-add"));
        }
      }
      calendar.classList.toggle("desk-discrete", index === 2);
    }
    buttons.append(...modes.map((s, i) => button(s, () => { if (mode !== i) draw(i); })));
    draw(0);
    return () => {
      const dates = inputs.map(i => i.value);
      if (dates.some(d => !datePattern.test(d) || d > spec.latest)) return "请选择不晚于 " + spec.latest + " 的有效日期。";
      if (week && dates.some(d => new Date(d).getUTCDay() !== 1)) return "请选择已结束周的周一。";
      if (mode === 1 && dates[0] > dates[1]) return "结束日期不能早于开始日期。";
      if (mode === 2 && new Set(dates).size !== dates.length) return "日期重复，请只保留一项。";
      dates.sort();
      const span = (Date.parse(dates.at(-1)) - Date.parse(dates[0])) / dayMs / step + 1;
      if ((mode === 1 || !week) && span > spec.max_count) return limit + "，请选择更短的范围。";
      return mode === 1 ? Array.from({length: span}, (_, i) => shift(dates[0], step * i)) : dates;
    };
  }

  function scopeTitle(task, selection) {
    const label = familyNames[family(selection.key)] ?? task?.title ?? selection.key;
    return label + " · " + names[selection.country] + (selection.budget ? " · 最多 " + selection.budget + " 积分" : "");
  }

  function contentLabel(task, id) {
    return task?.repair?.contents.find(c => c.id === id)?.label || id;
  }

  function steps(task, items) {
    return node("ol", "desk-steps", ...items.map(item =>
      node("li", "", node("div", "", node("b", "", period(task?.repair?.kind, item.date)),
        contentLabel(task, item.content), badge(phases[item.state] ?? "待核实")), node("p", "", item.note))));
  }

  function disclosure(lines) {
    return node("ul", "desk-disclosure", ...lines.map(line => node("li", "", line)));
  }

  function review(task, plan, reopen) {
    const {selection} = plan;
    const adjust = button("调整范围", reopen);
    const nodes = [
      node("h3", "", scopeTitle(task, selection)),
      node("div", "desk-totals", ...[["待补拉", plan.ready], ["跳过", plan.skipped], ["受阻", plan.blocked]]
        .map(([label, amount]) => node("span", "", label, node("b", "", amount)))),
      steps(task, plan.items),
    ];
    if (plan.disclosure.length) nodes.push(node("h3", "", "执行影响"), disclosure(plan.disclosure));
    if (!plan.can_execute || !available) {
      nodes.push(prompt(plan.reason || "当前不能执行，请重新核对。"));
      show("补拉预览", nodes, [adjust]);
      return;
    }
    const deadline = instant(plan.expires_at);
    const input = node("input", "");
    Object.assign(input, {type: "text", placeholder: "Confirm", autocomplete: "off", spellcheck: false});
    const verify = node("div", "desk-confirm", node("p", "", "核对范围和执行影响后，请输入 ", node("b", "", "Confirm"),
      "。"), field("确认文本", input), node("small", "", "预览有效至 " + stamp(plan.expires_at) + " · 北京时间"));
    const alert = node("p", "desk-error");
    alert.setAttribute("role", "status");
    const submit = button("确认执行", confirm, "desk-primary");
    submit.disabled = true;
    const version = show("补拉预览", [...nodes, verify, alert], [adjust, submit]);
    function check() {
      if (!current(version)) return;
      if (!Number.isFinite(deadline) || Date.now() >= deadline || !compatible(task.key)) {
        clearInterval(expiresTimer);
        alert.textContent = "预览已过期或现场已变化，请重新预览。";
        verify.remove();
        submit.remove();
        return false;
      }
      submit.disabled = input.value !== "Confirm";
      return !submit.disabled;
    }
    input.oninput = check;
    expiresTimer = setInterval(check, 1000);
    check();

    async function confirm() {
      if (submit.disabled || !check()) return;
      clearInterval(expiresTimer);
      input.disabled = adjust.disabled = submit.disabled = true;
      submit.textContent = "正在提交…";
      try {
        const run = await request("repairs/confirm", {plan_id: plan.plan_id, confirmation: input.value});
        if (disposed) return;
        if (!identifiers.test(run?.run_id) || !selectionMatches(run.selection, selection)) throw new Error();
        acceptRun(run);
        if (current(version)) runDetail(run);
      } catch (e) {
        if (!current(version)) return;
        verify.remove();
        alert.textContent = e.detail || "未确认执行结果，请先检查补拉记录，避免重复操作。";
        const openRecords = button("查看记录", () => {
          panel.close();
          switchView("records");
        });
        adjust.disabled = false;
        actions.replaceChildren(...([409, 422].includes(e.status) ? [adjust] : []), openRecords);
      }
    }
  }

  function poll() {
    clearTimeout(pendingTimer);
    if (!disposed && activeRun && (view === "records" || shownRun === activeRun)) {
      pendingTimer = setTimeout(() => {
        if (!document.hidden) loadHistory();
        else poll();
      }, 5000);
    }
  }

  function acceptRun(run) {
    historyVersion++;
    activeRun = pending(run) ? run.run_id : "";
    runs = [run, ...runs.filter(other => other.run_id !== run.run_id)].slice(0, 30);
    if (view === "records") renderRecords();
    poll();
  }

  function progress(run) {
    const complete = run.items.filter(i => ["skipped", "skip", "succeeded"].includes(i.state)).length;
    return "完成或跳过 " + complete + " / " + run.items.length;
  }

  function renderRecords() {
    if (!runs.length) {
      records.replaceChildren(node("p", "desk-empty", "暂无手动补拉记录。"));
      return;
    }
    records.replaceChildren(...runs.map(run => {
      const task = tasks.get(run.key);
      const scope = scopeTitle(task, run.selection);
      const dates = run.selection.dates;
      const when = dates.length > 1 ? dates.length + (task?.repair?.kind === "weeks" ? " 周" : " 个日期") :
        period(task?.repair?.kind, dates[0]);
      return node("div", "desk-record", node("div", "", node("b", "", scope),
        node("small", "", when + " · " + run.selection.contents.map(c => contentLabel(task, c)).join("、"))),
        node("div", "", badge(phases[run.status] ?? "待核实"), node("small", "", progress(run))),
        node("div", "", stamp(run.created_at), node("small", "", pending(run) && run.cancel_requested ? "已申请取消" : run.note)),
        button("详情", () => runDetail(run), "desk-detail"));
    }));
  }

  async function loadHistory() {
    const revision = ++historyVersion;
    if (!runs.length) records.textContent = "正在查询补拉记录…";
    try {
      const result = await request("repairs");
      if (disposed || revision !== historyVersion) return;
      runs = result.runs;
      activeRun = result.active;
      renderRecords();
      const open = runs.find(run => run.run_id === shownRun);
      if (open && panel.open && !cancelling && JSON.stringify(open) !== JSON.stringify(lastRun)) {
        runDetail(open, true);
      }
    } catch {
      if (disposed || revision !== historyVersion) return;
      records.replaceChildren(prompt("补拉记录读取失败，请刷新核实。"));
      if (shownRun && panel.open && !$("#desk-history-error")) {
        const warning = prompt("进度读取失败，请通过补拉记录核实。");
        warning.id = "desk-history-error";
        body.prepend(warning);
      }
    } finally {
      if (!disposed && revision === historyVersion) poll();
    }
  }

  function runDetail(run, updating = false) {
    const task = tasks.get(run.key);
    const scroll = body.scrollTop;
    const controls = [];
    const contents = [
      node("h3", "", scopeTitle(task, run.selection), badge(phases[run.status] ?? "待核实")),
      node("p", "", run.note),
      fields([["作业编号", run.run_id], ["创建时间", stamp(run.created_at) + " 北京时间"],
        ["最近更新", stamp(run.updated_at) + " 北京时间"]]),
      node("h3", "", "执行明细", node("small", "", progress(run))), steps(task, run.items),
    ];
    if (run.disclosure?.length) contents.push(node("details", "desk-impact",
      node("summary", "", "查看执行影响"), disclosure(run.disclosure)));
    if (pending(run)) {
      if (run.cancel_requested) controls.push(node("p", "desk-context", "已申请取消。正在执行的内容将完成后停止。"));
      else if (run.can_cancel !== true) controls.push(node("small", "", "可查看进度，请回到发起补拉的原登录会话取消。"));
      else controls.push(node("small", "", "进度每 5 秒更新"), button("取消剩余", () => {
        cancelling = true;
        const confirm = button("确认取消", cancel, "bad");
        actions.replaceChildren(node("small", "", "只取消未开始的内容，已执行的操作保留。"),
          button("返回", () => { runDetail(run); loadHistory(); }), confirm);
        async function cancel() {
          if (!current(version) || confirm.disabled) return;
          for (const b of actions.querySelectorAll("button")) b.disabled = true;
          try {
            const record = await request("repairs/cancel", {run_id: run.run_id});
            if (disposed) return;
            if (record.run_id !== run.run_id) throw new Error();
            acceptRun(record);
            if (current(version)) runDetail(record);
          } catch (e) {
            if (!current(version)) return;
            cancelling = false;
            actions.replaceChildren(prompt(e.detail || "未能核实取消结果，请查看补拉记录。"));
            loadHistory();
          }
        }
      }));
    }
    const version = show("补拉详情", contents, controls);
    shownRun = run.run_id;
    lastRun = run;
    if (updating) body.scrollTop = scroll;
    poll();
  }

  return {update, suspend, dispose, addRepair};
}
