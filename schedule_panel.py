"""Compact, read-only task inventory beside the portal's existing modules."""

SCHEDULE_CSS = r"""<style>
.portal-layout { display: grid; grid-template-columns: 300px minmax(0, 1fr); gap: 28px; max-width: 1480px; margin: 0 auto; padding: 32px 24px 64px; align-items: start; }
.tool-modules { min-width: 0; }
.tool-modules .hero { padding: 20px 0 36px; }
.tool-modules .grid { max-width: none; padding: 0; }
.schedule-sidebar { min-width: 0; padding: 16px 24px 16px 0; border-right: 1px solid var(--soft-border); position: sticky; top: 88px; max-height: calc(100dvh - 112px); overflow-y: auto; scrollbar-width: thin; }
.schedule-heading { display: flex; align-items: center; justify-content: space-between; gap: 12px; }
.schedule-heading h2 { font-size: 16px; line-height: 1.5; color: var(--heading); }
.schedule-heading-actions { display: flex; flex: 0 0 auto; align-items: center; gap: 8px; }
.schedule-refresh, .schedule-toggle { width: 34px; height: 34px; flex: 0 0 34px; display: grid; place-items: center; padding: 0; border: 1px solid var(--soft-border); border-radius: 6px; background: transparent; color: var(--muted); cursor: pointer; }
.schedule-refresh svg, .schedule-toggle svg { width: 16px; height: 16px; }
.schedule-refresh:hover, .schedule-toggle:hover { background: var(--hover-bg); color: var(--heading); }
.schedule-refresh:disabled { opacity: .5; cursor: wait; }
.schedule-refresh:focus-visible, .schedule-toggle:focus-visible, .schedule-sidebar summary:focus-visible { outline: 2px solid var(--blue); outline-offset: 3px; }
.schedule-expand-icon { display: none; }
.portal-layout[data-schedules-collapsed="true"] { grid-template-columns: 52px minmax(0, 1fr); }
.portal-layout[data-schedules-collapsed="true"] .schedule-sidebar { padding: 16px 0; overflow: visible; }
.portal-layout[data-schedules-collapsed="true"] .schedule-heading { justify-content: center; }
.portal-layout[data-schedules-collapsed="true"] .schedule-heading h2,
.portal-layout[data-schedules-collapsed="true"] .schedule-refresh,
.portal-layout[data-schedules-collapsed="true"] .schedule-collapse-icon { display: none; }
.portal-layout[data-schedules-collapsed="true"] .schedule-expand-icon { display: block; }
.schedule-source, .schedule-updated { font-size: 11px; line-height: 1.6; color: var(--subtle); overflow-wrap: anywhere; }
.schedule-message { font-size: 12px; line-height: 1.6; margin-top: 12px; color: var(--muted); }
.schedule-message[data-kind="error"] { color: var(--red); }
.schedule-message[data-kind="warning"] { color: var(--gold); }
.schedule-message[hidden] { display: none; }
.schedule-summary { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 16px 12px; padding: 20px 0; border-bottom: 1px solid var(--soft-border); }
.schedule-summary div { display: flex; flex-direction: column-reverse; gap: 4px; min-width: 0; }
.schedule-summary dt { font-size: 11px; color: var(--muted); }
.schedule-summary dd { font-size: 20px; line-height: 1.2; font-weight: 600; font-variant-numeric: tabular-nums; color: var(--heading); }
.schedule-summary [data-schedule-metric="failed"] { color: var(--red); }
.schedule-summary [data-schedule-metric="interrupted"] { color: var(--gold); }
.schedule-sidebar summary { cursor: pointer; color: var(--text); font-size: 12px; line-height: 1.6; overflow-wrap: anywhere; }
.schedule-list-disclosure > summary { padding: 16px 0 8px; font-weight: 600; }
.schedule-group { border-bottom: 1px solid var(--soft-border); }
.schedule-group > summary { padding: 12px 0; }
.schedule-group-count { float: right; color: var(--subtle); padding-left: 8px; font-variant-numeric: tabular-nums; }
.schedule-tasks { list-style: none; margin: 0; padding: 0; }
.schedule-task { padding: 14px 0; border-top: 1px solid var(--soft-border); min-width: 0; }
.schedule-task-title { font-size: 12px; font-weight: 600; color: var(--heading); line-height: 1.6; overflow-wrap: anywhere; }
.schedule-task-name { margin-top: 3px; font-size: 11px; line-height: 1.6; color: var(--muted); overflow-wrap: anywhere; }
.schedule-task-state { display: flex; flex-wrap: wrap; align-items: baseline; gap: 4px 8px; font-size: 11px; line-height: 1.7; margin-top: 4px; color: var(--subtle); }
.schedule-task-state .task-enabled { color: var(--blue); }
.schedule-task-state .task-running { color: var(--success-border); }
.schedule-task-result { font-size: 11px; line-height: 1.7; margin-top: 6px; color: var(--muted); overflow-wrap: anywhere; }
.schedule-task-result[data-outcome="failed"] { color: var(--red); }
.schedule-task-result[data-outcome="interrupted"] { color: var(--gold); }
.schedule-task-result[data-outcome="running"] { color: var(--blue); }
.schedule-task-result code { font-size: 10px; font-variant-numeric: tabular-nums; }
.schedule-task-schedule { font-size: 11px; line-height: 1.7; margin-top: 5px; color: var(--muted); overflow-wrap: anywhere; }
.schedule-task-times { display: grid; grid-template-columns: auto minmax(0, 1fr); gap: 3px 8px; margin-top: 8px; font-size: 11px; line-height: 1.7; font-variant-numeric: tabular-nums; }
.schedule-task-times dt { color: var(--subtle); }
.schedule-task-times dd { color: var(--muted); margin: 0; overflow-wrap: anywhere; }
.schedule-empty { padding: 8px 0 16px; font-size: 12px; line-height: 1.6; color: var(--subtle); }
.schedule-updated { margin-top: 16px; }
@media (max-width: 1200px) {
  .portal-layout { grid-template-columns: 276px minmax(0, 1fr); gap: 24px; }
  .tool-modules .grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
@media (max-width: 960px) {
  .portal-layout { grid-template-columns: minmax(0, 1fr); gap: 12px; padding-top: 20px; }
  .portal-layout[data-schedules-collapsed="true"] { grid-template-columns: minmax(0, 1fr); }
  .portal-layout[data-schedules-collapsed="true"] .schedule-sidebar { padding: 0 0 12px; }
  .portal-layout[data-schedules-collapsed="true"] .schedule-heading { justify-content: space-between; }
  .portal-layout[data-schedules-collapsed="true"] .schedule-heading h2 { display: block; }
  .schedule-sidebar { position: static; max-height: none; overflow: visible; border-right: 0; border-bottom: 1px solid var(--soft-border); padding: 0 0 20px; }
  .schedule-summary { grid-template-columns: repeat(6, minmax(0, 1fr)); gap: 12px; padding: 16px 0; }
}
@media (max-width: 540px) {
  .tool-modules .grid { grid-template-columns: minmax(0, 1fr); }
  .schedule-summary { grid-template-columns: repeat(3, minmax(0, 1fr)); }
  .schedule-heading h2 { font-size: 15px; }
}
</style>"""

