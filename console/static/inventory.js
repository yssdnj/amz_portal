(() => {
  'use strict';

  const AGE_BUCKETS = [
    { key: '0_30', label: '0-30天', color: '#34d399' },
    { key: '31_60', label: '31-60天', color: '#22d3ee' },
    { key: '61_90', label: '61-90天', color: '#60a5fa' },
    { key: '91_180', label: '91-180天', color: '#a78bfa' },
    { key: '181_270', label: '181-270天', color: '#fbbf24' },
    { key: '271_365', label: '271-365天', color: '#fb923c' },
    { key: '366_455', label: '366-455天', color: '#f87171' },
    { key: '456_plus', label: '456+天', color: '#e11d48' },
  ];

  const invState = {
    tab: new URLSearchParams(location.search).get('inventory') === 'carriers' ? 'carriers' : 'overview',
    marketplace: 'US',
    // Tab 1 state
    overview: null,
    overviewLoading: false,
    productLine: '',
    lifecycle: '',
    alert: '',
    ageBucket: '',
    q: '',
    sortBy: 'aged_181_plus',
    sortDir: 'desc',
    syncTimer: null,
    // Tab 2 (restock) state
    restock: null,
    restockLoading: false,
    restockPlanCode: '',
    restockParams: {
      target_days: 80,
      weight_30d: 0.3,
      weight_14d: 0.3,
      weight_7d: 0.4,
      growth_factor: 1.0,
      daily_basis: 'weighted',
      aged_guard: false,
      aged_min_qty: 5,
      aged_min_pct: 30,
      aged_min_dos: 30,
    },
    restockProductLine: '',
    restockLifecycle: '',
    restockScope: 'template',
    restockOnlyNeed: false,
    restockOnlyRemaining: false,
    restockOnlyExceedPlan: false,
    restockQ: '',
    restockSortBy: 'template_order',
    restockSortDir: 'asc',
    restockGroupByProduct: true,
    restockCollapsedGroups: {},
    restockShipmentsOpen: false,
    restockShipmentsView: 'shipment', // 'shipment' | 'product'
    restockShipProdExpanded: {},
    restockShipProdFilter: '',
    restockShipQ: '',
    expandedShipments: {},
    shipmentSyncTimer: null,
    restockDirtyMap: {},
    // Tab 3 state
    storage: null,
    storageLoading: false,
    selectedMonth: '',
    storageGroupBy: 'parent_asin', // 'parent_asin' | 'product_line' | 'size_tier' | 'sku'
    storageSizeTier: '',
    storageProductLines: [],
    storageConditions: [],
    storageAgeTiers: [],
    storageDiagnosis: '',
    storageRefurbished: 'all',
    plShowMsf: true,
    plShowAis: true,
    storageQ: '',
    storageSortBy: 'total_fee',
    aisOnly: false,
    expandedGroups: {},
    umsfOpen: false,
  };

  function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  function isAdmin() {
    const roleEl = document.querySelector('.account-role');
    return roleEl && roleEl.textContent.trim() === '管理员';
  }

  function toast(msg) {
    const t = document.getElementById('toast');
    if (!t) return;
    t.textContent = msg;
    t.hidden = false;
    clearTimeout(t._timer);
    t._timer = setTimeout(() => { t.hidden = true; }, 3200);
  }

  function fmtNum(v, digits = 0) {
    if (v === null || v === undefined || Number.isNaN(Number(v))) return '—';
    return Number(v).toLocaleString('en-US', {
      minimumFractionDigits: digits,
      maximumFractionDigits: digits,
    });
  }

  const MARKETPLACE_CURRENCY = {
    US: 'USD',
    UK: 'GBP',
    DE: 'EUR',
    FR: 'EUR',
    IT: 'EUR',
    ES: 'EUR',
    JP: 'JPY',
    CA: 'CAD',
    AU: 'AUD',
  };
  const CURRENCY_SYMBOL = {
    USD: '$',
    GBP: '£',
    EUR: '€',
    JPY: '¥',
    CAD: 'CA$',
    AUD: 'A$',
  };

  function activeCurrencySymbol(currencyOverride) {
    const tabCurrency = invState.tab === 'storage_fees'
      ? invState.storage?.currency
      : invState.overview?.currency;
    const raw = currencyOverride
      || tabCurrency
      || invState.storage?.currency
      || invState.overview?.currency
      || MARKETPLACE_CURRENCY[String(invState.marketplace || 'US').toUpperCase()]
      || 'USD';
    const code = String(raw).trim().toUpperCase();
    return CURRENCY_SYMBOL[code] || (code + ' ');
  }

  function fmtMoney(v, currencyOverride) {
    if (v === null || v === undefined || Number.isNaN(Number(v))) return '—';
    return activeCurrencySymbol(currencyOverride) + fmtNum(v, 2);
  }

  function fmtSignedMoney(v, currencyOverride) {
    const n = Number(v || 0);
    const sign = n > 0 ? '+' : (n < 0 ? '-' : '');
    return sign + activeCurrencySymbol(currencyOverride) + fmtNum(Math.abs(n), 2);
  }

  function syncSidebarSubmenu() {
    const submenu = document.getElementById('submenu-inventory');
    if (submenu) {
      submenu.querySelectorAll('.side-nav-subitem').forEach((btn) => {
        btn.classList.toggle('active', btn.dataset.subtab === invState.tab);
      });
    }
    const activeNav = document.querySelector('.side-nav-item.active');
    if (activeNav && activeNav.dataset.view === 'inventory') {
      const titles = {
        overview: '库存全景与库龄预警',
        restock: 'FBA 补货测算',
        storage_fees: '月度仓储费与 UMSF',
        carriers: '物流商',
      };
      const titleEl = document.getElementById('view-title');
      if (titleEl) titleEl.textContent = `库存管理 · ${titles[invState.tab] || '库存全景与库龄预警'}`;
    }
  }

  function rerender() {
    const body = document.getElementById('content-body');
    const countEl = document.getElementById('count-inventory');
    if (countEl) countEl.textContent = String(getCount());
    syncSidebarSubmenu();
    if (!body) return;
    const activeNav = document.querySelector('.side-nav-item.active');
    if (activeNav && activeNav.dataset.view === 'inventory') {
      body.replaceChildren(buildView());
    }
  }

  function getCount() {
    return invState.overview?.summary?.total_skus ?? 0;
  }

  async function fetchOverview() {
    invState.overviewLoading = true;
    const params = new URLSearchParams({
      marketplace: invState.marketplace,
      sort_by: invState.sortBy,
      sort_dir: invState.sortDir,
      limit: '300',
    });
    if (invState.productLine) params.set('product_line', invState.productLine);
    if (invState.lifecycle) params.set('lifecycle', invState.lifecycle);
    if (invState.alert) params.set('alert', invState.alert);
    if (invState.ageBucket) params.set('age_bucket', invState.ageBucket);
    if (invState.q.trim()) params.set('q', invState.q.trim());

    try {
      const res = await fetch(`../api/inventory/overview?${params}`, { cache: 'no-store' });
      if (res.status === 401) { window.location.href = '../login'; return; }
      if (!res.ok) throw new Error('加载库存全景失败');
      invState.overview = await res.json();
      if (invState.overview?.sync?.running && !invState.syncTimer) {
        startSyncPolling();
      }
    } catch (err) {
      toast(err.message || '加载库存全景失败');
    } finally {
      invState.overviewLoading = false;
      rerender();
    }
  }

  async function fetchStorageFees(opts = {}) {
    invState.storageLoading = true;
    if (opts.rescan) rerender();
    const params = new URLSearchParams({
      marketplace: invState.marketplace,
      fee_type: invState.aisOnly ? 'ais' : 'all',
      group_by: invState.storageGroupBy,
      sort_by: invState.storageSortBy,
      limit: '200',
    });
    if (invState.selectedMonth) params.set('month', invState.selectedMonth);
    if (invState.storageSizeTier) params.set('size_tier', invState.storageSizeTier);
    if (invState.storageProductLines.length) params.set('product_line', invState.storageProductLines.join(','));
    if (invState.storageConditions.length) params.set('condition', invState.storageConditions.join(','));
    if (invState.storageAgeTiers.length) params.set('age_tier', invState.storageAgeTiers.join(','));
    if (invState.storageDiagnosis) params.set('diagnosis', invState.storageDiagnosis);
    if (invState.storageRefurbished !== 'all') params.set('refurbished', invState.storageRefurbished);
    if (invState.storageQ.trim()) params.set('q', invState.storageQ.trim());
    if (opts.rescan) params.set('rescan', '1');

    try {
      const res = await fetch(`../api/inventory/storage-fees?${params}`, { cache: 'no-store' });
      if (res.status === 401) { window.location.href = '../login'; return; }
      if (!res.ok) throw new Error('加载仓储费数据失败');
      invState.storage = await res.json();
      if (opts.rescan) {
        const imp = invState.storage?.source?.files_imported || 0;
        toast(imp > 0 ? `重新扫描完成：新增/更新 ${imp} 份报表` : '重新扫描完成：目录无新增或变更文件');
      }
    } catch (err) {
      toast(err.message || '加载仓储费数据失败');
    } finally {
      invState.storageLoading = false;
      rerender();
    }
  }

  function buildRestockExportUrl() {
    const p = invState.restockParams;
    const params = new URLSearchParams({
      tab: 'restock',
      marketplace: invState.marketplace,
      scope: invState.restockScope,
      sort_by: invState.restockSortBy,
      sort_dir: invState.restockSortDir,
      target_days: String(p.target_days),
      weight_30d: String(p.weight_30d),
      weight_14d: String(p.weight_14d),
      weight_7d: String(p.weight_7d),
      growth_factor: String(p.growth_factor),
      daily_basis: p.daily_basis,
    });
    if (p.aged_guard) {
      params.set('aged_guard', '1');
      params.set('aged_min_qty', String(p.aged_min_qty));
      params.set('aged_min_pct', String(p.aged_min_pct));
      params.set('aged_min_dos', String(p.aged_min_dos));
    }
    const planCode = invState.restockPlanCode || invState.restock?.plan_code || '';
    if (planCode) params.set('plan_code', planCode);
    if (invState.restockProductLine) params.set('product_line', invState.restockProductLine);
    if (invState.restockLifecycle) params.set('lifecycle', invState.restockLifecycle);
    if (invState.restockOnlyNeed) params.set('only_need_restock', '1');
    if (invState.restockOnlyRemaining) params.set('only_remaining_to_ship', '1');
    if (invState.restockOnlyExceedPlan) params.set('only_exceed_plan', '1');
    if (invState.restockQ.trim()) params.set('q', invState.restockQ.trim());
    return `../api/inventory/export?${params}`;
  }

  async function fetchRestock(opts = {}) {
    invState.restockLoading = true;
    const params = new URLSearchParams({
      marketplace: invState.marketplace,
      scope: invState.restockScope,
      sort_by: invState.restockSortBy,
      sort_dir: invState.restockSortDir,
      limit: '500',
    });
    if (invState.restockPlanCode) params.set('plan_code', invState.restockPlanCode);
    if (opts.useLocalParams) {
      const p = invState.restockParams;
      params.set('target_days', String(p.target_days));
      params.set('weight_30d', String(p.weight_30d));
      params.set('weight_14d', String(p.weight_14d));
      params.set('weight_7d', String(p.weight_7d));
      params.set('growth_factor', String(p.growth_factor));
      params.set('daily_basis', p.daily_basis);
      if (p.aged_guard) {
        params.set('aged_guard', '1');
        params.set('aged_min_qty', String(p.aged_min_qty));
        params.set('aged_min_pct', String(p.aged_min_pct));
        params.set('aged_min_dos', String(p.aged_min_dos));
      }
    }
    if (invState.restockProductLine) params.set('product_line', invState.restockProductLine);
    if (invState.restockLifecycle) params.set('lifecycle', invState.restockLifecycle);
    if (invState.restockOnlyNeed) params.set('only_need_restock', '1');
    if (invState.restockOnlyRemaining) params.set('only_remaining_to_ship', '1');
    if (invState.restockOnlyExceedPlan) params.set('only_exceed_plan', '1');
    if (invState.restockQ.trim()) params.set('q', invState.restockQ.trim());

    try {
      const res = await fetch(`../api/inventory/restock?${params}`, { cache: 'no-store' });
      if (res.status === 401) { window.location.href = '../login'; return; }
      if (!res.ok) throw new Error('加载补货测算数据失败');
      const data = await res.json();
      invState.restock = data;
      invState.restockPlanCode = data.plan_code || invState.restockPlanCode;
      if (!opts.useLocalParams && data.settings) {
        invState.restockParams = {
          target_days: Number(data.settings.target_days ?? 80),
          weight_30d: Number(data.settings.weight_30d ?? 0.3),
          weight_14d: Number(data.settings.weight_14d ?? 0.3),
          weight_7d: Number(data.settings.weight_7d ?? 0.4),
          growth_factor: Number(data.settings.growth_factor ?? 1.0),
          daily_basis: data.settings.daily_basis || 'weighted',
          aged_guard: Boolean(invState.restockParams.aged_guard),
          aged_min_qty: Number(invState.restockParams.aged_min_qty ?? 5),
          aged_min_pct: Number(invState.restockParams.aged_min_pct ?? 30),
          aged_min_dos: Number(invState.restockParams.aged_min_dos ?? 30),
        };
      }
      if (invState.restock?.shipment_sync?.running && !invState.shipmentSyncTimer) {
        startShipmentSyncPolling();
      }
      invState.restockDirtyMap = {};
    } catch (err) {
      toast(err.message || '加载补货测算数据失败');
    } finally {
      invState.restockLoading = false;
      rerender();
    }
  }

  function startShipmentSyncPolling() {
    clearInterval(invState.shipmentSyncTimer);
    invState.shipmentSyncTimer = setInterval(async () => {
      try {
        const planCode = invState.restockPlanCode || invState.restock?.plan_code || '';
        const res = await fetch(`../api/inventory/shipments?marketplace=${encodeURIComponent(invState.marketplace)}&plan_month=${encodeURIComponent(planCode)}`, { cache: 'no-store' });
        if (!res.ok) return;
        const st = await res.json();
        const sync = st.sync || {};
        if (invState.restock) invState.restock.shipment_sync = sync;
        if (!sync.running) {
          clearInterval(invState.shipmentSyncTimer);
          invState.shipmentSyncTimer = null;
          toast(sync.last_error ? ('货件同步失败: ' + sync.last_error) : '本月 FBA 货件同步已完成');
          fetchRestock({ useLocalParams: true });
        }
      } catch (_) {}
    }, 2500);
  }

  async function triggerShipmentSync() {
    const planCode = invState.restockPlanCode || invState.restock?.plan_code || '';
    try {
      const res = await fetch('../api/inventory/sync-shipments', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'x-portal-control': '1' },
        body: JSON.stringify({ marketplace: invState.marketplace, plan_code: planCode }),
      });
      if (!res.ok) {
        const err = await res.json().catch(() => ({}));
        throw new Error(err.detail || '启动货件同步失败');
      }
      toast('已启动 SP-API 本月 FBA 货件同步…');
      if (invState.restock) {
        invState.restock.shipment_sync = { ...(invState.restock.shipment_sync || {}), running: true };
      }
      rerender();
      startShipmentSyncPolling();
    } catch (err) {
      toast(err.message || '货件同步请求失败');
    }
  }

  function startSyncPolling() {
    clearInterval(invState.syncTimer);
    invState.syncTimer = setInterval(async () => {
      try {
        const res = await fetch('../api/inventory/sync-status', { cache: 'no-store' });
        if (!res.ok) return;
        const st = await res.json();
        if (invState.overview) invState.overview.sync = st;
        if (!st.running) {
          clearInterval(invState.syncTimer);
          invState.syncTimer = null;
          toast(st.last_error ? ('同步失败: ' + st.last_error) : '实时库龄同步已完成');
          fetchOverview();
        }
      } catch (_) {}
    }, 2500);
  }

  async function triggerPlanningSync() {
    try {
      const res = await fetch('../api/inventory/sync-planning', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'x-portal-control': '1' },
        body: JSON.stringify({ marketplace: invState.marketplace }),
      });
      if (!res.ok) {
        const err = await res.json().catch(() => ({}));
        throw new Error(err.detail || '启动同步失败');
      }
      toast('已启动 SP-API 实时库龄同步…');
      if (invState.overview?.sync) invState.overview.sync.running = true;
      rerender();
      startSyncPolling();
    } catch (err) {
      toast(err.message || '同步请求失败');
    }
  }

  function buildTopbar() {
    const bar = el('div', 'inv-topbar');
    const left = el('div', 'inv-topbar-left');

    if (invState.tab === 'storage_fees') {
      const src = invState.storage?.source;
      if (!src) {
        left.append(el('span', '', invState.storageLoading ? '正在自动扫描仓储费目录…' : ''));
      } else if (!src.configured) {
        left.append(el('span', '', `站点 ${invState.marketplace} 未配置本地仓储费目录`));
      } else if (!src.exists) {
        left.append(el('span', 'inv-badge inv-badge-danger', (src.errors && src.errors[0]) || `目录不存在: ${src.directory}`));
      } else {
        const bk = src.files_by_kind || {};
        const scanTime = src.last_scan_at ? new Date(src.last_scan_at).toLocaleTimeString('zh-CN', { hour12: false }) : '';
        const parts = [
          `数据源：${src.directory}`,
          `${src.files_total || 0} 份 CSV（MSF ${bk.msf || 0} / AIS ${bk.ais || 0} / UMSF ${bk.umsf_comparison || 0}）`,
        ];
        if ((src.files_imported || 0) > 0) parts.push(`新增/更新 ${src.files_imported} 份`);
        if (scanTime) parts.push(`扫描于 ${scanTime}`);
        const metaRow = el('div', 'inv-meta-row');
        for (const part of parts) {
          metaRow.append(el('span', 'inv-source-text', part));
        }
        left.append(metaRow);
        if (src.errors && src.errors.length) {
          left.append(el('span', 'inv-badge inv-badge-danger', `异常 ${src.errors.length} 个文件：${src.errors[0]}`));
        }
        const rescanBtn = el('button', 'inv-rescan-btn', invState.storageLoading ? '扫描中…' : '重新扫描');
        rescanBtn.type = 'button';
        rescanBtn.disabled = invState.storageLoading;
        rescanBtn.addEventListener('click', () => fetchStorageFees({ rescan: true }));
        left.append(rescanBtn);
      }
    } else if (invState.tab === 'restock') {
      const r = invState.restock;
      const metaRow = el('div', 'inv-meta-row');
      const snap = r?.snapshot_date || invState.overview?.summary?.snapshot_date || '未同步';
      metaRow.append(
        el('span', '', `实时库存快照：${snap}`),
        el('span', '', `计划期数：${invState.restockPlanCode || r?.plan_code || '当期'}`),
        el('span', '', `共 ${fmtNum(r?.summary?.total_skus || 0)} SKU`)
      );
      left.append(metaRow);
    } else if (invState.overview) {
      const s = invState.overview.summary || {};
      const snapMeta = el('div', 'inv-meta-row');
      snapMeta.append(
        el('span', '', `实时库龄快照：${s.snapshot_date || '未同步'}`),
        el('span', '', `共 ${fmtNum(s.total_skus)} SKU`)
      );
      left.append(snapMeta);
    }

    const right = el('div', 'inv-topbar-right');
    if (invState.tab === 'restock') {
      const plans = invState.restock?.available_plans || [];
      const curPlan = invState.restockPlanCode || invState.restock?.plan_code || '';
      const planSel = el('select', 'inv-select');
      planSel.setAttribute('aria-label', '补货计划期数');
      for (const pc of plans) {
        const opt = el('option', '', pc);
        opt.value = pc;
        if (pc === curPlan) opt.selected = true;
        planSel.append(opt);
      }
      const newOpt = el('option', '', '+ 新建期数…');
      newOpt.value = '__new__';
      planSel.append(newOpt);
      planSel.addEventListener('change', () => {
        if (planSel.value === '__new__') {
          const code = window.prompt('请输入新计划期数（如 2027-01 或 US2701）：', '');
          if (code && code.trim()) {
            invState.restockPlanCode = code.trim();
            fetchRestock();
          } else {
            planSel.value = curPlan;
          }
          return;
        }
        invState.restockPlanCode = planSel.value;
        fetchRestock();
      });
      right.append(planSel);
    }

    const globalMkt = window.ConsoleHost?.getMarketplace?.() ?? '';
    const mktNote = el(
      'span',
      'inv-age-pill',
      globalMkt === '' ? `单站视角 · ${invState.marketplace}` : `站点 · ${invState.marketplace}`
    );
    mktNote.style.cursor = 'default';
    if (globalMkt === '') {
      mktNote.title = '库存与仓储费按单站币种/仓库统计，全局选「全部」时默认显示 US';
    }
    right.append(mktNote);

    const exportParams = new URLSearchParams({
      tab: invState.tab,
      marketplace: invState.marketplace,
    });
    if (invState.tab === 'storage_fees') {
      if (invState.selectedMonth) exportParams.set('month', invState.selectedMonth);
      if (invState.aisOnly) exportParams.set('fee_type', 'ais');
      if (invState.storageSizeTier) exportParams.set('size_tier', invState.storageSizeTier);
      if (invState.storageProductLines.length) exportParams.set('product_line', invState.storageProductLines.join(','));
      if (invState.storageConditions.length) exportParams.set('condition', invState.storageConditions.join(','));
      if (invState.storageAgeTiers.length) exportParams.set('age_tier', invState.storageAgeTiers.join(','));
      if (invState.storageDiagnosis) exportParams.set('diagnosis', invState.storageDiagnosis);
      if (invState.storageRefurbished !== 'all') exportParams.set('refurbished', invState.storageRefurbished);
      if (invState.storageQ.trim()) exportParams.set('q', invState.storageQ.trim());
    }
    const expLink = el('a', 'btn', '导出 CSV');
    if (invState.tab === 'restock') {
      expLink.id = 'inv-restock-export-link';
      expLink.href = buildRestockExportUrl();
    } else {
      expLink.href = `../api/inventory/export?${exportParams}`;
    }
    right.append(expLink);

    if (invState.tab === 'restock') {
      const shipRunning = Boolean(invState.restock?.shipment_sync?.running);
      const syncShipBtn = el('button', 'btn', shipRunning ? '同步货件中…' : '同步本月货件 (SP-API)');
      syncShipBtn.type = 'button';
      syncShipBtn.disabled = shipRunning;
      syncShipBtn.addEventListener('click', triggerShipmentSync);
      right.append(syncShipBtn);

      const dirtyCount = Object.keys(invState.restockDirtyMap || {}).length;
      const saveAllBtn = el('button', 'btn btn-solid', dirtyCount ? `全部保存 (${dirtyCount})` : '全部保存');
      saveAllBtn.id = 'inv-restock-save-all';
      saveAllBtn.type = 'button';
      saveAllBtn.setAttribute('data-restock-save-all', '1');
      saveAllBtn.disabled = dirtyCount === 0;
      saveAllBtn.addEventListener('click', saveDirtyRestockItems);
      right.append(saveAllBtn);
    }

    if (invState.tab === 'storage_fees') {
      const rulesBtn = el('button', 'btn', '官方收费规则');
      rulesBtn.type = 'button';
      rulesBtn.addEventListener('click', openStorageRulesModal);
      right.append(rulesBtn);
    }

    if (invState.tab === 'overview' && isAdmin()) {
      const running = Boolean(invState.overview?.sync?.running);
      const syncBtn = el('button', 'btn btn-solid', running ? '同步中…' : '同步实时库龄 (SP-API)');
      syncBtn.type = 'button';
      syncBtn.disabled = running;
      syncBtn.addEventListener('click', triggerPlanningSync);
      right.append(syncBtn);
    }

    bar.append(left, right);
    return bar;
  }

  function openStorageRulesModal() {
    document.querySelectorAll('.inv-modal-backdrop').forEach((n) => n.remove());
    const backdrop = el('div', 'inv-modal-backdrop');
    const modal = el('div', 'inv-modal');
    modal.setAttribute('role', 'dialog');
    modal.setAttribute('aria-modal', 'true');
    modal.setAttribute('aria-label', 'Amazon FBA 仓储费与超龄附加费官方规则');

    const head = el('div', 'inv-modal-head');
    const titleGroup = el('div', 'inv-title-group');
    titleGroup.append(
      el('div', 'inv-card-title', 'Amazon FBA 官方收费规则说明'),
      el('span', 'inv-tag', '美国站 US'),
      el('span', 'inv-tag', '已核对 Seller Central 官方原文')
    );
    const closeBtn = el('button', 'inv-modal-close', '×');
    closeBtn.type = 'button';
    closeBtn.setAttribute('aria-label', '关闭');
    head.append(titleGroup, closeBtn);

    const body = el('div', 'inv-modal-body');
    body.innerHTML = `
      <div class="inv-rule-section">
        <h4>淡旺季费用区别速览（淡季 1–9 月 vs 旺季 10–12 月）</h4>
        <div class="inv-table-wrap">
          <table class="inv-table">
            <thead>
              <tr><th>费用类型</th><th>是否分淡旺季</th><th>具体差异（US 非危险品）</th></tr>
            </thead>
            <tbody>
              <tr><td><strong>月度仓储费（MSF 基础费）</strong></td><td><strong>有（差距很大）</strong></td><td>标准尺寸 $0.78 → <strong>$2.40</strong>（约 3.1 倍）；大件 $0.56 → <strong>$1.40</strong>（2.5 倍）</td></tr>
              <tr><td><strong>仓储利用率附加费（SUS）</strong></td><td>无</td><td>淡季与旺季叠加的各周数阶梯金额完全一致（如 22–28 周全年 +$0.44）</td></tr>
              <tr><td><strong>超龄库存附加费（AIS）</strong></td><td>无</td><td>全年 1–12 月费率相同，仅按库龄档位计费，旺季不额外涨价</td></tr>
              <tr><td><strong>2027-02 统一月度仓储费（UMSF）</strong></td><td><strong>有</strong></td><td>旺季在全库龄档的淡季费率基础上统一加收：标准 <strong>+$1.62/cu.ft</strong>、大件 <strong>+$0.84/cu.ft</strong></td></tr>
            </tbody>
          </table>
        </div>
      </div>
      <div class="inv-rule-section">
        <h4>1. 月度库存仓储费（MSF）与仓储利用率附加费（SUS）（2027-01-31 前现行）</h4>
        <ul>
          <li><strong>扣款与计算：</strong>按日均占用体积（立方英尺 cu.ft）按月汇总，通常在<strong>次月 7–15 日</strong>扣款；未包含待移除库存。</li>
          <li><strong>仓储利用率附加费（SUS）触发条件：</strong>同时满足 ① 专业卖家 ② US 站首次入库超过 365 天 ③ 该尺寸分段日均在库 ≥ 25 cu.ft ④ 过去 13 周仓储利用率比率（日均在库体积 ÷ 日均发货体积 ÷ 7）<strong>&gt; 22 周</strong>，对库龄 <strong>&gt; 30 天</strong> 的库存加收：</li>
        </ul>
        <div class="inv-table-wrap">
          <table class="inv-table">
            <thead>
              <tr><th>非危险品 / 利用率比率</th><th class="num">标准尺寸 淡季(1–9月)</th><th class="num">标准尺寸 旺季(10–12月)</th><th class="num">大件 淡季(1–9月)</th><th class="num">大件 旺季(10–12月)</th></tr>
            </thead>
            <tbody>
              <tr><td>基础月仓储费（&lt; 22 周 / 豁免）</td><td class="num">$0.78</td><td class="num">$2.40</td><td class="num">$0.56</td><td class="num">$1.40</td></tr>
              <tr><td>22 – 28 周（含 SUS）</td><td class="num">$1.22 (+$0.44)</td><td class="num">$2.84 (+$0.44)</td><td class="num">$0.79 (+$0.23)</td><td class="num">$1.63 (+$0.23)</td></tr>
              <tr><td>28 – 36 周（含 SUS）</td><td class="num">$1.54 (+$0.76)</td><td class="num">$3.16 (+$0.76)</td><td class="num">$1.02 (+$0.46)</td><td class="num">$1.86 (+$0.46)</td></tr>
              <tr><td>36 – 44 周（含 SUS）</td><td class="num">$1.94 (+$1.16)</td><td class="num">$3.56 (+$1.16)</td><td class="num">$1.19 (+$0.63)</td><td class="num">$2.03 (+$0.63)</td></tr>
              <tr><td>44 – 52 周（含 SUS）</td><td class="num">$2.36 (+$1.58)</td><td class="num">$3.98 (+$1.58)</td><td class="num">$1.32 (+$0.76)</td><td class="num">$2.16 (+$0.76)</td></tr>
              <tr><td>52+ 周（含 SUS）</td><td class="num">$2.66 (+$1.88)</td><td class="num">$4.28 (+$1.88)</td><td class="num">$1.82 (+$1.26)</td><td class="num">$2.66 (+$1.26)</td></tr>
              <tr><td>危险品（Hazmat）</td><td class="num">$0.99</td><td class="num">$3.63</td><td class="num">$0.78</td><td class="num">$2.43</td></tr>
            </tbody>
          </table>
        </div>
      </div>
      <div class="inv-rule-section">
        <h4>2. 超龄库存附加费（AIS，2026-01-16 起生效，2027-01-31 前有效）</h4>
        <ul>
          <li><strong>快照与扣款时间：</strong>每月 <strong>15 日</strong> 按先进先出（FIFO）对全网库龄快照，通常在 <strong>18–22 日</strong> 扣款（在月仓储费之外另行收取）。</li>
          <li><strong>免计费截止点：</strong>在 <strong>每月 14 日 23:59 (PT)</strong> 前提交移除/弃置订单，即使尚未物理移出，也不会计入当月超龄费。</li>
        </ul>
        <div class="inv-table-wrap">
          <table class="inv-table">
            <thead>
              <tr><th>库龄档位</th><th class="num">2026-01-16 起 US 站收费（按月）</th><th>说明</th></tr>
            </thead>
            <tbody>
              <tr><td>181 – 210 天</td><td class="num">$0.50 / cu.ft</td><td>服饰、鞋靴、箱包、珠宝、手表除外</td></tr>
              <tr><td>211 – 240 天</td><td class="num">$1.00 / cu.ft</td><td>服饰、鞋靴、箱包、珠宝、手表除外</td></tr>
              <tr><td>241 – 270 天</td><td class="num">$1.50 / cu.ft</td><td>服饰、鞋靴、箱包、珠宝、手表除外</td></tr>
              <tr><td>271 – 300 天</td><td class="num">$5.45 / cu.ft</td><td>全品类适用，费率大幅跳升</td></tr>
              <tr><td>301 – 330 天</td><td class="num">$5.70 / cu.ft</td><td>全品类适用</td></tr>
              <tr><td>331 – 365 天</td><td class="num">$5.90 / cu.ft</td><td>全品类适用</td></tr>
              <tr><td>366 – 455 天</td><td class="num">$6.90 / cu.ft 或 $0.30 / 件</td><td>二者取较高者（2026-01-16 前旧规为 $0.15/件）</td></tr>
              <tr><td>456+ 天</td><td class="num">$7.90 / cu.ft 或 $0.35 / 件</td><td>二者取较高者，建议优先清仓/移除</td></tr>
            </tbody>
          </table>
        </div>
      </div>
      <div class="inv-rule-section">
        <h4>3. 2027-02-01 起统一月度仓储费（UMSF）新规</h4>
        <div class="inv-rule-note">
          自 <strong>2027 年 2 月 1 日</strong> 起，亚马逊取消仓储利用率附加费（SUS）与独立的超龄附加费（AIS），合并为按库龄分档的单一 <strong>统一月度仓储费（UMSF）</strong>（按各库龄档日均在库体积汇总，月末按 FNSKU 统一计费）。
        </div>
        <div class="inv-table-wrap">
          <table class="inv-table">
            <thead>
              <tr><th>UMSF 库龄档（淡季 1–9 月 / 非危险品）</th><th class="num">标准尺寸</th><th class="num">大件（Bulky &amp; Oversize）</th></tr>
            </thead>
            <tbody>
              <tr><td>0 – 180 天</td><td class="num">$0.78 / cu.ft</td><td class="num">$0.56 / cu.ft</td></tr>
              <tr><td>181 – 270 天（普通品类 / 服饰鞋包等）</td><td class="num">$2.78 / $1.78</td><td class="num">$2.56 / $1.56</td></tr>
              <tr><td>271 – 365 天</td><td class="num">$6.68 / cu.ft</td><td class="num">$6.46 / cu.ft</td></tr>
              <tr><td>366 – 455 天（取较高者）</td><td class="num">$7.68/ft³ 或 $0.78/ft³+$0.30/件</td><td class="num">$7.46/ft³ 或 $0.56/ft³+$0.30/件</td></tr>
              <tr><td>456+ 天（取较高者）</td><td class="num">$8.68/ft³ 或 $0.78/ft³+$0.35/件</td><td class="num">$8.46/ft³ 或 $0.56/ft³+$0.35/件</td></tr>
              <tr><td>旺季（10–12 月）在淡季基础上加收</td><td class="num">+$1.62 / cu.ft</td><td class="num">+$0.84 / cu.ft</td></tr>
            </tbody>
          </table>
        </div>
        <div class="inv-rule-links">
          <a href="https://sellercentral.amazon.com/help/hub/reference/G3EDYEF6KUCFQTNM" target="_blank" rel="noopener">官方文档：月度库存仓储费 ↗</a>
          <a href="https://sellercentral.amazon.com/help/hub/reference/GJQNPA23YWVA4SBD" target="_blank" rel="noopener">官方文档：超龄库存附加费 ↗</a>
          <a href="https://sellercentral.amazon.com/help/hub/reference/GVZX6EAEL2KZ3SGA" target="_blank" rel="noopener">官方文档：统一月度仓储费 (UMSF) ↗</a>
          <a href="https://sellercentral.amazon.com/help/hub/reference/external/G201411300" target="_blank" rel="noopener">官方文档：2027 年美国销售佣金及 FBA 费用总览 ↗</a>
        </div>
      </div>
      <div class="inv-rule-section">
        <h4>4. 2027 年低库存水平费与其他 FBA 费用更新</h4>
        <ul>
          <li><strong>2027-02-01 低库存水平费（Low-Inventory-Level Fee）评估逻辑优化：</strong>由现行“按过去 30 天和 90 天销量评估”改为“按评估日期<strong>前后各 4 周</strong>实际发货量评估”，仅当仍低于 <strong>28 天</strong>供货天数时收取，减少偶发爆单、季末收尾及清仓尾部商品被误收的情况。</li>
          <li><strong>2027-01-15 FBA 配送费与燃油附加费：</strong>FBA 每件售出商品的配送费平均上涨 <strong>$0.19</strong>（约占平均售价 0.8%）；2026 年 4 月推出的 <strong>FBA 燃油和物流附加费</strong>保持不变。</li>
        </ul>
      </div>
    `;

    const closeModal = () => {
      document.removeEventListener('keydown', onKeyDown);
      backdrop.remove();
    };
    const onKeyDown = (e) => {
      if (e.key === 'Escape') closeModal();
    };
    closeBtn.addEventListener('click', closeModal);
    backdrop.addEventListener('click', (e) => {
      if (e.target === backdrop) closeModal();
    });
    document.addEventListener('keydown', onKeyDown);

    modal.append(head, body);
    backdrop.append(modal);
    document.body.append(backdrop);
  }

  function makeKpiCard(label, val, sub, tone = '') {
    const card = el('div', 'inv-kpi-card' + (tone ? ` inv-kpi-${tone}` : ''));
    card.append(el('div', 'inv-kpi-label', label));
    card.append(el('div', 'inv-kpi-val', val));
    if (sub) card.append(el('div', 'inv-kpi-sub', sub));
    return card;
  }

  function buildOverviewTab() {
    const frag = document.createDocumentFragment();
    const data = invState.overview;
    if (!data) {
      frag.append(el('div', 'empty-state', invState.overviewLoading ? '正在加载库存全景数据…' : '暂无数据，请点击右上角「同步实时库龄 (SP-API)」'));
      return frag;
    }

    const s = data.summary || {};
    const kpi = el('div', 'inv-kpi-grid');
    kpi.append(
      makeKpiCard('FBA 可售库存', fmtNum(s.total_available), `SKU 总数 ${fmtNum(s.total_skus)} | 快照 ${s.snapshot_date || '未同步'}`, 'ok'),
      makeKpiCard('FBA 在途库存', fmtNum(s.total_inbound), `预留 ${fmtNum(s.total_reserved)} | 本地仓 ${fmtNum(s.total_local)}`, 'info'),
      makeKpiCard('181+ 超龄库存', fmtNum(s.aged_181_plus), `涉及 ${fmtNum(s.aged_181_skus)} 个 SKU`, s.aged_181_plus > 0 ? 'danger' : ''),
      makeKpiCard('91-180 准超龄', fmtNum(s.aging_91_180), `涉及 ${fmtNum(s.aging_91_180_skus)} 个 SKU`, s.aging_91_180 > 0 ? 'warn' : ''),
      makeKpiCard('冗余 / 低库存风险', `${fmtNum(s.excess_qty)} 件`, `冗余 ${fmtNum(s.excess_skus)} SKU | 低库存费风险 ${fmtNum(s.low_inv_risk_skus)} SKU`, s.low_inv_risk_skus > 0 ? 'warn' : ''),
      makeKpiCard('下月预估总仓储费', fmtMoney(s.est_total_next_fee), `基础 ${fmtMoney(s.est_next_month_storage)} + 超龄 ${fmtMoney(s.est_next_ais)}`, s.est_next_ais > 100 ? 'danger' : '')
    );
    frag.append(kpi);

    // 8-segment age distribution bar
    const ageCard = el('div', 'inv-card');
    const ageHead = el('div', 'inv-card-head');
    ageHead.append(
      el('div', 'inv-card-title', '实时库龄分布（点击分段筛选 SKU）'),
      el('div', 'inv-card-sub', invState.ageBucket ? `已筛选库龄段：${AGE_BUCKETS.find((b) => b.key === invState.ageBucket)?.label || invState.ageBucket}` : '181 天以上在 2027-02 UMSF 新规下费率显著阶梯上调')
    );
    ageCard.append(ageHead);

    const buckets = s.age_buckets || {};
    const totalAgedUnits = AGE_BUCKETS.reduce((acc, b) => acc + Number(buckets[b.key] || 0), 0);
    const bar = el('div', 'inv-age-bar');
    const legend = el('div', 'inv-age-legend');

    for (const b of AGE_BUCKETS) {
      const cnt = Number(buckets[b.key] || 0);
      const pct = totalAgedUnits > 0 ? (cnt / totalAgedUnits) * 100 : 0;
      if (cnt > 0) {
        const seg = el('button', 'inv-age-seg' + (invState.ageBucket && invState.ageBucket !== b.key ? ' dimmed' : ''));
        seg.type = 'button';
        seg.style.width = `${Math.max(pct, 1.2)}%`;
        seg.style.background = b.color;
        seg.title = `${b.label}: ${fmtNum(cnt)} 件 (${pct.toFixed(1)}%)`;
        seg.addEventListener('click', () => {
          invState.ageBucket = invState.ageBucket === b.key ? '' : b.key;
          fetchOverview();
        });
        bar.append(seg);
      }

      const pill = el('button', 'inv-age-pill' + (invState.ageBucket === b.key ? ' active' : ''));
      pill.type = 'button';
      const dot = el('span', 'inv-age-dot');
      dot.style.background = b.color;
      pill.append(dot, el('span', '', `${b.label}: ${fmtNum(cnt)} (${pct.toFixed(1)}%)`));
      pill.addEventListener('click', () => {
        invState.ageBucket = invState.ageBucket === b.key ? '' : b.key;
        fetchOverview();
      });
      legend.append(pill);
    }
    ageCard.append(bar, legend);
    frag.append(ageCard);

    // Filter bar
    const filterBar = el('div', 'inv-filter-bar');
    const pills = el('div', 'inv-pill-group');
    for (const [val, label] of [
      ['', '全部'],
      ['aged_181', '超龄 181+'],
      ['aging_91_180', '准超龄 91-180'],
      ['excess', '冗余库存'],
      ['low_inv_risk', '低库存费风险'],
      ['low_stock', '低可售 (<50)'],
    ]) {
      const p = el('button', 'inv-pill' + (invState.alert === val ? ' active' : ''), label);
      p.type = 'button';
      p.addEventListener('click', () => {
        invState.alert = val;
        fetchOverview();
      });
      pills.append(p);
    }

    const ctrls = el('div', 'inv-filter-controls');
    const plSel = el('select', 'inv-select');
    plSel.append(el('option', '', '全部产品线'));
    plSel.firstChild.value = '';
    for (const pl of data.facets?.product_lines || []) {
      const o = el('option', '', pl);
      o.value = pl;
      if (invState.productLine === pl) o.selected = true;
      plSel.append(o);
    }
    plSel.addEventListener('change', () => { invState.productLine = plSel.value; fetchOverview(); });

    const lcSel = el('select', 'inv-select');
    const lcNames = { new: '新品', mature: '成熟老品', tail: '尾部产品', clearance: '清仓' };
    lcSel.append(el('option', '', '全部生命周期'));
    lcSel.firstChild.value = '';
    for (const lc of data.facets?.lifecycles || []) {
      const o = el('option', '', lcNames[lc] || lc);
      o.value = lc;
      if (invState.lifecycle === lc) o.selected = true;
      lcSel.append(o);
    }
    lcSel.addEventListener('change', () => { invState.lifecycle = lcSel.value; fetchOverview(); });

    const qIn = el('input', 'inv-input');
    qIn.type = 'search';
    qIn.placeholder = '搜索 MSKU / ASIN / FNSKU / 品名…';
    qIn.value = invState.q;
    qIn.addEventListener('keydown', (e) => {
      if (e.key === 'Enter') { invState.q = qIn.value; fetchOverview(); }
    });
    qIn.addEventListener('search', () => { invState.q = qIn.value; fetchOverview(); });

    ctrls.append(plSel, lcSel, qIn);
    filterBar.append(pills, ctrls);
    frag.append(filterBar);

    // Table
    const wrap = el('div', 'inv-table-wrap');
    const tbl = el('table', 'inv-table');
    const thead = el('thead');
    const htr = el('tr');
    const cols = [
      { label: 'SKU / 品名 / 产品线', key: 'msku', num: false },
      { label: 'FBA 可售', key: 'available', num: true },
      { label: 'FBA 在途', key: 'inbound_quantity', num: true },
      { label: '预留 / 不可售', key: '', num: true },
      { label: '本地仓', key: '', num: true },
      { label: '库龄分布 & 181+ 超龄', key: 'aged_181_plus', num: true },
      { label: 'DOS / 低库存费', key: 'days_of_supply', num: true },
      { label: '冗余 & 建议动作', key: 'estimated_excess_qty', num: true },
      { label: '下月预估费 (基础+超龄)', key: 'est_total_next_fee', num: true },
    ];
    for (const c of cols) {
      const th = el('th', (c.num ? 'num ' : '') + (c.key ? 'sortable' : ''), c.label + (c.key && invState.sortBy === c.key ? (invState.sortDir === 'desc' ? ' ↓' : ' ↑') : ''));
      if (c.key) {
        th.addEventListener('click', () => {
          if (invState.sortBy === c.key) {
            invState.sortDir = invState.sortDir === 'desc' ? 'asc' : 'desc';
          } else {
            invState.sortBy = c.key;
            invState.sortDir = 'desc';
          }
          fetchOverview();
        });
      }
      htr.append(th);
    }
    thead.append(htr);
    tbl.append(thead);

    const tbody = el('tbody');
    if (!(data.items || []).length) {
      const tr = el('tr');
      const td = el('td', '', '无匹配 SKU');
      td.colSpan = cols.length;
      td.style.textAlign = 'center';
      td.style.color = 'var(--muted)';
      td.style.padding = '24px';
      tr.append(td);
      tbody.append(tr);
    } else {
      for (const r of data.items) {
        const tr = el('tr');
        const skuTd = el('td');
        const skuBox = el('div', 'inv-sku-cell');
        const skuHead = el('div', 'inv-sku-head');
        skuHead.append(el('span', 'inv-sku-main', r.msku));
        if (r.product_line) skuHead.append(el('span', 'inv-tag', r.product_line));
        skuBox.append(skuHead);
        const prodName = r.local_name || r.title;
        if (prodName) {
          const nameEl = el('div', 'inv-sku-name', prodName);
          nameEl.title = prodName;
          skuBox.append(nameEl);
        }
        const subItems = [r.asin, r.fnsku].filter(Boolean);
        if (subItems.length) {
          const subEl = el('div', 'inv-sku-meta');
          for (const item of subItems) subEl.append(el('span', '', item));
          skuBox.append(subEl);
        }
        skuTd.append(skuBox);

        const availTd = el('td', 'num', fmtNum(r.available));
        if (r.available < 20) availTd.style.color = 'var(--red)';

        const inbTd = el('td', 'num', fmtNum(r.inbound_quantity));
        if (r.inbound_quantity > 0) {
          inbTd.title = `建仓中 ${r.inbound_working} / 运输中 ${r.inbound_shipped} / 接收中 ${r.inbound_received}`;
        }

        const resTd = el('td', 'num', `${fmtNum(r.reserved_total)} / ${fmtNum(r.unfulfillable_quantity)}`);
        const locTd = el('td', 'num', r.lx_local_stock === null ? '—' : fmtNum(r.lx_local_stock));

        const ageTd = el('td', 'num');
        const totAge = AGE_BUCKETS.reduce((a, b) => a + Number(r[`age_${b.key}`] || 0), 0);
        if (totAge > 0) {
          const mini = el('div', 'inv-mini-bar');
          mini.style.marginLeft = 'auto';
          for (const b of AGE_BUCKETS) {
            const cnt = Number(r[`age_${b.key}`] || 0);
            if (cnt <= 0) continue;
            const seg = el('span');
            seg.style.width = `${(cnt / totAge) * 100}%`;
            seg.style.background = b.color;
            seg.title = `${b.label}: ${cnt}`;
            mini.append(seg);
          }
          ageTd.append(mini);
        }
        const agedTxt = el('span', r.aged_181_plus > 0 ? 'inv-badge inv-badge-danger' : '', r.aged_181_plus > 0 ? `181+: ${fmtNum(r.aged_181_plus)}` : (r.age_91_180 > 0 ? `91-180: ${fmtNum(r.age_91_180)}` : '健康'));
        ageTd.append(agedTxt);

        const dosTd = el('td', 'num');
        const dosVal = r.days_of_supply === null ? '—' : `${fmtNum(r.days_of_supply)}d`;
        dosTd.append(el('div', '', dosVal));
        if (r.low_inv_risk) {
          dosTd.append(el('span', 'inv-badge inv-badge-warn', `低库存风险${r.historical_days_of_supply !== null ? ` (${r.historical_days_of_supply}d)` : ''}`));
        } else if (r.historical_days_of_supply !== null) {
          dosTd.append(el('div', 'inv-sku-sub', `历史 ${r.historical_days_of_supply}d`));
        }

        const excTd = el('td', 'num');
        if (r.estimated_excess_qty > 0) {
          excTd.append(el('div', '', `${fmtNum(r.estimated_excess_qty)} 件`));
        } else {
          excTd.append(el('div', '', '0'));
        }
        if (r.recommended_action && r.recommended_action !== 'NoExcessInventory') {
          excTd.append(el('span', 'inv-tag', r.recommended_action));
        }

        const feeTd = el('td', 'num');
        feeTd.append(el('div', '', fmtMoney(r.est_total_next_fee)));
        if (r.est_ais_total > 0) {
          feeTd.append(el('div', 'inv-sku-sub', `含超龄 ${fmtMoney(r.est_ais_total)}`));
        }

        tr.append(skuTd, availTd, inbTd, resTd, locTd, ageTd, dosTd, excTd, feeTd);
        tbody.append(tr);
      }
    }
    tbl.append(tbody);
    wrap.append(tbl);
    frag.append(wrap);

    const floatDirtyCnt = Object.keys(invState.restockDirtyMap || {}).length;
    const floatBar = el('div', 'inv-dirty-floatbar');
    floatBar.setAttribute('data-restock-dirty-float', '1');
    floatBar.hidden = floatDirtyCnt === 0;
    const floatText = el('span', 'inv-dirty-float-txt', `有 ${floatDirtyCnt} 条未保存修改`);
    floatText.setAttribute('data-restock-dirty-text', '1');
    const floatSaveBtn = el('button', 'btn btn-solid', floatDirtyCnt ? `全部保存 (${floatDirtyCnt})` : '全部保存');
    floatSaveBtn.type = 'button';
    floatSaveBtn.setAttribute('data-restock-save-all', '1');
    floatSaveBtn.disabled = floatDirtyCnt === 0;
    floatSaveBtn.addEventListener('click', saveDirtyRestockItems);
    floatBar.append(floatText, floatSaveBtn);
    frag.append(floatBar);

    return frag;
  }

  function syncRestockSaveAllUI() {
    const cnt = Object.keys(invState.restockDirtyMap || {}).length;
    const label = cnt ? `全部保存 (${cnt})` : '全部保存';
    document.querySelectorAll('[data-restock-save-all="1"]').forEach((btn) => {
      btn.disabled = cnt === 0;
      btn.textContent = label;
    });
    const floatBar = document.querySelector('[data-restock-dirty-float="1"]');
    if (floatBar) floatBar.hidden = cnt === 0;
    const floatText = document.querySelector('[data-restock-dirty-text="1"]');
    if (floatText) floatText.textContent = `有 ${cnt} 条未保存修改`;
  }

  function buildStorageTab() {
    const frag = document.createDocumentFragment();
    const data = invState.storage;

    if (!data) {
      frag.append(el('div', 'empty-state', invState.storageLoading ? '正在自动扫描并加载仓储费目录…' : '目录中暂无可识别的仓储费报表'));
      return frag;
    }

    const s = data.summary || {};

    // Executive Diagnosis Banner (3-second takeaway for ops director)
    const insights = data.insights || [];
    if (insights.length) {
      const insGrid = el('div', 'inv-insights-grid');
      for (const item of insights) {
        const card = el('div', `inv-insight-card inv-insight-${item.tone || 'info'}`);
        card.append(el('div', 'inv-insight-title', item.title), el('div', 'inv-insight-detail', item.detail));
        insGrid.append(card);
      }
      frag.append(insGrid);
    }

    const aisPct = s.cumulative_total > 0 ? ((s.cumulative_ais / s.cumulative_total) * 100).toFixed(1) : '0.0';
    const momSub = s.latest_mom_delta !== null && s.latest_mom_delta !== undefined
      ? `环比 ${fmtSignedMoney(s.latest_mom_delta)} (${s.latest_mom_pct > 0 ? '+' : ''}${s.latest_mom_pct}%) | MSF ${fmtMoney(s.latest_msf)} + 超龄 ${fmtMoney(s.latest_ais)}`
      : `月仓储费 ${fmtMoney(s.latest_msf)} + 超龄费 ${fmtMoney(s.latest_ais)}`;
    const kpi = el('div', 'inv-kpi-grid');
    kpi.append(
      makeKpiCard(`最新月总仓储费 (${s.latest_month || '—'})`, fmtMoney(s.latest_total), momSub, s.latest_ais > 300 ? 'danger' : ''),
      makeKpiCard(`累计月仓储费 (MSF)`, fmtMoney(s.cumulative_msf), `${s.months_count || 0} 个月 | 含 SUS ${fmtMoney(s.cumulative_sus)}`, 'info'),
      makeKpiCard(`累计超龄附加费 (AIS)`, fmtMoney(s.cumulative_ais), `占总费 ${aisPct}% | 366+重度超龄 ${fmtMoney(s.aged_366_plus_total)}`, 'warn'),
      makeKpiCard('UMSF 2027-02 模拟 (3M)', fmtSignedMoney(s.umsf_delta_total), `旧规 ${fmtMoney(s.umsf_current_total)} → 新规 ${fmtMoney(s.umsf_new_total)} (${s.umsf_delta_pct > 0 ? '+' : ''}${s.umsf_delta_pct || 0}%)`, s.umsf_delta_total > 0 ? 'danger' : 'ok')
    );
    frag.append(kpi);

    // Grouped dual-bar monthly trend (MSF vs AIS side-by-side, total on top)
    const trend = data.monthly_trend || [];
    if (trend.length) {
      const chartCard = el('div', 'inv-card inv-chart-card');
      const head = el('div', 'inv-card-head');
      const trendTitle = el('div', 'inv-title-group');
      trendTitle.append(
        el('div', 'inv-card-title', '月度仓储费趋势'),
        el('div', 'inv-card-sub', '顶部为当月总费，点击柱子按月筛选')
      );
      head.append(trendTitle, el('div', 'inv-chart-legend'));
      const leg = head.lastChild;
      for (const [cls, lbl] of [['inv-bar-msf', '月仓储费 (MSF+SUS)'], ['inv-bar-ais', '超龄附加费 (AIS)']]) {
        const item = el('span', 'inv-age-pill');
        item.style.cursor = 'default';
        const dot = el('span', `inv-age-dot ${cls}`);
        item.append(dot, el('span', '', lbl));
        leg.append(item);
      }
      {
        const lineItem = el('span', 'inv-age-pill');
        lineItem.style.cursor = 'default';
        lineItem.append(el('span', 'inv-line-total'), el('span', '', '总费用 (折线)'));
        leg.append(lineItem);
      }
      if (invState.selectedMonth) {
        const resetBtn = el('button', 'inv-pill active', `已选 ${invState.selectedMonth} ×`);
        resetBtn.type = 'button';
        resetBtn.addEventListener('click', () => { invState.selectedMonth = ''; fetchStorageFees(); });
        leg.append(resetBtn);
      }
      const COND_TAG_LABELS = {
        New: '全新 (New)',
        'Used - Like New': 'Used - Like New',
        'Used - Very Good': 'Used - Very Good',
        'Used - Good': 'Used - Good',
        'Used - Acceptable': 'Used - Acceptable',
        'Used - Unknown': '翻新 (未标成色)',
      };
      const DIAG_TAG_LABELS = {
        urgent_clear: '优先清仓/移除',
        aged_bleed: '超龄出血',
        oversize_watch: '大件控库',
        aged_watch: '关注181+',
        healthy: '正常',
      };
      const activeDimTags = [];
      if (invState.storageProductLines.length) activeDimTags.push(`产品线: ${invState.storageProductLines.join(', ')}`);
      if (invState.storageConditions.length) {
        activeDimTags.push(`成色: ${invState.storageConditions.map((k) => COND_TAG_LABELS[k] || k).join(', ')}`);
      }
      if (invState.storageSizeTier) activeDimTags.push(`尺寸: ${invState.storageSizeTier}`);
      if (invState.storageAgeTiers.length) activeDimTags.push(`库龄: ${invState.storageAgeTiers.map((t) => `${t}天`).join(', ')}`);
      if (invState.storageDiagnosis) activeDimTags.push(`诊断: ${DIAG_TAG_LABELS[invState.storageDiagnosis] || invState.storageDiagnosis}`);
      if (invState.storageRefurbished === 'exclude') activeDimTags.push('隐藏翻新');
      else if (invState.storageRefurbished === 'only') activeDimTags.push('仅看翻新');
      if (invState.storageQ) activeDimTags.push(`搜索: ${invState.storageQ}`);
      if (invState.aisOnly) activeDimTags.push('仅看超龄');
      if (activeDimTags.length) {
        for (const tagText of activeDimTags) {
          leg.append(el('span', 'inv-age-pill inv-filter-tag', tagText));
        }
        const clearDimBtn = el('button', 'inv-pill active', '清除筛选 ×');
        clearDimBtn.type = 'button';
        clearDimBtn.addEventListener('click', () => {
          invState.storageProductLines = [];
          invState.storageConditions = [];
          invState.storageSizeTier = '';
          invState.storageAgeTiers = [];
          invState.storageDiagnosis = '';
          invState.storageRefurbished = 'all';
          invState.storageQ = '';
          invState.aisOnly = false;
          fetchStorageFees();
        });
        leg.append(clearDimBtn);
      }
      chartCard.append(head);

      const sym = activeCurrencySymbol(data.currency);
      const fmtBarAmt = (v) => {
        const n = Number(v || 0);
        if (n <= 0) return '';
        return n >= 10 ? `${sym}${Math.round(n)}` : `${sym}${n.toFixed(1)}`;
      };
      const fmtMom = (curr, prev) => {
        if (prev === null || prev === undefined) return { text: '首月无环比', cls: 'inv-mom-muted' };
        const c = Number(curr || 0);
        const p = Number(prev || 0);
        if (Math.abs(c - p) < 0.005) return { text: '持平 (0%)', cls: 'inv-mom-muted' };
        const delta = c - p;
        const pctStr = p > 0 ? `${delta > 0 ? '+' : ''}${((delta / p) * 100).toFixed(1)}%` : '新增';
        return { text: `${fmtSignedMoney(delta)} (${pctStr})`, cls: delta > 0 ? 'inv-mom-up' : 'inv-mom-down' };
      };

      const tipEl = el('div', 'inv-chart-tip');
      const maxVal = Math.max(
        ...trend.map((t) => Math.max(Number(t.total_fee || 0), Number(t.msf_total || 0), Number(t.ais_amount || 0))),
        1
      );
      const plotH = 144;
      const chartWrap = el('div', 'inv-chart-wrap');
      const chartInner = el('div', 'inv-chart-inner');
      const colNodes = [];
      for (let idx = 0; idx < trend.length; idx++) {
        const t = trend[idx];
        const prev = idx > 0 ? trend[idx - 1] : null;
        const col = el('div', 'inv-bar-col' + (invState.selectedMonth === t.month ? ' active' : ''));
        const pair = el('div', 'inv-bar-pair');

        const msfH = t.msf_total > 0 ? Math.max(Math.round((t.msf_total / maxVal) * plotH), 4) : 0;
        const aisH = t.ais_amount > 0 ? Math.max(Math.round((t.ais_amount / maxVal) * plotH), 4) : 0;

        const msfItem = el('div', 'inv-bar-item');
        const msfAmtText = fmtBarAmt(t.msf_total);
        if (msfAmtText) msfItem.append(el('div', 'inv-bar-num inv-bar-num-msf', msfAmtText));
        const msfBar = el('div', 'inv-bar-msf');
        msfBar.style.height = `${msfH}px`;
        msfItem.append(msfBar);

        const aisItem = el('div', 'inv-bar-item');
        const aisAmtText = fmtBarAmt(t.ais_amount);
        if (aisAmtText) aisItem.append(el('div', 'inv-bar-num inv-bar-num-ais', aisAmtText));
        const aisBar = el('div', 'inv-bar-ais');
        aisBar.style.height = `${aisH}px`;
        aisItem.append(aisBar);

        pair.append(msfItem, aisItem);

        col.append(el('div', 'inv-bar-val', `${sym}${Math.round(t.total_fee)}`), pair, el('div', 'inv-bar-label', t.month));
        col.addEventListener('mouseenter', () => {
          tipEl.innerHTML = '';
          const tipHead = el('div', 'inv-chart-tip-head');
          tipHead.append(
            el('span', '', t.month),
            el('span', 'inv-mom-muted', prev ? `环比 ${prev.month}` : '首月')
          );
          tipEl.append(tipHead);

          const addMetricRow = (label, valText, mom) => {
            const row = el('div', 'inv-chart-tip-row');
            const left = el('span', '', `${label} ${valText}`);
            const right = el('span', mom.cls, mom.text);
            row.append(left, right);
            tipEl.append(row);
          };

          addMetricRow('当月总费', fmtMoney(t.total_fee), fmtMom(t.total_fee, prev?.total_fee));
          addMetricRow('月仓储费 (MSF)', fmtMoney(t.msf_total), fmtMom(t.msf_total, prev?.msf_total));
          tipEl.append(el('div', 'inv-chart-tip-sub', `基础 ${fmtMoney(t.base_msf)} + SUS ${fmtMoney(t.sus)}`));
          addMetricRow('超龄费 (AIS)', fmtMoney(t.ais_amount), fmtMom(t.ais_amount, prev?.ais_amount));
          tipEl.append(el('div', 'inv-chart-tip-sub', `${fmtNum(t.ais_qty)} 件 / ${fmtNum(t.ais_sku_count || 0)} SKU`));

          tipEl.style.display = 'block';
          const cardRect = chartCard.getBoundingClientRect();
          const colRect = col.getBoundingClientRect();
          const tipW = tipEl.offsetWidth || 230;
          let left = colRect.right - cardRect.left + 10;
          if (left + tipW > chartCard.clientWidth - 8) {
            left = colRect.left - cardRect.left - tipW - 10;
          }
          left = Math.max(8, Math.min(left, chartCard.clientWidth - tipW - 8));
          const top = Math.max(8, colRect.top - cardRect.top + 4);
          tipEl.style.left = `${Math.round(left)}px`;
          tipEl.style.top = `${Math.round(top)}px`;
        });
        col.addEventListener('mouseleave', () => {
          tipEl.style.display = 'none';
        });
        col.addEventListener('click', () => {
          invState.selectedMonth = invState.selectedMonth === t.month ? '' : t.month;
          fetchStorageFees();
        });
        chartInner.append(col);
        colNodes.push({ col, pair, t });
      }
      const svgNS = 'http://www.w3.org/2000/svg';
      const svg = document.createElementNS(svgNS, 'svg');
      svg.setAttribute('class', 'inv-trend-svg');
      chartInner.append(svg);
      chartWrap.append(chartInner);
      chartCard.append(chartWrap, tipEl);
      frag.append(chartCard);

      const drawTrendLine = () => {
        if (!chartInner.isConnected) return;
        const w = chartInner.scrollWidth;
        const h = chartInner.clientHeight;
        if (!w || !h) return;
        svg.setAttribute('viewBox', `0 0 ${w} ${h}`);
        svg.setAttribute('width', String(w));
        svg.setAttribute('height', String(h));
        svg.innerHTML = '';

        const pts = [];
        for (const { col, pair, t } of colNodes) {
          const x = col.offsetLeft + col.offsetWidth / 2;
          const baseBottom = pair.offsetTop + pair.offsetHeight;
          const tot = Math.max(Number(t.total_fee || 0), 0);
          const y = baseBottom - Math.round((tot / maxVal) * plotH);
          pts.push({ x, y, t });
        }
        if (pts.length >= 2) {
          const polyline = document.createElementNS(svgNS, 'polyline');
          polyline.setAttribute('fill', 'none');
          polyline.setAttribute('stroke', '#f59e0b');
          polyline.setAttribute('stroke-width', '2.25');
          polyline.setAttribute('stroke-linecap', 'round');
          polyline.setAttribute('stroke-linejoin', 'round');
          polyline.setAttribute('points', pts.map((p) => `${p.x.toFixed(1)},${p.y.toFixed(1)}`).join(' '));
          svg.appendChild(polyline);
        }
        for (const p of pts) {
          const c = document.createElementNS(svgNS, 'circle');
          c.setAttribute('cx', p.x.toFixed(1));
          c.setAttribute('cy', p.y.toFixed(1));
          c.setAttribute('r', '4');
          c.setAttribute('fill', '#f59e0b');
          c.setAttribute('stroke', 'var(--panel, #fff)');
          c.setAttribute('stroke-width', '1.5');
          const tt = document.createElementNS(svgNS, 'title');
          tt.textContent = `${p.t.month} 总费用: ${fmtMoney(p.t.total_fee)}`;
          c.appendChild(tt);
          svg.appendChild(c);
        }
      };
      requestAnimationFrame(drawTrendLine);
      if (typeof ResizeObserver === 'function') {
        const ro = new ResizeObserver(() => {
          if (!chartInner.isConnected) { ro.disconnect(); return; }
          drawTrendLine();
        });
        ro.observe(chartInner);
      }
    }

    // 2-column Structural Breakdown Strip (Donut charts for Size Tier + Age Tier)
    const SIZE_TIER_COLORS = {
      'Standard-Size': '#38bdf8',
      Oversize: '#f87171',
    };
    const FALLBACK_COLORS = ['#94a3b8', '#a78bfa', '#34d399', '#fbbf24'];
    const AGE_TIER_COLORS = ['#fde047', '#fbbf24', '#fb923c', '#f97316', '#f87171', '#ef4444', '#dc2626', '#9f1239'];
    const AGE_TIER_COLOR_MAP = {
      '181-210': '#fde047',
      '211-240': '#fbbf24',
      '241-270': '#fb923c',
      '271-300': '#f97316',
      '301-330': '#f87171',
      '331-365': '#ef4444',
      '365+': '#e11d48',
      '366-455': '#dc2626',
      '456+': '#9f1239',
    };

    function makeDonutChart(slices, centerTop, centerSub) {
      const donut = el('div', 'inv-donut');
      const totalVal = slices.reduce((acc, item) => acc + Math.max(Number(item.val || 0), 0), 0);
      if (totalVal > 0) {
        const stops = [];
        let acc = 0;
        for (const item of slices) {
          const pct = (Math.max(Number(item.val || 0), 0) / totalVal) * 100;
          if (pct <= 0) continue;
          const next = acc + pct;
          stops.push(`${item.color} ${acc.toFixed(2)}% ${next.toFixed(2)}%`);
          acc = next;
        }
        donut.style.background = `conic-gradient(${stops.join(', ')})`;
      } else {
        donut.style.background = 'var(--inset)';
      }
      const hole = el('div', 'inv-donut-hole');
      hole.append(el('div', 'inv-donut-val', centerTop), el('div', 'inv-donut-sub', centerSub));
      donut.append(hole);
      return donut;
    }

    const bd = data.breakdowns || {};
    const productLines = bd.by_product_line || [];
    const sizeTiers = bd.by_size_tier || [];
    const ageTiers = bd.by_age_tier || [];
    const PL_COLORS = [
      '#38bdf8', '#34d399', '#a78bfa', '#fbbf24', '#fb923c', '#f472b6', '#60a5fa',
      '#2dd4bf', '#c084fc', '#facc15', '#f87171', '#818cf8', '#4ade80', '#94a3b8',
    ];

    if (productLines.length || sizeTiers.length || ageTiers.length) {
      const strip = el('div', 'inv-donut-strip');

      function makeLegendRow({ color, name, amount, pct, tooltip, active, onClick }) {
        const clickable = typeof onClick === 'function';
        const row = el(
          clickable ? 'button' : 'div',
          'inv-leg-row' + (clickable ? '' : ' inv-leg-static') + (active ? ' active' : '')
        );
        if (clickable) {
          row.type = 'button';
          row.addEventListener('click', (ev) => {
            if (ev.shiftKey) ev.preventDefault();
            onClick(ev);
          });
        }
        if (tooltip) row.title = tooltip;

        const left = el('span', 'inv-leg-left');
        const dot = el('span', 'inv-age-dot');
        dot.style.background = color;
        left.append(dot, el('span', 'inv-leg-name', name));

        const right = el('span', 'inv-leg-right');
        right.append(el('span', 'inv-leg-amt', amount), el('span', 'inv-leg-pct', `${pct}%`));

        row.append(left, right);
        return row;
      }

      // 1. By Product Line Donut (all product lines, fee-type toggle & Shift multi-select)
      if (productLines.length) {
        const plColorMap = new Map();
        productLines.forEach((x, idx) => {
          plColorMap.set(x.key, PL_COLORS[idx % PL_COLORS.length]);
        });
        const showMsf = invState.plShowMsf;
        const showAis = invState.plShowAis;
        const selectedSet = new Set(invState.storageProductLines);

        const visibleItems = productLines
          .map((x) => {
            const filterVal = x.key === '未分类' ? '未分类产品线' : x.key;
            const val = (showMsf ? Number(x.msf_total || 0) : 0) + (showAis ? Number(x.ais_amount || 0) : 0);
            return { ...x, filterVal, val };
          })
          .filter((x) => x.val > 0 || selectedSet.has(x.filterVal))
          .sort((a, b) => b.val - a.val);

        const plTotal = Math.round(visibleItems.reduce((acc, x) => acc + x.val, 0) * 100) / 100;
        const plCenterSub = showMsf && showAis ? '总仓储费' : (showMsf ? '月仓储费' : '超库龄费');

        const plCard = el('div', 'inv-card');
        const plHead = el('div', 'inv-card-head');
        const plTitleGroup = el('div', 'inv-title-group');
        plTitleGroup.append(
          el('div', 'inv-card-title', '产品线占比'),
          el(
            'div',
            'inv-card-sub',
            invState.storageProductLines.length
              ? `已选 ${invState.storageProductLines.length} 个（Shift 多选）`
              : `共 ${visibleItems.length} 个，点击筛选 / Shift 多选`
          )
        );

        const plToggles = el('div', 'inv-pl-toggles');
        const makePlToggle = (label, checked, activeCls, onToggle) => {
          const lbl = el('label', 'inv-mini-check' + (checked ? ` ${activeCls}` : ''));
          const cb = el('input');
          cb.type = 'checkbox';
          cb.checked = checked;
          cb.addEventListener('change', () => onToggle(cb.checked));
          lbl.append(cb, el('span', '', label));
          return lbl;
        };
        plToggles.append(
          makePlToggle('月仓储费', showMsf, 'active', (checked) => {
            invState.plShowMsf = checked;
            if (!invState.plShowMsf && !invState.plShowAis) invState.plShowAis = true;
            rerender();
          }),
          makePlToggle('超库龄费', showAis, 'active-ais', (checked) => {
            invState.plShowAis = checked;
            if (!invState.plShowMsf && !invState.plShowAis) invState.plShowMsf = true;
            rerender();
          })
        );
        plHead.append(plTitleGroup, plToggles);
        plCard.append(plHead);

        if (!visibleItems.length) {
          plCard.append(el('div', 'inv-card-sub', '当前筛选口径无费用'));
        } else {
          const plSlices = visibleItems.map((x) => ({
            val: x.val,
            color: plColorMap.get(x.key) || '#94a3b8',
          }));
          const plLayout = el('div', 'inv-pie-layout');
          plLayout.append(makeDonutChart(plSlices, fmtMoney(plTotal), plCenterSub));
          const plList = el('div', 'inv-pie-legend');
          for (const x of visibleItems) {
            const color = plColorMap.get(x.key) || '#94a3b8';
            const pct = plTotal > 0 ? Math.round((x.val / plTotal) * 1000) / 10 : 0;
            plList.append(makeLegendRow({
              color,
              name: x.label,
              amount: fmtMoney(x.val),
              pct,
              tooltip: `${x.label} (${x.sku_count} SKU)\nMSF: ${fmtMoney(x.msf_total)}\n超龄: ${fmtMoney(x.ais_amount)}\n合计: ${fmtMoney(x.total_fee)}`,
              active: selectedSet.has(x.filterVal),
              onClick: (ev) => {
                const isMulti = Boolean(ev && (ev.shiftKey || ev.ctrlKey || ev.metaKey));
                if (isMulti) {
                  if (selectedSet.has(x.filterVal)) {
                    invState.storageProductLines = invState.storageProductLines.filter((v) => v !== x.filterVal);
                  } else {
                    invState.storageProductLines = [...invState.storageProductLines, x.filterVal];
                  }
                } else if (invState.storageProductLines.length === 1 && invState.storageProductLines[0] === x.filterVal) {
                  invState.storageProductLines = [];
                } else {
                  invState.storageProductLines = [x.filterVal];
                }
                fetchStorageFees();
              },
            }));
          }
          plLayout.append(plList);
          plCard.append(plLayout);
        }
        strip.append(plCard);
      }

      // 2. By Product Condition / Refurbished Grade Donut (click & Shift multi-select)
      const conditionsBd = bd.by_condition || [];
      if (conditionsBd.length) {
        const COND_LABELS = {
          New: '全新 (New)',
          'Used - Like New': 'Used - Like New',
          'Used - Very Good': 'Used - Very Good',
          'Used - Good': 'Used - Good',
          'Used - Acceptable': 'Used - Acceptable',
          'Used - Unknown': '翻新 (未标成色)',
        };
        const COND_COLORS = {
          New: '#38bdf8',
          'Used - Like New': '#34d399',
          'Used - Very Good': '#fbbf24',
          'Used - Good': '#fb923c',
          'Used - Acceptable': '#f87171',
          'Used - Unknown': '#94a3b8',
        };
        const condSelectedSet = new Set(invState.storageConditions);
        const condCard = el('div', 'inv-card');
        const condHead = el('div', 'inv-card-head');
        condHead.append(
          el('div', 'inv-card-title', '商品成色 / 翻新级别'),
          el(
            'div',
            'inv-card-sub',
            invState.storageConditions.length
              ? `已选 ${invState.storageConditions.length} 种（Shift 多选）`
              : `共 ${conditionsBd.length} 种，点击筛选 / Shift 多选`
          )
        );
        condCard.append(condHead);
        const condTotal = conditionsBd.reduce((acc, x) => acc + Number(x.total_fee || 0), 0);
        const condSlices = conditionsBd.map((x, idx) => ({
          val: x.total_fee,
          color: COND_COLORS[x.key] || FALLBACK_COLORS[idx % FALLBACK_COLORS.length],
        }));
        const condLayout = el('div', 'inv-pie-layout');
        condLayout.append(makeDonutChart(condSlices, fmtMoney(condTotal), '成色分布'));
        const condList = el('div', 'inv-pie-legend');
        conditionsBd.forEach((x, idx) => {
          const color = COND_COLORS[x.key] || FALLBACK_COLORS[idx % FALLBACK_COLORS.length];
          const label = COND_LABELS[x.key] || x.label || x.key;
          condList.append(makeLegendRow({
            color,
            name: label,
            amount: fmtMoney(x.total_fee),
            pct: x.pct,
            tooltip: `${label} (${x.sku_count} SKU)\nMSF: ${fmtMoney(x.msf_total)}\n超龄: ${fmtMoney(x.ais_amount)}\n合计: ${fmtMoney(x.total_fee)}`,
            active: condSelectedSet.has(x.key),
            onClick: (ev) => {
              const isMulti = Boolean(ev && (ev.shiftKey || ev.ctrlKey || ev.metaKey));
              if (isMulti) {
                if (condSelectedSet.has(x.key)) {
                  invState.storageConditions = invState.storageConditions.filter((v) => v !== x.key);
                } else {
                  invState.storageConditions = [...invState.storageConditions, x.key];
                }
              } else if (invState.storageConditions.length === 1 && invState.storageConditions[0] === x.key) {
                invState.storageConditions = [];
              } else {
                invState.storageConditions = [x.key];
              }
              fetchStorageFees();
            },
          }));
        });
        condLayout.append(condList);
        condCard.append(condLayout);
        strip.append(condCard);
      }

      // 3. By Size Tier Donut
      const stCard = el('div', 'inv-card');
      const stHead = el('div', 'inv-card-head');
      stHead.append(
        el('div', 'inv-card-title', '尺寸分段占比'),
        el('div', 'inv-card-sub', invState.storageSizeTier ? `已筛：${invState.storageSizeTier}` : '点击筛选')
      );
      stCard.append(stHead);
      const stTotal = sizeTiers.reduce((acc, st) => acc + Number(st.total_fee || 0), 0);
      const stSlices = sizeTiers.map((st, idx) => ({
        val: st.total_fee,
        color: SIZE_TIER_COLORS[st.key] || FALLBACK_COLORS[idx % FALLBACK_COLORS.length],
      }));
      const stLayout = el('div', 'inv-pie-layout');
      stLayout.append(makeDonutChart(stSlices, fmtMoney(stTotal), '总仓储费'));
      const stList = el('div', 'inv-pie-legend');
      sizeTiers.forEach((st, idx) => {
        const color = SIZE_TIER_COLORS[st.key] || FALLBACK_COLORS[idx % FALLBACK_COLORS.length];
        stList.append(makeLegendRow({
          color,
          name: st.label,
          amount: fmtMoney(st.total_fee),
          pct: st.pct,
          tooltip: `${st.label} (${st.sku_count} SKU)\nMSF: ${fmtMoney(st.msf_total)}\n超龄: ${fmtMoney(st.ais_amount)} (${fmtNum(st.ais_qty)} 件)\n合计: ${fmtMoney(st.total_fee)}`,
          active: invState.storageSizeTier === st.key,
          onClick: () => {
            invState.storageSizeTier = invState.storageSizeTier === st.key ? '' : st.key;
            fetchStorageFees();
          },
        }));
      });
      stLayout.append(stList);
      stCard.append(stLayout);
      strip.append(stCard);

      // 3. Age Tier Donut (all age tiers, click & Shift multi-select)
      const atSelectedSet = new Set(invState.storageAgeTiers);
      const atCard = el('div', 'inv-card');
      const atHead = el('div', 'inv-card-head');
      atHead.append(
        el('div', 'inv-card-title', '超龄库龄分布'),
        el(
          'div',
          'inv-card-sub',
          invState.storageAgeTiers.length
            ? `已选 ${invState.storageAgeTiers.length} 档（Shift 多选）`
            : (ageTiers.length ? `181+ 天全部 ${ageTiers.length} 档，点击筛选 / Shift 多选` : '181+ 天阶梯')
        )
      );
      atCard.append(atHead);
      if (!ageTiers.length) {
        atCard.append(el('div', 'inv-card-sub', '当前范围内无超龄附加费'));
      } else {
        const atTotal = ageTiers.reduce((acc, at) => acc + Number(at.amount || 0), 0);
        const atSlices = ageTiers.map((at, idx) => ({
          val: at.amount,
          color: AGE_TIER_COLOR_MAP[at.tier] || AGE_TIER_COLORS[idx % AGE_TIER_COLORS.length],
        }));
        const atLayout = el('div', 'inv-pie-layout');
        atLayout.append(makeDonutChart(atSlices, fmtMoney(atTotal), '超龄合计'));
        const atList = el('div', 'inv-pie-legend');
        ageTiers.forEach((at, idx) => {
          const color = AGE_TIER_COLOR_MAP[at.tier] || AGE_TIER_COLORS[idx % AGE_TIER_COLORS.length];
          atList.append(makeLegendRow({
            color,
            name: `${at.tier}天`,
            amount: fmtMoney(at.amount),
            pct: at.pct,
            tooltip: `${at.tier} 天\n件数: ${fmtNum(at.qty)} 件\n超龄费: ${fmtMoney(at.amount)} (${at.pct}%)`,
            active: atSelectedSet.has(at.tier),
            onClick: (ev) => {
              const isMulti = Boolean(ev && (ev.shiftKey || ev.ctrlKey || ev.metaKey));
              if (isMulti) {
                if (atSelectedSet.has(at.tier)) {
                  invState.storageAgeTiers = invState.storageAgeTiers.filter((v) => v !== at.tier);
                } else {
                  invState.storageAgeTiers = [...invState.storageAgeTiers, at.tier];
                }
              } else if (invState.storageAgeTiers.length === 1 && invState.storageAgeTiers[0] === at.tier) {
                invState.storageAgeTiers = [];
              } else {
                invState.storageAgeTiers = [at.tier];
              }
              fetchStorageFees();
            },
          }));
        });
        atLayout.append(atList);
        atCard.append(atLayout);
      }
      strip.append(atCard);
      frag.append(strip);
    }

    // Multi-dimensional analysis table
    const gb = data.group_by || invState.storageGroupBy || 'parent_asin';
    const isGrouped = gb !== 'sku';
    const rowsToRender = isGrouped ? (data.groups || []) : (data.top_skus || []);
    const countLabel = isGrouped
      ? `共 ${fmtNum(data.total_groups)} 组 / ${fmtNum(data.total_skus)} 个 FNSKU`
      : `共 ${fmtNum(data.total_skus)} 个 FNSKU`;

    const skuCard = el('div', 'inv-card');
    const skuHead = el('div', 'inv-card-head');
    const skuTitleGroup = el('div', 'inv-title-group');
    skuTitleGroup.append(
      el('div', 'inv-card-title', '多维仓储费分析'),
      el('span', 'inv-tag', invState.selectedMonth || '全部已导入月份'),
      el('span', 'inv-tag', countLabel)
    );
    skuHead.append(skuTitleGroup);
    const skuCtrls = el('div', 'inv-filter-controls');

    const gbSel = el('select', 'inv-select');
    gbSel.setAttribute('aria-label', '汇总维度');
    for (const [k, l] of [
      ['parent_asin', '按父 ASIN 汇总'],
      ['product_line', '按产品线汇总'],
      ['size_tier', '按尺寸分段汇总'],
      ['sku', '按子 SKU 明细'],
    ]) {
      const o = el('option', '', l);
      o.value = k;
      if (invState.storageGroupBy === k) o.selected = true;
      gbSel.append(o);
    }
    gbSel.addEventListener('change', () => {
      invState.storageGroupBy = gbSel.value;
      invState.expandedGroups = {};
      fetchStorageFees();
    });

    const stSel = el('select', 'inv-select');
    stSel.setAttribute('aria-label', '尺寸分段筛选');
    const stAllOpt = el('option', '', '全部尺寸');
    stAllOpt.value = '';
    stSel.append(stAllOpt);
    for (const stVal of (data.facets?.size_tiers || [])) {
      const o = el('option', '', stVal);
      o.value = stVal;
      if (invState.storageSizeTier === stVal) o.selected = true;
      stSel.append(o);
    }
    stSel.addEventListener('change', () => { invState.storageSizeTier = stSel.value; fetchStorageFees(); });

    const plSel = el('select', 'inv-select');
    plSel.setAttribute('aria-label', '产品线筛选');
    const plAllOpt = el('option', '', '全部产品线');
    plAllOpt.value = '';
    plSel.append(plAllOpt);
    if (invState.storageProductLines.length > 1) {
      const multiOpt = el('option', '', `已选 ${invState.storageProductLines.length} 个产品线`);
      multiOpt.value = '__multi__';
      multiOpt.selected = true;
      plSel.append(multiOpt);
    }
    for (const plVal of (data.facets?.product_lines || [])) {
      const o = el('option', '', plVal);
      o.value = plVal;
      if (invState.storageProductLines.length === 1 && invState.storageProductLines[0] === plVal) o.selected = true;
      plSel.append(o);
    }
    plSel.addEventListener('change', () => {
      if (plSel.value === '') invState.storageProductLines = [];
      else if (plSel.value !== '__multi__') invState.storageProductLines = [plSel.value];
      fetchStorageFees();
    });

    const aisLabel = el('label', 'inv-check-label');
    const aisCb = el('input');
    aisCb.type = 'checkbox';
    aisCb.checked = invState.aisOnly;
    aisCb.addEventListener('change', () => { invState.aisOnly = aisCb.checked; fetchStorageFees(); });
    aisLabel.append(aisCb, el('span', '', '仅看超龄'));

    const refSel = el('select', 'inv-select');
    refSel.setAttribute('aria-label', '翻新商品筛选');
    for (const [k, l] of [
      ['all', '含翻新商品'],
      ['exclude', '隐藏翻新商品'],
      ['only', '仅看翻新商品'],
    ]) {
      const o = el('option', '', l);
      o.value = k;
      if (invState.storageRefurbished === k) o.selected = true;
      refSel.append(o);
    }
    refSel.addEventListener('change', () => { invState.storageRefurbished = refSel.value; fetchStorageFees(); });

    const diagSel = el('select', 'inv-select');
    diagSel.setAttribute('aria-label', '诊断建议筛选');
    for (const [k, l] of [
      ['', '全部诊断'],
      ['urgent_clear', '优先清仓/移除'],
      ['aged_bleed', '超龄出血'],
      ['oversize_watch', '大件控库'],
      ['aged_watch', '关注181+'],
      ['healthy', '正常'],
    ]) {
      const o = el('option', '', l);
      o.value = k;
      if (invState.storageDiagnosis === k) o.selected = true;
      diagSel.append(o);
    }
    diagSel.addEventListener('change', () => { invState.storageDiagnosis = diagSel.value; fetchStorageFees(); });

    const sq = el('input', 'inv-input');
    sq.type = 'search';
    sq.placeholder = '搜索父ASIN / MSKU / FNSKU / 品名…';
    sq.value = invState.storageQ;
    sq.addEventListener('keydown', (e) => { if (e.key === 'Enter') { invState.storageQ = sq.value; fetchStorageFees(); } });
    sq.addEventListener('search', () => { invState.storageQ = sq.value; fetchStorageFees(); });

    const sSort = el('select', 'inv-select');
    for (const [k, l] of [
      ['total_fee', '按总仓储费'],
      ['msf_total', '按月仓储费 (MSF)'],
      ['ais_amount', '按超龄费 (AIS)'],
      ['ais_qty', '按超龄件数'],
      ['est_total_volume', '按计费体积'],
    ]) {
      const o = el('option', '', l);
      o.value = k;
      if (invState.storageSortBy === k) o.selected = true;
      sSort.append(o);
    }
    sSort.addEventListener('change', () => { invState.storageSortBy = sSort.value; fetchStorageFees(); });
    skuCtrls.append(gbSel, stSel, plSel, aisLabel, refSel, diagSel, sq, sSort);
    skuHead.append(skuCtrls);
    skuCard.append(skuHead);

    const wrap = el('div', 'inv-table-wrap');
    const tbl = el('table', 'inv-table');
    const thead = el('thead');
    const htr = el('tr');
    for (const [lbl, isNum] of [
      [isGrouped ? '汇总维度 (点击展开子 SKU)' : 'MSKU / FNSKU / 品名', false],
      ['尺寸', false],
      ['月均在库', true],
      ['实时在库', true],
      ['月仓储费 (MSF)', true],
      ['超龄费 (AIS) & 件数', true],
      ['总仓储费', true],
      ['单件月费', true],
      ['费用占比', true],
      ['诊断建议', false],
      ['超龄库龄分布', false],
    ]) {
      const th = el('th', isNum ? 'num' : '', lbl);
      if (lbl === '实时在库') {
        th.title = '计费在库合计 = 可售 + 预留 + 不可售' + (s.live_snapshot_date ? `（快照 ${s.live_snapshot_date}）` : '');
      }
      htr.append(th);
    }
    thead.append(htr);
    tbl.append(thead);

    const DIAG_META = {
      urgent_clear: { label: '优先清仓/移除', cls: 'inv-badge-danger' },
      aged_bleed: { label: '超龄出血', cls: 'inv-badge-warn' },
      oversize_watch: { label: '大件控库', cls: 'inv-badge-info' },
      aged_watch: { label: '关注181+', cls: '' },
      healthy: { label: '正常', cls: 'inv-badge-ok' },
    };

    function makeDiagCell(diag) {
      const td = el('td');
      const meta = DIAG_META[diag] || DIAG_META.healthy;
      td.append(el('span', `inv-badge ${meta.cls}`.trim(), meta.label));
      return td;
    }

    function makeUnitFeeCell(val) {
      const td = el('td', 'num');
      if (val === null || val === undefined) {
        td.textContent = '—';
        return td;
      }
      td.textContent = `${fmtMoney(val)}/件`;
      if (Number(val) >= 1.0) {
        td.style.color = 'var(--red)';
        td.style.fontWeight = '600';
      }
      return td;
    }

    function makeAgeTagsCell(bdMap) {
      const bdTd = el('td');
      const tags = el('div', 'inv-tag-list');
      for (const [tier, info] of Object.entries(bdMap || {})) {
        if ((info.qty || 0) > 0 || (info.amount || 0) > 0) {
          tags.append(el('span', 'inv-tag', `${tier}d: ${info.qty}件/${fmtMoney(info.amount)}`));
        }
      }
      bdTd.append(tags);
      return bdTd;
    }

    function makeShareCell(pct) {
      const td = el('td', 'num');
      const box = el('div', 'inv-share-cell');
      box.append(el('span', '', `${Number(pct || 0).toFixed(1)}%`));
      const bar = el('div', 'inv-share-bar');
      const fill = el('div', 'inv-share-fill');
      fill.style.width = `${Math.min(Math.max(Number(pct || 0), 0), 100)}%`;
      bar.append(fill);
      box.append(bar);
      td.append(box);
      return td;
    }

    function makeLiveStockCell(item) {
      const td = el('td', 'num');
      if (item.live_billable_stock === null || item.live_billable_stock === undefined) {
        td.textContent = '—';
        td.style.color = 'var(--muted)';
        return td;
      }
      const box = el('div', 'inv-live-cell');
      const main = el('span', '', fmtNum(item.live_billable_stock));
      if (Number(item.live_billable_stock) === 0) main.style.color = 'var(--muted)';
      box.append(main);

      if (item.live_aged_181 !== null && item.live_aged_181 !== undefined && item.live_aged_181 > 0) {
        box.append(el('span', 'inv-live-sub inv-live-aged', `181+超龄 ${fmtNum(item.live_aged_181)}`));
      } else if (item.live_pending_removal > 0) {
        box.append(el('span', 'inv-live-sub', `待移除 ${fmtNum(item.live_pending_removal)}`));
      } else if (item.live_inbound > 0) {
        box.append(el('span', 'inv-live-sub', `在途 ${fmtNum(item.live_inbound)}`));
      } else if (Number(item.live_billable_stock) === 0) {
        box.append(el('span', 'inv-live-sub', '已清零'));
      }

      const lines = [
        `计费在库合计: ${fmtNum(item.live_billable_stock)}（可售 + 预留 + 不可售）`,
        `可售: ${fmtNum(item.live_available)}`,
        `预留: ${fmtNum(item.live_reserved)}`,
        `不可售: ${fmtNum(item.live_unfulfillable)}`,
        `待移除(免仓储费): ${fmtNum(item.live_pending_removal)}`,
        `在途/入库中: ${fmtNum(item.live_inbound)}`,
      ];
      if (item.live_aged_181 !== null && item.live_aged_181 !== undefined) {
        lines.push(`实时 181+ 超龄: ${fmtNum(item.live_aged_181)}`);
      }
      if (s.live_snapshot_date) lines.push(`快照日期: ${s.live_snapshot_date}`);
      td.title = lines.join('\n');
      td.append(box);
      return td;
    }

    const tbody = el('tbody');
    if (!rowsToRender.length) {
      const tr = el('tr');
      const td = el('td', '', '无匹配仓储费记录');
      td.colSpan = 11;
      td.style.textAlign = 'center';
      td.style.color = 'var(--muted)';
      td.style.padding = '24px';
      tr.append(td);
      tbody.append(tr);
    } else if (!isGrouped) {
      for (const r of rowsToRender) {
        const tr = el('tr');
        const nameTd = el('td');
        const box = el('div', 'inv-sku-cell');
        const headRow = el('div', 'inv-sku-head');
        headRow.append(el('span', 'inv-sku-main', r.msku || r.fnsku));
        if (r.is_refurbished) {
          const refLabel = r.condition && r.condition !== 'Used - Unknown' ? r.condition : '翻新';
          headRow.append(el('span', 'inv-tag inv-tag-refurb', refLabel));
        }
        if (r.product_line) headRow.append(el('span', 'inv-tag', r.product_line));
        box.append(headRow);
        if (r.product_name) {
          const pname = el('div', 'inv-sku-name', r.product_name);
          pname.title = r.product_name;
          box.append(pname);
        }
        const metaItems = [r.parent_asin ? `父:${r.parent_asin}` : '', r.fnsku, r.asin].filter(Boolean);
        if (metaItems.length) {
          const sub = el('div', 'inv-sku-meta');
          for (const item of metaItems) sub.append(el('span', '', item));
          box.append(sub);
        }
        nameTd.append(box);

        const aisTd = el('td', 'num');
        if (r.ais_amount > 0) {
          aisTd.append(el('span', 'inv-badge inv-badge-danger', `${fmtMoney(r.ais_amount)} / ${fmtNum(r.ais_qty)}件`));
        } else {
          aisTd.textContent = '0';
        }
        const totTd = el('td', 'num', fmtMoney(r.total_fee));
        totTd.style.fontWeight = '600';

        tr.append(
          nameTd,
          el('td', 'inv-nowrap', r.product_size_tier || '—'),
          el('td', 'num', fmtNum(r.avg_qty_on_hand, 1)),
          makeLiveStockCell(r),
          el('td', 'num', fmtMoney(r.msf_total)),
          aisTd,
          totTd,
          makeUnitFeeCell(r.fee_per_unit_month),
          makeShareCell(r.share_pct),
          makeDiagCell(r.diagnosis),
          makeAgeTagsCell(r.age_breakdown)
        );
        tbody.append(tr);
      }
    } else {
      for (const g of rowsToRender) {
        const expanded = Boolean(invState.expandedGroups[g.group_key]);
        const tr = el('tr', 'inv-group-row');
        tr.addEventListener('click', () => {
          invState.expandedGroups[g.group_key] = !expanded;
          rerender();
        });

        const nameTd = el('td');
        const box = el('div', 'inv-sku-cell');
        const titleRow = el('div', 'inv-group-title');
        titleRow.append(
          el('span', 'inv-group-caret', expanded ? '▾' : '▸'),
          el('span', 'inv-sku-main', g.group_label),
          el('span', 'inv-tag', `${g.sku_count} SKU`)
        );
        if (gb === 'parent_asin') {
          const pls = (g.product_lines || []).join(', ');
          if (pls) titleRow.append(el('span', 'inv-tag', pls));
          if (g.is_standalone) titleRow.append(el('span', 'inv-tag', '独立 ASIN'));
        }
        box.append(titleRow);
        if (gb === 'parent_asin' && g.parent_sku) {
          const pMeta = el('div', 'inv-sku-meta');
          pMeta.append(el('span', '', `父SKU: ${g.parent_sku}`));
          box.append(pMeta);
        }
        if (gb === 'parent_asin' && g.product_name) {
          const pname = el('div', 'inv-sku-name', g.product_name);
          pname.title = g.product_name;
          box.append(pname);
        }
        nameTd.append(box);

        const aisTd = el('td', 'num');
        if (g.ais_amount > 0) {
          aisTd.append(el('span', 'inv-badge inv-badge-danger', `${fmtMoney(g.ais_amount)} / ${fmtNum(g.ais_qty)}件`));
        } else {
          aisTd.textContent = '0';
        }
        const totTd = el('td', 'num', fmtMoney(g.total_fee));
        totTd.style.fontWeight = '600';

        tr.append(
          nameTd,
          el('td', 'inv-nowrap', (g.size_tiers || []).join(', ') || '—'),
          el('td', 'num', fmtNum(g.avg_qty_on_hand, 1)),
          makeLiveStockCell(g),
          el('td', 'num', fmtMoney(g.msf_total)),
          aisTd,
          totTd,
          makeUnitFeeCell(g.fee_per_unit_month),
          makeShareCell(g.share_pct),
          makeDiagCell(g.diagnosis),
          makeAgeTagsCell(g.age_breakdown)
        );
        tbody.append(tr);

        if (expanded) {
          for (const c of (g.children || [])) {
            const ctr = el('tr', 'inv-child-row');
            const cNameTd = el('td');
            const cBox = el('div', 'inv-sku-cell inv-child-indent');
            const cHead = el('div', 'inv-sku-head');
            cHead.append(el('span', 'inv-sku-main', c.msku || c.fnsku));
            if (c.is_refurbished) {
              const cRefLabel = c.condition && c.condition !== 'Used - Unknown' ? c.condition : '翻新';
              cHead.append(el('span', 'inv-tag inv-tag-refurb', cRefLabel));
            }
            if (c.product_line) cHead.append(el('span', 'inv-tag', c.product_line));
            cBox.append(cHead);
            if (c.product_name) {
              const cName = el('div', 'inv-sku-name', c.product_name);
              cName.title = c.product_name;
              cBox.append(cName);
            }
            const cMetaItems = [c.fnsku, c.asin].filter(Boolean);
            if (cMetaItems.length) {
              const cSub = el('div', 'inv-sku-meta');
              for (const item of cMetaItems) cSub.append(el('span', '', item));
              cBox.append(cSub);
            }
            cNameTd.append(cBox);

            const cAisTd = el('td', 'num');
            if (c.ais_amount > 0) {
              cAisTd.append(el('span', 'inv-badge inv-badge-danger', `${fmtMoney(c.ais_amount)} / ${fmtNum(c.ais_qty)}件`));
            } else {
              cAisTd.textContent = '0';
            }
            const cTotTd = el('td', 'num', fmtMoney(c.total_fee));

            ctr.append(
              cNameTd,
              el('td', 'inv-nowrap', c.product_size_tier || '—'),
              el('td', 'num', fmtNum(c.avg_qty_on_hand, 1)),
              makeLiveStockCell(c),
              el('td', 'num', fmtMoney(c.msf_total)),
              cAisTd,
              cTotTd,
              makeUnitFeeCell(c.fee_per_unit_month),
              makeShareCell(c.share_pct),
              makeDiagCell(c.diagnosis),
              makeAgeTagsCell(c.age_breakdown)
            );
            tbody.append(ctr);
          }
        }
      }
    }
    tbl.append(tbody);
    wrap.append(tbl);
    skuCard.append(wrap);
    frag.append(skuCard);

    // Collapsible UMSF 2027-02 comparison preview
    const umsf = data.umsf_comparison || {};
    if ((umsf.by_month || []).length) {
      const det = el('details', 'inv-card inv-details');
      det.open = invState.umsfOpen;
      det.addEventListener('toggle', () => { invState.umsfOpen = det.open; });

      const sum = el('summary');
      const sumTitle = el('div', 'inv-title-group');
      sumTitle.append(
        el('span', 'inv-card-title', '2027-02 UMSF 新规对比预览'),
        el('span', 'inv-tag', '2026-07 ~ 09'),
        el('span', 'inv-tag', `净差额 ${fmtSignedMoney(s.umsf_delta_total)} (${s.umsf_delta_pct > 0 ? '+' : ''}${s.umsf_delta_pct || 0}%)`)
      );
      sum.append(
        sumTitle,
        el('span', 'inv-card-sub', '点击展开/收起分月及涨降费 SKU 明细')
      );
      det.append(sum);

      const mWrap = el('div', 'inv-table-wrap');
      const mTbl = el('table', 'inv-table');
      mTbl.innerHTML = '<thead><tr><th>月份</th><th class="num">SKU 数</th><th class="num">旧规合计</th><th class="num">新规 UMSF</th><th class="num">净差额</th><th class="num">涨费 SKU</th><th class="num">降费 SKU</th></tr></thead>';
      const mBody = el('tbody');
      for (const m of umsf.by_month) {
        const tr = el('tr');
        tr.append(
          el('td', '', m.month),
          el('td', 'num', fmtNum(m.rows)),
          el('td', 'num', fmtMoney(m.current_total)),
          el('td', 'num', fmtMoney(m.umsf_total)),
          el('td', 'num', `${fmtSignedMoney(m.delta_total)} (${m.delta_pct > 0 ? '+' : ''}${m.delta_pct}%)`),
          el('td', 'num', fmtNum(m.inc_count)),
          el('td', 'num', fmtNum(m.dec_count))
        );
        mBody.append(tr);
      }
      mTbl.append(mBody);
      mWrap.append(mTbl);
      det.append(mWrap);

      const split = el('div', 'inv-split-grid');
      for (const [title, list, isInc] of [
        ['Top 涨费 SKU（3 个月合计 delta_total）', umsf.top_increases || [], true],
        ['Top 降费 SKU（3 个月合计 delta_total）', umsf.top_decreases || [], false],
      ]) {
        const subWrap = el('div', 'inv-table-wrap');
        const subTbl = el('table', 'inv-table');
        const h = el('thead');
        h.innerHTML = `<tr><th colspan="4">${title}</th></tr><tr><th>SKU</th><th class="num">旧规</th><th class="num">新规 UMSF</th><th class="num">差额</th></tr>`;
        subTbl.append(h);
        const sb = el('tbody');
        for (const item of list) {
          const tr = el('tr');
          const dTd = el('td', 'num', fmtSignedMoney(item.delta_total));
          dTd.style.color = isInc ? 'var(--red)' : 'var(--green)';
          dTd.style.fontWeight = '600';
          tr.append(
            el('td', '', `${item.msku || item.fnsku} (${item.asin})`),
            el('td', 'num', fmtMoney(item.current_total)),
            el('td', 'num', fmtMoney(item.umsf_total)),
            dTd
          );
          sb.append(tr);
        }
        subTbl.append(sb);
        subWrap.append(subTbl);
        split.append(subWrap);
      }
      det.append(split);
      frag.append(det);
    }

    return frag;
  }

  function computeRestockClient(item, p) {
    const d30 = Math.max(0, Number(item.sales_30d || 0)) / 30.0;
    const d14 = Math.max(0, Number(item.sales_14d || 0)) / 14.0;
    const d7 = Math.max(0, Number(item.sales_7d || 0)) / 7.0;
    const dMax = Math.max(d30, d14, d7);
    const w30 = Math.max(0, Number(p.weight_30d || 0));
    const w14 = Math.max(0, Number(p.weight_14d || 0));
    const w7 = Math.max(0, Number(p.weight_7d || 0));
    const wSum = w30 + w14 + w7;
    const dWeighted = wSum > 0 ? (d30 * w30 + d14 * w14 + d7 * w7) / wSum : 0;
    let baseDaily = dWeighted;
    if (p.daily_basis === 'max') baseDaily = dMax;
    else if (p.daily_basis === 'max_of_both') baseDaily = Math.max(dWeighted, dMax);
    const gf = Math.max(0, Number(p.growth_factor || 0));
    const adjDaily = baseDaily * gf;
    const targetStock = adjDaily * Math.max(0, Number(p.target_days || 0));
    const totalFba = Number(item.total_fba || 0);
    const rawSuggestedQty = Math.round(targetStock - totalFba);
    const estDosTotal = adjDaily > 0 ? Math.round((totalFba / adjDaily) * 10) / 10 : null;
    const aged181 = Math.max(0, Number(item.aged_181_plus || 0));
    const aged181Pct = totalFba > 0 ? Math.round((aged181 / totalFba) * 1000) / 10 : (aged181 > 0 ? 100 : 0);
    const agedBlocked = Boolean(
      p.aged_guard
      && rawSuggestedQty > 0
      && aged181 >= Math.max(1, Number(p.aged_min_qty || 5))
      && aged181Pct >= Math.max(0, Number(p.aged_min_pct ?? 30))
      && estDosTotal !== null
      && estDosTotal >= Math.max(0, Number(p.aged_min_dos ?? 30))
    );
    const suggestedQty = agedBlocked ? 0 : rawSuggestedQty;
    const hasFinal = item.final_ship_qty !== null && item.final_ship_qty !== undefined && item.final_ship_qty !== '';
    const planQty = Number(item.planned_ship_qty || 0);
    const plannedBase = hasFinal ? Number(item.final_ship_qty) : planQty;
    const shipped = Number(item.shipped_this_month || 0);
    const remainingToShip = plannedBase - shipped;
    return {
      daily_max: dMax,
      daily_weighted: dWeighted,
      base_daily_sales: baseDaily,
      adj_daily_sales: adjDaily,
      target_stock: targetStock,
      raw_suggested_qty: rawSuggestedQty,
      suggested_qty: suggestedQty,
      aged_181_plus: aged181,
      aged_181_pct: aged181Pct,
      aged_blocked: agedBlocked,
      remaining_to_ship: remainingToShip,
      est_dos_total: estDosTotal,
    };
  }

  function recomputeRestockInPlace() {
    const data = invState.restock;
    if (!data) return;
    const p = invState.restockParams;
    let needCount = 0;
    let sumSuggested = 0;
    let sumFinal = 0;
    let sumRemain = 0;

    for (const item of data.items || []) {
      const calc = computeRestockClient(item, p);
      Object.assign(item, calc);
      if (calc.suggested_qty > 0) {
        needCount += 1;
        sumSuggested += calc.suggested_qty;
      }
      if (item.final_ship_qty !== null && item.final_ship_qty !== undefined && item.final_ship_qty !== '') {
        sumFinal += Number(item.final_ship_qty);
      }
      sumRemain += Math.max(0, calc.remaining_to_ship);

      const tr = document.querySelector(`tr[data-restock-msku="${CSS.escape(item.msku)}"]`);
      if (!tr) continue;
      const setCell = (field, text, cls) => {
        const cell = tr.querySelector(`[data-restock-field="${field}"]`);
        if (!cell) return;
        cell.textContent = text;
        if (cls !== undefined) cell.className = cls;
      };
      setCell('base_daily', fmtNum(calc.adj_daily_sales, 2));
      setCell('dos', calc.est_dos_total === null ? '—' : `${fmtNum(calc.est_dos_total, 1)}d`);
      setCell('target_stock', fmtNum(Math.round(calc.target_stock)));
      const sugCls = 'num ' + (calc.suggested_qty > 0 ? 'inv-qty-need' : (calc.suggested_qty < 0 ? 'inv-qty-muted' : 'inv-qty-ok'));
      const sugCell = tr.querySelector('[data-restock-field="suggested_qty"]');
      if (sugCell) {
        sugCell.className = sugCls;
        if (calc.aged_blocked) {
          sugCell.replaceChildren(
            document.createTextNode(fmtNum(calc.suggested_qty)),
            el('div', 'inv-aged-blocked-sub', '超龄暂停')
          );
          sugCell.title = `已触发181+超龄熔断（原建议补货 ${fmtNum(calc.raw_suggested_qty)} 件）`;
        } else {
          sugCell.textContent = fmtNum(calc.suggested_qty);
          sugCell.title = '';
        }
      }
      const remCls = 'num ' + (calc.remaining_to_ship > 0 ? 'inv-qty-need' : 'inv-qty-ok');
      setCell('remaining_to_ship', fmtNum(calc.remaining_to_ship), remCls);
    }

    const kpiNeed = document.querySelector('[data-restock-kpi="need_skus"]');
    if (kpiNeed) kpiNeed.textContent = fmtNum(needCount);
    const kpiSug = document.querySelector('[data-restock-kpi="suggested"]');
    if (kpiSug) kpiSug.textContent = fmtNum(sumSuggested);
    const kpiFinal = document.querySelector('[data-restock-kpi="final"]');
    if (kpiFinal) kpiFinal.textContent = fmtNum(sumFinal);
    const kpiRem = document.querySelector('[data-restock-kpi="remaining"]');
    if (kpiRem) kpiRem.textContent = fmtNum(sumRemain);

    const expLink = document.getElementById('inv-restock-export-link');
    if (expLink) expLink.href = buildRestockExportUrl();
    syncRestockSaveAllUI();

    const visibleItems = filterRestockItems(data.items || []);
    const tot = summarizeRestockItems(visibleItems);
    const tTr = document.querySelector('tr[data-restock-total="1"]');
    if (tTr) {
      const setT = (field, text, cls) => {
        const cell = tTr.querySelector(`[data-total-field="${field}"]`);
        if (!cell) return;
        cell.textContent = text;
        if (cls !== undefined) cell.className = cls;
      };
      setT('meta', `共 ${fmtNum(tot.skuCount)} SKU · 需补 ${fmtNum(tot.needCount)} 个`);
      setT('adj_daily', fmtNum(tot.adjDaily, 2));
      setT('dos', tot.dos === null ? 'DOS —' : `DOS ${fmtNum(tot.dos, 1)}d`);
      setT('target_stock', fmtNum(Math.round(tot.targetStock)));
      setT('suggested', fmtNum(tot.suggestedNeed), 'num ' + (tot.suggestedNeed > 0 ? 'inv-qty-need' : 'inv-qty-ok'));
      setT('final', tot.finalizedCount ? fmtNum(tot.finalSum) : '—');
      setT('final_sub', `已定稿 ${tot.finalizedCount}/${tot.skuCount}`);
      setT('remaining', fmtNum(tot.remaining), 'num ' + (tot.remaining > 0 ? 'inv-qty-need' : 'inv-qty-ok'));
    }

    if (invState.restockGroupByProduct) {
      for (const grp of buildRestockGroups(visibleItems)) {
        const gTr = document.querySelector(`tr[data-restock-group="${CSS.escape(grp.code)}"]`);
        if (!gTr) continue;
        const setG = (field, text, cls) => {
          const cell = gTr.querySelector(`[data-group-field="${field}"]`);
          if (!cell) return;
          cell.textContent = text;
          if (cls !== undefined) cell.className = cls;
        };
        setG('meta', `${grp.subGroupsText ? grp.subGroupsText + ' · ' : ''}共 ${fmtNum(grp.skuCount)} SKU · 需补 ${fmtNum(grp.needCount)} 个`);
        setG('adj_daily', fmtNum(grp.adjDaily, 2));
        setG('dos', grp.dos === null ? 'DOS —' : `DOS ${fmtNum(grp.dos, 1)}d`);
        setG('target_stock', fmtNum(Math.round(grp.targetStock)));
        setG('suggested', fmtNum(grp.suggestedNeed), 'num ' + (grp.suggestedNeed > 0 ? 'inv-qty-need' : 'inv-qty-ok'));
        setG('final', grp.finalizedCount ? fmtNum(grp.finalSum) : '—');
        setG('final_sub', `已定稿 ${grp.finalizedCount}/${grp.skuCount}`);
        setG('remaining', fmtNum(grp.remaining), 'num ' + (grp.remaining > 0 ? 'inv-qty-need' : 'inv-qty-ok'));
      }
    }
  }

  function filterRestockItems(items) {
    let out = items;
    if (invState.restockOnlyNeed) {
      out = out.filter((it) => Number(it.suggested_qty || 0) > 0);
    }
    if (invState.restockOnlyRemaining) {
      out = out.filter((it) => Number(it.remaining_to_ship || 0) > 0);
    }
    if (invState.restockOnlyExceedPlan) {
      out = out.filter((it) => Number(it.suggested_qty || 0) > Number(it.planned_ship_qty || 0));
    }
    return out;
  }

  function summarizeRestockItems(items) {
    let needCount = 0;
    let sales30 = 0;
    let sales14 = 0;
    let sales7 = 0;
    let daily30 = 0;
    let daily14 = 0;
    let daily7 = 0;
    let adjDaily = 0;
    let totalFba = 0;
    let available = 0;
    let inbound = 0;
    let reserved = 0;
    let targetStock = 0;
    let suggestedNeed = 0;
    let plannedShip = 0;
    let finalSum = 0;
    let finalizedCount = 0;
    let shippedMonth = 0;
    let remaining = 0;
    for (const it of items) {
      if ((it.suggested_qty || 0) > 0) {
        needCount += 1;
        suggestedNeed += Number(it.suggested_qty || 0);
      }
      sales30 += Number(it.sales_30d || 0);
      sales14 += Number(it.sales_14d || 0);
      sales7 += Number(it.sales_7d || 0);
      daily30 += Number(it.daily_30d || 0);
      daily14 += Number(it.daily_14d || 0);
      daily7 += Number(it.daily_7d || 0);
      adjDaily += Number(it.adj_daily_sales || 0);
      totalFba += Number(it.total_fba || 0);
      available += Number(it.available || 0);
      inbound += Number(it.inbound_quantity || 0);
      reserved += Number(it.reserved_total || 0);
      targetStock += Number(it.target_stock || 0);
      plannedShip += Number(it.planned_ship_qty || 0);
      if (it.final_ship_qty !== null && it.final_ship_qty !== undefined && it.final_ship_qty !== '') {
        finalSum += Number(it.final_ship_qty);
        finalizedCount += 1;
      }
      shippedMonth += Number(it.shipped_this_month || 0);
      remaining += Math.max(0, Number(it.remaining_to_ship || 0));
    }
    return {
      skuCount: items.length,
      needCount,
      sales30,
      sales14,
      sales7,
      daily30,
      daily14,
      daily7,
      adjDaily,
      totalFba,
      available,
      inbound,
      reserved,
      targetStock,
      suggestedNeed,
      plannedShip,
      finalSum,
      finalizedCount,
      shippedMonth,
      remaining,
      dos: adjDaily > 0 ? Math.round((totalFba / adjDaily) * 10) / 10 : null,
    };
  }

  function buildRestockGroups(items) {
    const groups = [];
    const byCode = new Map();
    for (const item of items) {
      const code = item.product_code || '未分类';
      let grp = byCode.get(code);
      if (!grp) {
        grp = { code, items: [], subGroups: new Set() };
        byCode.set(code, grp);
        groups.push(grp);
      }
      grp.items.push(item);
      if (item.group_name) grp.subGroups.add(item.group_name);
      else if (item.product_line) grp.subGroups.add(item.product_line);
    }
    for (const grp of groups) {
      Object.assign(grp, summarizeRestockItems(grp.items));
      grp.subGroupsText = Array.from(grp.subGroups).join(' / ');
    }
    return groups;
  }

  function markRestockDirty(item) {
    invState.restockDirtyMap[item.msku] = {
      msku: item.msku,
      carryover_pending: Number(item.carryover_pending || 0),
      final_ship_qty: (item.final_ship_qty === null || item.final_ship_qty === undefined || item.final_ship_qty === '') ? null : Number(item.final_ship_qty),
      shipped_this_week: Number(item.shipped_this_week || 0),
      note: String(item.note || ''),
    };
    const tr = document.querySelector(`tr[data-restock-msku="${CSS.escape(item.msku)}"]`);
    if (tr) tr.classList.add('inv-row-dirty');
    recomputeRestockInPlace();
  }

  async function saveRestockSettings() {
    const p = invState.restockParams;
    const planCode = invState.restockPlanCode || invState.restock?.plan_code || '';
    try {
      const res = await fetch('../api/inventory/restock/settings', {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json', 'x-portal-control': '1' },
        body: JSON.stringify({
          marketplace: invState.marketplace,
          plan_code: planCode,
          target_days: Number(p.target_days),
          weight_30d: Number(p.weight_30d),
          weight_14d: Number(p.weight_14d),
          weight_7d: Number(p.weight_7d),
          growth_factor: Number(p.growth_factor),
          daily_basis: p.daily_basis,
        }),
      });
      if (!res.ok) {
        const err = await res.json().catch(() => ({}));
        throw new Error(err.detail || '保存测算参数失败');
      }
      toast('补货测算参数已保存');
      fetchRestock();
    } catch (err) {
      toast(err.message || '保存测算参数失败');
    }
  }

  async function saveSingleRestockItem(item) {
    const planCode = invState.restockPlanCode || invState.restock?.plan_code || '';
    try {
      const res = await fetch('../api/inventory/restock/item', {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json', 'x-portal-control': '1' },
        body: JSON.stringify({
          marketplace: invState.marketplace,
          plan_code: planCode,
          msku: item.msku,
          carryover_pending: Number(item.carryover_pending || 0),
          final_ship_qty: (item.final_ship_qty === null || item.final_ship_qty === undefined || item.final_ship_qty === '') ? null : Number(item.final_ship_qty),
          shipped_this_week: Number(item.shipped_this_week || 0),
          note: String(item.note || ''),
        }),
      });
      if (!res.ok) {
        const err = await res.json().catch(() => ({}));
        throw new Error(err.detail || '保存失败');
      }
      delete invState.restockDirtyMap[item.msku];
      const tr = document.querySelector(`tr[data-restock-msku="${CSS.escape(item.msku)}"]`);
      if (tr) tr.classList.remove('inv-row-dirty');
      recomputeRestockInPlace();
      toast(`已保存 ${item.msku}`);
    } catch (err) {
      toast(err.message || '保存失败');
    }
  }

  async function saveDirtyRestockItems() {
    const items = Object.values(invState.restockDirtyMap || {});
    if (!items.length) return;
    const planCode = invState.restockPlanCode || invState.restock?.plan_code || '';
    try {
      const res = await fetch('../api/inventory/restock/items', {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json', 'x-portal-control': '1' },
        body: JSON.stringify({
          marketplace: invState.marketplace,
          plan_code: planCode,
          items,
        }),
      });
      if (!res.ok) {
        const err = await res.json().catch(() => ({}));
        throw new Error(err.detail || '批量保存失败');
      }
      const data = await res.json();
      invState.restockDirtyMap = {};
      document.querySelectorAll('tr.inv-row-dirty').forEach((tr) => tr.classList.remove('inv-row-dirty'));
      recomputeRestockInPlace();
      toast(`已批量保存 ${data.saved || items.length} 条补货记录`);
    } catch (err) {
      toast(err.message || '批量保存失败');
    }
  }

  const PROD_STYLE_MAP = {
    SL:      { accent: '#3b82f6', tint: 'rgba(59, 130, 246, 0.045)',  badgeBg: 'rgba(59, 130, 246, 0.14)' },
    DL:      { accent: '#10b981', tint: 'rgba(16, 185, 129, 0.045)',  badgeBg: 'rgba(16, 185, 129, 0.14)' },
    Toy:     { accent: '#f59e0b', tint: 'rgba(245, 158, 11, 0.045)',  badgeBg: 'rgba(245, 158, 11, 0.15)' },
    DSL:     { accent: '#06b6d4', tint: 'rgba(6, 182, 212, 0.045)',   badgeBg: 'rgba(6, 182, 212, 0.14)' },
    MFL:     { accent: '#8b5cf6', tint: 'rgba(139, 92, 246, 0.045)',  badgeBg: 'rgba(139, 92, 246, 0.14)' },
    ToyDH:   { accent: '#f97316', tint: 'rgba(249, 115, 22, 0.045)',  badgeBg: 'rgba(249, 115, 22, 0.14)' },
    ShortDL: { accent: '#14b8a6', tint: 'rgba(20, 184, 166, 0.045)',  badgeBg: 'rgba(20, 184, 166, 0.14)' },
    SC:      { accent: '#ec4899', tint: 'rgba(236, 72, 153, 0.045)',  badgeBg: 'rgba(236, 72, 153, 0.14)' },
    SC2:     { accent: '#f43f5e', tint: 'rgba(244, 63, 94, 0.045)',   badgeBg: 'rgba(244, 63, 94, 0.14)' },
    VHAN:    { accent: '#6366f1', tint: 'rgba(99, 102, 241, 0.045)',  badgeBg: 'rgba(99, 102, 241, 0.14)' },
    VHAN2:   { accent: '#a855f7', tint: 'rgba(168, 85, 247, 0.045)',  badgeBg: 'rgba(168, 85, 247, 0.14)' },
    DHL:     { accent: '#0ea5e9', tint: 'rgba(14, 165, 233, 0.045)',  badgeBg: 'rgba(14, 165, 233, 0.14)' },
    SFM:     { accent: '#84cc16', tint: 'rgba(132, 204, 22, 0.045)',  badgeBg: 'rgba(132, 204, 22, 0.15)' },
    '飞盘':  { accent: '#eab308', tint: 'rgba(234, 179, 8, 0.045)',   badgeBg: 'rgba(234, 179, 8, 0.15)' },
    '水杯':  { accent: '#22d3ee', tint: 'rgba(34, 211, 238, 0.045)',  badgeBg: 'rgba(34, 211, 238, 0.14)' },
  };
  const PROD_FALLBACK_PALETTE = [
    { accent: '#60a5fa', tint: 'rgba(96, 165, 250, 0.04)',  badgeBg: 'rgba(96, 165, 250, 0.14)' },
    { accent: '#34d399', tint: 'rgba(52, 211, 153, 0.04)',  badgeBg: 'rgba(52, 211, 153, 0.14)' },
    { accent: '#fbbf24', tint: 'rgba(251, 191, 36, 0.04)',  badgeBg: 'rgba(251, 191, 36, 0.14)' },
    { accent: '#c084fc', tint: 'rgba(192, 132, 252, 0.04)', badgeBg: 'rgba(192, 132, 252, 0.14)' },
  ];

  function getProdStyle(code) {
    if (!code) return null;
    if (PROD_STYLE_MAP[code]) return PROD_STYLE_MAP[code];
    let h = 0;
    for (let i = 0; i < code.length; i++) h = (h * 31 + code.charCodeAt(i)) >>> 0;
    return PROD_FALLBACK_PALETTE[h % PROD_FALLBACK_PALETTE.length];
  }

  function buildRestockTab() {
    const frag = document.createDocumentFragment();
    if (invState.restockLoading && !invState.restock) {
      const loading = el('div', 'inv-empty', '正在加载 FBA 补货测算数据…');
      frag.append(loading);
      return frag;
    }
    const data = invState.restock;
    if (!data) {
      const empty = el('div', 'inv-empty', '暂无补货测算数据');
      frag.append(empty);
      return frag;
    }

    const p = invState.restockParams;
    const paramBar = el('div', 'inv-restock-params');

    const makeNumField = (labelText, value, opts, onInput) => {
      const f = el('div', 'inv-param-field');
      f.append(el('span', 'inv-param-label', labelText));
      const inp = el('input', 'inv-param-input');
      inp.type = 'number';
      if (opts.min !== undefined) inp.min = String(opts.min);
      if (opts.max !== undefined) inp.max = String(opts.max);
      if (opts.step !== undefined) inp.step = String(opts.step);
      inp.value = String(value);
      inp.addEventListener('input', () => {
        onInput(Number(inp.value));
        recomputeRestockInPlace();
      });
      f.append(inp);
      return f;
    };

    paramBar.append(
      makeNumField('目标覆盖天数 N', p.target_days, { min: 1, max: 365, step: 1 }, (v) => {
        p.target_days = Number.isFinite(v) && v >= 1 ? Math.round(v) : 80;
      })
    );

    const wField = el('div', 'inv-param-field');
    const wLabel = el('span', 'inv-param-label');
    const updateWeightHint = () => {
      const sum = Number(p.weight_30d || 0) + Number(p.weight_14d || 0) + Number(p.weight_7d || 0);
      wLabel.textContent = `30D / 14D / 7D 权重 (合计 ${sum.toFixed(2)})`;
    };
    updateWeightHint();
    wField.append(wLabel);
    const wRow = el('div', 'inv-param-weights');
    for (const [key, title] of [['weight_30d', '30D权重'], ['weight_14d', '14D权重'], ['weight_7d', '7D权重']]) {
      const wi = el('input', 'inv-param-input');
      wi.type = 'number';
      wi.min = '0';
      wi.max = '10';
      wi.step = '0.05';
      wi.title = title;
      wi.value = String(p[key]);
      wi.addEventListener('input', () => {
        p[key] = Number.isFinite(Number(wi.value)) ? Math.max(0, Number(wi.value)) : 0;
        updateWeightHint();
        recomputeRestockInPlace();
      });
      if (wRow.childNodes.length) wRow.append(el('span', 'inv-param-sep', '/'));
      wRow.append(wi);
    }
    wField.append(wRow);
    paramBar.append(wField);

    paramBar.append(
      makeNumField('增长系数', p.growth_factor, { min: 0.1, max: 5, step: 0.05 }, (v) => {
        p.growth_factor = Number.isFinite(v) && v >= 0.1 ? v : 1.0;
      })
    );

    const basisField = el('div', 'inv-param-field');
    basisField.append(el('span', 'inv-param-label', '日销基准'));
    const basisSel = el('select', 'inv-param-select');
    for (const [val, text] of [
      ['weighted', '加权日销'],
      ['max', '峰值 Max (30/14/7)'],
      ['max_of_both', '两者取大 Max(加权, 峰值)'],
    ]) {
      const opt = el('option', '', text);
      opt.value = val;
      if (p.daily_basis === val) opt.selected = true;
      basisSel.append(opt);
    }
    basisSel.addEventListener('change', () => {
      p.daily_basis = basisSel.value;
      recomputeRestockInPlace();
    });
    basisField.append(basisSel);
    paramBar.append(basisField);

    const agedField = el('div', 'inv-param-field inv-aged-guard-field');
    const agedToggle = el('label', 'inv-aged-guard-toggle');
    const agedChk = document.createElement('input');
    agedChk.type = 'checkbox';
    agedChk.checked = Boolean(p.aged_guard);
    agedToggle.append(agedChk, el('span', '', '181+超龄熔断'));
    const agedInputs = el('div', 'inv-aged-guard-inputs' + (p.aged_guard ? '' : ' is-off'));
    const makeGuardNum = (prefix, suffix, val, opts, onSet) => {
      const wrap = el('span', 'inv-aged-guard-item');
      wrap.append(el('span', 'inv-aged-guard-txt', prefix));
      const inp = el('input', 'inv-param-input inv-aged-guard-num');
      inp.type = 'number';
      inp.min = String(opts.min);
      inp.max = String(opts.max);
      inp.step = String(opts.step);
      inp.value = String(val);
      inp.addEventListener('input', () => {
        onSet(Number(inp.value));
        recomputeRestockInPlace();
      });
      wrap.append(inp, el('span', 'inv-aged-guard-txt', suffix));
      return wrap;
    };
    agedInputs.append(
      makeGuardNum('件数≥', '', p.aged_min_qty, { min: 1, max: 9999, step: 1 }, (v) => {
        p.aged_min_qty = Number.isFinite(v) && v >= 1 ? Math.round(v) : 5;
      }),
      makeGuardNum('占比≥', '%', p.aged_min_pct, { min: 0, max: 100, step: 5 }, (v) => {
        p.aged_min_pct = Number.isFinite(v) ? Math.max(0, Math.min(100, v)) : 30;
      }),
      makeGuardNum('DOS≥', '天', p.aged_min_dos, { min: 0, max: 365, step: 5 }, (v) => {
        p.aged_min_dos = Number.isFinite(v) ? Math.max(0, v) : 30;
      })
    );
    agedChk.addEventListener('change', () => {
      p.aged_guard = agedChk.checked;
      agedInputs.classList.toggle('is-off', !p.aged_guard);
      recomputeRestockInPlace();
    });
    agedField.append(agedToggle, agedInputs);
    paramBar.append(agedField);

    const pActions = el('div', 'inv-param-actions');
    const resetBtn = el('button', 'btn', '重置默认');
    resetBtn.type = 'button';
    resetBtn.addEventListener('click', () => {
      invState.restockParams = {
        target_days: 80,
        weight_30d: 0.3,
        weight_14d: 0.3,
        weight_7d: 0.4,
        growth_factor: 1.0,
        daily_basis: 'weighted',
        aged_guard: false,
        aged_min_qty: 5,
        aged_min_pct: 30,
        aged_min_dos: 30,
      };
      rerender();
    });
    const saveParamBtn = el('button', 'btn btn-solid', '保存参数');
    saveParamBtn.type = 'button';
    saveParamBtn.addEventListener('click', saveRestockSettings);
    pActions.append(resetBtn, saveParamBtn);
    paramBar.append(pActions);

    const s = data.summary || {};
    const kpiGrid = el('div', 'inv-kpi-grid');
    const makeKpi = (label, val, sub, cls, kpiKey) => {
      const card = el('div', 'inv-kpi' + (cls ? ' ' + cls : ''));
      card.append(el('div', 'inv-kpi-label', label));
      const vEl = el('div', 'inv-kpi-val', val);
      if (kpiKey) vEl.setAttribute('data-restock-kpi', kpiKey);
      card.append(vEl, el('div', 'inv-kpi-sub', sub));
      return card;
    };
    kpiGrid.append(
      makeKpi('需补货 SKU', fmtNum(s.need_restock_skus), `总计 ${fmtNum(s.total_skus)} SKU`, s.need_restock_skus > 0 ? 'inv-kpi-warn' : 'inv-kpi-ok', 'need_skus'),
      makeKpi('建议补货总量', fmtNum(s.total_suggested_qty), '目标库存 - FBA总库存', 'inv-kpi-info', 'suggested'),
      makeKpi('本月计划发货', fmtNum(s.total_planned_ship_qty), `计划发 ${fmtNum(s.planned_ship_skus)} 个 SKU`, 'inv-kpi-info'),
      makeKpi('人工定稿总量', fmtNum(s.total_final_ship_qty), `已定稿 ${fmtNum(s.finalized_skus)} 个 SKU`, '', 'final'),
      makeKpi('本月已发 (FBA)', fmtNum(s.total_shipped_this_month), `当月 ${fmtNum(s.month_shipments_count)} 票货件 · 已收 ${fmtNum(s.total_received_this_month)}`, 'inv-kpi-ok'),
      makeKpi('剩余待发总量', fmtNum(s.total_remaining_to_ship), '定稿(或本月计划) - 本月已发', s.total_remaining_to_ship > 0 ? 'inv-kpi-warn' : '', 'remaining'),
      makeKpi('FBA 总库存', fmtNum(s.total_fba), `可售 ${fmtNum(s.total_available)} / 在途 ${fmtNum(s.total_inbound)} / 预留 ${fmtNum(s.total_reserved)}`, '')
    );
    frag.append(kpiGrid);

    // Collapsible Monthly FBA Shipments Panel (same page, collapsed by default)
    const shipList = data.month_shipments || [];
    const shipDet = el('details', 'inv-card inv-details');
    shipDet.open = invState.restockShipmentsOpen;
    shipDet.addEventListener('toggle', () => { invState.restockShipmentsOpen = shipDet.open; });

    const shipSum = el('summary');
    const shipTitleGrp = el('div', 'inv-title-group');
    shipTitleGrp.append(
      el('span', 'inv-card-title', '本月 FBA 货件记录与明细'),
      el('span', 'inv-tag', `${data.plan_code || ''} · ${fmtNum(shipList.length)} 票货件`),
      el('span', 'inv-tag', `已发 ${fmtNum(s.total_shipped_this_month)} 件 / 已收 ${fmtNum(s.total_received_this_month)} 件`)
    );
    const shipSyncAt = data.shipments_synced_at ? `同步于 ${data.shipments_synced_at.replace('T', ' ').slice(0, 16)}` : '尚未同步，点击右上角「同步本月货件 (SP-API)」';
    shipSum.append(shipTitleGrp, el('span', 'inv-card-sub', shipSyncAt));
    shipDet.append(shipSum);

    if (!shipList.length) {
      const noShip = el('div', 'inv-empty', `当期 (${data.plan_code || ''}) 暂无已同步的 FBA 货件记录，请点击右上角「同步本月货件 (SP-API)」拉取最新货件。`);
      shipDet.append(noShip);
    } else {
      const shipToolbar = el('div', 'inv-ship-toolbar');
      const viewSeg = el('div', 'segmented inv-ship-view-seg');
      const prodCtrlWrap = el('div', 'inv-ship-prod-ctrls');
      const shipBodyHost = el('div', 'inv-ship-body');

      const shipQInput = el('input', 'inv-input inv-ship-search');
      shipQInput.type = 'search';
      shipQInput.placeholder = '搜索 ASIN / SKU / FNSKU / 品名 / 货件号…';
      shipQInput.value = invState.restockShipQ;

      const makeRecvRateEl = (shipped, received) => {
        const pct = shipped > 0 ? Math.round((received / shipped) * 100) : 0;
        const cls = pct >= 100 ? 'ok' : (pct > 0 ? 'part' : 'zero');
        return el('span', `inv-ship-recv-rate ${cls}`, `${pct}%`);
      };

      const renderShipBody = () => {
        viewSeg.querySelectorAll('.seg-btn').forEach((btn) => {
          btn.classList.toggle('active', btn.dataset.viewKey === invState.restockShipmentsView);
        });
        prodCtrlWrap.hidden = invState.restockShipmentsView !== 'product';

        const sq = invState.restockShipQ.trim().toLowerCase();
        const matchShipItem = (it) => !sq || [
          it.asin, it.msku, it.fnsku, it.item_name, it.product_code, it.product_line,
        ].some((v) => String(v || '').toLowerCase().includes(sq));

        if (invState.restockShipmentsView === 'product') {
          const allProdMap = new Map();
          let grandShippedAll = 0;
          for (const sh of shipList) {
            const shMatch = !sq || [sh.shipment_id, sh.shipment_name, sh.destination_fc, sh.created_date]
              .some((v) => String(v || '').toLowerCase().includes(sq));
            for (const it of sh.items || []) {
              if (!shMatch && !matchShipItem(it)) continue;
              const code = it.product_code || '未分类';
              if (!allProdMap.has(code)) {
                allProdMap.set(code, {
                  code,
                  productLine: it.product_line || code,
                  sortOrder: Number(it.sort_order ?? 999999),
                  skus: new Map(),
                  shipped: 0,
                  received: 0,
                  shipmentIds: new Set(),
                });
              }
              const grp = allProdMap.get(code);
              grp.sortOrder = Math.min(grp.sortOrder, Number(it.sort_order ?? 999999));
              const qShip = Number(it.quantity_shipped || 0);
              const qRecv = Number(it.quantity_received || 0);
              grp.shipped += qShip;
              grp.received += qRecv;
              grandShippedAll += qShip;
              grp.shipmentIds.add(sh.shipment_id);

              const mKey = it.msku || it.fnsku || '';
              if (!grp.skus.has(mKey)) {
                grp.skus.set(mKey, {
                  product_code: it.product_code || '',
                  product_line: it.product_line || '',
                  asin: it.asin || '',
                  msku: it.msku || '',
                  fnsku: it.fnsku || '',
                  item_name: it.item_name || '',
                  sort_order: Number(it.sort_order ?? 999999),
                  quantity_shipped: 0,
                  quantity_received: 0,
                  refs: [],
                });
              }
              const skuRec = grp.skus.get(mKey);
              skuRec.quantity_shipped += qShip;
              skuRec.quantity_received += qRecv;
              skuRec.refs.push({
                shipment_id: sh.shipment_id,
                shipment_name: sh.shipment_name || '',
                created_date: sh.created_date || '',
                destination_fc: sh.destination_fc || '',
                quantity_shipped: qShip,
                quantity_received: qRecv,
              });
            }
          }

          const allGroups = Array.from(allProdMap.values()).sort((a, b) => a.sortOrder - b.sortOrder || a.code.localeCompare(b.code));
          if (invState.restockShipProdFilter && !allProdMap.has(invState.restockShipProdFilter)) {
            invState.restockShipProdFilter = '';
          }

          const bodyFrag = document.createDocumentFragment();
          if (allGroups.length) {
            const cardsWrap = el('div', 'inv-ship-prod-cards');
            for (const g of allGroups) {
              const isSel = invState.restockShipProdFilter === g.code;
              const card = el('button', 'inv-ship-prod-card' + (isSel ? ' active' : ''));
              card.type = 'button';
              const pStyle = getProdStyle(g.code);
              if (pStyle) {
                card.style.setProperty('--prod-accent', pStyle.accent);
                card.style.setProperty('--prod-tint', pStyle.tint);
                card.style.setProperty('--prod-badge-bg', pStyle.badgeBg);
              }
              const sharePct = grandShippedAll > 0 ? ((g.shipped / grandShippedAll) * 100).toFixed(1) : '0.0';
              const recvPct = g.shipped > 0 ? Math.round((g.received / g.shipped) * 100) : 0;

              const cHead = el('div', 'inv-ship-prod-card-head');
              const cTitle = el('div', 'inv-ship-prod-card-title');
              cTitle.append(el('span', 'inv-prod-badge', g.code), el('span', 'inv-ship-prod-name', g.productLine));
              cHead.append(cTitle, el('span', 'inv-ship-prod-share', `${sharePct}%`));

              const cMain = el('div', 'inv-ship-prod-card-main', `已发 ${fmtNum(g.shipped)} 件`);
              const cSub = el('div', 'inv-ship-prod-card-sub', `${fmtNum(g.skus.size)} SKU · ${fmtNum(g.shipmentIds.size)} 票 · 已收 ${fmtNum(g.received)} (${recvPct}%)`);

              const barTrack = el('div', 'inv-ship-prod-bar');
              const barFill = el('div', 'inv-ship-prod-bar-fill');
              barFill.style.width = `${Math.min(100, Math.max(0, recvPct))}%`;
              barTrack.append(barFill);

              card.append(cHead, cMain, cSub, barTrack);
              card.addEventListener('click', () => {
                invState.restockShipProdFilter = isSel ? '' : g.code;
                renderShipBody();
              });
              cardsWrap.append(card);
            }
            bodyFrag.append(cardsWrap);
          }

          const prodGroups = invState.restockShipProdFilter
            ? allGroups.filter((g) => g.code === invState.restockShipProdFilter)
            : allGroups;

          const pWrap = el('div', 'inv-table-wrap inv-ship-prod-wrap');
          const pTbl = el('table', 'inv-table');
          pTbl.innerHTML = '<thead><tr><th>产品</th><th>ASIN</th><th>SKU</th><th>FNSKU</th><th>品名</th><th>发货批次 / 货件</th><th class="num">已发数量</th><th class="num">已签收</th></tr></thead>';
          const pBody = el('tbody');

          if (!prodGroups.length) {
            const emptyTr = el('tr');
            const emptyTd = el('td', 'inv-empty', '当前搜索条件下暂无发货明细');
            emptyTd.colSpan = 8;
            emptyTr.append(emptyTd);
            pBody.append(emptyTr);
          } else {
            let totSkus = 0;
            let totShipped = 0;
            let totReceived = 0;
            for (const g of prodGroups) {
              totSkus += g.skus.size;
              totShipped += g.shipped;
              totReceived += g.received;
            }
            const tTr = el('tr', 'inv-total-summary-row');
            const tMetaTd = el('td', '');
            tMetaTd.colSpan = 5;
            tMetaTd.append(el('span', 'inv-group-meta', `${fmtNum(prodGroups.length)} 个产品 · ${fmtNum(totSkus)} 个 SKU`));
            const tRecvTd = el('td', 'num inv-nowrap');
            tRecvTd.append(document.createTextNode(fmtNum(totReceived) + ' '), makeRecvRateEl(totShipped, totReceived));
            tTr.append(
              el('td', 'inv-nowrap', '总计'),
              tMetaTd,
              el('td', 'num', fmtNum(totShipped)),
              tRecvTd
            );
            pBody.append(tTr);

            const forceExpand = Boolean(sq) || Boolean(invState.restockShipProdFilter);
            for (const g of prodGroups) {
              const isExpanded = forceExpand ? true : Boolean(invState.restockShipProdExpanded[g.code]);
              const pStyle = getProdStyle(g.code);
              const gTr = el('tr', 'inv-prod-summary-row');
              if (pStyle) {
                gTr.style.setProperty('--prod-accent', pStyle.accent);
                gTr.style.setProperty('--prod-tint', pStyle.tint);
                gTr.style.setProperty('--prod-badge-bg', pStyle.badgeBg);
              }
              const sharePct = grandShippedAll > 0 ? ((g.shipped / grandShippedAll) * 100).toFixed(1) : '0.0';
              const gProdTd = el('td', 'inv-prod-cell inv-nowrap');
              gProdTd.append(el('span', 'inv-group-chevron', isExpanded ? '▾' : '▸'), el('span', 'inv-prod-badge', g.code));
              const gMetaTd = el('td', '');
              gMetaTd.colSpan = 5;
              gMetaTd.append(el('span', 'inv-group-meta', `${g.productLine} · ${fmtNum(g.skus.size)} SKU · ${fmtNum(g.shipmentIds.size)} 票货件 · 占比 ${sharePct}%`));
              const gRecvTd = el('td', 'num inv-nowrap');
              gRecvTd.append(document.createTextNode(fmtNum(g.received) + ' '), makeRecvRateEl(g.shipped, g.received));
              gTr.append(
                gProdTd,
                gMetaTd,
                el('td', 'num', fmtNum(g.shipped)),
                gRecvTd
              );
              gTr.addEventListener('click', () => {
                if (forceExpand) {
                  invState.restockShipProdFilter = '';
                } else {
                  invState.restockShipProdExpanded[g.code] = !isExpanded;
                }
                renderShipBody();
              });
              pBody.append(gTr);

              const skuRows = Array.from(g.skus.values()).sort((a, b) => a.sort_order - b.sort_order || b.quantity_shipped - a.quantity_shipped);
              for (const sku of skuRows) {
                const rTr = el('tr');
                rTr.hidden = !isExpanded;
                if (pStyle) {
                  rTr.classList.add('inv-prod-row');
                  rTr.style.setProperty('--prod-accent', pStyle.accent);
                  rTr.style.setProperty('--prod-tint', pStyle.tint);
                  rTr.style.setProperty('--prod-badge-bg', pStyle.badgeBg);
                }
                const rProdTd = el('td', 'inv-prod-cell');
                if (sku.product_code) rProdTd.append(el('span', 'inv-prod-badge', sku.product_code));

                // Group shipment refs by created_date into compact batch capsules
                const batchMap = new Map();
                for (const rf of sku.refs) {
                  const bKey = rf.created_date || rf.shipment_id;
                  if (!batchMap.has(bKey)) batchMap.set(bKey, { date: rf.created_date || '', refs: [], shipped: 0, received: 0 });
                  const b = batchMap.get(bKey);
                  b.refs.push(rf);
                  b.shipped += rf.quantity_shipped;
                  b.received += rf.quantity_received;
                }
                const refsTd = el('td', '');
                const refsWrap = el('div', 'inv-ship-ref-tags');
                for (const b of batchMap.values()) {
                  const shortDate = b.date ? b.date.slice(5) : (b.refs[0]?.destination_fc || b.refs[0]?.shipment_id || '');
                  const label = b.refs.length > 1
                    ? `${shortDate} (${b.refs.length}票) ×${fmtNum(b.shipped)}`
                    : `${shortDate} ${b.refs[0]?.destination_fc || ''} ×${fmtNum(b.shipped)}`.replace(/\s+/g, ' ').trim();
                  const tag = el('span', 'inv-ship-ref-tag', label);
                  tag.title = b.refs.map((rf) => `${rf.shipment_id} (${rf.destination_fc || '-'}) ${rf.shipment_name}：已发 ${rf.quantity_shipped} / 已收 ${rf.quantity_received}`).join('\n');
                  refsWrap.append(tag);
                }
                refsTd.append(refsWrap);

                rTr.append(
                  rProdTd,
                  el('td', 'inv-nowrap inv-mono', sku.asin || '—'),
                  el('td', 'inv-nowrap inv-mono', sku.msku || '—'),
                  el('td', 'inv-nowrap inv-mono', sku.fnsku || '—'),
                  el('td', 'inv-nowrap', sku.item_name || ''),
                  refsTd,
                  el('td', 'num', fmtNum(sku.quantity_shipped)),
                  el('td', 'num', fmtNum(sku.quantity_received))
                );
                pBody.append(rTr);
              }
            }
          }
          pTbl.append(pBody);
          pWrap.append(pTbl);
          bodyFrag.append(pWrap);
          shipBodyHost.replaceChildren(bodyFrag);
        } else {
          const sWrap = el('div', 'inv-table-wrap');
          const sTbl = el('table', 'inv-table');
          sTbl.innerHTML = '<thead><tr><th>货件号</th><th>货件名称 / 批次</th><th>创建日期</th><th>目的仓</th><th>状态</th><th class="num">SKU 数</th><th class="num">已发数量</th><th class="num">已签收</th><th>明细</th></tr></thead>';
          const sBody = el('tbody');
          let matchedShips = 0;
          for (const sh of shipList) {
            const shMetaMatch = !sq || [sh.shipment_id, sh.shipment_name, sh.destination_fc, sh.created_date]
              .some((v) => String(v || '').toLowerCase().includes(sq));
            const allItems = sh.items || [];
            const visItems = sq && !shMetaMatch ? allItems.filter(matchShipItem) : allItems;
            if (sq && !shMetaMatch && !visItems.length) continue;
            matchedShips += 1;

            const isOpen = Boolean(invState.expandedShipments[sh.shipment_id]) || (Boolean(sq) && !shMetaMatch);
            const sTr = el('tr');
            const statusCls = sh.shipment_status === 'CLOSED'
              ? 'inv-badge inv-badge-ok'
              : (sh.shipment_status === 'SHIPPED' || sh.shipment_status === 'RECEIVING' || sh.shipment_status === 'IN_TRANSIT' ? 'inv-badge inv-badge-info' : 'inv-badge');
            const stTd = el('td');
            stTd.append(el('span', statusCls, sh.shipment_status || '—'));

            const btnTd = el('td', 'inv-nowrap');
            const toggleBtn = el('button', 'btn', isOpen ? '收起 SKU' : `查看 ${visItems.length} SKU`);
            toggleBtn.type = 'button';

            const subTr = el('tr', 'inv-ship-detail-row');
            subTr.hidden = !isOpen;
            const subTd = el('td');
            subTd.colSpan = 9;
            const subWrap = el('div', 'inv-ship-subwrap');
            const subTbl = el('table', 'inv-table inv-ship-subtable');
            subTbl.innerHTML = '<thead><tr><th>产品</th><th>ASIN</th><th>SKU</th><th>FNSKU</th><th>品名</th><th class="num">已发数量</th><th class="num">已签收</th><th class="num">装箱数</th></tr></thead>';
            const subBody = el('tbody');
            for (const it of visItems) {
              const itr = el('tr');
              const pCode = it.product_code || '';
              const pStyle = getProdStyle(pCode);
              if (pStyle) {
                itr.classList.add('inv-prod-row');
                itr.style.setProperty('--prod-accent', pStyle.accent);
                itr.style.setProperty('--prod-tint', pStyle.tint);
                itr.style.setProperty('--prod-badge-bg', pStyle.badgeBg);
              }
              const pTd = el('td', 'inv-prod-cell');
              if (pCode) pTd.append(el('span', 'inv-prod-badge', pCode));
              itr.append(
                pTd,
                el('td', 'inv-nowrap inv-mono', it.asin || '—'),
                el('td', 'inv-nowrap inv-mono', it.msku || '—'),
                el('td', 'inv-nowrap inv-mono', it.fnsku || '—'),
                el('td', 'inv-nowrap', it.item_name || ''),
                el('td', 'num', fmtNum(it.quantity_shipped)),
                el('td', 'num', fmtNum(it.quantity_received)),
                el('td', 'num', fmtNum(it.quantity_in_case))
              );
              subBody.append(itr);
            }
            subTbl.append(subBody);
            subWrap.append(subTbl);
            subTd.append(subWrap);
            subTr.append(subTd);

            toggleBtn.addEventListener('click', () => {
              const next = !Boolean(invState.expandedShipments[sh.shipment_id]);
              invState.expandedShipments[sh.shipment_id] = next;
              subTr.hidden = !next;
              toggleBtn.textContent = next ? '收起 SKU' : `查看 ${visItems.length} SKU`;
            });
            btnTd.append(toggleBtn);

            sTr.append(
              el('td', 'inv-nowrap', sh.shipment_id),
              el('td', '', sh.shipment_name || '—'),
              el('td', 'inv-nowrap', sh.created_date || '—'),
              el('td', 'inv-nowrap', sh.destination_fc || '—'),
              stTd,
              el('td', 'num', fmtNum(sh.sku_count)),
              el('td', 'num', fmtNum(sh.units_shipped)),
              el('td', 'num', fmtNum(sh.units_received)),
              btnTd
            );
            sBody.append(sTr, subTr);
          }
          if (!matchedShips) {
            const emptyTr = el('tr');
            const emptyTd = el('td', 'inv-empty', '当前搜索条件下暂无匹配货件');
            emptyTd.colSpan = 9;
            emptyTr.append(emptyTd);
            sBody.append(emptyTr);
          }
          sTbl.append(sBody);
          sWrap.append(sTbl);
          shipBodyHost.replaceChildren(sWrap);
        }
      };

      for (const [vKey, vLabel] of [['shipment', '按货件查看'], ['product', '按产品查看']]) {
        const vBtn = el('button', 'seg-btn' + (invState.restockShipmentsView === vKey ? ' active' : ''), vLabel);
        vBtn.type = 'button';
        vBtn.dataset.viewKey = vKey;
        vBtn.addEventListener('click', () => {
          if (invState.restockShipmentsView !== vKey) {
            invState.restockShipmentsView = vKey;
            renderShipBody();
          }
        });
        viewSeg.append(vBtn);
      }

      const expAllBtn = el('button', 'btn', '全部展开');
      expAllBtn.type = 'button';
      expAllBtn.addEventListener('click', () => {
        for (const sh of shipList) {
          for (const it of sh.items || []) {
            invState.restockShipProdExpanded[it.product_code || '未分类'] = true;
          }
        }
        renderShipBody();
      });
      const colAllBtn = el('button', 'btn', '全部折叠');
      colAllBtn.type = 'button';
      colAllBtn.addEventListener('click', () => {
        invState.restockShipProdExpanded = {};
        invState.restockShipProdFilter = '';
        renderShipBody();
      });
      prodCtrlWrap.append(expAllBtn, colAllBtn);

      let shipQTimer = null;
      shipQInput.addEventListener('input', () => {
        invState.restockShipQ = shipQInput.value;
        clearTimeout(shipQTimer);
        shipQTimer = setTimeout(renderShipBody, 180);
      });

      shipToolbar.append(viewSeg, prodCtrlWrap, shipQInput);
      shipDet.append(shipToolbar, shipBodyHost);
      renderShipBody();
    }
    frag.append(shipDet);
    frag.append(paramBar);

    // Filter bar
    const fbar = el('div', 'inv-filterbar');
    const facets = data.facets || {};

    const tplCount = data.template_count || 0;
    if (tplCount > 0) {
      const pcode = String(data.plan_code || invState.restockPlanCode || '2026-12');
      const tplLabel = /^\d{4}-\d{2}$/.test(pcode) ? `US${pcode.slice(2, 4)}${pcode.slice(5, 7)} 模板 (${tplCount})` : `模板 (${tplCount})`;
      const scopeSel = el('select', 'inv-select');
      scopeSel.setAttribute('aria-label', 'SKU 清单范围');
      for (const [val, text] of [
        ['template', tplLabel],
        ['all', '全部 SKU'],
      ]) {
        const opt = el('option', '', text);
        opt.value = val;
        if (invState.restockScope === val) opt.selected = true;
        scopeSel.append(opt);
      }
      scopeSel.addEventListener('change', () => {
        invState.restockScope = scopeSel.value;
        fetchRestock({ useLocalParams: true });
      });
      fbar.append(scopeSel);
    }

    const plSel = el('select', 'inv-select');
    plSel.append(el('option', '', '全部产品线'));
    plSel.firstChild.value = '';
    const plOpts = (facets.product_line_options && facets.product_line_options.length)
      ? facets.product_line_options
      : (facets.product_lines || []).map((pl) => ({ value: pl, label: pl }));
    for (const item of plOpts) {
      const opt = el('option', '', item.label);
      opt.value = item.value;
      if (invState.restockProductLine === item.value) opt.selected = true;
      plSel.append(opt);
    }
    plSel.addEventListener('change', () => {
      invState.restockProductLine = plSel.value;
      fetchRestock({ useLocalParams: true });
    });

    const lcSel = el('select', 'inv-select');
    lcSel.append(el('option', '', '全部生命周期'));
    lcSel.firstChild.value = '';
    for (const lc of facets.lifecycles || []) {
      const opt = el('option', '', lc);
      opt.value = lc;
      if (invState.restockLifecycle === lc) opt.selected = true;
      lcSel.append(opt);
    }
    lcSel.addEventListener('change', () => {
      invState.restockLifecycle = lcSel.value;
      fetchRestock({ useLocalParams: true });
    });

    const needWrap = el('label', 'inv-check-wrap');
    const needChk = document.createElement('input');
    needChk.type = 'checkbox';
    needChk.checked = invState.restockOnlyNeed;
    needChk.addEventListener('change', () => {
      invState.restockOnlyNeed = needChk.checked;
      fetchRestock({ useLocalParams: true });
    });
    needWrap.append(needChk, el('span', '', '仅看需补货'));

    const remWrap = el('label', 'inv-check-wrap');
    const remChk = document.createElement('input');
    remChk.type = 'checkbox';
    remChk.checked = invState.restockOnlyRemaining;
    remChk.addEventListener('change', () => {
      invState.restockOnlyRemaining = remChk.checked;
      fetchRestock({ useLocalParams: true });
    });
    remWrap.append(remChk, el('span', '', '仅看有待发'));

    const exceedWrap = el('label', 'inv-check-wrap');
    const exceedChk = document.createElement('input');
    exceedChk.type = 'checkbox';
    exceedChk.checked = invState.restockOnlyExceedPlan;
    exceedChk.addEventListener('change', () => {
      invState.restockOnlyExceedPlan = exceedChk.checked;
      fetchRestock({ useLocalParams: true });
    });
    exceedWrap.append(exceedChk, el('span', '', '建议 > 本月计划'));

    const qInput = el('input', 'inv-input');
    qInput.type = 'search';
    qInput.placeholder = '搜索 MSKU / FNSKU / ASIN / 品名 / 备注…';
    qInput.value = invState.restockQ;
    let qTimer = null;
    qInput.addEventListener('input', () => {
      invState.restockQ = qInput.value;
      clearTimeout(qTimer);
      qTimer = setTimeout(() => fetchRestock({ useLocalParams: true }), 260);
    });

    const grpWrap = el('label', 'inv-check-wrap');
    const grpChk = document.createElement('input');
    grpChk.type = 'checkbox';
    grpChk.checked = invState.restockGroupByProduct;
    grpChk.addEventListener('change', () => {
      invState.restockGroupByProduct = grpChk.checked;
      rerender();
    });
    grpWrap.append(grpChk, el('span', '', '按产品分组'));

    fbar.append(plSel, lcSel, needWrap, remWrap, exceedWrap, grpWrap, qInput);
    if (invState.restockGroupByProduct && (data.items || []).length) {
      const setAllCollapsed = (collapsed) => {
        const codes = new Set((data.items || []).map((it) => it.product_code || '未分类'));
        for (const c of codes) invState.restockCollapsedGroups[c] = collapsed;
        rerender();
      };
      const colAllBtn = el('button', 'btn', '全部折叠');
      colAllBtn.type = 'button';
      colAllBtn.addEventListener('click', () => setAllCollapsed(true));
      const expAllBtn = el('button', 'btn', '全部展开');
      expAllBtn.type = 'button';
      expAllBtn.addEventListener('click', () => setAllCollapsed(false));
      fbar.append(colAllBtn, expAllBtn);
    }
    if (invState.restockSortBy !== 'template_order' || invState.restockSortDir !== 'asc') {
      const resetSortBtn = el('button', 'btn', '恢复 US2612 默认顺序');
      resetSortBtn.type = 'button';
      resetSortBtn.addEventListener('click', () => {
        invState.restockSortBy = 'template_order';
        invState.restockSortDir = 'asc';
        fetchRestock({ useLocalParams: true });
      });
      fbar.append(resetSortBtn);
    }
    const fbarDirtyCnt = Object.keys(invState.restockDirtyMap || {}).length;
    const fbarSaveBtn = el('button', 'btn btn-solid inv-fbar-save-all', fbarDirtyCnt ? `全部保存 (${fbarDirtyCnt})` : '全部保存');
    fbarSaveBtn.type = 'button';
    fbarSaveBtn.setAttribute('data-restock-save-all', '1');
    fbarSaveBtn.disabled = fbarDirtyCnt === 0;
    fbarSaveBtn.addEventListener('click', saveDirtyRestockItems);
    fbar.append(fbarSaveBtn);
    frag.append(fbar);

    // Table
    const wrap = el('div', 'inv-table-wrap');
    const tbl = el('table', 'inv-table');
    const thead = el('thead');
    const htr = el('tr');
    const cols = [
      { key: 'product_code', label: '产品' },
      { key: 'asin', label: 'ASIN' },
      { key: 'msku', label: 'SKU', sortable: true },
      { key: 'fnsku', label: 'FNSKU' },
      { key: 'title', label: '品名' },
      { key: 'sales_30d', label: '30D / 14D / 7D 销量', align: 'num', sortable: true },
      { key: 'base_daily_sales', label: '基准日销', align: 'num', sortable: true },
      { key: 'total_fba', label: 'FBA 总库存', subLabel: '可售/在途/预留', align: 'num', sortable: true },
      { key: 'target_stock', label: '目标库存', align: 'num', sortable: true },
      { key: 'suggested_qty', label: '建议补货量', align: 'num', sortable: true },
      { key: 'planned_ship_qty', label: '本月计划发货', align: 'num', sortable: true },
      { key: 'final_ship_qty', label: '人工定稿发货', align: 'num' },
      { key: 'shipped_this_month', label: '本月已发', align: 'num', sortable: true },
      { key: 'remaining_to_ship', label: '剩余待发', align: 'num', sortable: true },
      { key: 'note', label: '备注' },
    ];
    for (const c of cols) {
      const th = el('th', (c.align === 'num' ? 'num ' : '') + (c.sortable ? 'sortable' : ''));
      const arrow = c.sortable && invState.restockSortBy === c.key ? (invState.restockSortDir === 'asc' ? ' ▲' : ' ▼') : '';
      if (c.subLabel) {
        th.append(el('div', '', c.label + arrow), el('div', 'inv-th-sub', c.subLabel));
      } else {
        th.textContent = c.label + arrow;
      }
      if (c.sortable) {
        th.addEventListener('click', () => {
          if (invState.restockSortBy === c.key) {
            invState.restockSortDir = invState.restockSortDir === 'asc' ? 'desc' : 'asc';
          } else {
            invState.restockSortBy = c.key;
            invState.restockSortDir = 'desc';
          }
          fetchRestock({ useLocalParams: true });
        });
      }
      htr.append(th);
    }
    thead.append(htr);
    tbl.append(thead);

    const tbody = el('tbody');
    const rawItems = data.items || [];
    for (const item of rawItems) {
      const calc = computeRestockClient(item, p);
      Object.assign(item, calc);
    }
    const items = filterRestockItems(rawItems);
    if (!items.length) {
      const tr = el('tr');
      const td = el('td', '', '当前筛选条件下暂无 SKU 数据');
      td.colSpan = cols.length;
      td.style.textAlign = 'center';
      td.style.padding = '28px';
      td.style.color = 'var(--muted)';
      tr.append(td);
      tbody.append(tr);
    } else {
      const tot = summarizeRestockItems(items);
      const tTr = el('tr', 'inv-total-summary-row');
      tTr.setAttribute('data-restock-total', '1');
      const tLabelTd = el('td', 'inv-nowrap', '总计');
      const tMetaTd = el('td', '');
      tMetaTd.colSpan = 4;
      const tMetaSpan = el('span', 'inv-group-meta', `共 ${fmtNum(tot.skuCount)} SKU · 需补 ${fmtNum(tot.needCount)} 个`);
      tMetaSpan.setAttribute('data-total-field', 'meta');
      tMetaTd.append(tMetaSpan);

      const tSalesTd = el('td', 'num');
      const tSalesStack = el('div', 'inv-sales-stack');
      tSalesStack.append(
        el('span', '', `${fmtNum(tot.sales30)} / ${fmtNum(tot.sales14)} / ${fmtNum(tot.sales7)}`),
        el('span', 'inv-sales-sub', `日均 ${fmtNum(tot.daily30, 1)} / ${fmtNum(tot.daily14, 1)} / ${fmtNum(tot.daily7, 1)}`)
      );
      tSalesTd.append(tSalesStack);

      const tDailyTd = el('td', 'num');
      const tDailyVal = el('div', '', fmtNum(tot.adjDaily, 2));
      tDailyVal.setAttribute('data-total-field', 'adj_daily');
      const tDosSub = el('div', 'inv-sales-sub', tot.dos === null ? 'DOS —' : `DOS ${fmtNum(tot.dos, 1)}d`);
      tDosSub.setAttribute('data-total-field', 'dos');
      tDailyTd.append(tDailyVal, tDosSub);

      const tInvTd = el('td', 'num');
      const tInvStack = el('div', 'inv-sales-stack');
      tInvStack.append(
        el('span', '', fmtNum(tot.totalFba)),
        el('span', 'inv-sales-sub', `${fmtNum(tot.available)} / ${fmtNum(tot.inbound)} / ${fmtNum(tot.reserved)}`)
      );
      tInvTd.append(tInvStack);

      const tTargetTd = el('td', 'num', fmtNum(Math.round(tot.targetStock)));
      tTargetTd.setAttribute('data-total-field', 'target_stock');

      const tSugTd = el('td', 'num ' + (tot.suggestedNeed > 0 ? 'inv-qty-need' : 'inv-qty-ok'), fmtNum(tot.suggestedNeed));
      tSugTd.setAttribute('data-total-field', 'suggested');

      const tPlannedTd = el('td', 'num ' + (tot.plannedShip > 0 ? 'inv-qty-need' : 'inv-qty-muted'), fmtNum(tot.plannedShip));

      const tFinalTd = el('td', 'num');
      const tFinalStack = el('div', 'inv-sales-stack');
      const tFinalVal = el('span', '', tot.finalizedCount ? fmtNum(tot.finalSum) : '—');
      tFinalVal.setAttribute('data-total-field', 'final');
      const tFinalSub = el('span', 'inv-sales-sub', `已定稿 ${tot.finalizedCount}/${tot.skuCount}`);
      tFinalSub.setAttribute('data-total-field', 'final_sub');
      tFinalStack.append(tFinalVal, tFinalSub);
      tFinalTd.append(tFinalStack);

      const tMonthTd = el('td', 'num ' + (tot.shippedMonth > 0 ? 'inv-qty-ok' : 'inv-qty-muted'), fmtNum(tot.shippedMonth));

      const tRemTd = el('td', 'num ' + (tot.remaining > 0 ? 'inv-qty-need' : 'inv-qty-ok'), fmtNum(tot.remaining));
      tRemTd.setAttribute('data-total-field', 'remaining');

      const tTailTd = el('td', 'inv-group-meta', '当前列表合计');

      tTr.append(tLabelTd, tMetaTd, tSalesTd, tDailyTd, tInvTd, tTargetTd, tSugTd, tPlannedTd, tFinalTd, tMonthTd, tRemTd, tTailTd);
      tbody.append(tTr);

      const renderDetailRow = (item, prevCode, parentGroupCode, isHidden) => {
        const prodCode = item.product_code || '';
        const prodStyle = getProdStyle(prodCode);
        const tr = el('tr');
        tr.setAttribute('data-restock-msku', item.msku);
        if (parentGroupCode !== null) {
          tr.setAttribute('data-restock-parent-group', parentGroupCode);
          if (isHidden) tr.hidden = true;
        }
        if (prodStyle) {
          tr.classList.add('inv-prod-row');
          tr.style.setProperty('--prod-accent', prodStyle.accent);
          tr.style.setProperty('--prod-tint', prodStyle.tint);
          tr.style.setProperty('--prod-badge-bg', prodStyle.badgeBg);
        }
        if (prevCode !== null && prodCode !== prevCode) {
          tr.classList.add('inv-prod-group-start');
        }
        if (invState.restockDirtyMap[item.msku]) tr.classList.add('inv-row-dirty');

        const prodTd = el('td', 'inv-prod-cell');
        if (prodCode) prodTd.append(el('span', 'inv-prod-badge', prodCode));
        const asinTd = el('td', 'inv-nowrap', item.asin || '—');
        const mskuTd = el('td', 'inv-nowrap', item.msku || '—');
        const fnskuTd = el('td', 'inv-nowrap', item.fnsku || '—');
        const nameTd = el('td', 'inv-nowrap', item.item_name || '');

        const salesTd = el('td', 'num');
        const salesStack = el('div', 'inv-sales-stack');
        salesStack.append(
          el('span', '', `${fmtNum(item.sales_30d)} / ${fmtNum(item.sales_14d)} / ${fmtNum(item.sales_7d)}`),
          el('span', 'inv-sales-sub', `日均 ${fmtNum(item.daily_30d, 1)} / ${fmtNum(item.daily_14d, 1)} / ${fmtNum(item.daily_7d, 1)}`)
        );
        salesTd.append(salesStack);

        const dailyTd = el('td', 'num');
        const dailyVal = el('div', '', fmtNum(item.adj_daily_sales, 2));
        dailyVal.setAttribute('data-restock-field', 'base_daily');
        const dosSub = el('div', 'inv-sales-sub', item.est_dos_total === null ? 'DOS —' : `DOS ${fmtNum(item.est_dos_total, 1)}d`);
        dosSub.setAttribute('data-restock-field', 'dos');
        dailyTd.append(dailyVal, dosSub);

        const invTd = el('td', 'num');
        const invStack = el('div', 'inv-sales-stack');
        const invMain = el('div', 'inv-inv-main');
        invMain.append(el('span', '', fmtNum(item.total_fba)));
        const aged181Qty = Number(item.aged_181_plus || 0);
        if (aged181Qty > 0) {
          const agedPctVal = Number(item.aged_181_pct ?? (item.total_fba > 0 ? Math.round((aged181Qty / item.total_fba) * 1000) / 10 : 100));
          const ageParts = [];
          if (item.age_181_270) ageParts.push(`181-270天: ${fmtNum(item.age_181_270)}`);
          if (item.age_271_365) ageParts.push(`271-365天: ${fmtNum(item.age_271_365)}`);
          if (item.age_366_455) ageParts.push(`366-455天: ${fmtNum(item.age_366_455)}`);
          if (item.age_456_plus) ageParts.push(`456+天: ${fmtNum(item.age_456_plus)}`);
          const tip = `181+天超龄库存：${fmtNum(aged181Qty)} 件（占总库存 ${agedPctVal}%）`
            + (ageParts.length ? `\n明细：${ageParts.join(' / ')}` : '');
          const agedBadge = el('span', 'inv-aged-badge', '181+');
          agedBadge.title = tip;
          invMain.title = tip;
          invMain.append(agedBadge);
        }
        invStack.append(
          invMain,
          el('span', 'inv-sales-sub', `${fmtNum(item.available)} / ${fmtNum(item.inbound_quantity)} / ${fmtNum(item.reserved_total)}`)
        );
        invTd.append(invStack);

        const targetTd = el('td', 'num', fmtNum(Math.round(item.target_stock)));
        targetTd.setAttribute('data-restock-field', 'target_stock');

        const sugCls = 'num ' + (item.suggested_qty > 0 ? 'inv-qty-need' : (item.suggested_qty < 0 ? 'inv-qty-muted' : 'inv-qty-ok'));
        const sugTd = el('td', sugCls);
        sugTd.setAttribute('data-restock-field', 'suggested_qty');
        if (item.aged_blocked) {
          sugTd.append(document.createTextNode(fmtNum(item.suggested_qty)), el('div', 'inv-aged-blocked-sub', '超龄暂停'));
          sugTd.title = `已触发181+超龄熔断（原建议补货 ${fmtNum(item.raw_suggested_qty)} 件）`;
        } else {
          sugTd.textContent = fmtNum(item.suggested_qty);
        }

        const plannedVal = Number(item.planned_ship_qty || 0);
        const plannedTd = el('td', 'num ' + (plannedVal > 0 ? 'inv-qty-need' : 'inv-qty-muted'), plannedVal > 0 ? fmtNum(plannedVal) : '0');

        const finalTd = el('td', 'num');
        const finalWrap = el('div', 'inv-inline-group');
        const finalInp = el('input', 'inv-inline-num');
        finalInp.type = 'number';
        finalInp.min = '0';
        finalInp.placeholder = '按建议';
        finalInp.value = item.final_ship_qty === null || item.final_ship_qty === undefined ? '' : String(item.final_ship_qty);
        finalInp.addEventListener('input', () => {
          finalInp.value === '' ? (item.final_ship_qty = null) : (item.final_ship_qty = Math.max(0, Math.round(Number(finalInp.value))));
          markRestockDirty(item);
        });
        const adoptBtn = el('button', 'inv-adopt-btn', '←');
        adoptBtn.type = 'button';
        adoptBtn.title = '采纳建议补货量';
        adoptBtn.addEventListener('click', () => {
          const val = Math.max(0, item.suggested_qty || 0);
          item.final_ship_qty = val;
          finalInp.value = String(val);
          markRestockDirty(item);
        });
        finalWrap.append(finalInp, adoptBtn);
        finalTd.append(finalWrap);

        const shippedMonthVal = Number(item.shipped_this_month || 0);
        const shippedMonthTd = el('td', 'num ' + (shippedMonthVal > 0 ? 'inv-qty-ok' : 'inv-qty-muted'), fmtNum(shippedMonthVal));
        const shipRefs = item.month_shipments || [];
        if (shipRefs.length) {
          shippedMonthTd.title = shipRefs
            .map((r) => `${r.shipment_id} (${r.destination_fc || '-'} / ${r.shipment_status || '-'}): 已发 ${r.quantity_shipped}, 已收 ${r.quantity_received}`)
            .join('\n');
        }

        const remCls = 'num ' + (item.remaining_to_ship > 0 ? 'inv-qty-need' : 'inv-qty-ok');
        const remTd = el('td', remCls, fmtNum(item.remaining_to_ship));
        remTd.setAttribute('data-restock-field', 'remaining_to_ship');

        const noteTd = el('td');
        const noteInp = el('input', 'inv-inline-text');
        noteInp.type = 'text';
        noteInp.maxLength = 512;
        noteInp.placeholder = '备注…';
        noteInp.value = item.note || '';
        noteInp.addEventListener('input', () => {
          item.note = noteInp.value;
          markRestockDirty(item);
        });
        noteTd.append(noteInp);

        tr.append(prodTd, asinTd, mskuTd, fnskuTd, nameTd, salesTd, dailyTd, invTd, targetTd, sugTd, plannedTd, finalTd, shippedMonthTd, remTd, noteTd);
        tbody.append(tr);
      };

      if (invState.restockGroupByProduct) {
        const groups = buildRestockGroups(items);
        for (const grp of groups) {
          const collapsed = Boolean(invState.restockCollapsedGroups[grp.code]);
          const prodStyle = getProdStyle(grp.code === '未分类' ? '' : grp.code);
          const gTr = el('tr', 'inv-prod-summary-row');
          gTr.setAttribute('data-restock-group', grp.code);
          if (prodStyle) {
            gTr.style.setProperty('--prod-accent', prodStyle.accent);
            gTr.style.setProperty('--prod-tint', prodStyle.tint);
            gTr.style.setProperty('--prod-badge-bg', prodStyle.badgeBg);
          }

          const gProdTd = el('td', 'inv-prod-cell');
          const chev = el('span', 'inv-group-chevron', collapsed ? '▸' : '▾');
          gProdTd.append(chev, el('span', 'inv-prod-badge', grp.code));

          const gMetaTd = el('td', '');
          gMetaTd.colSpan = 4;
          const gMetaSpan = el('span', 'inv-group-meta', `${grp.subGroupsText ? grp.subGroupsText + ' · ' : ''}共 ${fmtNum(grp.skuCount)} SKU · 需补 ${fmtNum(grp.needCount)} 个`);
          gMetaSpan.setAttribute('data-group-field', 'meta');
          gMetaTd.append(gMetaSpan);

          const gSalesTd = el('td', 'num');
          const gSalesStack = el('div', 'inv-sales-stack');
          gSalesStack.append(
            el('span', '', `${fmtNum(grp.sales30)} / ${fmtNum(grp.sales14)} / ${fmtNum(grp.sales7)}`),
            el('span', 'inv-sales-sub', `日均 ${fmtNum(grp.daily30, 1)} / ${fmtNum(grp.daily14, 1)} / ${fmtNum(grp.daily7, 1)}`)
          );
          gSalesTd.append(gSalesStack);

          const gDailyTd = el('td', 'num');
          const gDailyVal = el('div', '', fmtNum(grp.adjDaily, 2));
          gDailyVal.setAttribute('data-group-field', 'adj_daily');
          const gDosSub = el('div', 'inv-sales-sub', grp.dos === null ? 'DOS —' : `DOS ${fmtNum(grp.dos, 1)}d`);
          gDosSub.setAttribute('data-group-field', 'dos');
          gDailyTd.append(gDailyVal, gDosSub);

          const gInvTd = el('td', 'num');
          const gInvStack = el('div', 'inv-sales-stack');
          gInvStack.append(
            el('span', '', fmtNum(grp.totalFba)),
            el('span', 'inv-sales-sub', `${fmtNum(grp.available)} / ${fmtNum(grp.inbound)} / ${fmtNum(grp.reserved)}`)
          );
          gInvTd.append(gInvStack);

          const gTargetTd = el('td', 'num', fmtNum(Math.round(grp.targetStock)));
          gTargetTd.setAttribute('data-group-field', 'target_stock');

          const gSugTd = el('td', 'num ' + (grp.suggestedNeed > 0 ? 'inv-qty-need' : 'inv-qty-ok'), fmtNum(grp.suggestedNeed));
          gSugTd.setAttribute('data-group-field', 'suggested');

          const gPlannedTd = el('td', 'num ' + (grp.plannedShip > 0 ? 'inv-qty-need' : 'inv-qty-muted'), fmtNum(grp.plannedShip));

          const gFinalTd = el('td', 'num');
          const gFinalStack = el('div', 'inv-sales-stack');
          const gFinalVal = el('span', '', grp.finalizedCount ? fmtNum(grp.finalSum) : '—');
          gFinalVal.setAttribute('data-group-field', 'final');
          const gFinalSub = el('span', 'inv-sales-sub', `已定稿 ${grp.finalizedCount}/${grp.skuCount}`);
          gFinalSub.setAttribute('data-group-field', 'final_sub');
          gFinalStack.append(gFinalVal, gFinalSub);
          gFinalTd.append(gFinalStack);

          const gMonthTd = el('td', 'num ' + (grp.shippedMonth > 0 ? 'inv-qty-ok' : 'inv-qty-muted'), fmtNum(grp.shippedMonth));

          const gRemTd = el('td', 'num ' + (grp.remaining > 0 ? 'inv-qty-need' : 'inv-qty-ok'), fmtNum(grp.remaining));
          gRemTd.setAttribute('data-group-field', 'remaining');

          const gTailTd = el('td', 'inv-group-meta');
          gTailTd.textContent = collapsed ? '点击展开明细' : '点击折叠明细';

          gTr.addEventListener('click', () => {
            const nextCollapsed = !Boolean(invState.restockCollapsedGroups[grp.code]);
            invState.restockCollapsedGroups[grp.code] = nextCollapsed;
            chev.textContent = nextCollapsed ? '▸' : '▾';
            gTailTd.textContent = nextCollapsed ? '点击展开明细' : '点击折叠明细';
            document.querySelectorAll(`tr[data-restock-parent-group="${CSS.escape(grp.code)}"]`).forEach((row) => {
              row.hidden = nextCollapsed;
            });
          });

          gTr.append(gProdTd, gMetaTd, gSalesTd, gDailyTd, gInvTd, gTargetTd, gSugTd, gPlannedTd, gFinalTd, gMonthTd, gRemTd, gTailTd);
          tbody.append(gTr);

          for (const item of grp.items) {
            renderDetailRow(item, null, grp.code, collapsed);
          }
        }
      } else {
        let prevProdCode = null;
        for (const item of items) {
          renderDetailRow(item, prevProdCode, null, false);
          prevProdCode = item.product_code || '';
        }
      }
    }
    tbl.append(tbody);
    wrap.append(tbl);
    frag.append(wrap);

    const floatDirtyCnt = Object.keys(invState.restockDirtyMap || {}).length;
    const floatBar = el('div', 'inv-dirty-floatbar');
    floatBar.setAttribute('data-restock-dirty-float', '1');
    floatBar.hidden = floatDirtyCnt === 0;
    const floatText = el('span', 'inv-dirty-float-txt', `有 ${floatDirtyCnt} 条未保存修改`);
    floatText.setAttribute('data-restock-dirty-text', '1');
    const floatSaveBtn = el('button', 'btn btn-solid', floatDirtyCnt ? `全部保存 (${floatDirtyCnt})` : '全部保存');
    floatSaveBtn.type = 'button';
    floatSaveBtn.setAttribute('data-restock-save-all', '1');
    floatSaveBtn.disabled = floatDirtyCnt === 0;
    floatSaveBtn.addEventListener('click', saveDirtyRestockItems);
    floatBar.append(floatText, floatSaveBtn);
    frag.append(floatBar);

    return frag;
  }

  function syncRestockSaveAllUI() {
    const cnt = Object.keys(invState.restockDirtyMap || {}).length;
    const label = cnt ? `全部保存 (${cnt})` : '全部保存';
    document.querySelectorAll('[data-restock-save-all="1"]').forEach((btn) => {
      btn.disabled = cnt === 0;
      btn.textContent = label;
    });
    const floatBar = document.querySelector('[data-restock-dirty-float="1"]');
    if (floatBar) floatBar.hidden = cnt === 0;
    const floatText = document.querySelector('[data-restock-dirty-text="1"]');
    if (floatText) floatText.textContent = `有 ${cnt} 条未保存修改`;
  }

  const carriers = window.InventoryCarriers?.create({ el, fmtNum, makeKpiCard });

  function buildView() {
    if (invState.tab === 'carriers') {
      return carriers?.buildView() || el('div', 'empty-state', '物流商模块未加载，请刷新页面');
    }
    const shell = el('div', 'inv-shell');
    shell.append(buildTopbar());
    if (invState.tab === 'overview') shell.append(buildOverviewTab());
    else if (invState.tab === 'restock') shell.append(buildRestockTab());
    else shell.append(buildStorageTab());
    return shell;
  }

  function onActivate() {
    if (invState.tab === 'overview' && !invState.overview) fetchOverview();
    else if (invState.tab === 'restock' && !invState.restock) fetchRestock();
    else if (invState.tab === 'storage_fees' && !invState.storage) fetchStorageFees();
    else if (invState.tab === 'carriers') carriers?.onActivate();
  }

  function setTab(tabId) {
    if (!['overview', 'restock', 'storage_fees', 'carriers'].includes(tabId)) return;
    invState.tab = tabId;
    onActivate();
    rerender();
  }

  function setMarketplace(mkt) {
    const clean = (mkt || '').toUpperCase().trim();
    // The carrier can show all countries. Other inventory views fall back to US.
    carriers?.setMarketplace(clean);
    const target = ['US', 'UK', 'DE'].includes(clean) ? clean : 'US';
    if (invState.marketplace === target) return;
    invState.marketplace = target;
    invState.selectedMonth = '';
    invState.overview = null;
    invState.restock = null;
    invState.storage = null;
    if (window.ConsoleHost?.isActiveView?.('inventory')) {
      if (invState.tab === 'overview') fetchOverview();
      else if (invState.tab === 'restock') fetchRestock();
      else if (invState.tab === 'storage_fees') fetchStorageFees();
      rerender();
    }
  }

  window.InventoryView = {
    buildView,
    onActivate,
    getCount,
    getTab: () => invState.tab,
    setTab,
    setMarketplace,
  };
})();
