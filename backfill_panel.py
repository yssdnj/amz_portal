"""Portal backfill dialog; the authenticated HTTP boundary owns plans and runs."""

CSS = """<style>
.schedule-task:has(.bf-trigger) { display: flow-root; }
.bf-trigger { float: right; margin: 0 0 4px 8px; }
#bf-dialog { width: min(660px, calc(100% - 24px)); padding: 0; overflow: hidden; font-size: 14px; }
#bf-dialog[open] { display: flex; flex-direction: column; }
#bf-dialog [hidden] { display: none; }
.bf-header, .bf-footer, .bf-toolbar { display: flex; align-items: center; gap: 8px; }
.bf-header, .bf-footer { padding: 12px 20px; flex: none; justify-content: space-between; }
.bf-header { border-bottom: 1px solid var(--soft-border); }
.bf-footer { border-top: 1px solid var(--soft-border); flex-wrap: wrap; }
#bf-actions { display: flex; flex-wrap: wrap; gap: 6px; }
.bf-main { overflow: auto; overscroll-behavior: contain; padding: 16px 20px; min-height: 0; }
#bf-dialog h4 { color: var(--heading); font-size: 15px; margin: 14px 0 6px; }
#bf-dialog p, .bf-meta, .bf-facts, .bf-hint, .bf-dates label, .bf-footer { color: var(--muted); font-size: 13px; line-height: 1.6; overflow-wrap: anywhere; }
#bf-dialog p { margin: 4px 0; }
#bf-context { color: var(--heading); font-weight: 600; }
.bf-meta { font-variant-numeric: tabular-nums; }
#bf-role { margin-top: 6px; }
#bf-dialog .bf-warning { color: var(--gold); }
.bf-toolbar { justify-content: space-between; margin: 16px 0 8px; }
.bf-month { font-variant-numeric: tabular-nums; }
.bf-grid, .bf-week { display: grid; grid-template-columns: repeat(7, minmax(0, 1fr)); gap: 4px; }
.bf-week { color: var(--muted); text-align: center; font-size: 12px; line-height: 24px; }
.bf-day { min-width: 0; height: 52px; border-radius: 4px; border: 1px solid var(--border);
  background: var(--button-bg); color: var(--text); display: grid; align-content: center; justify-items: center;
  font: inherit; font-variant-numeric: tabular-nums; gap: 1px; cursor: pointer; }
.bf-day:disabled { background: transparent; border-color: var(--soft-border); color: var(--muted); opacity: 1; cursor: default; }
.bf-day small { font-size: 11px; line-height: 16px; white-space: nowrap; }
.bf-day[data-state=missing] small, .bf-day[data-state=partial] small { color: var(--blue); }
.bf-day[data-state=blocked] small { color: var(--gold); }
.bf-day:not(:disabled):hover { background: var(--hover-bg); }
.bf-day[aria-pressed=true] { background: var(--blue-bg); border: 2px solid var(--blue); font-weight: 600; }
.bf-dates { display: flex; flex-wrap: wrap; align-items: end; gap: 8px; margin: 12px 0 4px; }
.bf-dates label { flex: 1 1 130px; min-width: 0; }
#bf-dialog input, #bf-dialog select { display: block; min-width: 0; width: 100%; font: inherit; padding: 5px 8px;
  color: var(--heading); background: var(--surface); border: 1px solid var(--border); border-radius: 5px; min-height: 34px; }
.bf-button { font: inherit; font-size: 13px; padding: 6px 12px; min-height: 34px; border: 1px solid var(--border);
  border-radius: 6px; color: var(--heading); background: var(--button-bg); cursor: pointer; }
.bf-button:not(:disabled):hover { background: var(--hover-bg); }
.bf-button:disabled { opacity: .55; cursor: default; }
.bf-button.bf-primary { background: var(--success-bg); border-color: var(--success-border); color: var(--on-success); }
.bf-button.bf-primary:not(:disabled):hover { background: var(--success-bg); filter: brightness(1.08); }
#bf-dialog details { margin: 10px 0 0; font-size: 13px; }
#bf-dialog summary { color: var(--text); cursor: pointer; padding: 4px 0; }
#bf-dialog :is(input,select,summary):focus-visible { outline: 2px solid var(--blue); outline-offset: 1px; }
.bf-facts { display: grid; grid-template-columns: minmax(64px, auto) minmax(0, 1fr); gap: 3px 12px; margin: 6px 0; }
.bf-facts dt { color: var(--subtle); }
.bf-facts dd, .bf-line { overflow-wrap: anywhere; white-space: pre-line; }
.bf-block { border-top: 1px solid var(--soft-border); padding-top: 6px; margin-top: 8px; }
.bf-confirm { display: flex; align-items: end; gap: 8px; flex-wrap: wrap; margin: 12px 0 0; }
.bf-confirm label { font-size: 13px; color: var(--muted); }
@media (max-width: 540px) {
  .bf-header, .bf-footer { padding: 10px 12px; }
  .bf-main { padding: 12px; }
  .bf-grid, .bf-week { gap: 2px; }
  .bf-day { height: 44px; }
  .bf-day small { font-size: 10px; }
  .bf-dates { gap: 6px; }
  .bf-dates label { flex-basis: 110px; }
}
</style>"""