SCHEDULE_HTML = r"""<aside class="schedule-sidebar" aria-labelledby="schedule-title">
  <div class="schedule-heading">
    <h2 id="schedule-title">计划任务</h2>
    <div class="schedule-heading-actions">
    <button type="button" class="schedule-refresh" id="schedule-refresh" title="刷新计划任务统计" aria-label="刷新计划任务统计">
      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M21 12a9 9 0 1 1-9-9c2.52 0 4.93 1 6.74 2.74L21 8"/><path d="M21 3v5h-5"/></svg>
    </button>
    <button type="button" class="schedule-toggle" id="schedule-toggle" title="收起计划任务" aria-label="收起计划任务" aria-expanded="true" aria-controls="schedule-body">
      <!-- Lucide panel-left-close / panel-left-open, ISC license. -->
      <svg class="schedule-collapse-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect width="18" height="18" x="3" y="3" rx="2"/><path d="M9 3v18"/><path d="m16 15-3-3 3-3"/></svg>
      <svg class="schedule-expand-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect width="18" height="18" x="3" y="3" rx="2"/><path d="M9 3v18"/><path d="m14 9 3 3-3 3"/></svg>
    </button>
    </div>
  </div>
  <div id="schedule-body">
  <div id="backfill-notice" class="schedule-message" role="status" hidden></div>
  <p class="schedule-source" id="schedule-source">Windows 计划任务</p>
  <p class="schedule-message" id="schedule-message" role="status" aria-live="polite">读取中</p>
  <dl class="schedule-summary" aria-label="计划任务统计">
    <div><dt>任务总数</dt><dd data-schedule-metric="total">--</dd></div>
    <div><dt>已启用</dt><dd data-schedule-metric="enabled">--</dd></div>
    <div><dt>已禁用</dt><dd data-schedule-metric="disabled">--</dd></div>
    <div><dt>运行中</dt><dd data-schedule-metric="running">--</dd></div>
    <div><dt>上次失败</dt><dd data-schedule-metric="failed">--</dd></div>
    <div><dt>上次中断</dt><dd data-schedule-metric="interrupted">--</dd></div>
  </dl>
  <details class="schedule-list-disclosure" id="schedule-list-disclosure" open>
    <summary>按项目查看</summary>
    <div id="schedule-groups"></div>
  </details>
  <p class="schedule-updated" id="schedule-updated">尚未读取</p>
  </div>
</aside>"""

