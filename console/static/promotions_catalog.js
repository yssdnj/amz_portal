(() => {
  'use strict';

  let host = null;
  const el = (tag, cls, text) => {
    if (host?.el) return host.el(tag, cls, text);
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  };
  const showToast = (msg) => host?.showToast?.(msg);
  const redirectToLogin = () => host?.redirectToLogin?.();

  const STANDARD_STATUS_OPTIONS = [
    '',
    'Running',
    'Upcoming',
    'Ended',
    'Canceled',
    'Canceling',
    'Failed',
    'Has Issues',
    'Processing',
  ];

  const CATALOG_TABS = {
    standard_coupon: {
      type: 'STANDARD_COUPON',
      label: 'Standard Coupon',
      subtitle: '标准优惠券 · Promotions API + Coupon Performance Report',
      statusOptions: STANDARD_STATUS_OPTIONS,
    },
    best_deal: {
      type: 'BEST_DEAL',
      label: 'Best Deal',
      subtitle: '7 天大促 · Promotions API + Promotion Performance Report',
      statusOptions: STANDARD_STATUS_OPTIONS,
    },
    lightning_deal: {
      type: 'LIGHTNING_DEAL',
      label: 'Lightning Deal',
      subtitle: '秒杀活动 · Promotions API + Promotion Performance Report',
      statusOptions: STANDARD_STATUS_OPTIONS,
    },
    fixed_price_discount: {
      type: 'FIXED_PRICE_DISCOUNT',
      label: 'Fixed Price Discount',
      subtitle: '固定价格折扣 · Promotions API + 期间非促销归因表现',
      statusOptions: STANDARD_STATUS_OPTIONS,
    },
    buy_x_get_y: {
      type: 'BUY_X_GET_Y',
      label: 'Buy X, Get Y',
      subtitle: '满件/买赠促销 · Promotions API + Promotion Performance Report',
      statusOptions: STANDARD_STATUS_OPTIONS,
    },
  };

  function createTabState() {
    return {
      page: 1,
      pageSize: 25,
      query: '',
      status: '',
      sort: 'end_at',
      direction: 'desc',
      loading: false,
      error: null,
      unavailable: false,
      data: null,
    };
  }

  const tabStates = {};
  for (const key of Object.keys(CATALOG_TABS)) {
    tabStates[key] = createTabState();
  }

  const state = {
    currentTab: 'standard_coupon',
    summary: null,
    loadingSummary: false,
    searchTimer: null,
    drawer: {
      open: false,
      fullscreen: false,
      activityId: null,
      snapshotDate: '',
      tab: 'items', // 'items' | 'snapshots' | 'sales_traffic'
      itemQuery: '',
      loadingDetail: false,
      loadingItems: false,
      loadingSalesTraffic: false,
      loadingOrders: false,
      error: null,
      detail: null,
      itemsData: null,
      salesTraffic: null,
      ordersData: null,
      ordersPage: 1,
      ordersQuery: '',
    },
  };

  function isNullish(v) {
    return v === null || v === undefined || v === '';
  }

  function toNum(v) {
    if (isNullish(v)) return null;
    const n = Number(v);
    return Number.isFinite(n) ? n : null;
  }

  function fmtInt(v) {
    const n = toNum(v);
    return n === null ? '-' : Math.round(n).toLocaleString('en-US');
  }

  function fmtMoney(v, currency) {
    const n = toNum(v);
    if (n === null) return '-';
    const prefix = currency && currency !== 'USD' ? `${currency} ` : '$';
    return `${prefix}${n.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
  }

  function fmtPct(v) {
    const n = toNum(v);
    return n === null ? '-' : `${(n * 100).toFixed(1)}%`;
  }

  function fmtDec1(v) {
    const n = toNum(v);
    return n === null ? '-' : n.toFixed(1);
  }

  function fmtRawPct(v) {
    const n = toNum(v);
    return n === null ? '-' : `${n.toFixed(1)}%`;
  }

  const ptFormatter = new Intl.DateTimeFormat('en-CA', {
    timeZone: 'America/Los_Angeles',
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  });

  function formatPtTime(iso) {
    if (!iso) return '-';
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return String(iso);
    const parts = {};
    for (const p of ptFormatter.formatToParts(d)) {
      if (p.type !== 'literal') parts[p.type] = p.value;
    }
    const hh = parts.hour === '24' ? '00' : parts.hour;
    return `${parts.year}-${parts.month}-${parts.day} ${hh}:${parts.minute}`;
  }

  function formatDateShort(val) {
    if (!val) return '-';
    return String(val).slice(0, 10);
  }

  function statusBadgeClass(status) {
    const s = String(status || '').toUpperCase();
    if (s === 'RUNNING' || s === 'ACTIVE') return 'pc-badge is-running';
    if (s === 'UPCOMING' || s === 'SCHEDULED' || s === 'PROCESSING' || s === 'APPROVED' || s === 'PENDING') return 'pc-badge is-scheduled';
    if (s === 'HAS ISSUES' || s === 'NEEDS_ATTENTION' || s === 'NEEDS_YOUR_ATTENTION' || s === 'FAILED') return 'pc-badge is-warning';
    if (s === 'CANCELED' || s === 'CANCELLED' || s === 'CANCELING') return 'pc-badge is-cancelled';
    return 'pc-badge is-ended';
  }

  function formatBenefit(benefit) {
    if (!benefit || typeof benefit !== 'object') return '-';
    const node = (benefit.discount && typeof benefit.discount === 'object') ? benefit.discount : benefit;
    const bType = String(node.type || benefit.type || '').toUpperCase();
    const pct = !isNullish(node.percentOff) ? node.percentOff : (!isNullish(node.percentage) ? node.percentage : null);
    if ((bType === 'PERCENTAGE_OFF' || bType === 'PERCENT_OFF') && pct !== null) {
      return `${pct}% OFF`;
    }
    const moneyObj = node.price || node.amount || node.moneyOff;
    if ((bType === 'MONEY_OFF' || bType === 'AMOUNT_OFF') && moneyObj && !isNullish(moneyObj.amount)) {
      return `${fmtMoney(moneyObj.amount, moneyObj.currencyCode)} OFF`;
    }
    if (bType === 'FIXED_PRICE' && moneyObj && !isNullish(moneyObj.amount)) {
      return `固定价 ${fmtMoney(moneyObj.amount, moneyObj.currencyCode)}`;
    }
    if (bType === 'FREE_ITEMS' && !isNullish(node.quantity)) {
      return `赠 ${node.quantity} 件`;
    }
    if (pct !== null) return `${pct}% OFF`;
    if (moneyObj && !isNullish(moneyObj.amount)) {
      return `${fmtMoney(moneyObj.amount, moneyObj.currencyCode)} OFF`;
    }
    return bType || '-';
  }

  function formatCustomerSegments(segments) {
    if (!Array.isArray(segments) || !segments.length) return '全部买家';
    const labels = [];
    for (const seg of segments) {
      let raw = '';
      if (typeof seg === 'string') raw = seg.trim();
      else if (seg && typeof seg === 'object') raw = String(seg.segmentId || seg.name || seg.segmentType || '').trim();
      if (!raw) continue;
      const mapped = raw.toUpperCase() === 'PRIME_EXCLUSIVE' ? 'Prime 会员' : raw;
      if (!labels.includes(mapped)) labels.push(mapped);
    }
    return labels.length ? labels.join(', ') : '全部买家';
  }

  function formatPurchaseReq(req) {
    if (!req || typeof req !== 'object') return '-';
    const cond = req.condition || req;
    if (cond.quantityThreshold && !isNullish(cond.quantityThreshold.quantity)) {
      return `满 ${cond.quantityThreshold.quantity} 件`;
    }
    if (cond.amountThreshold && !isNullish(cond.amountThreshold.amount)) {
      return `满 ${fmtMoney(cond.amountThreshold.amount, cond.amountThreshold.currencyCode)}`;
    }
    if (!isNullish(cond.minimumQuantity)) return `满 ${cond.minimumQuantity} 件`;
    return '-';
  }

  function formatBudget(budget) {
    if (!budget || typeof budget !== 'object') return '-';
    const bType = String(budget.type || '').toUpperCase();
    if (budget.value && typeof budget.value === 'object' && !isNullish(budget.value.amount)) {
      return fmtMoney(budget.value.amount, budget.value.currencyCode);
    }
    if (!isNullish(budget.value)) {
      if (bType === 'AMOUNT' || bType === 'DOLLAR' || bType === 'CURRENCY') return fmtMoney(budget.value);
      return `${fmtInt(budget.value)}${bType === 'UNITS' ? ' 件' : ''}`;
    }
    if (!isNullish(budget.amount)) return fmtMoney(budget.amount);
    return '-';
  }

  function formatFeeSummary(row) {
    const parts = [];
    if (!isNullish(row.upfront_fee)) {
      parts.push(`前置 ${fmtMoney(row.upfront_fee)}`);
    }
    if (!isNullish(row.sales_fee_rate)) {
      const rate = Number(row.sales_fee_rate);
      if (Number.isFinite(rate)) {
        const display = rate <= 1 ? `${(rate * 100).toFixed(1)}%` : `${rate.toFixed(1)}%`;
        parts.push(`佣金 ${display}`);
      }
    }
    return parts.length ? parts.join(' / ') : '-';
  }

  async function fetchSummary() {
    if (state.loadingSummary) return;
    state.loadingSummary = true;
    try {
      const res = await fetch('../api/promotions/catalog/summary', { cache: 'no-store' });
      if (res.status === 401) { redirectToLogin(); return; }
      if (res.ok) {
        state.summary = await res.json();
        host?.updateSidebarCounts?.();
        host?.rerenderIfActive?.('promotions');
      }
    } catch (_) {
      // silent for background count
    } finally {
      state.loadingSummary = false;
    }
  }

  async function fetchList(tabKey = state.currentTab) {
    const cfg = CATALOG_TABS[tabKey];
    const ts = tabStates[tabKey];
    if (!cfg || !ts) return;
    ts.loading = true;
    ts.error = null;
    ts.unavailable = false;
    if (state.currentTab === tabKey) host?.rerenderIfActive?.('promotions');
    try {
      const params = new URLSearchParams({
        activity_type: cfg.type,
        page: String(ts.page),
        page_size: String(ts.pageSize),
        query: ts.query,
        status: ts.status,
        sort: ts.sort,
        direction: ts.direction,
      });
      const res = await fetch(`../api/promotions/catalog/list?${params.toString()}`, { cache: 'no-store' });
      if (res.status === 401) { redirectToLogin(); return; }
      if (res.status === 503) {
        const body = await res.json().catch(() => ({}));
        ts.unavailable = true;
        ts.error = body.detail || '促销数据库暂不可用（amazon_center）';
        return;
      }
      if (!res.ok) {
        const body = await res.json().catch(() => ({}));
        throw new Error(body.detail || `HTTP ${res.status}`);
      }
      ts.data = await res.json();
      if (state.summary && state.summary.counts) {
        state.summary.counts[cfg.type] = ts.data.total ?? state.summary.counts[cfg.type];
        host?.updateSidebarCounts?.();
      }
    } catch (err) {
      ts.error = err.message || '加载促销列表失败';
      showToast(ts.error);
    } finally {
      ts.loading = false;
      if (state.currentTab === tabKey) host?.rerenderIfActive?.('promotions');
    }
  }

  async function openDrawer(activityId) {
    state.drawer.open = true;
    state.drawer.activityId = activityId;
    state.drawer.snapshotDate = '';
    state.drawer.tab = 'items';
    state.drawer.itemQuery = '';
    state.drawer.error = null;
    state.drawer.detail = null;
    state.drawer.itemsData = null;
    state.drawer.salesTraffic = null;
    state.drawer.ordersData = null;
    state.drawer.ordersPage = 1;
    state.drawer.ordersQuery = '';
    state.drawer.loadingDetail = true;
    renderDrawer();

    try {
      const res = await fetch(`../api/promotions/catalog/${encodeURIComponent(activityId)}`, { cache: 'no-store' });
      if (res.status === 401) { redirectToLogin(); return; }
      if (!res.ok) {
        const body = await res.json().catch(() => ({}));
        throw new Error(body.detail || `HTTP ${res.status}`);
      }
      const detail = await res.json();
      state.drawer.detail = detail;
      const defaultSnap = detail.snapshot_date || detail.snapshots?.[0]?.snapshot_date || '';
      state.drawer.snapshotDate = defaultSnap ? String(defaultSnap).slice(0, 10) : '';
      state.drawer.loadingDetail = false;
      renderDrawer();
      if (state.drawer.snapshotDate) {
        fetchDrawerItems(activityId, state.drawer.snapshotDate);
      }
    } catch (err) {
      state.drawer.loadingDetail = false;
      state.drawer.error = err.message || '加载活动详情失败';
      renderDrawer();
    }
  }

  async function fetchDrawerItems(activityId, snapshotDate) {
    if (!snapshotDate) return;
    state.drawer.loadingItems = true;
    renderDrawer();
    try {
      const params = new URLSearchParams({ snapshot_date: snapshotDate });
      const res = await fetch(`../api/promotions/catalog/${encodeURIComponent(activityId)}/items?${params.toString()}`, { cache: 'no-store' });
      if (res.status === 401) { redirectToLogin(); return; }
      if (!res.ok) {
        const body = await res.json().catch(() => ({}));
        throw new Error(body.detail || `HTTP ${res.status}`);
      }
      state.drawer.itemsData = await res.json();
    } catch (err) {
      showToast('加载商品明细失败：' + (err.message || '异常'));
    } finally {
      state.drawer.loadingItems = false;
      renderDrawer();
    }
  }

  async function fetchDrawerSalesTraffic(activityId) {
    state.drawer.loadingSalesTraffic = true;
    renderDrawer();
    try {
      const res = await fetch(`../api/promotions/catalog/${encodeURIComponent(activityId)}/sales-traffic`, { cache: 'no-store' });
      if (res.status === 401) { redirectToLogin(); return; }
      if (!res.ok) {
        const body = await res.json().catch(() => ({}));
        throw new Error(body.detail || `HTTP ${res.status}`);
      }
      state.drawer.salesTraffic = await res.json();
    } catch (err) {
      showToast('加载期间表现失败：' + (err.message || '异常'));
    } finally {
      state.drawer.loadingSalesTraffic = false;
      renderDrawer();
    }
  }

  async function fetchDrawerOrders(activityId, page = state.drawer.ordersPage, query = state.drawer.ordersQuery) {
    state.drawer.loadingOrders = true;
    renderDrawer();
    try {
      const params = new URLSearchParams({
        page: String(page),
        page_size: '50',
        query: query || '',
      });
      const res = await fetch(`../api/promotions/catalog/${encodeURIComponent(activityId)}/orders?${params.toString()}`, { cache: 'no-store' });
      if (res.status === 401) { redirectToLogin(); return; }
      if (!res.ok) {
        const body = await res.json().catch(() => ({}));
        throw new Error(body.detail || `HTTP ${res.status}`);
      }
      state.drawer.ordersData = await res.json();
    } catch (err) {
      showToast('加载关联订单失败：' + (err.message || '异常'));
    } finally {
      state.drawer.loadingOrders = false;
      renderDrawer();
    }
  }

  function closeDrawer() {
    state.drawer.open = false;
    state.drawer.fullscreen = false;
    const backdrop = document.getElementById('pc-drawer-backdrop');
    if (backdrop) backdrop.hidden = true;
  }

  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape' && state.drawer.open) {
      closeDrawer();
    }
  });

  function ensureDrawerDom() {
    let backdrop = document.getElementById('pc-drawer-backdrop');
    if (!backdrop) {
      backdrop = el('div', 'pc-drawer-backdrop');
      backdrop.id = 'pc-drawer-backdrop';
      backdrop.hidden = true;
      backdrop.addEventListener('click', (e) => {
        if (e.target === backdrop) closeDrawer();
      });
      const drawer = el('aside', 'pc-drawer');
      drawer.id = 'pc-drawer';
      drawer.setAttribute('role', 'dialog');
      drawer.setAttribute('aria-modal', 'true');
      drawer.setAttribute('aria-label', '促销活动详情');
      backdrop.append(drawer);
      document.body.append(backdrop);
    }
    return backdrop;
  }

  function renderDrawer() {
    const backdrop = ensureDrawerDom();
    const drawer = document.getElementById('pc-drawer');
    if (!state.drawer.open) {
      backdrop.hidden = true;
      return;
    }
    backdrop.hidden = false;
    drawer.classList.toggle('is-fullscreen', Boolean(state.drawer.fullscreen));
    drawer.replaceChildren();

    const detail = state.drawer.detail;
    const head = el('div', 'pc-drawer-head');
    const headLeft = el('div', 'pc-drawer-head-info');
    if (detail) {
      const titleRow = el('div', 'pc-drawer-title-row');
      titleRow.append(
        el('span', statusBadgeClass(detail.status), detail.status || '-'),
        el('h3', 'pc-drawer-title', detail.name || '-')
      );
      const idText = detail.promotion_id || detail.report_activity_id || `#${detail.id}`;
      const subRow = el('div', 'pc-drawer-sub');
      const idBtn = el('button', 'pc-copy-id', `ID: ${idText}`);
      idBtn.type = 'button';
      idBtn.title = '点击复制活动 ID';
      idBtn.addEventListener('click', () => {
        navigator.clipboard?.writeText?.(String(idText)).then(() => showToast('已复制活动 ID'));
      });
      subRow.append(
        idBtn,
        el('span', 'pc-sub-sep', '·'),
        el('span', '', `美西排期：${formatPtTime(detail.start_at)} ~ ${formatPtTime(detail.end_at)}`),
        el('span', 'pc-sub-sep', '·'),
        el('span', '', detail.config_source || '-')
      );
      if (detail.order_promo_key) {
        const keyBtn = el('button', 'pc-copy-id', `订单键: ${detail.order_promo_key}`);
        keyBtn.type = 'button';
        keyBtn.title = '点击复制订单 promotion-ids 匹配键';
        keyBtn.addEventListener('click', () => {
          navigator.clipboard?.writeText?.(String(detail.order_promo_key)).then(() => showToast('已复制订单匹配键'));
        });
        subRow.append(el('span', 'pc-sub-sep', '·'), keyBtn);
      }
      headLeft.append(titleRow, subRow);
    } else {
      headLeft.append(el('h3', 'pc-drawer-title', state.drawer.loadingDetail ? '正在加载活动详情…' : '活动详情'));
    }

    const headRight = el('div', 'pc-drawer-actions');
    if (detail && detail.snapshots?.length) {
      const snapSel = el('select', 'promo-select pc-snap-select');
      snapSel.setAttribute('aria-label', '选择快照日期');
      for (const s of detail.snapshots) {
        const dStr = formatDateShort(s.snapshot_date);
        const opt = el('option', '', `快照 ${dStr}`);
        opt.value = dStr;
        if (dStr === state.drawer.snapshotDate) opt.selected = true;
        snapSel.append(opt);
      }
      snapSel.addEventListener('change', () => {
        state.drawer.snapshotDate = snapSel.value;
        state.drawer.itemsData = null;
        fetchDrawerItems(detail.id, snapSel.value);
      });
      headRight.append(snapSel);
    }
    if (detail && state.drawer.snapshotDate) {
      const exportLink = el('a', 'btn', '导出明细 XLSX');
      exportLink.href = `../api/promotions/catalog/${encodeURIComponent(detail.id)}/export.xlsx?snapshot_date=${encodeURIComponent(state.drawer.snapshotDate)}`;
      exportLink.setAttribute('download', '');
      headRight.append(exportLink);
    }
    const fsBtn = el('button', 'btn', state.drawer.fullscreen ? '退出全屏' : '全屏');
    fsBtn.type = 'button';
    fsBtn.addEventListener('click', () => {
      state.drawer.fullscreen = !state.drawer.fullscreen;
      renderDrawer();
    });
    headRight.append(fsBtn);
    const closeBtn = el('button', 'btn', '关闭');
    closeBtn.type = 'button';
    closeBtn.addEventListener('click', closeDrawer);
    headRight.append(closeBtn);
    head.append(headLeft, headRight);
    drawer.append(head);

    const body = el('div', 'pc-drawer-body');
    if (state.drawer.loadingDetail) {
      body.append(el('div', 'empty-state', '正在读取活动配置与累计表现…'));
      drawer.append(body);
      return;
    }
    if (state.drawer.error) {
      body.append(el('div', 'empty-state', state.drawer.error));
      drawer.append(body);
      return;
    }
    if (!detail) {
      drawer.append(body);
      return;
    }

    // Drawer KPI Strip
    const kpiStrip = el('div', 'pc-drawer-kpis');
    const isCoupon = detail.activity_type === 'STANDARD_COUPON';
    const kpiItems = isCoupon
      ? [
          ['累计销售额', fmtMoney(detail.sales, detail.sales_currency_code)],
          ['Clips / 兑换', `${fmtInt(detail.clips)} / ${fmtInt(detail.redemptions)} (${fmtPct(detail.redemption_rate)})`],
          ['销量 / 日均', `${fmtInt(detail.units_sold)} / ${fmtDec1(detail.daily_units)} 件/天`],
          ['预算 / 已耗', `${formatBudget(detail.budget_config)} / ${fmtMoney(detail.budget_spent)}`],
        ]
      : [
          ['累计销售额', fmtMoney(detail.sales, detail.sales_currency_code)],
          ['销量 / 日均', `${fmtInt(detail.units_sold)} / ${fmtDec1(detail.daily_units)} 件/天`],
          ['浏览量 (GV)', fmtInt(detail.glance_views)],
          ['转化率', fmtPct(detail.conversion)],
        ];
    for (const [label, val] of kpiItems) {
      const box = el('div', 'pc-drawer-kpi');
      box.append(el('div', 'promo-kpi-label', label), el('div', 'pc-drawer-kpi-val', val));
      kpiStrip.append(box);
    }
    body.append(kpiStrip);

    if (detail.metrics_unavailable_reason) {
      body.append(el('div', 'pc-notice', detail.metrics_unavailable_reason));
    }

    // Drawer Tabs
    const tabBar = el('div', 'pc-drawer-tabs');
    const seg = el('div', 'promo-segmented');
    const tabDefs = [
      ['items', `商品明细 (${fmtInt(detail.asin_count)})`],
      ['snapshots', `历史快照 (${(detail.snapshots || []).length})`],
      ['sales_traffic', '期间商品表现'],
    ];
    if (['STANDARD_COUPON', 'BUY_X_GET_Y'].includes(detail.activity_type)) {
      tabDefs.push(['orders', '关联订单']);
    }
    for (const [k, label] of tabDefs) {
      const btn = el('button', 'promo-seg-btn' + (state.drawer.tab === k ? ' is-active' : ''), label);
      btn.type = 'button';
      btn.addEventListener('click', () => {
        state.drawer.tab = k;
        if (k === 'sales_traffic' && !state.drawer.salesTraffic && !state.drawer.loadingSalesTraffic) {
          fetchDrawerSalesTraffic(detail.id);
        } else if (k === 'orders' && !state.drawer.ordersData && !state.drawer.loadingOrders) {
          fetchDrawerOrders(detail.id);
        } else {
          renderDrawer();
        }
      });
      seg.append(btn);
    }
    tabBar.append(seg);

    if (state.drawer.tab === 'items') {
      const itemFilter = el('input', 'promo-input pc-drawer-search');
      itemFilter.type = 'search';
      itemFilter.placeholder = '筛 ASIN / SKU / 款号…';
      itemFilter.value = state.drawer.itemQuery;
      itemFilter.addEventListener('input', () => {
        state.drawer.itemQuery = itemFilter.value.trim();
        renderDrawer();
        const nextInput = drawer.querySelector('.pc-drawer-search');
        if (nextInput) {
          nextInput.focus();
          nextInput.setSelectionRange(nextInput.value.length, nextInput.value.length);
        }
      });
      tabBar.append(itemFilter);
    } else if (state.drawer.tab === 'orders') {
      const ordFilter = el('input', 'promo-input pc-drawer-search');
      ordFilter.type = 'search';
      ordFilter.placeholder = '搜订单号 / ASIN / SKU (回车)…';
      ordFilter.value = state.drawer.ordersQuery;
      ordFilter.addEventListener('keydown', (e) => {
        if (e.key === 'Enter') {
          state.drawer.ordersQuery = ordFilter.value.trim();
          state.drawer.ordersPage = 1;
          fetchDrawerOrders(detail.id, 1, state.drawer.ordersQuery);
        }
      });
      tabBar.append(ordFilter);
    }
    body.append(tabBar);

    // Tab content
    if (state.drawer.tab === 'items') {
      body.append(buildDrawerItemsTable(detail));
    } else if (state.drawer.tab === 'snapshots') {
      body.append(buildDrawerSnapshotsTable(detail));
    } else if (state.drawer.tab === 'orders') {
      body.append(buildDrawerOrders(detail));
    } else {
      body.append(buildDrawerSalesTraffic(detail));
    }

    // Collapsible config & issues
    const cfgDetails = el('details', 'pc-config-details');
    cfgDetails.append(el('summary', 'pc-config-summary', `活动配置与异常诊断 (异常 ${fmtInt(detail.issue_count)})`));
    const cfgGrid = el('div', 'pc-config-grid');
    cfgGrid.append(
      el('div', 'pc-kv', `优惠规则：${formatBenefit(detail.benefit)}`),
      el('div', 'pc-kv', `购买门槛：${formatPurchaseReq(detail.purchase_requirements)}`),
      el('div', 'pc-kv', `费率：${formatFeeSummary(detail)}`),
      el('div', 'pc-kv', `预计费用：${fmtMoney(detail.estimated_fee)}（前置 ${fmtMoney(detail.estimated_upfront_fee)} + 可变 ${fmtMoney(detail.estimated_variable_fee)}）`),
      el('div', 'pc-kv', `预算配置：${formatBudget(detail.budget_config)}`),
      el('div', 'pc-kv', `受众：${formatCustomerSegments(detail.customer_segments)}`),
      el('div', 'pc-kv', `数据完整性：${detail.items_complete ? '完整' : '部分/仅报告'}`),
      el('div', 'pc-kv', `原始状态：${detail.raw_status || '-'}`)
    );
    cfgDetails.append(cfgGrid);
    const allIssues = [...(detail.configuration?.issues || []), ...(detail.item_issues || [])];
    if (allIssues.length) {
      const ul = el('ul', 'pc-issue-list');
      for (const iss of allIssues.slice(0, 20)) {
        const msg = typeof iss === 'string' ? iss : (iss.message || iss.code || JSON.stringify(iss));
        ul.append(el('li', '', msg));
      }
      cfgDetails.append(ul);
    }
    body.append(cfgDetails);

    drawer.append(body);
  }

  function buildDrawerItemsTable(detail) {
    if (state.drawer.loadingItems) {
      return el('div', 'empty-state', '正在加载商品明细…');
    }
    const data = state.drawer.itemsData;
    if (!data) {
      return el('div', 'empty-state', '暂无商品明细快照');
    }
    let items = data.items || [];
    if (data.selection_scope === 'CATALOG' && !items.length) {
      return el('div', 'pc-notice', '该活动选择范围为全目录（CATALOG），Amazon 接口未返回逐项 ASIN 清单。');
    }
    if (state.drawer.itemQuery) {
      const q = state.drawer.itemQuery.toLowerCase();
      items = items.filter((it) =>
        [it.asin, it.sku, it.style_code, it.product_name, it.color, it.size]
          .some((v) => String(v || '').toLowerCase().includes(q))
      );
    }
    const wrap = el('div', 'promo-table-wrap pc-drawer-table-wrap');
    const table = el('table', 'promo-table');
    const thead = document.createElement('thead');
    const hr = document.createElement('tr');
    const isPriceType = !['STANDARD_COUPON', 'BUY_X_GET_Y'].includes(detail.activity_type);
    const headers = [
      ['ASIN', false],
      ['SKU', false],
      ['款号', false],
      ['规格', false],
      ['商品名称', false],
      [isPriceType ? '促销价' : '优惠规则', true],
      ['Featured Offer', true],
      ['销量', true],
      ['销售额', true],
      ['浏览量', true],
      ['转化率', true],
      ['角色', false],
    ];
    for (const [label, isNum] of headers) {
      hr.append(el('th', isNum ? 'is-num' : '', label));
    }
    thead.append(hr);
    table.append(thead);

    const tbody = document.createElement('tbody');
    if (!items.length) {
      const tr = document.createElement('tr');
      const td = el('td', 'empty-state', '没有匹配的商品明细');
      td.colSpan = headers.length;
      tr.append(td);
      tbody.append(tr);
    } else {
      for (const it of items) {
        const tr = document.createElement('tr');
        const spec = [it.color, it.size].filter(Boolean).join(' / ') || '-';
        const tdName = el('td', 'pc-item-name', it.product_name || '-');
        tdName.title = it.product_name || '';
        const priceOrRule = isPriceType
          ? fmtMoney(it.promotion_price, it.currency_code)
          : formatBenefit(it.benefit);
        tr.append(
          el('td', 'pc-mono', it.asin || '-'),
          el('td', 'pc-mono', it.sku || '-'),
          el('td', 'pc-mono', it.style_code || '-'),
          el('td', '', spec),
          tdName,
          el('td', 'is-num', priceOrRule),
          el('td', 'is-num', fmtMoney(it.featured_offer, it.featured_offer_currency)),
          el('td', 'is-num', fmtInt(it.units_sold)),
          el('td', 'is-num', fmtMoney(it.sales, it.sales_currency_code)),
          el('td', 'is-num', fmtInt(it.glance_views)),
          el('td', 'is-num', fmtPct(it.conversion)),
          el('td', '', it.selection_role || '-')
        );
        tbody.append(tr);
      }
    }
    table.append(tbody);
    wrap.append(table);
    return wrap;
  }

  function buildDrawerSnapshotsTable(detail) {
    const snaps = detail.snapshots || [];
    if (!snaps.length) return el('div', 'empty-state', '暂无历史快照记录');
    const wrap = el('div', 'promo-table-wrap pc-drawer-table-wrap');
    const table = el('table', 'promo-table');
    const thead = document.createElement('thead');
    const hr = document.createElement('tr');
    for (const [label, isNum] of [
      ['快照日期', false],
      ['状态', false],
      ['销售额', true],
      ['销量', true],
      ['浏览量', true],
      ['转化率', true],
      ['采集时间', false],
      ['操作', false],
    ]) {
      hr.append(el('th', isNum ? 'is-num' : '', label));
    }
    thead.append(hr);
    table.append(thead);

    const tbody = document.createElement('tbody');
    for (const s of snaps) {
      const tr = document.createElement('tr');
      const dStr = formatDateShort(s.snapshot_date);
      const tdOp = el('td', '');
      const viewBtn = el('button', 'btn pc-btn-xs', dStr === state.drawer.snapshotDate ? '当前' : '查看明细');
      viewBtn.type = 'button';
      viewBtn.disabled = dStr === state.drawer.snapshotDate;
      viewBtn.addEventListener('click', () => {
        state.drawer.snapshotDate = dStr;
        state.drawer.tab = 'items';
        fetchDrawerItems(detail.id, dStr);
      });
      tdOp.append(viewBtn);

      const tdStatus = el('td', '');
      tdStatus.append(el('span', statusBadgeClass(s.status), s.status || '-'));

      tr.append(
        el('td', 'pc-mono', dStr),
        tdStatus,
        el('td', 'is-num', fmtMoney(s.sales, s.sales_currency_code)),
        el('td', 'is-num', fmtInt(s.units_sold)),
        el('td', 'is-num', fmtInt(s.glance_views)),
        el('td', 'is-num', fmtPct(s.conversion)),
        el('td', '', formatPtTime(s.observed_at)),
        tdOp
      );
      tbody.append(tr);
    }
    table.append(tbody);
    wrap.append(table);
    return wrap;
  }

  function buildDrawerSalesTraffic(detail) {
    if (state.drawer.loadingSalesTraffic) {
      return el('div', 'empty-state', '正在加载期间商品表现…');
    }
    const st = state.drawer.salesTraffic;
    if (!st || !st.available) {
      return el('div', 'pc-notice', '该活动尚未导入 GET_SALES_AND_TRAFFIC_REPORT 期间商品表现数据（非促销归因）。');
    }
    const wrapBox = el('div', 'pc-st-wrap');
    const headBar = el('div', 'pc-st-head');
    headBar.append(
      el('div', 'promo-meta-line', `非促销归因 · 期间 ${st.period_start || '-'} ~ ${st.period_end || '-'} · 覆盖 ${fmtInt(st.matched)} / ${fmtInt(st.total)} 个商品 · 报告 ${st.report_id || '-'}`)
    );
    const exp = el('a', 'btn pc-btn-xs', '导出期间表现 XLSX');
    exp.href = `../api/promotions/catalog/${encodeURIComponent(detail.id)}/sales-traffic/export.xlsx`;
    exp.setAttribute('download', '');
    headBar.append(exp);
    wrapBox.append(headBar);

    const wrap = el('div', 'promo-table-wrap pc-drawer-table-wrap');
    const table = el('table', 'promo-table');
    const thead = document.createElement('thead');
    const hr = document.createElement('tr');
    for (const [label, isNum] of [
      ['ASIN', false],
      ['SKU', false],
      ['款号', false],
      ['规格', false],
      ['订购数量', true],
      ['订购销售额', true],
      ['Page Views', true],
      ['Sessions', true],
      ['转化率', true],
      ['Featured Offer 占比', true],
    ]) {
      hr.append(el('th', isNum ? 'is-num' : '', label));
    }
    thead.append(hr);
    table.append(thead);

    const tbody = document.createElement('tbody');
    for (const it of st.items || []) {
      const tr = document.createElement('tr');
      const spec = [it.color, it.size].filter(Boolean).join(' / ') || '-';
      tr.append(
        el('td', 'pc-mono', it.asin || '-'),
        el('td', 'pc-mono', it.sku || '-'),
        el('td', 'pc-mono', it.style_code || '-'),
        el('td', '', spec),
        el('td', 'is-num', fmtInt(it.units_ordered)),
        el('td', 'is-num', fmtMoney(it.ordered_product_sales)),
        el('td', 'is-num', fmtInt(it.page_views)),
        el('td', 'is-num', fmtInt(it.sessions)),
        el('td', 'is-num', fmtRawPct(it.unit_session_percentage)),
        el('td', 'is-num', fmtRawPct(it.buy_box_percentage))
      );
      tbody.append(tr);
    }
    table.append(tbody);
    wrap.append(table);
    wrapBox.append(wrap);
    return wrapBox;
  }

  function buildOrdersTrendCard(trend) {
    const card = el('section', 'pc-trend-card');
    const head = el('div', 'pc-trend-head');
    const totOrders = trend.reduce((a, d) => a + (d.orders || 0), 0);
    const totUnits = trend.reduce((a, d) => a + (d.units || 0), 0);
    const totSales = trend.reduce((a, d) => a + (d.sales || 0), 0);
    head.append(
      el('div', 'pc-trend-title', `每日订单与销量趋势 (美西 PT · 共 ${trend.length} 天)`),
      el('div', 'pc-trend-legend', `合计 ${fmtInt(totOrders)} 单 · ${fmtInt(totUnits)} 件 · ${fmtMoney(totSales)}`)
    );
    card.append(head);

    const svgNS = 'http://www.w3.org/2000/svg';
    const W = 760;
    const H = 164;
    const padL = 36;
    const padR = 36;
    const padT = 16;
    const padB = 26;
    const plotW = W - padL - padR;
    const plotH = H - padT - padB;

    const maxUnits = Math.max(1, ...trend.map((d) => d.units || 0));
    const maxOrders = Math.max(1, ...trend.map((d) => d.orders || 0));
    const maxVal = Math.max(maxUnits, maxOrders);
    const n = trend.length;
    const slotW = plotW / n;
    const barW = Math.max(4, Math.min(26, slotW * 0.56));

    const svg = document.createElementNS(svgNS, 'svg');
    svg.setAttribute('viewBox', `0 0 ${W} ${H}`);
    svg.setAttribute('class', 'pc-trend-svg');

    // Baseline & mid grid
    for (const ratio of [0, 0.5, 1]) {
      const y = padT + plotH * (1 - ratio);
      const line = document.createElementNS(svgNS, 'line');
      line.setAttribute('x1', String(padL));
      line.setAttribute('x2', String(W - padR));
      line.setAttribute('y1', y.toFixed(1));
      line.setAttribute('y2', y.toFixed(1));
      line.setAttribute('class', ratio === 0 ? 'pc-trend-axis' : 'pc-trend-grid');
      svg.appendChild(line);

      const lbl = document.createElementNS(svgNS, 'text');
      lbl.setAttribute('x', String(padL - 6));
      lbl.setAttribute('y', (y + 3).toFixed(1));
      lbl.setAttribute('text-anchor', 'end');
      lbl.setAttribute('class', 'pc-trend-ylabel');
      lbl.textContent = String(Math.round(maxVal * ratio));
      svg.appendChild(lbl);
    }

    const linePts = [];
    const labelStep = Math.max(1, Math.ceil(n / 8));
    trend.forEach((d, i) => {
      const cx = padL + slotW * (i + 0.5);
      const uH = ((d.units || 0) / maxVal) * plotH;
      const uY = padT + plotH - uH;

      const rect = document.createElementNS(svgNS, 'rect');
      rect.setAttribute('x', (cx - barW / 2).toFixed(1));
      rect.setAttribute('y', uY.toFixed(1));
      rect.setAttribute('width', barW.toFixed(1));
      rect.setAttribute('height', Math.max(1, uH).toFixed(1));
      rect.setAttribute('rx', '2');
      rect.setAttribute('class', 'pc-trend-bar');
      const tip = document.createElementNS(svgNS, 'title');
      tip.textContent = `${d.date}\n订单: ${d.orders} 单\n销量: ${d.units} 件\n净销售额: ${fmtMoney(d.sales)}\n折扣: ${fmtMoney(d.discount)}`;
      rect.appendChild(tip);
      svg.appendChild(rect);

      const oY = padT + plotH - ((d.orders || 0) / maxVal) * plotH;
      linePts.push(`${cx.toFixed(1)},${oY.toFixed(1)}`);

      if (i === 0 || i === n - 1 || i % labelStep === 0) {
        const xl = document.createElementNS(svgNS, 'text');
        xl.setAttribute('x', cx.toFixed(1));
        xl.setAttribute('y', String(H - 6));
        xl.setAttribute('text-anchor', 'middle');
        xl.setAttribute('class', 'pc-trend-xlabel');
        xl.textContent = d.date.slice(5);
        svg.appendChild(xl);
      }
    });

    if (linePts.length > 1) {
      const poly = document.createElementNS(svgNS, 'polyline');
      poly.setAttribute('points', linePts.join(' '));
      poly.setAttribute('fill', 'none');
      poly.setAttribute('class', 'pc-trend-line');
      svg.appendChild(poly);
    }

    trend.forEach((d, i) => {
      const cx = padL + slotW * (i + 0.5);
      const oY = padT + plotH - ((d.orders || 0) / maxVal) * plotH;
      const dot = document.createElementNS(svgNS, 'circle');
      dot.setAttribute('cx', cx.toFixed(1));
      dot.setAttribute('cy', oY.toFixed(1));
      dot.setAttribute('r', n > 40 ? '2' : '3');
      dot.setAttribute('class', 'pc-trend-dot');
      const tip = document.createElementNS(svgNS, 'title');
      tip.textContent = `${d.date} · 订单 ${d.orders} 单 / 销量 ${d.units} 件 / ${fmtMoney(d.sales)}`;
      dot.appendChild(tip);
      svg.appendChild(dot);
    });

    card.append(svg);
    const foot = el('div', 'pc-trend-foot');
    foot.append(
      el('span', 'pc-trend-key pc-trend-key-bar', '柱状：每日销量 (件)'),
      el('span', 'pc-trend-key pc-trend-key-line', '折线：每日订单数 (单)')
    );
    card.append(foot);
    return card;
  }

  function buildDrawerOrders(detail) {
    if (state.drawer.loadingOrders) {
      return el('div', 'empty-state', '正在加载关联订单明细…');
    }
    const od = state.drawer.ordersData;
    if (!od || !od.available) {
      return el('div', 'pc-notice', '暂无关联订单反算记录。');
    }
    const wrapBox = el('div', 'pc-st-wrap');
    const headBar = el('div', 'pc-st-head');
    headBar.append(
      el('div', 'promo-meta-line', `共命中 ${fmtInt(od.total)} 条订单行 · 按促销ID匹配并排除取消单`)
    );
    const exp = el('a', 'btn pc-btn-xs', '导出关联订单 & ASIN统计 XLSX');
    exp.href = `../api/promotions/catalog/${encodeURIComponent(detail.id)}/orders/export.xlsx`;
    exp.setAttribute('download', '');
    headBar.append(exp);
    wrapBox.append(headBar);

    if (Array.isArray(od.daily_trend) && od.daily_trend.length) {
      wrapBox.append(buildOrdersTrendCard(od.daily_trend));
    }

    const wrap = el('div', 'promo-table-wrap pc-drawer-table-wrap');
    const table = el('table', 'promo-table');
    const thead = document.createElement('thead');
    const hr = document.createElement('tr');
    for (const [label, isNum] of [
      ['订单号', false],
      ['下单时间 (PT)', false],
      ['状态', false],
      ['ASIN', false],
      ['SKU', false],
      ['数量', true],
      ['商品金额', true],
      ['分摊折扣', true],
      ['净销售额', true],
      ['叠加', false],
    ]) {
      hr.append(el('th', isNum ? 'is-num' : '', label));
    }
    thead.append(hr);
    table.append(thead);

    const tbody = document.createElement('tbody');
    const items = od.items || [];
    if (!items.length) {
      const tr = document.createElement('tr');
      const td = el('td', 'empty-state', '暂无匹配的关联订单');
      td.colSpan = 10;
      tr.append(td);
      tbody.append(tr);
    } else {
      for (const it of items) {
        const tr = document.createElement('tr');
        tr.append(
          el('td', 'pc-mono', it.amazon_order_id || '-'),
          el('td', '', formatPtTime(it.purchase_date)),
          el('td', '', it.order_status || '-'),
          el('td', 'pc-mono', it.asin || '-'),
          el('td', 'pc-mono', it.sku || '-'),
          el('td', 'is-num', fmtInt(it.quantity)),
          el('td', 'is-num', fmtMoney(it.item_price)),
          el('td', 'is-num', fmtMoney(it.allocated_discount)),
          el('td', 'is-num', fmtMoney(it.net_sales)),
          el('td', '', it.is_stacked ? '是' : '否')
        );
        tbody.append(tr);
      }
    }
    table.append(tbody);
    wrap.append(table);
    wrapBox.append(wrap);

    const totalPages = Math.max(1, Math.ceil((od.total || 0) / (od.page_size || 50)));
    if (totalPages > 1) {
      const pager = el('div', 'pc-pager');
      pager.append(el('div', 'promo-meta-line', `第 ${state.drawer.ordersPage} / ${totalPages} 页`));
      const btns = el('div', 'pc-pager-btns');
      const prev = el('button', 'btn pc-btn-xs', '上一页');
      prev.type = 'button';
      prev.disabled = state.drawer.ordersPage <= 1;
      prev.addEventListener('click', () => {
        state.drawer.ordersPage -= 1;
        fetchDrawerOrders(detail.id);
      });
      const next = el('button', 'btn pc-btn-xs', '下一页');
      next.type = 'button';
      next.disabled = state.drawer.ordersPage >= totalPages;
      next.addEventListener('click', () => {
        state.drawer.ordersPage += 1;
        fetchDrawerOrders(detail.id);
      });
      btns.append(prev, next);
      pager.append(btns);
      wrapBox.append(pager);
    }
    return wrapBox;
  }

  function getColumnsForTab(tabKey) {
    if (tabKey === 'standard_coupon') {
      return [
        { key: 'name', label: '活动名称', sortKey: 'name' },
        { key: 'products', label: '产品' },
        { key: 'status', label: '状态', sortKey: 'status' },
        { key: 'schedule', label: '排期 (美西 PT)', sortKey: 'end_at' },
        { key: 'asin_count', label: 'ASIN', sortKey: 'asin_count', num: true },
        { key: 'benefit', label: '优惠规则', sortKey: 'benefit' },
        { key: 'clips', label: 'Clips', sortKey: 'clips', num: true },
        { key: 'redemptions', label: '兑换', sortKey: 'redemptions', num: true },
        { key: 'redemption_rate', label: '兑换率', sortKey: 'redemption_rate', num: true },
        { key: 'daily_units', label: '日均销量', sortKey: 'daily_units', num: true },
        { key: 'sales', label: '销售额', sortKey: 'sales', num: true },
        { key: 'estimated_fee', label: '预计费用', sortKey: 'estimated_fee', num: true },
        { key: 'budget', label: '预算 / 已耗', sortKey: 'budget_spent', num: true },
        { key: 'snapshot_date', label: '快照日期', sortKey: 'snapshot_date' },
      ];
    }
    if (tabKey === 'fixed_price_discount') {
      return [
        { key: 'name', label: '活动名称', sortKey: 'name' },
        { key: 'products', label: '产品' },
        { key: 'status', label: '状态', sortKey: 'status' },
        { key: 'schedule', label: '排期 (美西 PT)', sortKey: 'end_at' },
        { key: 'asin_count', label: 'ASIN', sortKey: 'asin_count', num: true },
        { key: 'daily_units', label: '日均销量', sortKey: 'daily_units', num: true },
        { key: 'fees', label: '费用率', sortKey: 'upfront_fee', num: true },
        { key: 'issues', label: '异常', num: true },
        { key: 'config_source', label: '数据来源' },
        { key: 'snapshot_date', label: '快照日期', sortKey: 'snapshot_date' },
      ];
    }
    if (tabKey === 'buy_x_get_y') {
      return [
        { key: 'name', label: '活动名称', sortKey: 'name' },
        { key: 'products', label: '产品' },
        { key: 'status', label: '状态', sortKey: 'status' },
        { key: 'schedule', label: '排期 (美西 PT)', sortKey: 'end_at' },
        { key: 'asin_count', label: 'ASIN', sortKey: 'asin_count', num: true },
        { key: 'purchase_req', label: '购买条件', sortKey: 'purchase_requirements' },
        { key: 'benefit', label: '优惠规则', sortKey: 'benefit' },
        { key: 'budget_only', label: '预算', sortKey: 'budget_config', num: true },
        { key: 'sales', label: '销售额', sortKey: 'sales', num: true },
        { key: 'units_sold', label: '销量', sortKey: 'units_sold', num: true },
        { key: 'daily_units', label: '日均销量', sortKey: 'daily_units', num: true },
        { key: 'conversion', label: '转化率', sortKey: 'conversion', num: true },
        { key: 'snapshot_date', label: '快照日期', sortKey: 'snapshot_date' },
      ];
    }
    // best_deal & lightning_deal
    return [
      { key: 'name', label: '活动名称', sortKey: 'name' },
      { key: 'products', label: '产品' },
      { key: 'status', label: '状态', sortKey: 'status' },
      { key: 'schedule', label: '排期 (美西 PT)', sortKey: 'end_at' },
      { key: 'asin_count', label: 'ASIN', sortKey: 'asin_count', num: true },
      { key: 'fees', label: '费率', sortKey: 'upfront_fee', num: true },
      { key: 'estimated_fee', label: '预计费用', sortKey: 'estimated_fee', num: true },
      { key: 'sales', label: '销售额', sortKey: 'sales', num: true },
      { key: 'units_sold', label: '销量', sortKey: 'units_sold', num: true },
      { key: 'daily_units', label: '日均销量', sortKey: 'daily_units', num: true },
      { key: 'glance_views', label: '浏览量', sortKey: 'glance_views', num: true },
      { key: 'conversion', label: '转化率', sortKey: 'conversion', num: true },
      { key: 'config_source', label: '来源' },
      { key: 'snapshot_date', label: '快照日期', sortKey: 'snapshot_date' },
    ];
  }

  function renderCell(row, colKey) {
    if (colKey === 'name') {
      const td = el('td', 'pc-name-cell');
      const title = el('div', 'pc-name-title', row.name || '-');
      title.title = row.name || '';
      const idStr = row.promotion_id || row.report_activity_id || `#${row.id}`;
      td.append(title, el('div', 'pc-name-id pc-mono', idStr));
      return td;
    }
    if (colKey === 'products') {
      const td = el('td', 'pc-products-cell');
      const list = Array.isArray(row.products) ? row.products : [];
      if (!list.length) {
        td.textContent = isNullish(row.asin_count) ? '全目录' : '-';
        return td;
      }
      td.title = list.map((p) => `${p.product} (${p.count})`).join('、');
      const wrap = el('div', 'pc-prod-tags');
      for (const p of list) {
        wrap.append(el('span', 'pc-prod-tag', `${p.product} (${p.count})`));
      }
      td.append(wrap);
      return td;
    }
    if (colKey === 'status') {
      const td = el('td', '');
      td.append(el('span', statusBadgeClass(row.status), row.status || '-'));
      return td;
    }
    if (colKey === 'schedule') {
      const td = el('td', 'pc-schedule-cell');
      td.append(
        el('div', '', formatPtTime(row.start_at)),
        el('div', 'pc-schedule-end', `~ ${formatPtTime(row.end_at)}`)
      );
      return td;
    }
    if (colKey === 'asin_count') {
      return el('td', 'is-num', isNullish(row.asin_count) ? '全目录' : fmtInt(row.asin_count));
    }
    if (colKey === 'benefit') return el('td', '', formatBenefit(row.benefit));
    if (colKey === 'purchase_req') return el('td', '', formatPurchaseReq(row.purchase_requirements));
    if (colKey === 'clips') return el('td', 'is-num', fmtInt(row.clips));
    if (colKey === 'redemptions') return el('td', 'is-num', fmtInt(row.redemptions));
    if (colKey === 'redemption_rate') return el('td', 'is-num', fmtPct(row.redemption_rate));
    if (colKey === 'sales') return el('td', 'is-num', fmtMoney(row.sales, row.sales_currency_code));
    if (colKey === 'units_sold') return el('td', 'is-num', fmtInt(row.units_sold));
    if (colKey === 'daily_units') return el('td', 'is-num', fmtDec1(row.daily_units));
    if (colKey === 'glance_views') return el('td', 'is-num', fmtInt(row.glance_views));
    if (colKey === 'conversion') return el('td', 'is-num', fmtPct(row.conversion));
    if (colKey === 'budget') {
      return el('td', 'is-num', `${formatBudget(row.budget_config)} / ${fmtMoney(row.budget_spent)}`);
    }
    if (colKey === 'budget_only') return el('td', 'is-num', formatBudget(row.budget_config));
    if (colKey === 'fees') return el('td', 'is-num', formatFeeSummary(row));
    if (colKey === 'estimated_fee') {
      const td = el('td', 'is-num', fmtMoney(row.estimated_fee));
      if (!isNullish(row.estimated_fee)) {
        td.title = `前置 ${fmtMoney(row.estimated_upfront_fee)} + 可变 ${fmtMoney(row.estimated_variable_fee)}`;
      }
      return td;
    }
    if (colKey === 'issues') {
      const cnt = Number(row.issue_count || 0);
      const td = el('td', 'is-num');
      td.append(el('span', cnt > 0 ? 'pc-badge is-warning' : '', fmtInt(cnt)));
      return td;
    }
    if (colKey === 'config_source') return el('td', 'pc-source-cell', row.config_source || '-');
    if (colKey === 'snapshot_date') return el('td', 'pc-mono', formatDateShort(row.snapshot_date));
    return el('td', '', '-');
  }

  function buildToolbar(tabKey, cfg, ts) {
    const card = el('section', 'promo-card promo-toolbar');
    const left = el('div', 'promo-toolbar-group');
    left.append(
      el('span', 'pc-type-title', cfg.label),
      el('span', 'pc-pill', 'US 站 · 美西排期 (PT)'),
      el('span', 'promo-meta-line', cfg.subtitle)
    );

    const right = el('div', 'promo-toolbar-group');
    const searchInput = el('input', 'promo-input');
    searchInput.type = 'search';
    searchInput.placeholder = '搜索活动名称 / Promotion ID…';
    searchInput.value = ts.query;
    searchInput.addEventListener('input', () => {
      ts.query = searchInput.value.trim();
      ts.page = 1;
      clearTimeout(state.searchTimer);
      state.searchTimer = setTimeout(() => fetchList(tabKey), 300);
    });
    searchInput.addEventListener('keydown', (e) => {
      if (e.key === 'Enter') {
        clearTimeout(state.searchTimer);
        ts.query = searchInput.value.trim();
        ts.page = 1;
        fetchList(tabKey);
      }
    });

    const statusSel = el('select', 'promo-select');
    statusSel.setAttribute('aria-label', '状态筛选');
    for (const st of cfg.statusOptions) {
      const opt = el('option', '', st || '全部状态');
      opt.value = st;
      if (st === ts.status) opt.selected = true;
      statusSel.append(opt);
    }
    statusSel.addEventListener('change', () => {
      ts.status = statusSel.value;
      ts.page = 1;
      fetchList(tabKey);
    });

    const sizeSel = el('select', 'promo-select');
    sizeSel.setAttribute('aria-label', '每页条数');
    for (const sz of [25, 50, 100]) {
      const opt = el('option', '', `${sz} 条/页`);
      opt.value = String(sz);
      if (sz === ts.pageSize) opt.selected = true;
      sizeSel.append(opt);
    }
    sizeSel.addEventListener('change', () => {
      ts.pageSize = Number(sizeSel.value) || 25;
      ts.page = 1;
      fetchList(tabKey);
    });

    const refreshBtn = el('button', 'btn', ts.loading ? '刷新中…' : '刷新');
    refreshBtn.type = 'button';
    refreshBtn.disabled = ts.loading;
    refreshBtn.addEventListener('click', () => fetchList(tabKey));

    right.append(searchInput, statusSel, sizeSel, refreshBtn);
    card.append(left, right);
    return card;
  }

  function buildKpiGrid(tabKey, ts) {
    const items = ts.data?.items || [];
    const total = ts.data?.total ?? 0;
    const activeCount = items.filter((r) => ['RUNNING', 'ACTIVE', 'UPCOMING', 'SCHEDULED', 'PROCESSING'].includes(String(r.status || '').toUpperCase())).length;
    const asinSum = items.reduce((acc, r) => acc + (Number(r.asin_count) || 0), 0);
    const salesSum = items.reduce((acc, r) => acc + (toNum(r.sales) || 0), 0);
    const unitsSum = items.reduce((acc, r) => acc + (toNum(r.units_sold) || 0), 0);
    const viewsSum = items.reduce((acc, r) => acc + (toNum(r.glance_views) || 0), 0);
    const clipsSum = items.reduce((acc, r) => acc + (toNum(r.clips) || 0), 0);
    const redeemSum = items.reduce((acc, r) => acc + (toNum(r.redemptions) || 0), 0);
    const spentSum = items.reduce((acc, r) => acc + (toNum(r.budget_spent) || 0), 0);
    const issueSum = items.reduce((acc, r) => acc + (Number(r.issue_count) || 0), 0);

    const totalDays = items.reduce((acc, r) => acc + (toNum(r.duration_days) || 0), 0);
    const pageDailyUnits = totalDays > 0 ? unitsSum / totalDays : null;
    const pageRedeemRate = clipsSum > 0 ? redeemSum / clipsSum : null;

    let cards = [];
    if (tabKey === 'standard_coupon') {
      cards = [
        ['活动总数', fmtInt(total), `当前页 ${items.length} 条`],
        ['进行中 / 待开始 (当页)', fmtInt(activeCount), 'Running / Upcoming'],
        ['当页覆盖 ASIN', fmtInt(asinSum), '含去重配置商品数'],
        ['当页累计销售额', fmtMoney(salesSum), `日均销量 ${fmtDec1(pageDailyUnits)} 件/天`],
        ['Clips / 兑换 (当页)', `${fmtInt(clipsSum)} / ${fmtInt(redeemSum)}`, `整体兑换率 ${fmtPct(pageRedeemRate)}`],
        ['预算已消耗 (当页)', fmtMoney(spentSum), 'Reports API 累计'],
      ];
    } else if (tabKey === 'fixed_price_discount') {
      cards = [
        ['活动总数', fmtInt(total), `当前页 ${items.length} 条`],
        ['进行中 / 待开始 (当页)', fmtInt(activeCount), 'Running / Upcoming'],
        ['当页覆盖 ASIN', fmtInt(asinSum), '仅统计 FIXED_PRICE'],
        ['异常提示数 (当页)', fmtInt(issueSum), '含活动与商品配置异常'],
        ['归因数据口径', '暂不支持', 'SP-API 未提供活动归因'],
        ['期间流量分析', '抽屉内查看', '支持导入期间销售与流量'],
      ];
    } else {
      const cvr = viewsSum > 0 ? unitsSum / viewsSum : null;
      cards = [
        ['活动总数', fmtInt(total), `当前页 ${items.length} 条`],
        ['进行中 / 待开始 (当页)', fmtInt(activeCount), 'Running / Upcoming'],
        ['当页覆盖 ASIN', fmtInt(asinSum), '点击行查看明细'],
        ['当页累计销售额', fmtMoney(salesSum), '活动累计净销售额'],
        ['当页累计销量', fmtInt(unitsSum), `加权日均 ${fmtDec1(pageDailyUnits)} 件/天 · 浏览 ${fmtInt(viewsSum)}`],
        ['当页综合转化率', fmtPct(cvr), '销量 / 浏览量'],
      ];
    }

    const grid = el('section', 'promo-kpi-grid');
    for (const [label, value, sub] of cards) {
      const box = el('div', 'promo-kpi-box');
      box.append(
        el('div', 'promo-kpi-label', label),
        el('div', 'promo-kpi-value', value),
        el('div', 'promo-kpi-sub', sub)
      );
      grid.append(box);
    }
    return grid;
  }

  function buildTableCard(tabKey, ts) {
    const card = el('section', 'promo-card');
    const items = ts.data?.items || [];
    const total = ts.data?.total ?? 0;
    const cols = getColumnsForTab(tabKey);

    const wrap = el('div', 'promo-table-wrap');
    const table = el('table', 'promo-table');
    const thead = document.createElement('thead');
    const hr = document.createElement('tr');
    for (const col of cols) {
      const isSorted = col.sortKey && ts.sort === col.sortKey;
      const arrow = isSorted ? (ts.direction === 'asc' ? ' ↑' : ' ↓') : '';
      const cls = (col.num ? 'is-num ' : '') + (col.sortKey ? 'is-sortable' : '');
      const th = el('th', cls.trim(), col.label + arrow);
      if (col.sortKey) {
        th.addEventListener('click', () => {
          if (ts.sort === col.sortKey) {
            ts.direction = ts.direction === 'asc' ? 'desc' : 'asc';
          } else {
            ts.sort = col.sortKey;
            ts.direction = 'desc';
          }
          ts.page = 1;
          fetchList(tabKey);
        });
      }
      hr.append(th);
    }
    hr.append(el('th', '', '操作'));
    thead.append(hr);
    table.append(thead);

    const tbody = document.createElement('tbody');
    if (!items.length) {
      const tr = document.createElement('tr');
      const td = el('td', 'empty-state', ts.loading ? '正在加载…' : '当前筛选条件下暂无促销活动');
      td.colSpan = cols.length + 1;
      tr.append(td);
      tbody.append(tr);
    } else {
      for (const row of items) {
        const tr = document.createElement('tr');
        tr.className = 'pc-clickable-row';
        tr.addEventListener('click', () => openDrawer(row.id));
        for (const col of cols) {
          tr.append(renderCell(row, col.key));
        }
        const tdOp = el('td', '');
        const btn = el('button', 'btn pc-btn-xs', '详情');
        btn.type = 'button';
        btn.addEventListener('click', (e) => {
          e.stopPropagation();
          openDrawer(row.id);
        });
        tdOp.append(btn);
        tr.append(tdOp);
        tbody.append(tr);
      }
    }
    table.append(tbody);
    wrap.append(table);
    card.append(wrap);

    // Pagination footer
    const totalPages = Math.max(1, Math.ceil(total / ts.pageSize));
    const pager = el('div', 'pc-pager');
    pager.append(el('div', 'promo-meta-line', `共 ${fmtInt(total)} 条 · 第 ${ts.page} / ${totalPages} 页`));
    const pagerBtns = el('div', 'pc-pager-btns');
    const prevBtn = el('button', 'btn pc-btn-xs', '上一页');
    prevBtn.type = 'button';
    prevBtn.disabled = ts.page <= 1 || ts.loading;
    prevBtn.addEventListener('click', () => {
      if (ts.page > 1) {
        ts.page -= 1;
        fetchList(tabKey);
      }
    });
    const nextBtn = el('button', 'btn pc-btn-xs', '下一页');
    nextBtn.type = 'button';
    nextBtn.disabled = ts.page >= totalPages || ts.loading;
    nextBtn.addEventListener('click', () => {
      if (ts.page < totalPages) {
        ts.page += 1;
        fetchList(tabKey);
      }
    });
    pagerBtns.append(prevBtn, nextBtn);
    pager.append(pagerBtns);
    card.append(pager);

    return card;
  }

  function buildView() {
    const tabKey = state.currentTab;
    const cfg = CATALOG_TABS[tabKey] || CATALOG_TABS.standard_coupon;
    const ts = tabStates[tabKey] || tabStates.standard_coupon;

    if (!ts.data && !ts.loading && !ts.unavailable && !ts.error) {
      fetchList(tabKey);
    }

    const shell = el('div', 'promo-shell');
    shell.append(buildToolbar(tabKey, cfg, ts));

    if (ts.unavailable) {
      const offline = el('section', 'promo-card pc-offline-card');
      offline.append(
        el('div', 'promo-chart-title', '促销数据库暂不可用（amazon_center）'),
        el('div', 'promo-meta-line', ts.error || '请确认 MySQL 服务已启动，或检查 .env 中的 PORTAL_PROMO_DB_* 配置。')
      );
      const retryBtn = el('button', 'btn btn-solid', '重新连接');
      retryBtn.type = 'button';
      retryBtn.addEventListener('click', () => fetchList(tabKey));
      offline.append(retryBtn);
      shell.append(offline);
      return shell;
    }

    if (!ts.data && ts.loading) {
      shell.append(el('div', 'promo-card empty-state', `正在加载 ${cfg.label} 数据…`));
      return shell;
    }

    if (!ts.data && ts.error) {
      const errCard = el('section', 'promo-card pc-offline-card');
      errCard.append(
        el('div', 'promo-chart-title', '加载失败'),
        el('div', 'promo-meta-line', ts.error)
      );
      const retryBtn = el('button', 'btn', '重试');
      retryBtn.type = 'button';
      retryBtn.addEventListener('click', () => fetchList(tabKey));
      errCard.append(retryBtn);
      shell.append(errCard);
      return shell;
    }

    shell.append(buildKpiGrid(tabKey, ts));
    shell.append(buildTableCard(tabKey, ts));
    return shell;
  }

  window.PromotionsCatalogView = {
    init(h) {
      host = h;
      fetchSummary();
    },
    isCatalogTab(tab) {
      return Object.prototype.hasOwnProperty.call(CATALOG_TABS, tab);
    },
    setTab(tab) {
      if (Object.prototype.hasOwnProperty.call(CATALOG_TABS, tab)) {
        state.currentTab = tab;
      }
    },
    onActivate() {
      const ts = tabStates[state.currentTab];
      if (ts && !ts.data && !ts.loading) {
        fetchList(state.currentTab);
      }
    },
    buildView,
    getTotalCount() {
      return state.summary?.total ?? 0;
    },
  };
})();