DIALOG = """<!-- Lucide calendar-plus, x, chevron-left/right (ISC), same strokes as sidebar. -->
<template id="bf-trigger-template"><button type="button" class="schedule-toggle bf-trigger"
  aria-label="补齐数据" title="补齐数据" aria-haspopup="dialog" aria-controls="bf-dialog">
  <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linejoin="round" stroke-linecap="round" aria-hidden="true"><path d="M16 2v4M8 2v4M3 10h18M16 19h6m-3-3v6"/><path d="M13 21H5a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2v7"/></svg>
</button></template>
<dialog id="bf-dialog" aria-labelledby="bf-title">
  <header class="bf-header"><h3 id="bf-title">补齐数据</h3>
    <button type="button" class="schedule-toggle" id="bf-close" aria-label="关闭" title="关闭" autofocus>
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><path d="m6 6 12 12M18 6 6 18"/></svg></button></header>
  <div class="bf-main">
    <div id="bf-context" class="bf-meta"></div><div id="bf-identity" class="bf-meta"></div>
    <p id="bf-role"></p><div id="bf-other"></div>
    <section id="bf-scope">
      <p id="bf-purpose"></p>
      <div id="bf-calendar">
        <div class="bf-toolbar">
          <button id="bf-prev" class="schedule-toggle" aria-label="上个月" title="上个月"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><path d="m15 18-6-6 6-6"/></svg></button>
          <strong id="bf-month" class="bf-month" aria-live="polite"></strong>
          <button id="bf-next" class="schedule-toggle" aria-label="下个月" title="下个月"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><path d="m9 18 6-6-6-6"/></svg></button>
        </div>
        <div class="bf-week" aria-hidden="true"><span>一</span><span>二</span><span>三</span><span>四</span><span>五</span><span>六</span><span>日</span></div>
        <div class="bf-grid" id="bf-grid" role="group" aria-label="日期状态"></div>
        <details id="bf-evidence"><summary>逐日核查依据</summary><select id="bf-inspect" aria-label="查看日期依据"></select><div id="bf-detail"></div></details>
        <div class="bf-dates"><label>开始日期<input type="date" id="bf-start"></label><label>结束日期<input type="date" id="bf-end"></label></div>
      </div>
    </section>
    <section id="bf-result"></section>
    <p id="bf-message" class="bf-warning" role="status" aria-live="polite"></p>
  </div>
  <footer class="bf-footer"><span id="bf-summary" role="status"></span><div id="bf-actions"></div></footer>
</dialog>"""