SCHEDULE_SCRIPT = r"""
let scheduleRefreshing = false;
let scheduleInitialized = false;
const scheduleGroups = document.getElementById('schedule-groups');
const scheduleDisclosure = document.getElementById('schedule-list-disclosure');
const scheduleMedia = matchMedia('(max-width: 960px)');
function adaptSchedulePanel() { scheduleDisclosure.open = !scheduleMedia.matches; }
adaptSchedulePanel();
scheduleMedia.addEventListener('change', adaptSchedulePanel);

const scheduleCollapseKey = 'amazon-portal-schedules-collapsed';
const scheduleLayout = document.querySelector('.portal-layout');
const scheduleToggle = document.getElementById('schedule-toggle');
function setScheduleCollapsed(collapsed, persist = false) {
  scheduleLayout.dataset.schedulesCollapsed = String(collapsed);
  document.getElementById('schedule-body').hidden = collapsed;
  scheduleToggle.setAttribute('aria-expanded', String(!collapsed));
  const label = collapsed ? '展开计划任务' : '收起计划任务';
  scheduleToggle.setAttribute('aria-label', label);
  scheduleToggle.title = label;
  if (persist) {
    try { localStorage.setItem(scheduleCollapseKey, String(collapsed)); } catch (_) {}
  }
}
function restoreScheduleCollapsed() {
  let collapsed = false;
  try { collapsed = localStorage.getItem(scheduleCollapseKey) === 'true'; } catch (_) {}
  setScheduleCollapsed(collapsed);
}
restoreScheduleCollapsed();
scheduleToggle.addEventListener('click', () => setScheduleCollapsed(scheduleLayout.dataset.schedulesCollapsed !== 'true', true));
window.addEventListener('storage', event => {
  if (event.key === scheduleCollapseKey || event.key === null) restoreScheduleCollapsed();
});

function scheduleElement(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined && text !== null) node.textContent = String(text);
  return node;
}

function scheduleDate(value) {
  if (!value) return null;
  const date = new Date(value);
  if (!Number.isFinite(date.getTime())) return null;
  return new Intl.DateTimeFormat('zh-CN', {timeZone: 'Asia/Shanghai', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false}).format(date);
}

function renderScheduleTask(task) {
  const row = scheduleElement('li', 'schedule-task');
  row.dataset.taskId = task.id;
  const purpose = task.purpose && task.purpose !== '其他任务' ? task.purpose : '';
  const label = [task.product, task.country, purpose || task.name].filter(Boolean).join(' · ');
  const title = scheduleElement('h3', 'schedule-task-title', label || task.name);
  title.title = task.id;
  row.append(title);
  appendBackfillAction(row, task);
  if (purpose && task.name && task.name !== purpose) {
    const name = scheduleElement('p', 'schedule-task-name', task.name);
    name.title = task.id;
    row.append(name);
  }
  const states = scheduleElement('div', 'schedule-task-state');
  states.append(scheduleElement('span', task.enabled ? 'task-enabled' : '', task.enabled ? '已启用' : '已禁用'));
  const runLabel = task.running ? '运行中' : task.state === 'Queued' ? '排队中' : task.state === 'Unknown' ? '状态未知' : '未运行';
  states.append(scheduleElement('span', task.running ? 'task-running' : '', runLabel));
  row.append(states);
  const labels = {success: '成功', failed: '失败', interrupted: '已中断', never: '尚未运行', running: '执行中', pending: '未完成', unknown: '未知'};
  const result = scheduleElement('p', 'schedule-task-result', '上次结果：' + (labels[task.last_outcome] || '未知'));
  result.dataset.outcome = task.last_outcome;
  if (task.last_code !== null && task.last_code !== undefined && !['never', 'unknown'].includes(task.last_outcome)) {
    result.append(scheduleElement('code', '', ' (' + task.last_code + ')'));
  }
  row.append(result);
  if (Array.isArray(task.stages)) {
    const stageNames = {'D-1': 'D-1 日报', 'D-8': 'D-8 回刷'};
    const stageStates = {success: '完成', partial: '部分完成', failed: '失败'};
    for (const stage of task.stages) {
      row.append(scheduleElement('p', 'schedule-task-result',
        stageNames[stage.role] + ' · ' + stage.date + '：' + stageStates[stage.status]));
    }
    if (!task.stages.length && task.last_run && !task.running) {
      row.append(scheduleElement('p', 'schedule-task-schedule', '本次无可核对的分项结果'));
    }
  }
  (task.schedule || []).forEach(rule => row.append(scheduleElement('p', 'schedule-task-schedule', rule)));
  if (task.retry_count > 0) {
    row.append(scheduleElement('p', 'schedule-task-schedule', '失败重试 ' + task.retry_count + ' 次' + (task.retry_interval ? '，间隔 ' + task.retry_interval : '')));
  }
  const times = scheduleElement('dl', 'schedule-task-times');
  times.append(scheduleElement('dt', '', '上次执行'), scheduleElement('dd', '', scheduleDate(task.last_run) || (task.info_available ? '尚无记录' : '读取失败')));
  const next = !task.enabled ? '已禁用' : task.running ? (scheduleDate(task.next_run) || '本次执行中') : scheduleDate(task.next_run) || (task.info_available ? '无计划时间' : '读取失败');
  times.append(scheduleElement('dt', '', '下次执行'), scheduleElement('dd', '', next));
  row.append(times);
  return row;
}

function renderSchedules(data) {
  const message = document.getElementById('schedule-message');
  const source = document.getElementById('schedule-source');
  source.textContent = data.platform === 'Windows' ? 'Windows · ' + (data.time_zone === 'China Standard Time' ? '北京时间' : data.time_zone || '系统时区') : data.platform || '系统计划任务';
  const available = data.available === true && data.summary && Array.isArray(data.groups);
  document.querySelectorAll('[data-schedule-metric]').forEach(node => {
    const value = available ? data.summary[node.dataset.scheduleMetric] : null;
    node.textContent = Number.isInteger(value) ? String(value) : '--';
  });
  if (!available) {
    message.textContent = data.error || '计划任务读取失败，请重试';
    message.dataset.kind = 'error';
    message.hidden = false;
    scheduleGroups.replaceChildren();
    document.getElementById('schedule-updated').textContent = '未取得有效统计';
    return;
  }
  message.hidden = !data.partial;
  message.dataset.kind = 'warning';
  message.textContent = data.partial ? '部分任务的执行记录读取失败' : '';
  const openGroups = new Set([...scheduleGroups.querySelectorAll('details[open]')].map(node => node.dataset.project));
  const fragment = document.createDocumentFragment();
  data.groups.forEach(group => {
    const details = scheduleElement('details', 'schedule-group');
    details.dataset.project = group.id;
    details.open = scheduleInitialized ? openGroups.has(group.id) : group.tasks.some(task => task.last_outcome === 'failed');
    const heading = scheduleElement('summary', '', group.name);
    heading.append(scheduleElement('span', 'schedule-group-count', group.tasks.length + ' 项'));
    details.append(heading);
    if (group.tasks.length) {
      const list = scheduleElement('ul', 'schedule-tasks');
      group.tasks.forEach(task => list.append(renderScheduleTask(task)));
      details.append(list);
    } else {
      details.append(scheduleElement('p', 'schedule-empty', '未发现计划任务'));
    }
    fragment.append(details);
  });
  scheduleGroups.replaceChildren(fragment);
  scheduleInitialized = true;
  const collected = scheduleDate(data.collected_at);
  document.getElementById('schedule-updated').textContent = collected ? '采集于 ' + collected + ' · 每分钟更新' : '采集时间未知';
}

async function refreshSchedules() {
  if (scheduleRefreshing) return;
  scheduleRefreshing = true;
  const button = document.getElementById('schedule-refresh');
  button.disabled = true;
  button.setAttribute('aria-busy', 'true');
  try {
    const response = await fetch('/api/schedules', {cache: 'no-store', signal: AbortSignal.timeout(20000)});
    if (response.status === 401) { redirectToLogin(); return; }
    if (!response.ok) throw new Error('Task inventory unavailable');
    renderSchedules(await response.json());
  } catch (_) {
    renderSchedules({available: false, error: '计划任务连接中断，请重试'});
  } finally {
    scheduleRefreshing = false;
    button.disabled = false;
    button.removeAttribute('aria-busy');
  }
}
document.getElementById('schedule-refresh').addEventListener('click', refreshSchedules);
refreshSchedules();
setInterval(refreshSchedules, 60000);
"""


def apply_schedule_panel(page):
    return (page.replace("__SCHEDULE_CSS__", SCHEDULE_CSS)
            .replace("__SCHEDULE_PANEL__", SCHEDULE_HTML)
            .replace("__SCHEDULE_SCRIPT__", SCHEDULE_SCRIPT))
