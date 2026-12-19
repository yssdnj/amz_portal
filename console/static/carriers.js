(() => {
  'use strict';

  const CARRIERS = [
    { id: 'jinlian', name: '锦联国际', api: '../api/inventory/carriers/jinlian/' },
  ];
  const PAGE_SIZE = 20;
  const STALE_DAYS = 5;
  const TABS = { shipments: '运单跟踪', rates: '运费试算', products: '可用渠道' };
  const STATUS = {
    DELETED: '已作废', CANCELLED: '已取消', CANCELED: '已取消', SHIPPED: '已发货',
    CREATED: '已创建', PENDING: '待处理', ALREADY_WAREHOUSED: '已入库',
    ALREADY_OUT_OF_WAREHOUSE: '已出库', ALREADY_DEPARTED_PORT: '已离港',
    ALREADY_ARRIVED_PORT: '已到港', ALREADY_PICKED_UP: '已提货',
    CUSTOMS_CLEARANCE: '清关中', CUSTOMS_CLEARED: '清关完成', CUSTOMS_INSPECTION: '查验中',
    ARRIVED_AT_DESTINATION: '已抵目的国', OUT_FOR_DELIVERY: '派送中',
    APPOINTMENT_SCHEDULED: '已预约派送', EXCEPTION: '运输异常', HOLD: '扣件/暂扣',
    RETURNED: '已退回', RECEIVED: '已收货',
    IN_TRANSIT: '运输中', ALREADY_SIGNED: '已签收', DELIVERED: '已送达',
    NO_WAYBILL: '待签入', UNKNOWN: '状态待更新',
  };
  const FBA_STATUS = {
    WORKING: '处理中', SHIPPED: '已发货', IN_TRANSIT: '运输中', DELIVERED: '已送达',
    CHECKED_IN: '已登记', RECEIVING: '接收中', CLOSED: '已关闭', CANCELLED: '已取消',
  };
  const RATE_COUNTRIES = [
    ['US', '美国 (US)'], ['GB', '英国 (GB)'], ['DE', '德国 (DE)'],
    ['CA', '加拿大 (CA)'], ['JP', '日本 (JP)'], ['FR', '法国 (FR)'],
    ['IT', '意大利 (IT)'], ['ES', '西班牙 (ES)'], ['AU', '澳大利亚 (AU)'],
  ];
  const QUICK_FILTERS = {
    __signed__: '已签收',
    __stale__: '停滞 ≥ ' + STALE_DAYS + ' 天',
    __fba_issue__: 'FBA 异常/差异',
  };
  const voided = item => ['DELETED', 'CANCELED', 'CANCELLED'].includes(item.order_status);
  const delivered = item => ['ALREADY_SIGNED', 'DELIVERED'].includes(item.waybill_status);
  const stage = item => voided(item) ? item.order_status :
    item.waybill_status || (item.has_waybill ? 'UNKNOWN' : 'NO_WAYBILL');
  const countryFor = market => market === 'UK' ? 'GB' : market || 'US';
  const warehouseFor = item => item.warehouse || item.fba?.destination_fc || '';
  const BEIJING_OFFSET_MS = 8 * 3600000;
  const DAY_MS = 86400000;
  const DATE_PRESETS = {
    7: '近 7 天', 30: '近 30 天', 90: '近 90 天', this_month: '本月', last_month: '上月',
  };
  const isoDay = ms => new Date(ms).toISOString().slice(0, 10);
  const today = () => isoDay(Date.now() + BEIJING_OFFSET_MS);

  function parseOrderNumbers(raw) {
    const text = String(raw || '').trim();
    if (!text) return [];
    const sep = /[,，;；\r\n]/.test(text) ? /[,，;；\r\n]+/ : /\s+/;
    return [...new Set(text.split(sep).map(s => s.trim()).filter(Boolean))];
  }

  function toUtcMs(value) {
    if (!value) return NaN;
    if (/(?:Z|[+-]\d{2}:?\d{2})$/i.test(value)) return Date.parse(value);
    const normalized = value.trim().replace(' ', 'T');
    return Date.parse(normalized + '+08:00');
  }

  function daysBetween(startValue, endValue) {
    const start = toUtcMs(startValue);
    if (!Number.isFinite(start)) return null;
    const end = endValue ? toUtcMs(endValue) : Date.now();
    if (!Number.isFinite(end)) return null;
    return Math.max(0, Math.floor((end - start) / DAY_MS));
  }

  const daysSince = value => daysBetween(value, null);

  function staleDays(item) {
    if (voided(item) || delivered(item)) return null;
    return daysSince(item.latest?.time || item.created_at);
  }

  function transitDays(item) {
    if (voided(item) || !item.created_at) return null;
    return daysBetween(item.created_at, delivered(item) && item.latest?.time ? item.latest.time : null);
  }

  function fbaAlert(item) {
    const fba = item.fba;
    if (!fba || voided(item)) return null;
    if (!delivered(item) && ['RECEIVING', 'CLOSED'].includes(fba.shipment_status)) {
      return { label: 'FBA 已接收', tone: 'info' };
    }
    if (delivered(item) && fba.units_received === 0 && (daysSince(item.latest?.time) ?? 0) >= STALE_DAYS) {
      return { label: '签收未接收', tone: 'warn' };
    }
    if (fba.units_received > 0 && fba.units_shipped > 0 && fba.units_received !== fba.units_shipped) {
      const diff = fba.units_received - fba.units_shipped;
      return { label: '差异 ' + (diff > 0 ? '+' : '') + diff, tone: 'warn' };
    }
    return null;
  }

  function copyText(value, label) {
    const text = String(value || '').trim();
    if (!text) return;
    const notify = () => window.ConsoleHost?.showToast?.('已复制' + (label ? label + '：' : '：') + text);
    if (navigator.clipboard?.writeText) {
      navigator.clipboard.writeText(text).then(notify, () => fallbackCopy(text, notify));
      return;
    }
    fallbackCopy(text, notify);
  }

  function fallbackCopy(text, done) {
    const area = document.createElement('textarea');
    area.value = text;
    area.style.position = 'fixed';
    area.style.opacity = '0';
    document.body.append(area);
    area.select();
    try { document.execCommand('copy'); done(); } catch (_) {}
    area.remove();
  }

  function presetRange(key, day = today()) {
    if (key === 'this_month') return { start: day.slice(0, 8) + '01', end: day };
    if (key === 'last_month') {
      const [year, month] = day.split('-').map(Number);
      const end = isoDay(Date.UTC(year, month - 1, 0));
      return { start: end.slice(0, 8) + '01', end };
    }
    return { start: isoDay(Date.parse(day) - (Number(key) - 1) * DAY_MS), end: day };
  }

  // Jinlian lists use UTC ISO timestamps. Tracking detail already uses Beijing wall time.
  function beijingTime(value) {
    if (!value) return '';
    if (!/(?:Z|[+-]\d{2}:?\d{2})$/i.test(value)) return value.replace('T', ' ');
    const timestamp = Date.parse(value);
    if (!Number.isFinite(timestamp)) return value;
    return new Date(timestamp + BEIJING_OFFSET_MS).toISOString().slice(0, 19).replace('T', ' ');
  }

  function create({ el, fmtNum, makeKpiCard }) {
    const carrier = CARRIERS[0];
    const root = el('div', 'inv-shell inv-carriers');
    const state = {
      tab: 'shipments', market: '', preset: '30', ...presetRange('30'), mode: 'dates', numbers: '',
      filter: '', search: '', page: 1, productSearch: '', productPage: 1, expanded: '',
      sort: { key: '', dir: 'desc' },
      rateSort: { key: 'total', dir: 'asc' },
      quote: { country: 'US', weight: '', package_type: 'parcel', billing_location: '',
        has_battery: false, is_liquid: false, us_import_fee: false },
    };
    const results = { shipments: {}, tracking: {}, products: {}, points: {}, rates: {} };

    function copyButton(value, label) {
      const node = button('复制', event => {
        event.stopPropagation();
        copyText(value, label);
      }, 'carrier-copy');
      node.setAttribute('aria-label', '复制' + label + ' ' + value);
      node.title = '复制' + label;
      return node;
    }

    function button(label, click, cls = 'btn') {
      const node = el('button', cls, label);
      node.type = 'button';
      node.addEventListener('click', click);
      return node;
    }

    function control(label, field) {
      const wrap = el('label', 'carrier-field');
      wrap.append(el('span', 'inv-card-sub', label), field);
      return wrap;
    }

    function input(type, label, value, update) {
      const node = el('input', 'inv-input');
      node.type = type;
      node.setAttribute('aria-label', label);
      node.value = value;
      node.addEventListener('input', () => update(node.value));
      return node;
    }

    function select(label, options, current, update) {
      const node = el('select', 'inv-select');
      node.setAttribute('aria-label', label);
      for (const [value, name] of options) node.add(new Option(name, value));
      node.value = current;
      node.addEventListener('change', () => update(node.value));
      return node;
    }

    function segments(label, options, current, update) {
      const group = el('div', 'segmented');
      group.setAttribute('role', 'group');
      group.setAttribute('aria-label', label);
      for (const [id, name] of Object.entries(options)) {
        const node = button(name, () => {
          if (id !== current) update(id);
        }, 'seg-btn' + (current === id ? ' active' : ''));
        node.setAttribute('aria-pressed', String(current === id));
        node.dataset.focusKey = id;
        group.append(node);
      }
      return group;
    }

    function sortableHeader(tr, label, key, sortState, onSort) {
      const isNum = label.startsWith('#');
      const text = label.replace(/^#/, '');
      const th = el('th', isNum ? 'num' : '');
      th.scope = 'col';
      if (!key) {
        th.textContent = text;
      } else {
        const active = sortState.key === key;
        th.setAttribute('aria-sort', active ? (sortState.dir === 'asc' ? 'ascending' : 'descending') : 'none');
        const arrow = active ? (sortState.dir === 'asc' ? ' ▲' : ' ▼') : '';
        const btn = button(text + arrow, () => onSort(key), 'carrier-sort-btn' + (active ? ' is-active' : ''));
        th.append(btn);
      }
      tr.append(th);
    }

    function table(label, headers, cls = '') {
      const wrap = el('div', 'inv-table-wrap');
      const grid = el('table', 'inv-table ' + cls);
      grid.setAttribute('aria-label', label);
      const tr = grid.createTHead().insertRow();
      for (const header of headers) {
        const th = el('th', header.startsWith('#') ? 'num' : '', header.replace(/^#/, ''));
        th.scope = 'col';
        tr.append(th);
      }
      wrap.append(grid);
      return { wrap, body: grid.createTBody() };
    }

    function sortTable(label, cols, sortState, onSort, cls = '') {
      const wrap = el('div', 'inv-table-wrap');
      const grid = el('table', 'inv-table ' + cls);
      grid.setAttribute('aria-label', label);
      const tr = grid.createTHead().insertRow();
      for (const [text, key] of cols) sortableHeader(tr, text, key, sortState, onSort);
      wrap.append(grid);
      return { wrap, body: grid.createTBody() };
    }

    function stack(main, sub, cls = '') {
      const td = el('td', cls);
      td.append(el('div', 'carrier-main', main || '—'), el('div', 'inv-sku-meta', sub || ''));
      return td;
    }

    function notice(message, retry, warning = false) {
      const box = el('div', 'carrier-notice' + (retry || warning ? ' is-warning' : ''));
      box.setAttribute('role', retry ? 'alert' : 'status');
      box.append(el('span', '', message));
      if (retry) box.append(button('重试', retry));
      return box;
    }

    function availability(result, name, retry, empty) {
      if (result.busy) return notice('正在查询' + name + '…');
      if (result.error) return notice(result.error, result.status === 503 ? null : retry, result.status === 503);
      if (!result.data?.items.length) return notice(empty);
      return null;
    }

    function paginate(key, count, update) {
      const pages = Math.ceil(count / PAGE_SIZE);
      if (pages <= 1) return;
      const nav = el('div', 'row-actions carrier-pages');
      const move = delta => {
        const list = nav.parentElement;
        state[key] += delta;
        update();
        list.scrollIntoView({ block: 'start' });
      };
      const prev = button('上一页', () => move(-1));
      const next = button('下一页', () => move(1));
      prev.disabled = state[key] <= 1;
      next.disabled = state[key] >= pages;
      nav.append(prev, el('span', 'inv-card-sub', '第 ' + state[key] + ' / ' + pages + ' 页'), next);
      return nav;
    }

    function reset(key) {
      results[key].controller?.abort();
      results[key] = {};
    }

    async function load(key, path, payload) {
      reset(key);
      const request = results[key];
      request.filters = payload;
      const activeTab = state.tab;
      request.controller = new AbortController();
      request.busy = true;
      render();
      try {
        const opts = { cache: 'no-store', signal: request.controller.signal };
        if (payload) Object.assign(opts, {
          method: 'POST', body: JSON.stringify(payload),
          headers: { 'Content-Type': 'application/json', 'x-portal-control': '1' },
        });
        const res = await fetch(carrier.api + path, opts);
        if (res.status === 401) { window.ConsoleHost.redirectToLogin(); return; }
        const data = await res.json().catch(() => ({}));
        if (!res.ok || !Array.isArray(data.items)) {
          request.status = res.status;
          request.error = typeof data.detail === 'string' ? data.detail :
            res.status === 422 ? '请检查单号、日期或重量格式后重试' : '物流商查询失败，请稍后重试';
        } else {
          request.data = data;
          if (key === 'points' && !data.items.some(p => String(p.id) === state.quote.billing_location)) {
            state.quote.billing_location = String(data.items[0]?.id || '');
          }
        }
      } catch (err) {
        if (err.name !== 'AbortError') request.error = '网络连接失败，请检查网络后重试';
      } finally {
        request.busy = false;
        if (request === results[key] && activeTab === state.tab) render();
      }
    }

    function fetchShipments() {
      const payload = { marketplace: state.market };
      if (state.mode === 'orders') {
        payload.order_numbers = parseOrderNumbers(state.numbers);
        if (!payload.order_numbers.length || payload.order_numbers.length > 50) {
          window.ConsoleHost.showToast('请输入 1 至 50 个客户单号');
          return;
        }
      } else {
        const days = (Date.parse(state.end) - Date.parse(state.start)) / DAY_MS;
        if (!Number.isFinite(days) || days < 0 || days >= 90) {
          window.ConsoleHost.showToast('请按先后顺序选择日期，最多查询 90 天');
          return;
        }
        payload.date_start = state.start;
        payload.date_end = state.end;
      }
      state.filter = state.search = state.expanded = '';
      state.page = 1;
      reset('tracking');
      load('shipments', 'shipments', payload);
    }

    function fetchProducts() {
      state.productPage = 1;
      load('products', 'products');
    }
    const fetchPoints = () => load('points', 'pickup-points');
    const fetchTracking = () => load('tracking', 'tracking', { order_number: state.expanded });

    function onActivate() {
      const key = state.tab === 'rates' ? 'points' : state.tab;
      const result = results[key];
      if (result.busy || result.data || result.error) return;
      if (key === 'shipments' && (state.mode !== 'orders' || state.numbers.trim())) fetchShipments();
      if (key === 'products') fetchProducts();
      if (key === 'points') fetchPoints();
    }

    function setMarketplace(market) {
      if (state.market === market) return;
      state.market = market;
      state.quote.country = countryFor(market);
      state.quote.us_import_fee = false;
      state.expanded = '';
      for (const key of ['shipments', 'tracking', 'rates']) reset(key);
      if (window.ConsoleHost?.isActiveView('inventory') && window.InventoryView.getTab() === 'carriers') {
        onActivate();
        render();
      }
    }

    function topbar() {
      const bar = el('div', 'inv-topbar');
      const left = el('div', 'inv-topbar-left');
      left.append(el('strong', 'inv-card-title', carrier.name), segments('物流功能', TABS, state.tab, tab => {
        state.tab = tab;
        onActivate();
        render();
      }));
      const right = el('div', 'inv-topbar-right');
      const result = results[state.tab];
      if (result.data) {
        right.append(el('span', 'inv-card-sub tabular carrier-timestamp',
          '北京时间 ' + beijingTime(result.data.queried_at).slice(5, 16) + ' 查询'));
      }
      if (state.tab === 'shipments') {
        right.append(el('span', 'inv-badge', state.market ? '站点 · ' + state.market : '全部站点'));
        const download = button('导出 CSV', () => downloadCsv(filteredShipments()));
        download.disabled = !filteredShipments().length;
        download.dataset.carrierExport = '1';
        right.append(download);
      } else if (state.tab === 'products') {
        const refresh = button('刷新渠道', fetchProducts);
        refresh.disabled = result.busy;
        right.append(refresh);
      }
      bar.append(left, right);
      return bar;
    }

    function shipmentForm() {
      const form = el('form', 'inv-filter-bar carrier-query');
      const controls = el('div', 'inv-filter-controls');
      controls.append(segments('查询方式', { dates: '按日期', orders: '按单号' }, state.mode, mode => {
        state.mode = mode;
        render();
      }));
      if (state.mode === 'dates') {
        const presets = el('div', 'carrier-presets');
        presets.setAttribute('role', 'group');
        presets.setAttribute('aria-label', '快捷日期');
        function syncPresets() {
          const day = today();
          const matches = Object.keys(DATE_PRESETS).filter(key => {
            const { start, end } = presetRange(key, day);
            return state.start === start && state.end === end;
          });
          // On the 7th or 30th, month-to-date can equal a rolling window.
          const selected = matches.includes(state.preset) ? state.preset : matches[0];
          for (const preset of presets.children) {
            const active = preset.dataset.preset === selected;
            preset.classList.toggle('active', active);
            preset.setAttribute('aria-pressed', String(active));
          }
        }
        const start = input('date', '发货开始日期', state.start, value => { state.start = value; syncPresets(); });
        const end = input('date', '发货结束日期', state.end, value => { state.end = value; syncPresets(); });
        start.required = end.required = true;
        const range = el('div', 'carrier-range');
        range.append(start, el('span', 'inv-card-sub', '至'), end);
        controls.append(range, presets);
        for (const [key, label] of Object.entries(DATE_PRESETS)) {
          const preset = button(label, () => {
            state.preset = key;
            Object.assign(state, presetRange(key));
            fetchShipments();
          }, 'inv-age-pill');
          preset.dataset.preset = key;
          preset.dataset.focusKey = 'period-' + key;
          presets.append(preset);
        }
        syncPresets();
      } else {
        const field = input('text', '客户单号', state.numbers, value => { state.numbers = value; });
        field.classList.add('inv-input-wide');
        field.required = true;
        field.placeholder = '客户单号 / FBA 货件号，多个用逗号分隔';
        controls.append(field);
      }
      const submit = el('button', 'btn btn-solid', results.shipments.busy ? '查询中…' : '查询运单');
      submit.type = 'submit';
      submit.disabled = !!results.shipments.busy;
      form.addEventListener('submit', event => { event.preventDefault(); fetchShipments(); });
      form.append(controls, submit);
      return form;
    }

    function kpiFilterCard(title, val, sub, tone, filterKey, onSelect) {
      const card = makeKpiCard(title, val, sub, tone);
      if (filterKey !== null) {
        const active = state.filter === filterKey && filterKey !== '';
        card.classList.add('carrier-kpi-clickable');
        if (active) card.classList.add('is-active');
        card.setAttribute('role', 'button');
        card.tabIndex = 0;
        card.setAttribute('aria-pressed', String(active));
        const toggle = () => onSelect(state.filter === filterKey ? '' : filterKey);
        card.addEventListener('click', toggle);
        card.addEventListener('keydown', event => {
          if (event.key === 'Enter' || event.key === ' ') {
            event.preventDefault();
            toggle();
          }
        });
      }
      return card;
    }

    function overview(items, partial, onFilter) {
      const active = items.filter(item => !voided(item));
      const billed = active.filter(item => item.has_waybill);
      const signed = billed.filter(delivered).length;
      const stale = active.filter(i => (staleDays(i) ?? 0) >= STALE_DAYS).length;
      const fba = active.filter(item => item.fba);
      const fbaIssues = active.filter(i => !!fbaAlert(i)).length;
      const sum = (rows, fn, digits = 0) => {
        const values = rows.map(fn).filter(v => v != null);
        return values.length ? fmtNum(values.reduce((total, value) => total + value, 0), digits) : '—';
      };
      const kpis = el('div', 'inv-kpi-grid');
      kpis.append(
        kpiFilterCard('有效预报单', active.length + ' 票',
          '已作废/取消 ' + (items.length - active.length) + ' 票' + (stale ? ' · 停滞 ' + stale + ' 票' : ''),
          stale ? 'warn' : '', stale ? '__stale__' : '', onFilter),
        kpiFilterCard('物流签收', partial ? '部分数据缺失' : signed + ' / ' + billed.length + ' 票',
          '已签收 / 已生成运单（点击筛选）', partial ? 'warn' : 'ok', '__signed__', onFilter),
        makeKpiCard('计费重', sum(billed, i => i.charge_weight, 2) + ' kg',
          '实重 ' + sum(billed, i => i.weight, 2) + ' kg · ' + sum(billed, i => i.quantity) + ' 箱'),
        kpiFilterCard('FBA 接收 / 发出', sum(fba, i => i.fba.units_received) + ' / ' +
          sum(fba, i => i.fba.units_shipped) + ' 件',
          '匹配 ' + fba.length + ' 票' + (fbaIssues ? ' · 差异/异常 ' + fbaIssues + ' 票' : ''),
          fbaIssues ? 'warn' : 'info', fbaIssues ? '__fba_issue__' : null, onFilter)
      );
      return kpis;
    }

    function matchesFilter(item, filter) {
      if (!filter) return true;
      if (filter === '__signed__') return !voided(item) && delivered(item);
      if (filter === '__stale__') return (staleDays(item) ?? 0) >= STALE_DAYS;
      if (filter === '__fba_issue__') return !!fbaAlert(item);
      return stage(item) === filter;
    }

    function sortShipments(items) {
      const { key, dir } = state.sort;
      if (!key) return items;
      const mult = dir === 'asc' ? 1 : -1;
      const val = item => {
        if (key === 'quantity') return item.quantity ?? -Infinity;
        if (key === 'charge_weight') return item.charge_weight ?? item.weight ?? -Infinity;
        if (key === 'fba_received') return item.fba?.units_received ?? -Infinity;
        if (key === 'created_at') return toUtcMs(item.created_at) || 0;
        return 0;
      };
      return [...items].sort((a, b) => (val(a) - val(b)) * mult);
    }

    function filteredShipments() {
      const query = state.search.trim().toLowerCase();
      const filtered = (results.shipments.data?.items || []).filter(item =>
        matchesFilter(item, state.filter) &&
        (!query || [item.order_number, item.service_number, item.transfer_number, warehouseFor(item),
          item.product, item.product_code, item.country, item.country_name].join(' ').toLowerCase().includes(query)));
      return sortShipments(filtered);
    }

    function downloadCsv(items) {
      const field = value => {
        let text = String(value ?? '');
        if (/^\s*[=+\-@]/.test(text)) text = "'" + text;
        return '"' + text.replaceAll('"', '""') + '"';
      };
      const records = [
        ['客户单号', '锦联单号', '转单号', '创建时间（北京时间）', '目的国', 'FBA 仓', '运输渠道', '预报状态', '运单状态',
          '箱数', '实重 (kg)', '计费重 (kg)', '停滞天数', 'FBA 已接收', 'FBA 已发出', 'FBA 提示', '最新轨迹时间（北京时间）', '最新轨迹'],
        ...items.map(i => [i.order_number, i.service_number, i.transfer_number, beijingTime(i.created_at),
          i.country, warehouseFor(i), i.product, STATUS[i.order_status] || i.order_status,
          STATUS[stage(i)] || stage(i), i.quantity, i.weight, i.charge_weight,
          staleDays(i) ?? '', i.fba?.units_received, i.fba?.units_shipped, fbaAlert(i)?.label || '',
          beijingTime(i.latest?.time), i.latest?.content]),
      ];
      const csv = records.map(row => row.map(field).join(',')).join('\r\n');
      const a = el('a');
      a.href = URL.createObjectURL(new Blob(['\ufeff', csv], { type: 'text/csv;charset=utf-8' }));
      a.download = carrier.name + '_运单_' + today() + '.csv';
      a.click();
      setTimeout(() => URL.revokeObjectURL(a.href), 1000);
    }

    function downloadRatesCsv(items) {
      const field = value => {
        let text = String(value ?? '');
        if (/^\s*[=+\-@]/.test(text)) text = "'" + text;
        return '"' + text.replaceAll('"', '""') + '"';
      };
      const records = [
        ['渠道代码', '运输渠道', '最小天数', '最大天数', '计费重 (kg)', '币种', '燃油附加费', '试算总价'],
        ...items.map(r => [r.code, r.name, r.min_days ?? '', r.max_days ?? '',
          r.charge_weight ?? '', r.currency, r.fuel ?? '', r.total ?? '']),
      ];
      const csv = records.map(row => row.map(field).join(',')).join('\r\n');
      const a = el('a');
      a.href = URL.createObjectURL(new Blob(['\ufeff', csv], { type: 'text/csv;charset=utf-8' }));
      a.download = carrier.name + '_试算报价_' + state.quote.country + '_' + today() + '.csv';
      a.click();
      setTimeout(() => URL.revokeObjectURL(a.href), 1000);
    }

    function detail(item) {
      const panel = el('div', 'carrier-detail');
      const left = el('section');
      left.append(el('h3', 'inv-card-title', '物流轨迹'));
      const message = availability(results.tracking, '物流轨迹', fetchTracking, '锦联暂未发布这票货件的轨迹。');
      if (message) left.append(message);
      else {
        const timeline = el('ol', 'carrier-timeline');
        for (const event of results.tracking.data.items) {
          const li = el('li');
          li.append(el('div', 'inv-sku-meta', [beijingTime(event.time), event.location].filter(Boolean).join(' · ')),
            el('div', '', event.content || '—'));
          timeline.append(li);
        }
        left.append(timeline);
      }
      const right = el('section');
      right.append(el('h3', 'inv-card-title', '入库明细'));
      const meta = el('div', 'inv-meta-row inv-card-sub');
      meta.append(el('span', '', '预报单 ' + (STATUS[item.order_status] || item.order_status || '—')));
      if (item.order_number) {
        const chip = el('span', 'carrier-meta-copy', '客户单号 ' + item.order_number);
        chip.append(copyButton(item.order_number, '客户单号'));
        meta.append(chip);
      }
      if (item.service_number) {
        const chip = el('span', 'carrier-meta-copy', '锦联单号 ' + item.service_number);
        chip.append(copyButton(item.service_number, '锦联单号'));
        meta.append(chip);
      }
      if (item.transfer_number) {
        const chip = el('span', 'carrier-meta-copy', '转单号 ' + item.transfer_number);
        chip.append(copyButton(item.transfer_number, '转单号'));
        meta.append(chip);
      }
      if (item.product_code) meta.append(el('span', '', '渠道 ' + item.product_code));
      const quoteWeight = item.charge_weight || item.weight;
      if (quoteWeight > 0) {
        meta.append(button('按此重量试算', () => {
          state.quote.country = countryFor(item.country === 'GB' ? 'UK' : item.country);
          state.quote.weight = String(quoteWeight);
          state.quote.us_import_fee = false;
          reset('rates');
          state.tab = 'rates';
          onActivate();
          render();
        }, 'btn carrier-link-btn'));
      }
      right.append(meta);
      if (item.boxes.length) {
        const grid = table('逐箱入库明细', ['箱号', '长 × 宽 × 高 (cm)', '#实重', '#体积重', '#计费重']);
        for (const box of item.boxes) {
          const row = grid.body.insertRow();
          row.append(el('td', '', box.box || '—'),
            el('td', 'inv-nowrap', [box.length, box.width, box.height].map(v => v ?? '—').join(' × ')));
          for (const n of [box.weight, box.volume_weight, box.charge_weight]) row.append(el('td', 'num', fmtNum(n, 3)));
        }
        right.append(grid.wrap, el('div', 'inv-card-sub', '重量单位为 kg，整票计费重以锦联运单为准。'));
      } else right.append(el('div', 'inv-card-sub', '暂无逐箱入库数据'));
      if (item.fba) {
        const status = FBA_STATUS[item.fba.shipment_status] || item.fba.shipment_status || '—';
        right.append(el('div', 'inv-card-sub', 'FBA ' + status + ' · 本地货件同步于 ' +
          (beijingTime(item.fba.synced_at).slice(5, 16) || '—')));
      }
      panel.append(left, right);
      return panel;
    }

    function shipmentGrid(items, onSort) {
      const grid = sortTable('锦联国际运单', [
        ['客户单号 / 锦联单号', ''], ['目的仓 / 运输渠道', ''], ['物流状态', 'created_at'],
        ['最新轨迹', ''], ['#箱数', 'quantity'], ['#计费重 / 实重 (kg)', 'charge_weight'],
        ['#FBA 接收 / 发出', 'fba_received'], ['明细', ''],
      ], state.sort, onSort, 'carrier-shipments');
      for (const item of items.slice((state.page - 1) * PAGE_SIZE, state.page * PAGE_SIZE)) {
        const row = grid.body.insertRow();
        const open = state.expanded === item.order_number && !!state.expanded;
        row.className = 'carrier-row' + (open ? ' is-open' : '');
        const label = stage(item);
        const waiting = ['CREATED', 'PENDING', 'NO_WAYBILL', 'UNKNOWN'].includes(label);
        const tone = voided(item) ? '' : delivered(item) ? ' inv-badge-ok' :
          waiting ? ' inv-badge-warn' : ' inv-badge-info';
        const status = el('td', 'carrier-status');
        const elapsed = transitDays(item);
        const stale = staleDays(item);
        const statusMetaParts = [];
        if (item.created_at) statusMetaParts.push('预报 ' + beijingTime(item.created_at).slice(5, 10));
        if (elapsed != null) statusMetaParts.push(delivered(item) ? '历时 ' + elapsed + ' 天' : '在途 ' + elapsed + ' 天');
        status.append(el('span', 'inv-badge' + tone, STATUS[label] || label),
          el('div', 'inv-sku-meta', statusMetaParts.join(' · ')));
        if (stale != null && stale >= STALE_DAYS) {
          status.append(el('div', 'carrier-stale', '停滞 ' + stale + ' 天'));
        }
        const last = item.latest;
        const event = stack(last?.content, [beijingTime(last?.time).slice(0, 16), last?.location].filter(Boolean).join(' · '),
          'carrier-event');
        event.title = last?.content || '';
        const fba = item.fba;
        const alert = fbaAlert(item);
        const progress = stack(fba ? fmtNum(fba.units_received) + ' / ' + fmtNum(fba.units_shipped) : '—',
          fba ? FBA_STATUS[fba.shipment_status] || fba.shipment_status : '未匹配', 'num carrier-progress');
        if (alert) {
          progress.append(el('div', 'carrier-fba-alert is-' + alert.tone, alert.label));
        }
        if (fba?.units_shipped > 0) {
          const meter = el('progress');
          meter.setAttribute('aria-label', 'FBA 接收进度');
          meter.max = fba.units_shipped;
          meter.value = fba.units_received;
          progress.append(meter);
        }
        const action = el('td', 'carrier-action');
        if (item.order_number && !voided(item)) {
          const expand = button(open ? '收起' : '查看轨迹', () => {
            state.expanded = open ? '' : item.order_number;
            if (open) { reset('tracking'); render(); }
            else fetchTracking();
          });
          expand.setAttribute('aria-expanded', String(open));
          expand.dataset.focusKey = 'track-' + item.order_number;
          expand.setAttribute('aria-label', (open ? '收起 ' : '查看轨迹 ') + item.order_number);
          action.append(expand);
        }
        const destination = [item.country, warehouseFor(item)].filter(Boolean).join(' · ');
        const numberCell = stack('', item.service_number, 'carrier-number');
        const mainEl = numberCell.querySelector('.carrier-main');
        if (mainEl) {
          mainEl.textContent = '';
          mainEl.append(el('span', '', item.order_number || '—'));
          if (item.order_number && !voided(item)) {
            mainEl.append(copyButton(item.order_number, '客户单号'));
          }
        }
        row.append(numberCell,
          stack(destination, item.product, 'carrier-destination'), status, event,
          el('td', 'num carrier-quantity', fmtNum(item.quantity)),
          stack(fmtNum(item.charge_weight, 2), fmtNum(item.weight, 2), 'num carrier-weight'), progress, action);
        if (open) {
          const details = grid.body.insertRow().insertCell();
          details.colSpan = 8;
          details.className = 'carrier-expanded';
          details.append(detail(item));
        }
      }
      return grid.wrap;
    }

    function shipments() {
      root.append(shipmentForm());
      const result = results.shipments;
      if (!result.busy && !result.data && !result.error) {
        root.append(notice('请输入客户单号或 FBA 货件号，可一次查询 50 票。'));
        return;
      }
      const message = availability(result, '锦联运单', fetchShipments, '没有符合条件的预报单，请调整站点、日期或客户单号。');
      if (message) { root.append(message); return; }
      const { items, warnings } = result.data;
      for (const warning of warnings) root.append(notice(warning, null, true));
      const bar = el('div', 'inv-filter-bar');
      const title = el('div', 'inv-title-group');
      const count = el('span', 'inv-card-sub');
      const filters = result.filters;
      const range = filters.order_numbers ? '按单号查询' : filters.date_start + ' 至 ' + filters.date_end;
      title.append(el('strong', 'inv-card-title', '运单明细'), count, el('span', 'inv-card-sub', range));
      const controls = el('div', 'inv-filter-controls');
      const list = el('div', 'carrier-list');
      let statusSelect = null;
      const onSort = key => {
        if (state.sort.key === key) state.sort.dir = state.sort.dir === 'asc' ? 'desc' : 'asc';
        else state.sort = { key, dir: 'desc' };
        state.page = 1;
        draw();
      };
      function syncQuickSelect() {
        if (!statusSelect) return;
        const quickOpt = statusSelect.querySelector('[data-quick-filter]');
        if (quickOpt) quickOpt.remove();
        if (QUICK_FILTERS[state.filter]) {
          const opt = new Option(QUICK_FILTERS[state.filter], state.filter);
          opt.dataset.quickFilter = '1';
          statusSelect.add(opt, 1);
        }
        statusSelect.value = state.filter;
      }
      function draw() {
        const filtered = filteredShipments();
        count.textContent = filtered.length === items.length ? '共 ' + items.length + ' 票' :
          '已筛选 ' + filtered.length + ' / ' + items.length + ' 票';
        root.querySelector('[data-carrier-export]').disabled = !filtered.length;
        list.replaceChildren(filtered.length ? shipmentGrid(filtered, onSort) : notice('没有匹配的运单，请调整物流状态或搜索词。'));
        const pages = paginate('page', filtered.length, draw);
        if (pages) list.append(pages);
      }
      function update(key, value) {
        state[key] = value;
        state.page = 1;
        const stillVisible = state.expanded && filteredShipments().some(i => i.order_number === state.expanded);
        if (!stillVisible) {
          state.expanded = '';
          reset('tracking');
        }
        syncQuickSelect();
        root.querySelectorAll('.carrier-kpi-clickable').forEach(card => {
          const active = state.filter && card.dataset.filterKey === state.filter;
          card.classList.toggle('is-active', !!active);
          card.setAttribute('aria-pressed', String(!!active));
        });
        draw();
      }
      const kpis = overview(items, items.some(item => item.has_waybill && !item.waybill_status), nextFilter => {
        update('filter', nextFilter);
      });
      const kpiCards = kpis.querySelectorAll('.carrier-kpi-clickable');
      const hasStale = items.some(i => (staleDays(i) ?? 0) >= STALE_DAYS);
      const hasFbaIssue = items.some(i => !!fbaAlert(i));
      const filterKeys = [hasStale ? '__stale__' : '', '__signed__', ...(hasFbaIssue ? ['__fba_issue__'] : [])];
      kpiCards.forEach((card, idx) => { card.dataset.filterKey = filterKeys[idx] || ''; });
      root.append(kpis);
      const options = [...new Set(items.map(stage))].map(key => [key, STATUS[key] || key]);
      const search = input('search', '搜索运单明细', state.search, value => update('search', value));
      search.placeholder = '单号、目的仓或运输渠道';
      statusSelect = select('物流状态', [['', '全部物流状态'], ...options], state.filter, v => update('filter', v));
      syncQuickSelect();
      controls.append(statusSelect, search);
      bar.append(title, controls);
      root.append(bar, list);
      draw();
    }

    function products() {
      const result = results.products;
      const message = availability(result, '可用渠道', fetchProducts, '锦联暂未为此账号开放运输渠道。');
      if (message) { root.append(message); return; }
      const bar = el('div', 'inv-filter-bar');
      const count = el('span', 'inv-card-sub');
      const title = el('div', 'inv-title-group');
      title.append(el('strong', 'inv-card-title', '账号可用渠道'), count);
      const list = el('div', 'carrier-list');
      const usage = new Map();
      for (const item of results.shipments.data?.items || []) {
        if (item.product_code && !voided(item)) {
          usage.set(item.product_code, (usage.get(item.product_code) || 0) + 1);
        }
      }
      const draw = () => {
        const query = state.productSearch.toLowerCase().trim();
        const items = result.data.items.filter(p => (p.code + ' ' + p.name).toLowerCase().includes(query));
        count.textContent = '共 ' + items.length + ' 条';
        const showUsage = usage.size > 0;
        const headers = showUsage ? ['渠道代码', '渠道名称', '#近期运单', '操作'] : ['渠道代码', '渠道名称', '操作'];
        const grid = table('可用渠道', headers);
        const offset = (state.productPage - 1) * PAGE_SIZE;
        for (const p of items.slice(offset, offset + PAGE_SIZE)) {
          const row = grid.body.insertRow();
          row.append(el('td', 'inv-nowrap', p.code), el('td', '', p.name));
          if (showUsage) {
            const cnt = usage.get(p.code) || 0;
            row.append(el('td', 'num', cnt ? cnt + ' 票' : '—'));
          }
          const action = el('td', 'carrier-action');
          action.append(button('去试算', () => {
            state.tab = 'rates';
            onActivate();
            render();
          }, 'btn carrier-link-btn'));
          row.append(action);
        }
        list.replaceChildren(items.length ? grid.wrap : notice('未找到该渠道，请尝试其他代码或名称。'));
        const pages = paginate('productPage', items.length, draw);
        if (pages) list.append(pages);
      };
      const search = input('search', '搜索渠道', state.productSearch, value => {
        state.productSearch = value;
        state.productPage = 1;
        draw();
      });
      search.placeholder = '搜索渠道名称或代码';
      bar.append(title, search);
      root.append(bar, list);
      draw();
    }

    function rates() {
      const points = results.points;
      const message = availability(points, '收货点', fetchPoints, '锦联未提供可用于试算的收货点。');
      if (message) { root.append(message); return; }
      const form = el('form', 'inv-card');
      const fields = el('div', 'inv-filter-controls carrier-rate-fields');
      const quote = state.quote;
      const output = el('div', 'carrier-list');
      const submit = el('button', 'btn btn-solid', results.rates.busy ? '试算中…' : '试算运费');
      submit.type = 'submit';
      submit.disabled = !!results.rates.busy;
      const update = (key, value) => {
        quote[key] = value;
        reset('rates');
        output.replaceChildren();
        root.querySelector('.carrier-timestamp')?.remove();
        submit.disabled = false;
        submit.textContent = '试算运费';
      };
      const country = select('目的国', RATE_COUNTRIES, quote.country, v => {
        update('country', v);
        quote.us_import_fee = false;
        render();
      });
      const weight = input('number', '货物重量 (kg)', quote.weight, v => update('weight', v));
      Object.assign(weight, { min: '0.001', max: '100000', step: '0.001', required: true, placeholder: '输入重量' });
      fields.append(control('目的国', country),
        control('收货点', select('收货点', points.data.items.map(p => [p.id, p.name]),
          quote.billing_location, v => update('billing_location', v))),
        control('包裹类型', select('包裹类型', [['parcel', '包裹'], ['bag', '袋子'], ['document', '文件']],
          quote.package_type, v => update('package_type', v))),
        control('货物重量 (kg)', weight), submit);
      const options = el('div', 'inv-meta-row');
      for (const [key, label] of [['has_battery', '含电池'], ['is_liquid', '含液体'], ['us_import_fee', '计入美国进口处理费']]) {
        if (key === 'us_import_fee' && quote.country !== 'US') continue;
        const wrap = el('label', 'inv-check-label');
        const check = el('input');
        check.type = 'checkbox';
        check.checked = quote[key];
        check.addEventListener('change', () => update(key, check.checked));
        wrap.append(check, label);
        options.append(wrap);
      }
      function calculate() {
        load('rates', 'rates', { ...quote, billing_location: Number(quote.billing_location) });
      }
      form.addEventListener('submit', event => { event.preventDefault(); calculate(); });
      form.append(fields, options);
      root.append(form, output);
      const result = results.rates;
      if (!result.data && !result.busy && !result.error) {
        output.append(notice('选择收货点并输入货物重量，可查询锦联当前报价。试算不会创建订单。'));
        return;
      }
      const info = availability(result, '运费报价', calculate, '当前条件下锦联未返回报价，请更换收货点或调整重量后重试。');
      if (info) { output.append(info); return; }
      const sortRates = key => {
        if (state.rateSort.key === key) state.rateSort.dir = state.rateSort.dir === 'asc' ? 'desc' : 'asc';
        else state.rateSort = { key, dir: 'asc' };
        drawRates();
      };
      function drawRates() {
        const { key, dir } = state.rateSort;
        const mult = dir === 'asc' ? 1 : -1;
        const val = r => {
          if (key === 'min_days') return r.min_days ?? Infinity;
          if (key === 'charge_weight') return r.charge_weight ?? Infinity;
          if (key === 'fuel') return r.fuel ?? Infinity;
          return r.total ?? Infinity;
        };
        const items = [...result.data.items].sort((a, b) =>
          (key === 'total' ? a.currency.localeCompare(b.currency) : 0) || (val(a) - val(b)) * mult);
        const grid = sortTable('试算报价', [
          ['渠道代码', ''], ['运输渠道', ''], ['参考时效', 'min_days'],
          ['#计费重 (kg)', 'charge_weight'], ['#燃油附加费', 'fuel'], ['#试算总价', 'total'],
        ], state.rateSort, sortRates);
        for (const r of items) {
          const days = [...new Set([r.min_days, r.max_days].filter(v => v != null))];
          const price = n => n == null ? '—' : [r.currency, fmtNum(n, 2)].filter(Boolean).join(' ');
          grid.body.insertRow().append(el('td', '', r.code), el('td', '', r.name),
            el('td', 'inv-nowrap', days.length ? days.join('–') + ' 天' : '—'),
            el('td', 'num', fmtNum(r.charge_weight, 3)), el('td', 'num', price(r.fuel)),
            el('td', 'num inv-sku-main', price(r.total)));
        }
        const foot = el('div', 'carrier-rates-foot');
        foot.append(el('span', 'inv-card-sub', '共 ' + items.length + ' 条报价，币种和最终费用以锦联结算为准。'),
          button('导出报价 CSV', () => downloadRatesCsv(items)));
        output.replaceChildren(grid.wrap, foot);
      }
      drawRates();
    }

    function render() {
      const active = document.activeElement;
      const focusKey = root.contains(active) && active.dataset.focusKey;
      const label = root.contains(active) && active.matches('input, select') && active.getAttribute('aria-label');
      root.replaceChildren(topbar());
      if (state.tab === 'shipments') shipments();
      if (state.tab === 'rates') rates();
      if (state.tab === 'products') products();
      if (focusKey) root.querySelector('[data-focus-key="' + CSS.escape(focusKey) + '"]')?.focus({ preventScroll: true });
      if (label) root.querySelector('[aria-label="' + CSS.escape(label) + '"]')?.focus({ preventScroll: true });
    }

    return {
      onActivate, setMarketplace,
      buildView() { render(); return root; },
    };
  }

  window.InventoryCarriers = { create };
})();