SCRIPT = r"""
const {appendBackfillAction, openBackfill} = (() => {
  const el = id => document.getElementById('bf-' + id);
  const dialog = el('dialog'), result = el('result'), actions = el('actions');
  const node = (tag, text, cls) => scheduleElement(tag, cls, text);
  const text = (id, value) => { el(id).textContent = value; };
  const warn = message => text('message', message);
  const uuid = value => typeof value === 'string' && /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/.test(value);
  const states = {complete:['✓','完整'], partial:['◐','部分'], missing:['−','缺失'], blocked:['!','阻塞'],
                  unknown:['?','未知'], not_available:['×','不可补']};
  const statuses = {queued:'排队中', running:'执行中', waiting:'批间等待', succeeded:'成功', partial:'部分完成',
                    failed:'失败', needs_review:'需核查', cancelled:'已取消'};
  const live = r => ['queued','running','waiting','needs_review'].includes(r?.status);
  const bridgeError = '业务桥接不可用：当前环境不支持，或桥接未安装、无法访问、协议自检未通过。无法判断缺失。';
  const messages = {BRIDGE_UNAVAILABLE:bridgeError, PREVIEW_UNAVAILABLE:'未取得业务证据，无法判断缺失。',
    SCOPE_BLOCKED:'范围含阻塞或未知证据，请重新检查。', SCOPE_CHANGED:'数据范围已变化，请重新检查。',
    PLAN_EXPIRED:'计划已过期，请重新检查。', BACKFILL_BUSY:'另有补齐作业占用执行位置。',
    FORBIDDEN:'当前账号没有此权限。'};
  const explain = code => (Object.hasOwn(messages, code) ? messages[code] + ' ' : '') + code;
  const list = values => values?.length ? values.join('、') : '无';
  const entries = obj => Object.entries(obj || {}).map(([k,v]) => k + ': ' +
      (v == null ? '未知' : Array.isArray(v) ? list(v) : v)).join('\n') || '无';
  const fmt = value => new Intl.DateTimeFormat('zh-CN', {timeZone:'Asia/Shanghai',year:'numeric',
      month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',second:'2-digit',hour12:false}).format(new Date(value));
  function btn(label, click, primary=false) {
    const b = node('button',label,'bf-button' + (primary ? ' bf-primary' : ''));
    b.type = 'button'; b.onclick = click; return b;
  }
  function facts(parent, pairs) {
    const dl = node('dl',null,'bf-facts');
    for (const [k,v] of pairs) dl.append(node('dt',k),node('dd',v));
    parent.append(dl);
  }
  async function api(suffix, body) {
    const opts = {cache:'no-store', mode:'same-origin', redirect:'error', signal:AbortSignal.timeout(30000)};
    if (body !== undefined) Object.assign(opts, {method:'POST', headers:{
      'Content-Type':'application/json','X-Portal-Backfill':'1'}, body:JSON.stringify(body)});
    const response = await fetch('api/backfill/' + suffix, opts);
    if (response.status === 401) { redirectToLogin(); throw Error('LOGIN_REQUIRED'); }
    const data = await response.json();
    if (!response.ok) throw Error(explain(data.detail || '读取失败'));
    return data;
  }

  let catalog = [], primary = false, active = null, view = null, revision = 0, timer, openerKey;
  const tracked = new Map();
  function trackPlan(plan, posting = false) {
    const record = {task_key:plan.task_key, plan_id:plan.plan_id, posting, run:null};
    tracked.set(record.task_key,record);
    return record;
  }
  function invalidate() { clearTimeout(timer); return ++revision; }
  const current = ticket => ticket === revision && dialog.open;
  function appendBackfillAction(row, task) {
    const spec = catalog.find(t => t.task_id === task.id);
    const old = row.querySelector('.bf-trigger');
    if (!spec) { old?.remove(); return; }
    if (old?.dataset.key === spec.task_key) return;
    old?.remove();
    const b = document.getElementById('bf-trigger-template').content.firstElementChild.cloneNode(true);
    b.dataset.key = spec.task_key; b.onclick = () => openBackfill(spec.task_key);
    row.prepend(b);
  }
  function setCatalog(caps) {
    catalog = caps.tasks; primary = caps.can_execute === true; active = caps.active_run;
    for (const row of document.querySelectorAll('.schedule-task')) appendBackfillAction(row,{id:row.dataset.taskId});
    document.getElementById('backfill-notice').hidden = true;
  }
  async function loadCatalog() {
    const notice = document.getElementById('backfill-notice');
    try { setCatalog(await api('capabilities')); }
    catch (e) {
      notice.hidden = false;
      notice.replaceChildren(node('span','补齐目录无法读取，无法判断缺失。' + e.message + ' '), btn('重试',loadCatalog));
    }
  }
  function header() {
    const t = view.task;
    const name = t.kind === 'ads' ? 'Ads ' + t.product + ' 日报' : t.kind === 'promotion' ? '促销观察快照' : '达人订单空字段';
    text('context',[name,t.country,t.profile_id && 'Profile '+t.profile_id].filter(Boolean).join(' · '));
    text('identity',t.project_id + ' · ' + t.task_id + ' · ' + t.timezone);
    text('role',primary ? '' : '查看与只读检查 · 仅主账号可执行或取消后续批次。');
    el('other').replaceChildren();
    if (active && active.task_key !== t.task_key) {
      el('other').append(btn('查看占用中的作业 · '+active.task_key, () => openBackfill(active.task_key)));
    }
  }
  function phase(name) {
    invalidate(); view.phase = name; view.busy = false;
    el('scope').hidden = name !== 'scope';
    result.replaceChildren(); actions.replaceChildren(); warn(''); text('summary','');
    el('evidence').open = false; dialog.querySelector('.bf-main').scrollTop = 0;
    if (dialog.open && !dialog.contains(document.activeElement)) el('close').focus({preventScroll:true});
  }
  async function openBackfill(key) {
    const t = catalog.find(x=>x.task_key === key);
    if (!t) return;
    const record = tracked.get(key), wasPosting = record?.posting;
    view = {task:t, month:t.local_today.slice(0,7), selected:new Set(), days:[], ready:false};
    phase('loading'); header();
    if (!dialog.open) { openerKey = key; dialog.showModal(); }
    el('close').focus(); text('summary','正在读取任务能力…');
    const ticket = revision;
    try {
      const caps = await api('capabilities');
      const fresh = caps.tasks.find(x=>x.task_key === key);
      const receipt = record && fresh ? retainReceipt(record,caps.active_run) : null;
      if (!current(ticket)) { presentReceipt(record,receipt); return; }
      setCatalog(caps);
      if (!fresh) throw Error('任务不在当前补齐目录中。');
      view.task = fresh; view.month = fresh.local_today.slice(0,7); header();
      if (wasPosting) {
        if (receipt) showRun(receipt);
        else if (record.posting) showSubmitting(record);
        else showUncertain(record,'未取得匹配的作业回执。');
      } else if (active?.task_key === key && (!record || record.run)) showRun(active);
      else if (receipt) showRun(receipt);
      else startScope();
    } catch (e) {
      if (!current(ticket)) return;
      warn('无法核查任务能力：' + e.message); text('summary','');
      actions.append(btn('重新读取',()=>openBackfill(key)));
    }
  }
  el('close').onclick = () => dialog.close();
  dialog.addEventListener('close', () => {
    if (dialog.open) return;
    invalidate();
    const opener = [...document.querySelectorAll('.bf-trigger')].find(b=>b.dataset.key === openerKey);
    (opener?.checkVisibility() ? opener : document.getElementById('schedule-toggle')).focus();
    view = null;
  });
  dialog.addEventListener('keydown', e => {
    if (e.key !== 'Tab') return;
    const items = [...dialog.querySelectorAll('button:not(:disabled),input:not(:disabled),summary,select:not(:disabled)')]
      .filter(n=>n.checkVisibility());
    const boundary = e.shiftKey ? items[0] : items.at(-1);
    if (document.activeElement === boundary) {
      e.preventDefault(); (e.shiftKey ? items.at(-1) : items[0]).focus();
    }
  });
"""

CALENDAR_SCRIPT = r"""
  const dayMs = 86400000;
  const dateMs = d => Date.parse(d + 'T00:00:00Z');
  const span = (a,b) => (dateMs(b)-dateMs(a))/dayMs+1;
  const moveMonth = (m,n) => {
    const d = new Date(m+'-01T00:00:00Z'); d.setUTCMonth(d.getUTCMonth()+n); return d.toISOString().slice(0,7);
  };
  function blankDays(month, t) {
    const length = span(month+'-01',moveMonth(month,1)+'-01')-1;
    return Array.from({length}, (_,i) => {
      const date = month+'-'+String(i+1).padStart(2,'0');
      const eligible = t.kind === 'ads' ? date < t.local_today : date === t.local_today;
      return {date,state:eligible ? 'unknown' : 'not_available'};
    });
  }
  async function readMonth(t, month) {
    const data = await api('calendar?' + new URLSearchParams({task_key:t.task_key,month}));
    const expected = blankDays(month,{...t,local_today:data.local_today});
    if (data.task_key !== t.task_key || data.month !== month || data.days?.length !== expected.length ||
        !data.days.every((d,i)=>d.date === expected[i].date && Object.hasOwn(states,d.state)))
      throw Error('日历证据不完整，无法判断缺失。');
    return data;
  }
  function safeDay(d) {
    return !d.error_codes?.length && !d.evidence?.some(e=>e.error_codes?.length ||
      !(d.state === 'complete' ? ['complete'] : ['complete','missing','partial']).includes(e.state));
  }
  const selectable = d => ['missing','partial'].includes(d.state) && safeDay(d);
  function rangeError(a,b) {
    if (!a && !b) return '';
    if (!a || !b) return '请填写完整的起止日期。';
    if (!(span(a,b) >= 1 && span(a,b) <= 31)) return '请选择连续不超过 31 天的范围。';
    if (b >= view.task.local_today) return '最多可选至站点昨天。';
    return '';
  }
  function scopeControls() {
    const v = view, dated = v.task.kind !== 'influencer';
    const a = el('start').value, b = el('end').value, problem = rangeError(a,b);
    const ranged = v.intent === 'range';
    const count = ranged ? (problem ? 0 : span(a,b)) : v.selected.size;
    v.missing.disabled = !v.ready || v.busy || !!problem;
    el('start').disabled = el('end').disabled = !v.ready;
    v.check.disabled = !v.task.available || v.busy || (dated && (!v.ready || !count || !!problem));
    const scope = ranged ? (problem ? '日期范围未就绪' : '连续范围 '+count+' 日') : '已选 '+count+' 日';
    text('summary', v.busy ? '正在核查…' : dated ? scope : 'Amazon US · 只读检查');
    for (const b of el('grid').children) b.setAttribute('aria-pressed',String(v.selected.has(b.dataset.date)));
  }
  function dayInfo(d) {
    const lines = [d.date + ' · ' + states[d.state][1]];
    if (d.state === 'not_available') lines.push(view.task.kind === 'promotion' ? '非今日观察，不可还原历史快照' : '未到站点可补日期');
    if (d.counts) lines.push(entries(d.counts));
    for (const e of d.evidence || []) lines.push(e.key+' · '+(states[e.state]?.[1] || e.state) +
      (e.counts ? ' · '+entries(e.counts) : '') + (e.error_codes?.length ? ' · '+list(e.error_codes) : ''));
    if (d.error_codes?.length) lines.push(list(d.error_codes));
    return lines.join('\n');
  }
  function showEvidence() {
    const d = view.days.find(d=>d.date === el('inspect').value);
    el('detail').replaceChildren(node('p',d ? dayInfo(d) : '尚未取得依据','bf-line'));
  }
  el('inspect').onchange = showEvidence;
  function renderDays() {
    const v = view, grid = el('grid'), inspect = el('inspect');
    grid.replaceChildren(); inspect.replaceChildren();
    for (const [i,d] of v.days.entries()) {
      const [symbol,label] = states[d.state];
      const b = btn('', () => {
        const dates = new Set(v.selected);
        if (dates.has(d.date)) dates.delete(d.date); else dates.add(d.date);
        const sorted = [...dates].sort();
        if (dates.size && span(sorted[0],sorted.at(-1)) > 31) { warn('请选择连续不超过 31 天的范围。'); return; }
        invalidate(); v.busy = false; v.intent = 'subset';
        v.selected = dates; el('start').value = el('end').value = '';
        inspect.value = d.date; showEvidence(); warn(''); scopeControls();
      });
      b.className = 'bf-day'; b.dataset.date = d.date; b.dataset.state = d.state;
      b.disabled = !v.ready || !selectable(d); b.title = dayInfo(d);
      b.setAttribute('aria-label',d.date + ' ' + label);
      if (!i) b.style.gridColumnStart = 1 + (new Date(dateMs(d.date)).getUTCDay()+6)%7;
      const number = node('span');
      number.append(node('small',symbol+' ','bf-symbol'),node('span',Number(d.date.slice(-2))));
      b.append(number,node('small',label)); grid.append(b);
      const choice = node('option',d.date+' · '+label);
      choice.value = d.date; inspect.append(choice);
    }
    showEvidence(); scopeControls();
  }
  async function loadMonth(month) {
    const ticket = invalidate(), v = view, t = v.task;
    v.month = month; v.ready = false; v.busy = false;
    v.days = blankDays(month,t);
    text('month',month); warn(t.available ? '正在读取日历…' : bridgeError);
    el('next').disabled = month >= t.local_today.slice(0,7);
    renderDays();
    if (!t.available) return;
    try {
      const data = await readMonth(t,month);
      if (!current(ticket)) return;
      t.local_today = data.local_today;
      if (data.error_codes.length) throw Error(data.error_codes.map(explain).join(' · '));
      v.days = data.days; v.ready = true; warn('');
    } catch (e) {
      if (!current(ticket)) return;
      warn('未取得完整业务证据，无法判断缺失。' + e.message);
      el('message').append(' ',btn('重读日历',()=>loadMonth(month)));
    }
    for (const d of v.days) if (!selectable(d)) v.selected.delete(d.date);
    renderDays();
  }
  async function selectMissing() {
    const v = view, a = el('start').value, b = el('end').value;
    const problem = rangeError(a,b);
    if (problem || !v.ready || v.busy) return;
    const ticket = invalidate(); v.intent = 'subset'; v.busy = true; scopeControls();
    try {
      let days = v.days;
      if (a) {
        const first = a.slice(0,7), last = b.slice(0,7);
        const months = [];
        for (let m=first; m<=last; m=moveMonth(m,1)) months.push(m);
        const chunks = await Promise.all(months.map(async m=>{
          if (m === v.month) return v.days;
          const data = await readMonth(v.task,m);
          if (data.error_codes.length) throw Error(data.error_codes.map(explain).join(' · '));
          return data.days;
        }));
        days = chunks.flat().filter(d=>d.date >= a && d.date <= b);
      }
      if (!current(ticket)) return;
      v.selected = new Set(days.filter(selectable).map(d=>d.date));
      warn(days.some(d=>['unknown','blocked'].includes(d.state)) ? '未知或阻塞日期未纳入选择。' : '');
    } catch (e) {
      if (!current(ticket)) return;
      v.selected.clear(); warn('无法核查所选范围：'+e.message);
    } finally {
      if (current(ticket)) { v.busy = false; scopeControls(); }
    }
  }
  function rangeChanged() {
    invalidate(); view.selected.clear(); view.busy = false;
    view.intent = el('start').value || el('end').value ? 'range' : 'subset';
    warn(rangeError(el('start').value,el('end').value)); scopeControls();
  }
  el('start').oninput = el('end').oninput = rangeChanged;
  el('prev').onclick = () => loadMonth(moveMonth(view.month,-1));
  el('next').onclick = () => loadMonth(moveMonth(view.month,1));
  function startScope() {
    const v = view, t = v.task;
    phase('scope'); v.selected.clear(); v.intent = 'subset'; v.ready = false;
    el('start').value = el('end').value = '';
    text('purpose', {ads:'日报与 History · 仅补缺失阶段，不重跑当前配置快照。',
      promotion:'按北京时间记录观察快照；只补今日采集，历史未采集不可还原。',
      influencer:'原任务含 TikTok；本次仅补 Amazon US 达人订单的缺失字段，不查询 TikTok，不覆盖已有值。'}[t.kind]);
    el('calendar').hidden = t.kind === 'influencer';
    for (const id of ['start','end']) el(id).parentElement.hidden = t.kind !== 'ads';
    v.missing = btn('只选缺失',selectMissing); v.missing.hidden = t.kind === 'influencer';
    v.check = btn('检查缺失',check,true); actions.append(v.missing,v.check);
    if (t.kind !== 'influencer') loadMonth(v.month);
    else { scopeControls(); if (!t.available) warn(bridgeError); }
  }
  async function check() {
    const v = view;
    if (v.phase !== 'scope' || v.check.disabled) return;
    const ticket = invalidate(), body = {task_key:v.task.task_key};
    let dates = [];
    if (v.intent === 'range') {
      const a = el('start').value, b = el('end').value;
      body.start_date = a; body.end_date = b;
      dates = Array.from({length:span(a,b)}, (_,i)=>new Date(dateMs(a)+i*dayMs).toISOString().slice(0,10));
    } else if (v.task.kind !== 'influencer') {
      dates = [...v.selected].sort(); body.selected_dates = dates;
    }
    v.busy = true; warn(''); scopeControls();
    try {
      const plan = await api('check',body);
      if (current(ticket)) showPlan(plan,dates);
    } catch (e) {
      if (current(ticket)) { v.busy = false; warn(e.message); scopeControls(); }
    }
  }
"""

RESULT_SCRIPT = r"""
  function showDisclosure(ds) {
    result.append(node('h4','本次 API 调用范围'));
    if (!ds.length) result.append(node('p','没有待执行的 API 调用。'));
    for (const d of ds) {
      const box = node('div',null,'bf-block');
      box.append(node('strong',d.method+' '+d.path,'bf-line'));
      facts(box,[['环境 / 区域',[d.environment,d.region,d.marketplace || '未指定站点'].join(' · ')],
        ['用途',d.purpose],['目标日期',d.dates.length ? list(d.dates) : '不按日期'],
        ['查询参数',entries(d.query)],['涉及字段',list(d.sensitive_fields)],['保存位置',list(d.storage)]]);
      if (d.counts) facts(box,[['范围计数',entries(d.counts)]]);
      if (d.request_body) {
        const b = d.request_body;
        facts(box,[['报告类型',b.reportType],['报告站点',list(b.marketplaceIds)],
                   ['报告筛选范围（UTC）',entries(b.reportOptions)]]);
      }
      result.append(box);
    }
  }
  function showSteps(steps) {
    if (!steps.length) { result.append(node('p','无待执行批次。')); return; }
    for (const [i,s] of steps.entries()) result.append(node('p',
      '批次 '+(i+1)+' · '+s.operation+' · '+(s.dates.length ? list(s.dates) : 'Amazon 待补字段') +
      (s.state ? ' · '+(statuses[s.state] || s.state) : '')+(s.counts ? ' · '+entries(s.counts) : '')+
      (s.error_codes?.length ? ' · '+list(s.error_codes) : ''),'bf-line'));
  }
  function admissible(p,dates) {
    const work = new Set(p.days.filter(selectable).map(d=>d.date));
    const planned = new Set(p.steps.flatMap(s=>s.dates));
    return p.protocol === 1 && uuid(p.plan_id) && p.task_key === view.task.task_key &&
      !p.error_codes.length && p.days.length === dates.length && p.days.every((d,i)=>
        d.date === dates[i] && (d.state === 'complete' || selectable(d)) && safeDay(d)) &&
      p.steps.every(s=>(!s.state || s.state === 'queued') && !s.error_codes?.length) &&
      work.size === planned.size && [...planned].every(d=>work.has(d)) && (!p.steps.length || p.disclosure.length);
  }
  function showPlan(p, dates) {
    const valid = admissible(p,dates);
    phase('plan');
    result.append(node('h4','只读检查结果'));
    facts(result,[['本次范围',dates.length ? list(dates) : 'Amazon US 达人订单空字段'],
      ['检查时间',fmt(p.checked_at_utc)+' 北京时间'],['有效至',fmt(p.expires_at_utc)+' 北京时间']]);
    if (p.days.length) {
      const details = node('details');
      details.append(node('summary','已检查日期依据'));
      for (const d of p.days) details.append(node('p',dayInfo(d),'bf-line'));
      result.append(details);
    }
    result.append(node('h4','执行批次')); showSteps(p.steps);
    showDisclosure(p.disclosure);
    result.append(node('p','沿用项目原生重试策略；门户不会自动重新提交执行。'));
    actions.append(btn('返回检查',startScope)); text('summary','已检查 · '+p.steps.length+' 批');
    if (!valid) { warn('计划含阻塞项或与选择不符，不能执行。'+list(p.error_codes)); return; }
    if (active) { warn('已有作业占用执行位置，请核查状态后重新检查。'); return; }
    if (!primary) return;
    const form = node('form',null,'bf-confirm'), label = node('label','确认文本');
    const input = node('input'); input.type = 'text'; input.autocomplete = 'off'; input.spellcheck = false;
    input.placeholder = 'Confirm'; label.append(input);
    const submit = btn('确认执行',null,true); submit.type = 'submit';
    const expired = () => !(Date.now() < Date.parse(p.expires_at_utc));
    const gate = () => {
      submit.disabled = !primary || expired() || input.value !== 'Confirm';
      if (expired()) warn('计划已过期，请重新检查。');
    };
    form.append(label,submit); result.append(form); input.oninput = gate; gate();
    if (!expired()) timer = setTimeout(gate,Math.max(1,Date.parse(p.expires_at_utc)-Date.now()+1));
    form.onsubmit = event => {
      event.preventDefault(); gate();
      if (!submit.disabled && view.phase === 'plan') execute(p);
    };
    el('close').focus({preventScroll:true});
  }
  function showSubmitting(p) {
    phase('submitting'); view.submission = p;
    text('summary','正在提交…'); facts(result,[['计划 ID',p.plan_id]]);
  }
  async function execute(plan) {
    const p = trackPlan(plan,true);
    showSubmitting(p);
    try {
      const r = await api('execute',{plan_id:p.plan_id,confirmation:'Confirm'});
      if (tracked.get(p.task_key) !== p) return;
      if (!matchesPlan(r,p)) throw Error('未能识别返回的作业。');
      presentReceipt(p,retainReceipt(p,r));
    } catch (e) {
      if (tracked.get(p.task_key) === p && dialog.open && view?.phase === 'submitting' && view.submission === p) {
        if (p.run) showRun(p.run);
        else showUncertain(p,e.message);
      }
    } finally { p.posting = false; }
  }
  function showUncertain(p, message) {
    showSubmitting(p);
    warn('提交未获确认，请核查作业状态。'+message);
    text('summary','不会自动重新提交');
    // An uncertain POST is never replayed. Discovery and polling are read-only.
    actions.append(btn('核查作业状态',async () => {
      const id = invalidate();
      try {
        const caps = await api('capabilities');
        const receipt = caps.tasks.some(t=>t.task_key === p.task_key) ? retainReceipt(p,caps.active_run) : null;
        if (!current(id)) { presentReceipt(p,receipt); return; }
        setCatalog(caps); header();
        if (receipt) showRun(receipt);
        else warn('未发现此计划的活动作业；这不代表执行失败。请按计划 ID 核查。');
      } catch (err) { if (current(id)) warn('无法核查作业状态：'+err.message); }
    }));
    actions.append(btn('返回检查',()=>dismissPlan(p)));
  }
  function validRun(r, taskKey = view.task.task_key) {
    return uuid(r?.run_id) && r.task_key === taskKey && Object.hasOwn(statuses,r.status);
  }
  function matchesPlan(r,p) { return validRun(r,p.task_key) && r.plan_id === p.plan_id; }
  function dismissPlan(p) {
    if (tracked.get(p.task_key) === p) tracked.delete(p.task_key);
    openBackfill(p.task_key);
  }
  function retainReceipt(p,r) {
    // Transport settlement and Escape do not retire a plan; replacement or dismissal does.
    if (tracked.get(p.task_key) !== p) return null;
    const known = p.run;
    // Receipts establish one ID. Polls own progress; a receipt can still prove completion.
    if (!matchesPlan(r,p) || (known && (known.run_id !== r.run_id || !live(known) || live(r)))) return known;
    p.run = r;
    return r;
  }
  function presentReceipt(p,r) {
    if (!r || !dialog.open) return;
    const waiting = view.phase === 'submitting' && view.submission === p;
    const finishing = view.phase === 'run' && matchesPlan(view.run,p) && view.run.run_id === r.run_id
      && live(view.run) && !live(r);
    if (waiting || finishing) showRun(r);
  }
  function showRun(r) {
    if (!validRun(r)) throw Error('作业身份或状态不匹配。');
    const prior = tracked.get(r.task_key);
    const record = prior?.plan_id === r.plan_id ? prior : trackPlan(r);
    const saved = record.run;
    if (saved && (saved.run_id !== r.run_id || !live(saved))) r = saved;
    const v = view, restoreCancel = document.activeElement?.id === 'bf-cancel';
    const main = dialog.querySelector('.bf-main');
    const scroll = v.phase === 'run' ? main.scrollTop : 0;
    phase('run');
    v.run = record.run = r;
    if (live(r)) active = r;
    else if (active?.run_id === r.run_id) active = null;
    result.append(node('h4','作业状态 · '+statuses[r.status]));
    facts(result,[['作业 ID',r.run_id],['计划 ID',r.plan_id],['当前批次',r.current_step == null ? '无' : (r.current_step+1)+' / '+r.steps.length],
      ['完成日期',list(r.completed_dates)],['最近更新',fmt(r.updated_at_utc)+' 北京时间'],
      ['计数',entries(r.counts)]]);
    showSteps(r.steps);
    if (r.recovery_required) result.append(node('p','需要核查业务证据；不会自动重启作业。','bf-warning'));
    if (r.error_codes.length) result.append(node('p',r.error_codes.map(explain).join(' · '),'bf-warning'));
    result.append(node('h4','安全日志'));
    for (const event of r.events) result.append(node('p',fmt(event.created_at_utc)+' · '+event.code+
      (Object.keys(event.counts).length ? ' · '+entries(event.counts) : ''),'bf-line'));
    if (!r.events.length) result.append(node('p','暂无事件'));
    text('summary', r.cancel_requested ? '已请求取消后续批次' : live(r) ? '关闭弹窗不终止作业' : statuses[r.status]);
    if (live(r)) {
      if (primary) {
        const cancel = btn('取消后续批次',()=>updateRun(r,true));
        cancel.id = 'bf-cancel'; cancel.disabled = r.cancel_requested; actions.append(cancel);
        if (restoreCancel && !cancel.disabled) cancel.focus({preventScroll:true});
      }
      timer = setTimeout(()=>updateRun(r,false),3000);
    } else actions.append(btn('返回检查',()=>dismissPlan(record)));
    main.scrollTop = scroll;
  }
  async function updateRun(r, cancel, redraw = false) {
    const id = invalidate();
    if (cancel) { el('cancel').disabled = true; text('summary','正在请求取消后续批次…'); }
    try {
      const next = await api('runs/'+r.run_id+(cancel ? '/cancel' : ''),cancel ? {} : undefined);
      if (!current(id)) return;
      if (next.run_id !== r.run_id || !matchesPlan(next,r)) throw Error('作业身份不匹配。');
      if (cancel || redraw || JSON.stringify(next) !== JSON.stringify(r)) showRun(next);
      else timer = setTimeout(()=>updateRun(r,false),3000);
    } catch (e) {
      if (!current(id)) return;
      warn('无法核查作业状态：'+e.message); text('summary','请按作业 ID 核查');
      actions.replaceChildren(btn('重读状态',()=>updateRun(r,false,true)));
    }
  }
  loadCatalog();
  return {appendBackfillAction,openBackfill};
})();
"""


def apply_backfill_panel(html: str) -> str:
    return (html.replace("__BACKFILL_CSS__", CSS)
            .replace("__BACKFILL_DIALOG__", DIALOG)
            .replace("__BACKFILL_SCRIPT__", SCRIPT + CALENDAR_SCRIPT + RESULT_SCRIPT))
