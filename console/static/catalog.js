(() => {
  'use strict';

  let host = null;
  const el = (...args) => host.el(...args);
  const showToast = (msg) => host.showToast(msg);
  const redirectToLogin = () => host.redirectToLogin();
  const formatTime = (iso) => host.formatTime(iso);


  const LIFECYCLE_LABELS = {
    '': '未分类',
    new: '新品',
    mature: '成熟老品',
    tail: '尾部产品',
    clearance: '清仓',
  };


  const CATALOG_COL_STORAGE_KEY = 'amazon-portal-catalog-cols-v3';
  const CATALOG_LAYOUT_STORAGE_KEY = 'amazon-portal-catalog-layout-v3';
  const CATALOG_GROUP_STORAGE_KEY = 'amazon-portal-catalog-group';
  const CATALOG_COMPARE_STORAGE_KEY = 'amazon-portal-catalog-compare';
  const CATALOG_PERIOD_STORAGE_KEY = 'amazon-portal-catalog-period';
  const CATALOG_CHARTS_OPEN_KEY = 'amazon-portal-catalog-charts-open';
  const CATALOG_CHARTS_TAB_KEY = 'amazon-portal-catalog-charts-tab';
  const CATALOG_CHART_BAR_METRIC_KEY = 'amazon-portal-catalog-chart-bar';
  const CATALOG_CHART_DONUT_DIM_KEY = 'amazon-portal-catalog-chart-donut';
  const CATALOG_CHART_QUAD_MODE_KEY = 'amazon-portal-catalog-chart-quad';

  const STOREFRONT_HOSTS = {
    US: 'https://www.amazon.com/dp/',
    UK: 'https://www.amazon.co.uk/dp/',
    DE: 'https://www.amazon.de/dp/',
  };

  function loadCatalogGroupMode() {
    try {
      return localStorage.getItem(CATALOG_GROUP_STORAGE_KEY) !== 'child';
    } catch (_) {
      return true;
    }
  }

  function saveCatalogGroupMode(isParent) {
    try { localStorage.setItem(CATALOG_GROUP_STORAGE_KEY, isParent ? 'parent' : 'child'); } catch (_) {}
  }

  function loadShowCompare() {
    try {
      return localStorage.getItem(CATALOG_COMPARE_STORAGE_KEY) !== '0';
    } catch (_) {
      return true;
    }
  }

  function saveShowCompare(val) {
    try { localStorage.setItem(CATALOG_COMPARE_STORAGE_KEY, val ? '1' : '0'); } catch (_) {}
  }

  function loadCatalogPeriod() {
    try {
      const p = localStorage.getItem(CATALOG_PERIOD_STORAGE_KEY);
      if (['1d', '7d', '14d', '30d', 'this_week', 'last_week', 'this_month', 'last_month'].includes(p)) return p;
    } catch (_) {}
    return '30d';
  }

  function saveCatalogPeriod(val) {
    try {
      if (val) localStorage.setItem(CATALOG_PERIOD_STORAGE_KEY, val);
    } catch (_) {}
  }

  function loadStorageOption(key, allowed, fallback) {
    try {
      const v = localStorage.getItem(key);
      if (allowed ? allowed.includes(v) : v !== null) return v;
    } catch (_) {}
    return fallback;
  }

  function saveStorageOption(key, val) {
    try { localStorage.setItem(key, String(val)); } catch (_) {}
  }

  const PERIOD_LABELS = {
    '1d': '昨天',
    '7d': '7D',
    '14d': '14D',
    '30d': '30D',
    this_week: '本周',
    last_week: '上周',
    this_month: '本月',
    last_month: '上月',
  };
  function formatColLabelForPeriod(col) {
    if (col.group !== 'biz' && col.group !== 'ads') return col.label;
    const p = catalogState.catalogPeriod || '30d';
    const pl = PERIOD_LABELS[p] || '30D';
    if (col.key === 'sales') {
      return p === '30d' ? '7D / 30D 销量' : `${pl} 销量`;
    }
    return `${pl} ${col.label}`;
  }

  const CATALOG_COLUMN_GROUPS = [
    { id: 'spec', name: '规格与分类' },
    { id: 'finance', name: '定价与成本毛利' },
    { id: 'inventory', name: '库存与补货预警' },
    { id: 'biz', name: '销售与流量' },
    { id: 'ads', name: '广告数据' },
    { id: 'ops', name: '榜单与运营' },
  ];

  const CATALOG_COLUMNS = [
    { key: 'local_name', group: 'spec', label: '品名', defaultOn: true, sourceTip: '来源：领星 ERP 本地品名 (local_name)，仅子体行展示' },
    { key: 'title', group: 'spec', label: 'Listing 标题', defaultOn: false, sourceTip: '来源：Amazon SP-API GET_MERCHANT_LISTINGS_ALL_DATA (item-name)' },
    { key: 'variant', group: 'spec', label: '颜色 / 尺寸 / 版本', defaultOn: true, sourceTip: '来源：Amazon SP-API Catalog Items 官方变体属性（color / size / set_name·style）；无官方属性时兜底展示解析值（父体行展示在售/子体数）' },
    { key: 'status', group: 'spec', label: 'Listing 状态', defaultOn: false, sourceTip: '来源：Amazon SP-API (Active / Inactive)' },
    { key: 'original_price', group: 'finance', label: '原价', sortKey: 'original_price', defaultOn: false, sourceTip: '来源：Amazon / 领星 List Price (list_price)' },
    { key: 'sale_price', group: 'finance', label: '优惠价 / 有效期', sortKey: 'sale_price', defaultOn: false, sourceTip: '来源：Amazon SP-API 促销优惠价 (sale_price) 及有效期区间' },
    { key: 'price', group: 'finance', label: '售价（可试算）', sortKey: 'price', defaultOn: true, sourceTip: '来源：Amazon SP-API 当前售价；子体行可直接修改数字实时试算毛利（仅本地试算，不回写亚马逊）' },
    { key: 'fba_fee', group: 'finance', label: 'FBA 尾程', sortKey: 'fba_fee', defaultOn: false, sourceTip: '来源：Amazon SP-API FBA 费用预览报表 (expected-fulfillment-fee-per-unit) + 领星补齐' },
    { key: 'referral_fee', group: 'finance', label: '平台佣金', sortKey: 'referral_fee', defaultOn: false, sourceTip: '来源：Amazon SP-API FBA 费用预览报表 (estimated-referral-fee-per-unit)；试算改价时按佣金率联动重算' },
    { key: 'freight_usd', group: 'finance', label: '头程运费', sortKey: 'freight_usd', defaultOn: false, sourceTip: '来源：领星 ERP 本地产品档案头程费用 (cg_transport_costs)；为 0 表示产品档案未填固定头程' },
    { key: 'cost_rmb', group: 'finance', label: '采购成本(RMB)', sortKey: 'cost_rmb', defaultOn: false, sourceTip: '来源：领星 ERP 本地产品档案采购单价 (cg_price)' },
    { key: 'profit', group: 'finance', label: '预估毛利 / 率%', sortKey: 'est_margin_pct', defaultOn: true, sourceTip: '来源：中台计算 = 售价 - 采购(RMB÷汇率) - 头程 - FBA尾程 - 佣金（当前固定汇率 USD=6.8 / GBP=8.6 / EUR=7.2，修改售价时实时联动重算）' },
    { key: 'fba_available', group: 'inventory', label: 'FBA 可售', sortKey: 'fba_available', defaultOn: true, sourceTip: '来源：Amazon SP-API FBA 库存报表 (afn-fulfillable-quantity)' },
    { key: 'fba_inbound', group: 'inventory', label: 'FBA 在途', sortKey: 'fba_inbound', defaultOn: true, sourceTip: '来源：Amazon SP-API FBA 库存报表 (working + shipped + receiving)' },
    { key: 'fba_reserved', group: 'inventory', label: 'FBA 预留', defaultOn: false, sourceTip: '来源：Amazon SP-API FBA 库存报表 (afn-reserved-quantity)' },
    { key: 'fba_unfulfillable', group: 'inventory', label: '不可售', defaultOn: false, sourceTip: '来源：Amazon SP-API FBA 库存报表 (afn-unsellable-quantity)' },
    { key: 'total_inventory', group: 'inventory', label: '总库存', sortKey: 'total_inventory', defaultOn: false, sourceTip: '来源：中台计算 = FBA 可售 + FBA 在途 + FBA 预留' },
    { key: 'dos', group: 'inventory', label: '日均 / 可售天数', sortKey: 'dos_days', defaultOn: true, sourceTip: '来源：中台计算（日均 = 30D销量÷30；可售天数 = FBA可售 ÷ 日均）' },
    { key: 'sales', group: 'biz', label: '销量', sortKey: 'sales_30d', defaultOn: true, sourceTip: '来源：领星 ERP Listing 销量（按当前所选统计周期）' },
    { key: 'orders_30d', group: 'biz', label: '订单量', sortKey: 'orders_30d', defaultOn: false, sourceTip: '来源：Amazon SP-API 业务报表 (GET_SALES_AND_TRAFFIC_REPORT totalOrderItems)，领星兜底' },
    { key: 'revenue_30d', group: 'biz', label: '销售额', sortKey: 'revenue_30d', defaultOn: true, sourceTip: '来源：领星 ERP 销售额 (amount，按当前所选统计周期)' },
    { key: 'promo_amount_30d', group: 'biz', label: '促销金额', sortKey: 'promo_amount_30d', defaultOn: false, sourceTip: '来源：领星 ERP 促销折扣金额 (promotion_discount)' },
    { key: 'sessions_30d', group: 'biz', label: '会话', sortKey: 'sessions_30d', defaultOn: true, sourceTip: '来源：Amazon SP-API 业务报表 (GET_SALES_AND_TRAFFIC_REPORT sessions，按子ASIN汇总)' },
    { key: 'mobile_sessions_30d', group: 'biz', label: 'Mobile 会话', sortKey: 'mobile_sessions_30d', defaultOn: false, sourceTip: '来源：Amazon SP-API 业务报表 (mobileAppSessions)' },
    { key: 'pc_sessions_30d', group: 'biz', label: 'PC 会话', sortKey: 'pc_sessions_30d', defaultOn: false, sourceTip: '来源：Amazon SP-API 业务报表 (browserSessions)' },
    { key: 'cvr_30d', group: 'biz', label: '转化率', sortKey: 'cvr_30d', defaultOn: true, sourceTip: '来源：Amazon SP-API 业务报表计算 = 订单量 ÷ 总会话数' },
    { key: 'tacos_30d', group: 'biz', label: 'TACOS', sortKey: 'acos_30d', defaultOn: true, sourceTip: '来源：中台/领星计算 = 广告花费 ÷ 总销售额；开启同环比时展示百分点 (pp) 变化（下降标绿，上升标红）' },
    { key: 'acoas_30d', group: 'biz', label: 'ACoAS', sortKey: 'acoas_30d', defaultOn: false, sourceTip: '来源：领星/中台计算 = 广告花费 ÷ (销售额 - 促销金额)' },
    { key: 'adv_order_rate_30d', group: 'biz', label: '广告订单占比', sortKey: 'adv_order_rate_30d', defaultOn: false, sourceTip: '来源：领星 ERP / 中台计算 = 广告订单 ÷ 总订单' },
    { key: 'return_rate_30d', group: 'biz', label: '退货率', sortKey: 'return_rate_30d', defaultOn: false, sourceTip: '来源：领星 ERP 退货率 (return_rate)' },
    { key: 'impressions_30d', group: 'ads', label: '曝光', sortKey: 'impressions_30d', defaultOn: false, sourceTip: '来源：领星 ERP 广告数据曝光量 (impressions，含 SP/SD 及分摊 SB/SBV)' },
    { key: 'clicks_30d', group: 'ads', label: '点击', sortKey: 'clicks_30d', defaultOn: false, sourceTip: '来源：领星 ERP 广告数据点击量 (clicks)' },
    { key: 'ctr_30d', group: 'ads', label: '点击率', sortKey: 'ctr_30d', defaultOn: false, sourceTip: '来源：领星 ERP / 中台聚合 = 点击 ÷ 曝光 (CTR)' },
    { key: 'cpc_30d', group: 'ads', label: 'CPC', sortKey: 'cpc_30d', defaultOn: false, sourceTip: '来源：领星 ERP / 中台聚合 = 广告花费 ÷ 点击 (CPC)' },
    { key: 'ad_spend_30d', group: 'ads', label: '广告花费', sortKey: 'ad_spend_30d', defaultOn: true, sourceTip: '来源：领星 ERP 广告花费 (spend)；开启同环比时展示较上期及去年同期变化' },
    { key: 'ad_sales_30d', group: 'ads', label: '广告销售额', sortKey: 'ad_sales_30d', defaultOn: false, sourceTip: '来源：领星 ERP 广告销售额 (ad_sales_amount)' },
    { key: 'ad_orders_30d', group: 'ads', label: '广告订单', sortKey: 'ad_orders_30d', defaultOn: false, sourceTip: '来源：领星 ERP 广告订单数 (ad_order_quantity)' },
    { key: 'ad_units_30d', group: 'ads', label: '广告销量', sortKey: 'ad_units_30d', defaultOn: false, sourceTip: '来源：领星 ERP 广告销量 (ads_sales_volume_quantity)' },
    { key: 'ad_cvr_30d', group: 'ads', label: '广告转化率', sortKey: 'ad_cvr_30d', defaultOn: false, sourceTip: '来源：领星 ERP / 中台聚合 = 广告订单 ÷ 点击 (ad_cvr)' },
    { key: 'ad_acos_30d', group: 'ads', label: 'ACOS', sortKey: 'ad_acos_30d', defaultOn: true, sourceTip: '来源：领星 ERP / 中台聚合 = 广告花费 ÷ 广告销售额' },
    { key: 'roas_30d', group: 'ads', label: 'ROAS', sortKey: 'roas_30d', defaultOn: false, sourceTip: '来源：领星 ERP / 中台聚合 = 广告销售额 ÷ 广告花费' },
    { key: 'rating', group: 'ops', label: '评分 / 评论数', sortKey: 'review_count', defaultOn: false, sourceTip: '来源：领星 ERP Listing 评分 (avg_star) 与评论数 (review_num)' },
    { key: 'bsr_rank', group: 'ops', label: 'BSR 大类排名', sortKey: 'bsr_rank', defaultOn: true, sourceTip: '来源：领星 ERP Listing 大类排名 (rank / category_rank)；变动为较前一日中台快照对比（↑上升 / ↓下降）' },
    { key: 'sub_bsr_rank', group: 'ops', label: 'BSR 小类排名', sortKey: 'sub_bsr_rank', defaultOn: false, sourceTip: '来源：领星 ERP Listing 小类排名 (small_rank)；变动为较前一日中台快照对比（↑上升 / ↓下降）' },
    { key: 'open_age', group: 'ops', label: '上架 / 天数', sortKey: 'age_days', defaultOn: false, sourceTip: '来源：Amazon SP-API 开售日期 (open-date) 与中台计算库龄天数' },
    { key: 'lifecycle', group: 'ops', label: '生命周期', defaultOn: true, sourceTip: '来源：中台人工运营标签（首次同步按产品线自动归类，可人工编辑）' },
    { key: 'note', group: 'ops', label: '备注', defaultOn: false, sourceTip: '来源：中台人工运营备注（仅保存在本中台，不同步回写亚马逊或领星）' },
    { key: 'synced_at', group: 'ops', label: '最后同步', defaultOn: false, sourceTip: '来源：中台最近一次 SP-API 与领星同步落库时间' },
  ];

  const CATALOG_VIEW_PRESETS = [
    { id: 'core', label: '核心总览', cols: CATALOG_COLUMNS.filter((c) => c.defaultOn).map((c) => c.key) },
    { id: 'finance', label: '定价毛利', cols: ['local_name', 'variant', 'original_price', 'sale_price', 'price', 'fba_fee', 'referral_fee', 'freight_usd', 'cost_rmb', 'profit'] },
    { id: 'inventory', label: '库存补货', cols: ['local_name', 'variant', 'fba_available', 'fba_inbound', 'fba_reserved', 'fba_unfulfillable', 'total_inventory', 'dos', 'sales', 'lifecycle'] },
    { id: 'biz', label: '销售流量', cols: ['local_name', 'variant', 'sales', 'orders_30d', 'revenue_30d', 'promo_amount_30d', 'sessions_30d', 'mobile_sessions_30d', 'pc_sessions_30d', 'cvr_30d', 'tacos_30d', 'acoas_30d', 'adv_order_rate_30d', 'return_rate_30d', 'rating', 'bsr_rank', 'sub_bsr_rank'] },
    { id: 'ads', label: '广告分析', cols: ['local_name', 'variant', 'sales', 'revenue_30d', 'tacos_30d', 'acoas_30d', 'adv_order_rate_30d', 'impressions_30d', 'clicks_30d', 'ctr_30d', 'cpc_30d', 'ad_spend_30d', 'ad_sales_30d', 'ad_orders_30d', 'ad_units_30d', 'ad_cvr_30d', 'ad_acos_30d', 'roas_30d'] },
  ];

  function reconcileVisibleCols(rawCols) {
    const validKeys = new Set(CATALOG_COLUMNS.map((c) => c.key));
    if (Array.isArray(rawCols)) {
      const expanded = [];
      for (const k of rawCols) {
        if (k === 'ads_30d') expanded.push('ad_spend_30d', 'tacos_30d');
        else if (validKeys.has(k)) expanded.push(k);
      }
      if (expanded.length) return new Set(expanded);
    }
    return new Set(CATALOG_COLUMNS.filter((c) => c.defaultOn).map((c) => c.key));
  }

  function loadVisibleCols() {
    try {
      const raw = localStorage.getItem(CATALOG_COL_STORAGE_KEY);
      if (raw) return reconcileVisibleCols(JSON.parse(raw));
    } catch (_) {}
    return reconcileVisibleCols(null);
  }

  function saveVisibleCols(setObj) {
    try { localStorage.setItem(CATALOG_COL_STORAGE_KEY, JSON.stringify([...setObj])); } catch (_) {}
  }

  function defaultCatalogLayout() {
    const colOrderByGroup = {};
    for (const grp of CATALOG_COLUMN_GROUPS) {
      colOrderByGroup[grp.id] = CATALOG_COLUMNS.filter((c) => c.group === grp.id).map((c) => c.key);
    }
    return {
      groupOrder: CATALOG_COLUMN_GROUPS.map((g) => g.id),
      colOrderByGroup,
    };
  }

  function reconcileCatalogLayout(rawLayout) {
    const def = defaultCatalogLayout();
    const validGroups = new Set(def.groupOrder);
    if (!rawLayout || typeof rawLayout !== 'object') return def;
    const savedGroups = Array.isArray(rawLayout.groupOrder)
      ? rawLayout.groupOrder.filter((g) => validGroups.has(g))
      : [];
    const groupOrder = [...new Set([...savedGroups, ...def.groupOrder])];
    const colOrderByGroup = {};
    for (const gid of groupOrder) {
      const defCols = def.colOrderByGroup[gid] || [];
      const validCols = new Set(defCols);
      const rawGroupCols = Array.isArray(rawLayout.colOrderByGroup?.[gid]) ? rawLayout.colOrderByGroup[gid] : [];
      const savedCols = [];
      for (const k of rawGroupCols) {
        if (k === 'ads_30d' && gid === 'ops') savedCols.push('ad_spend_30d', 'tacos_30d');
        else if (validCols.has(k)) savedCols.push(k);
      }
      colOrderByGroup[gid] = [...new Set([...savedCols, ...defCols])];
    }
    return { groupOrder, colOrderByGroup };
  }

  function loadCatalogLayout() {
    try {
      const raw = localStorage.getItem(CATALOG_LAYOUT_STORAGE_KEY);
      if (!raw) return defaultCatalogLayout();
      return reconcileCatalogLayout(JSON.parse(raw));
    } catch (_) {
      return defaultCatalogLayout();
    }
  }

  function saveCatalogLayout(layout) {
    try { localStorage.setItem(CATALOG_LAYOUT_STORAGE_KEY, JSON.stringify(layout)); } catch (_) {}
  }

  function getOrderedCatalogColumns() {
    const colMap = new Map(CATALOG_COLUMNS.map((c) => [c.key, c]));
    const ordered = [];
    const layout = catalogState.catalogLayout || defaultCatalogLayout();
    for (const gid of layout.groupOrder) {
      for (const key of (layout.colOrderByGroup[gid] || [])) {
        const col = colMap.get(key);
        if (col) ordered.push(col);
      }
    }
    return ordered;
  }

  function moveArrayItem(arr, fromIdx, toIdx) {
    if (!Array.isArray(arr) || fromIdx === toIdx) return false;
    if (fromIdx < 0 || fromIdx >= arr.length || toIdx < 0 || toIdx >= arr.length) return false;
    const [moved] = arr.splice(fromIdx, 1);
    arr.splice(toIdx, 0, moved);
    return true;
  }

  const catalogState = {
    catalog: null,
    catalogFilter: { marketplace: '', status: '', lifecycle: '', low_stock: false, q: '' },
    catalogSort: { key: 'sales_30d', dir: 'desc' },
    catalogGroupByParent: loadCatalogGroupMode(),
    catalogPeriod: loadCatalogPeriod(),
    showCompare: loadShowCompare(),
    chartsOpen: loadStorageOption(CATALOG_CHARTS_OPEN_KEY, null, '1') !== '0',
    chartsTab: loadStorageOption(CATALOG_CHARTS_TAB_KEY, ['all', 'overview', 'quadrant'], 'all'),
    chartBarMetric: loadStorageOption(CATALOG_CHART_BAR_METRIC_KEY, ['revenue', 'sales', 'profit'], 'revenue'),
    chartDonutDim: loadStorageOption(CATALOG_CHART_DONUT_DIM_KEY, ['dos', 'lifecycle', 'product_line'], 'dos'),
    chartQuadMode: loadStorageOption(CATALOG_CHART_QUAD_MODE_KEY, ['traffic', 'profit', 'ads'], 'traffic'),
    expandedParents: new Set(),
    collapsedColGroups: new Set(),
    expandedBullets: new Set(),
    visibleCols: loadVisibleCols(),
    catalogLayout: loadCatalogLayout(),
    userCorePreset: null,
    presetUsername: '',
    simulatedPrices: new Map(),
    dragContext: null,
    colPickerOpen: false,
    editingSku: null,
    syncPollTimer: null,
    catalogLastSyncToken: null,
    catalogUpdatePending: false,
  };

  function buildCatalogQueryParams() {
    const f = catalogState.catalogFilter;
    const params = new URLSearchParams();
    if (f.marketplace) params.set('marketplace', f.marketplace);
    if (f.status) params.set('status', f.status);
    if (f.lifecycle) params.set('lifecycle', f.lifecycle);
    if (f.low_stock) params.set('low_stock', 'true');
    if (f.q) params.set('q', f.q);
    if (catalogState.catalogPeriod) params.set('period', catalogState.catalogPeriod);
    return params.toString();
  }

  async function fetchUserPresets() {
    try {
      const res = await fetch('../api/catalog/presets', { cache: 'no-store' });
      if (res.status === 401) { redirectToLogin(); return; }
      if (!res.ok) return;
      const body = await res.json();
      catalogState.presetUsername = body.username || '';
      catalogState.userCorePreset = body.core || null;
      if (catalogState.userCorePreset) {
        let hasLocalCols = false;
        try { hasLocalCols = Boolean(localStorage.getItem(CATALOG_COL_STORAGE_KEY)); } catch (_) {}
        if (!hasLocalCols) {
          catalogState.visibleCols = reconcileVisibleCols(catalogState.userCorePreset.visible_cols);
          catalogState.catalogLayout = reconcileCatalogLayout(catalogState.userCorePreset.layout);
          saveVisibleCols(catalogState.visibleCols);
          saveCatalogLayout(catalogState.catalogLayout);
        }
      }
      if (host.isActiveView('catalog')) host.rerenderIfActive('catalog');
    } catch (_) {}
  }

  async function saveUserCorePreset() {
    if (!catalogState.visibleCols.size) {
      showToast('请至少勾选 1 列后再保存个人精选');
      return;
    }
    try {
      const res = await fetch('../api/catalog/presets/core', {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json', 'X-Portal-Control': '1' },
        body: JSON.stringify({
          visible_cols: [...catalogState.visibleCols],
          layout: catalogState.catalogLayout,
        }),
      });
      if (res.status === 401) { redirectToLogin(); return; }
      const body = await res.json().catch(() => ({}));
      if (!res.ok) {
        showToast(body.detail || '保存个人精选失败');
        return;
      }
      catalogState.presetUsername = body.username || catalogState.presetUsername;
      catalogState.userCorePreset = body.core || null;
      showToast(`已保存为 ${catalogState.presetUsername || '当前账号'} 的核心精选`);
      host.rerenderIfActive('catalog');
    } catch (err) {
      showToast('保存失败：' + (err.message || '网络异常'));
    }
  }

  async function fetchCatalog() {
    try {
      const qs = buildCatalogQueryParams();
      const url = '../api/catalog/skus?limit=1000' + (qs ? '&' + qs : '');
      const res = await fetch(url, { cache: 'no-store' });
      if (res.status === 401) { redirectToLogin(); return; }
      if (!res.ok) {
        const errBody = await res.json().catch(() => ({}));
        if (errBody.detail) showToast(errBody.detail);
        return;
      }
      catalogState.catalog = await res.json();
      catalogState.catalogLastSyncToken = catalogSyncToken(catalogState.catalog?.sync);
      catalogState.catalogUpdatePending = false;
      host.updateSidebarCounts();
      if (host.isActiveView('catalog')) host.rerenderIfActive('catalog');
    } catch (_) {}
  }


  function openSkuDialog(sku) {
    catalogState.editingSku = sku;
    const dialog = document.getElementById('sku-edit-dialog');
    document.getElementById('sku-dialog-sub').textContent = `${sku.marketplace} · ${sku.msku}` + (sku.asin ? ` (${sku.asin})` : '');
    const form = document.getElementById('sku-edit-form');
    for (const field of ['lifecycle', 'note']) {
      if (form.elements[field]) form.elements[field].value = sku[field] || '';
    }
    dialog.showModal();
  }

  async function pollCatalogSync() {
    if (catalogState.syncPollTimer) {
      clearTimeout(catalogState.syncPollTimer);
      catalogState.syncPollTimer = null;
    }
    try {
      const res = await fetch('../api/catalog/sync/status', { cache: 'no-store' });
      if (res.status === 401) { redirectToLogin(); return; }
      if (!res.ok) return;
      const syncStatus = await res.json();
      if (catalogState.catalog) {
        catalogState.catalog.sync = syncStatus;
        if (host.isActiveView('catalog')) host.rerenderIfActive('catalog');
      }
      if (syncStatus.running) {
        catalogState.syncPollTimer = setTimeout(pollCatalogSync, 3000);
      } else {
        await fetchCatalog();
        showToast(syncStatus.last_error ? ('同步完成（部分异常）：' + syncStatus.last_error) : '商品运营同步已完成');
      }
    } catch (_) {}
  }

  function catalogSyncToken(syncObj) {
    if (!syncObj) return '';
    if (syncObj.latest_finished_at) return String(syncObj.latest_finished_at);
    const first = Array.isArray(syncObj.runs) && syncObj.runs.length ? syncObj.runs[0] : null;
    if (!first) return '';
    return String(first.finished_at || first.started_at || first.id || '');
  }

  function formatAutoSyncClock(iso) {
    if (!iso) return '--:--';
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return '--:--';
    try {
      const parts = new Intl.DateTimeFormat('zh-CN', {
        timeZone: 'Asia/Shanghai',
        hour: '2-digit',
        minute: '2-digit',
        hour12: false,
      }).formatToParts(d);
      const map = {};
      for (const p of parts) {
        if (p.type !== 'literal') map[p.type] = p.value;
      }
      const hh = map.hour === '24' ? '00' : map.hour;
      return `${hh}:${map.minute}`;
    } catch (_) {
      return iso.slice(11, 16) || '--:--';
    }
  }

  function isCatalogUserBusy() {
    if (catalogState.colPickerOpen) return true;
    if (document.querySelector('dialog[open]')) return true;
    const ae = document.activeElement;
    if (ae && ['INPUT', 'TEXTAREA', 'SELECT'].includes(ae.tagName)) return true;
    return false;
  }

  async function refreshCatalogSilently() {
    const wrap = document.querySelector('#content .data-table-wrap');
    const scrollLeft = wrap ? wrap.scrollLeft : 0;
    const scrollTop = wrap ? wrap.scrollTop : 0;
    const winY = window.scrollY;
    await fetchCatalog();
    requestAnimationFrame(() => {
      window.scrollTo(0, winY);
      const nextWrap = document.querySelector('#content .data-table-wrap');
      if (nextWrap) {
        nextWrap.scrollLeft = scrollLeft;
        nextWrap.scrollTop = scrollTop;
      }
    });
  }

  async function checkCatalogAutoRefresh() {
    if (!host.isActiveView('catalog')) return;
    if (document.visibilityState !== 'visible') return;
    if (catalogState.syncPollTimer) return;
    try {
      const res = await fetch('../api/catalog/sync/status', { cache: 'no-store' });
      if (res.status === 401) { redirectToLogin(); return; }
      if (!res.ok) return;
      const syncStatus = await res.json();
      if (syncStatus.running) {
        if (catalogState.catalog) catalogState.catalog.sync = syncStatus;
        if (!isCatalogUserBusy()) host.rerenderIfActive('catalog');
        catalogState.syncPollTimer = setTimeout(pollCatalogSync, 3000);
        return;
      }
      const nextToken = catalogSyncToken(syncStatus);
      if (catalogState.catalog) catalogState.catalog.sync = syncStatus;
      if (nextToken && catalogState.catalogLastSyncToken && nextToken !== catalogState.catalogLastSyncToken) {
        if (isCatalogUserBusy()) {
          catalogState.catalogUpdatePending = true;
          const actionsEl = document.querySelector('#content .section-controls .section-actions');
          if (actionsEl && !document.getElementById('catalog-pending-refresh')) {
            const pBtn = el('button', 'pending-refresh-pill', '有新数据 · 点击刷新');
            pBtn.id = 'catalog-pending-refresh';
            pBtn.type = 'button';
            pBtn.addEventListener('click', () => refreshCatalogSilently());
            actionsEl.prepend(pBtn);
          }
        } else {
          await refreshCatalogSilently();
        }
      } else if (nextToken && !catalogState.catalogLastSyncToken) {
        catalogState.catalogLastSyncToken = nextToken;
      }
    } catch (_) {}
  }

  async function toggleCatalogAutoSync() {
    const cur = catalogState.catalog?.sync?.auto_sync?.enabled !== false;
    try {
      const res = await fetch('../api/catalog/sync/auto', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-Portal-Control': '1' },
        body: JSON.stringify({ enabled: !cur }),
      });
      if (res.status === 401) { redirectToLogin(); return; }
      const body = await res.json().catch(() => ({}));
      if (!res.ok) {
        showToast(body.detail || '切换自动同步失败');
        return;
      }
      if (catalogState.catalog) catalogState.catalog.sync = body;
      showToast(body.auto_sync?.enabled ? '已开启后端定时自动同步' : '已暂停后端定时自动同步');
      host.rerenderIfActive('catalog');
    } catch (err) {
      showToast('请求失败：' + (err.message || '网络异常'));
    }
  }

  async function triggerCatalogSync() {
    const selectedMkt = catalogState.catalogFilter.marketplace;
    const mkts = selectedMkt ? [selectedMkt] : ['US', 'UK', 'DE'];
    try {
      const res = await fetch('../api/catalog/sync', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-Portal-Control': '1' },
        body: JSON.stringify({ marketplaces: mkts, sources: ['sp_api', 'lingxing'] }),
      });
      if (res.status === 401) { redirectToLogin(); return; }
      const body = await res.json().catch(() => ({}));
      if (!res.ok) {
        showToast(body.detail || '触发同步失败');
        return;
      }
      if (catalogState.catalog?.sync) catalogState.catalog.sync.running = true;
      host.rerenderIfActive('catalog');
      showToast(`已提交 ${mkts.join(' / ')} 商品同步任务（SP-API + 领星）`);
      catalogState.syncPollTimer = setTimeout(pollCatalogSync, 2000);
    } catch (err) {
      showToast('请求失败：' + (err.message || '网络异常'));
    }
  }

  function groupCatalogByParent(items) {
    const knownParents = new Set((items || []).map((x) => x.parent_asin).filter(Boolean));
    const groups = new Map();
    for (const item of items || []) {
      const isParentShell = !item.parent_asin && item.asin && knownParents.has(item.asin)
        && (item.listing_status || '').toLowerCase() === 'incomplete';
      if (isParentShell) continue;
      const mkt = item.marketplace || 'US';
      const keyId = item.parent_asin || item.asin || item.msku;
      const gKey = `${mkt}::${keyId}`;
      if (!groups.has(gKey)) groups.set(gKey, []);
      groups.get(gKey).push(item);
    }

    const lifecyclePriority = { mature: 4, new: 3, clearance: 2, tail: 1, '': 0 };
    const result = [];
    for (const [gKey, rawChildren] of groups.entries()) {
      const children = [...rawChildren].sort((a, b) => {
        const sd = (b.sales_30d ?? -1) - (a.sales_30d ?? -1);
        if (sd !== 0) return sd;
        return (b.fba_available ?? 0) - (a.fba_available ?? 0);
      });
      const rep = children[0];
      const mkt = rep.marketplace || 'US';
      const parentAsin = rep.parent_asin || '';
      const parentSku = children.find((c) => c.parent_sku)?.parent_sku || (children.length === 1 && !parentAsin ? rep.msku : '');
      const displayAsin = parentAsin || rep.asin || '';
      const host = STOREFRONT_HOSTS[mkt] || STOREFRONT_HOSTS.US;
      const storefrontUrl = displayAsin ? host + encodeURIComponent(displayAsin) : (rep.storefront_url || '');
      const activeCount = children.filter((c) => (c.listing_status || '').toLowerCase() === 'active').length;

      const lineCounts = {};
      for (const c of children) {
        if (c.product_line) lineCounts[c.product_line] = (lineCounts[c.product_line] || 0) + 1;
      }
      const productLine = Object.entries(lineCounts).sort((a, b) => b[1] - a[1])[0]?.[0] || '';

      let lifecycle = '';
      for (const c of children) {
        const lc = c.lifecycle || '';
        if ((lifecyclePriority[lc] || 0) > (lifecyclePriority[lifecycle] || 0)) lifecycle = lc;
      }

      const minMaxPos = (key) => {
        const vals = children.map((c) => c[key]).filter((v) => v != null && Number(v) > 0).map(Number);
        return vals.length ? [Math.min(...vals), Math.max(...vals)] : [null, null];
      };
      const minMaxAny = (key) => {
        const vals = children.map((c) => c[key]).filter((v) => v != null).map(Number);
        return vals.length ? [Math.min(...vals), Math.max(...vals)] : [null, null];
      };

      const [origPriceMin, origPriceMax] = minMaxPos('original_price');
      const [salePriceMin, salePriceMax] = minMaxPos('sale_price');
      const saleStartDates = children.filter((c) => c.sale_price != null && Number(c.sale_price) > 0 && c.sale_start_date).map((c) => c.sale_start_date).sort();
      const saleEndDates = children.filter((c) => c.sale_price != null && Number(c.sale_price) > 0 && c.sale_end_date).map((c) => c.sale_end_date).sort();
      const [priceMin, priceMax] = minMaxPos('price');
      let [fbaFeeMin, fbaFeeMax] = minMaxPos('fba_fee');
      if (fbaFeeMin == null) [fbaFeeMin, fbaFeeMax] = minMaxAny('fba_fee');
      let [refFeeMin, refFeeMax] = minMaxPos('referral_fee');
      if (refFeeMin == null) [refFeeMin, refFeeMax] = minMaxAny('referral_fee');
      const [costMin, costMax] = minMaxAny('cost_rmb');
      const [freightMin, freightMax] = minMaxAny('freight_usd');
      const [estProfitMin, estProfitMax] = minMaxAny('est_profit');
      const [estMarginMin, estMarginMax] = minMaxAny('est_margin_pct');

      const sumOpt = (key) => {
        const vals = children.map((c) => c[key]).filter((v) => v != null).map(Number);
        return vals.length ? vals.reduce((acc, v) => acc + v, 0) : null;
      };
      const sumByAsin = (key) => {
        const seen = new Set();
        let total = null;
        for (const c of children) {
          const ak = c.asin || c.msku;
          if (!ak || seen.has(ak)) continue;
          seen.add(ak);
          if (c[key] != null) total = (total || 0) + Number(c[key]);
        }
        return total;
      };

      const fbaAvail = children.reduce((acc, c) => acc + Number(c.fba_available || 0), 0);
      const fbaInbound = children.reduce((acc, c) => acc + Number(c.fba_inbound || 0), 0);
      const fbaReserved = children.reduce((acc, c) => acc + Number(c.fba_reserved || 0), 0);
      const fbaUnfulfill = children.reduce((acc, c) => acc + Number(c.fba_unfulfillable || 0), 0);
      const totalInv = children.reduce((acc, c) => acc + Number(c.total_inventory ?? ((c.fba_available || 0) + (c.fba_inbound || 0))), 0);

      const lxLocal = sumOpt('lx_local_stock');
      const sales7d = sumOpt('sales_7d');
      const prevSales7d = sumOpt('prev_sales_7d');
      const yoySales7d = sumOpt('yoy_sales_7d');
      const sales30d = sumOpt('sales_30d');
      const prevSales30d = sumOpt('prev_sales_30d');
      const yoySales30d = sumOpt('yoy_sales_30d');
      const revenue30d = sumOpt('revenue_30d');
      const prevRevenue30d = sumOpt('prev_revenue_30d');
      const yoyRevenue30d = sumOpt('yoy_revenue_30d');
      const adSpend30d = sumOpt('ad_spend_30d');
      const prevAdSpend30d = sumOpt('prev_ad_spend_30d');
      const yoyAdSpend30d = sumOpt('yoy_ad_spend_30d');

      const sessions30d = sumByAsin('sessions_30d');
      const prevSessions30d = sumByAsin('prev_sessions_30d');
      const yoySessions30d = sumByAsin('yoy_sessions_30d');
      const mobileSessions30d = sumByAsin('mobile_sessions_30d');
      const prevMobileSessions30d = sumByAsin('prev_mobile_sessions_30d');
      const yoyMobileSessions30d = sumByAsin('yoy_mobile_sessions_30d');
      const pcSessions30d = sumByAsin('pc_sessions_30d');
      const prevPcSessions30d = sumByAsin('prev_pc_sessions_30d');
      const yoyPcSessions30d = sumByAsin('yoy_pc_sessions_30d');
      const spOrdersSum = sumByAsin('orders_30d');
      const orders30d = spOrdersSum != null ? spOrdersSum : sumOpt('orders_30d');
      const prevOrders30d = sumOpt('prev_orders_30d');
      const yoyOrders30d = sumOpt('yoy_orders_30d');
      const promoAmount30d = sumOpt('promo_amount_30d');
      const prevPromoAmount30d = sumOpt('prev_promo_amount_30d');
      const yoyPromoAmount30d = sumOpt('yoy_promo_amount_30d');
      const netRevenue30d = sumOpt('net_revenue_30d');
      const prevNetRevenue30d = sumOpt('prev_net_revenue_30d');
      const yoyNetRevenue30d = sumOpt('yoy_net_revenue_30d');
      const impressions30d = sumOpt('impressions_30d');
      const prevImpressions30d = sumOpt('prev_impressions_30d');
      const yoyImpressions30d = sumOpt('yoy_impressions_30d');
      const clicks30d = sumOpt('clicks_30d');
      const prevClicks30d = sumOpt('prev_clicks_30d');
      const yoyClicks30d = sumOpt('yoy_clicks_30d');
      const adOrders30d = sumOpt('ad_orders_30d');
      const prevAdOrders30d = sumOpt('prev_ad_orders_30d');
      const yoyAdOrders30d = sumOpt('yoy_ad_orders_30d');
      const adUnits30d = sumOpt('ad_units_30d');
      const prevAdUnits30d = sumOpt('prev_ad_units_30d');
      const yoyAdUnits30d = sumOpt('yoy_ad_units_30d');
      const adSales30d = sumOpt('ad_sales_30d');
      const prevAdSales30d = sumOpt('prev_ad_sales_30d');
      const yoyAdSales30d = sumOpt('yoy_ad_sales_30d');

      const dailySales = sales30d != null ? Number((sales30d / 30).toFixed(2)) : null;
      const dosDays = (dailySales && dailySales > 0) ? Number((fbaAvail / dailySales).toFixed(1)) : null;
      const acos30d = (adSpend30d != null && revenue30d && revenue30d > 0) ? (adSpend30d / revenue30d) : null;
      const cvr30d = (orders30d != null && sessions30d && sessions30d > 0) ? (orders30d / sessions30d) : null;
      const acoas30d = (adSpend30d != null && netRevenue30d && netRevenue30d > 0) ? (adSpend30d / netRevenue30d) : null;
      const advOrderRate30d = (adOrders30d != null && orders30d && orders30d > 0) ? (adOrders30d / orders30d) : null;
      const retRates = children.map((c) => c.return_rate_30d).filter((v) => v != null).map(Number);
      const returnRate30d = retRates.length ? (retRates.reduce((a, b) => a + b, 0) / retRates.length) : null;
      const prevRetRates = children.map((c) => c.prev_return_rate_30d).filter((v) => v != null).map(Number);
      const prevReturnRate30d = prevRetRates.length ? (prevRetRates.reduce((a, b) => a + b, 0) / prevRetRates.length) : null;
      const yoyRetRates = children.map((c) => c.yoy_return_rate_30d).filter((v) => v != null).map(Number);
      const yoyReturnRate30d = yoyRetRates.length ? (yoyRetRates.reduce((a, b) => a + b, 0) / yoyRetRates.length) : null;
      const ctr30d = (clicks30d != null && impressions30d && impressions30d > 0) ? (clicks30d / impressions30d) : null;
      const cpc30d = (adSpend30d != null && clicks30d && clicks30d > 0) ? (adSpend30d / clicks30d) : null;
      const adCvr30d = (adOrders30d != null && clicks30d && clicks30d > 0) ? (adOrders30d / clicks30d) : null;
      const adAcos30d = (adSpend30d != null && adSales30d && adSales30d > 0) ? (adSpend30d / adSales30d) : null;
      const roas30d = (adSales30d != null && adSpend30d && adSpend30d > 0) ? (adSales30d / adSpend30d) : null;

      const profits = children.map((c) => c.est_profit).filter((v) => v != null).map(Number);
      const margins = children.map((c) => c.est_margin_pct).filter((v) => v != null).map(Number);
      const estProfit = profits.length ? Number((profits.reduce((a, b) => a + b, 0) / profits.length).toFixed(2)) : null;
      const estMargin = margins.length ? Number((margins.reduce((a, b) => a + b, 0) / margins.length).toFixed(1)) : null;

      const ratings = children.map((c) => c.rating).filter((v) => v != null).map(Number);
      const reviews = children.map((c) => c.review_count).filter((v) => v != null).map(Number);
      const rankRow = children.filter((c) => c.bsr_rank != null).sort((a, b) => Number(a.bsr_rank) - Number(b.bsr_rank))[0] || null;
      const subRankRow = children.filter((c) => c.sub_bsr_rank != null).sort((a, b) => Number(a.sub_bsr_rank) - Number(b.sub_bsr_rank))[0] || null;
      const openDates = children.map((c) => c.open_date).filter(Boolean).sort();
      const ages = children.map((c) => c.age_days).filter((v) => v != null).map(Number);
      const owners = children.map((c) => c.owner).filter(Boolean);
      const notes = children.map((c) => c.note).filter(Boolean);
      const spTimes = children.map((c) => c.sp_synced_at).filter(Boolean).sort();
      const lxTimes = children.map((c) => c.lx_synced_at).filter(Boolean).sort();

      result.push({
        is_parent_group: true,
        group_key: gKey,
        children,
        child_count: children.length,
        active_count: activeCount,
        marketplace: mkt,
        asin: displayAsin,
        parent_asin: parentAsin,
        parent_sku: parentSku,
        storefront_url: storefrontUrl,
        msku: rep.msku,
        image_url: children.find((c) => c.image_url)?.image_url || '',
        title: rep.title || rep.local_name || '',
        bullet_points: children.find((c) => Array.isArray(c.bullet_points) && c.bullet_points.length)?.bullet_points || [],
        local_name: rep.local_name || '',
        product_line: productLine,
        model_code: rep.model_code || '',
        brand: rep.brand || '',
        category: rep.category || '',
        fulfillment_channel: rep.fulfillment_channel || '',
        listing_status: activeCount > 0 ? 'Active' : 'Inactive',
        currency: rep.currency || '',
        original_price: origPriceMin,
        original_price_min: origPriceMin,
        original_price_max: origPriceMax,
        sale_price: salePriceMin,
        sale_price_min: salePriceMin,
        sale_price_max: salePriceMax,
        sale_start_date: saleStartDates[0] || '',
        sale_end_date: saleEndDates[saleEndDates.length - 1] || '',
        price: priceMin,
        price_min: priceMin,
        price_max: priceMax,
        cost_rmb: costMin,
        cost_min: costMin,
        cost_max: costMax,
        freight_usd: freightMin,
        freight_min: freightMin,
        freight_max: freightMax,
        fba_fee: fbaFeeMin,
        fba_fee_min: fbaFeeMin,
        fba_fee_max: fbaFeeMax,
        referral_fee: refFeeMin,
        referral_fee_min: refFeeMin,
        referral_fee_max: refFeeMax,
        est_profit: estProfit,
        est_profit_min: estProfitMin,
        est_profit_max: estProfitMax,
        est_margin_pct: estMargin,
        est_margin_min: estMarginMin,
        est_margin_max: estMarginMax,
        fba_available: fbaAvail,
        fba_inbound: fbaInbound,
        fba_reserved: fbaReserved,
        fba_unfulfillable: fbaUnfulfill,
        total_inventory: totalInv,
        lx_local_stock: lxLocal,
        daily_sales_30d: dailySales,
        dos_days: dosDays,
        sales_7d: sales7d,
        prev_sales_7d: prevSales7d,
        yoy_sales_7d: yoySales7d,
        sales_30d: sales30d,
        prev_sales_30d: prevSales30d,
        yoy_sales_30d: yoySales30d,
        revenue_30d: revenue30d,
        prev_revenue_30d: prevRevenue30d,
        yoy_revenue_30d: yoyRevenue30d,
        ad_spend_30d: adSpend30d,
        prev_ad_spend_30d: prevAdSpend30d,
        yoy_ad_spend_30d: yoyAdSpend30d,
        acos_30d: acos30d,
        sessions_30d: sessions30d,
        prev_sessions_30d: prevSessions30d,
        yoy_sessions_30d: yoySessions30d,
        mobile_sessions_30d: mobileSessions30d,
        prev_mobile_sessions_30d: prevMobileSessions30d,
        yoy_mobile_sessions_30d: yoyMobileSessions30d,
        pc_sessions_30d: pcSessions30d,
        prev_pc_sessions_30d: prevPcSessions30d,
        yoy_pc_sessions_30d: yoyPcSessions30d,
        orders_30d: orders30d,
        prev_orders_30d: prevOrders30d,
        yoy_orders_30d: yoyOrders30d,
        cvr_30d: cvr30d,
        promo_amount_30d: promoAmount30d,
        prev_promo_amount_30d: prevPromoAmount30d,
        yoy_promo_amount_30d: yoyPromoAmount30d,
        net_revenue_30d: netRevenue30d,
        prev_net_revenue_30d: prevNetRevenue30d,
        yoy_net_revenue_30d: yoyNetRevenue30d,
        acoas_30d: acoas30d,
        adv_order_rate_30d: advOrderRate30d,
        return_rate_30d: returnRate30d,
        prev_return_rate_30d: prevReturnRate30d,
        yoy_return_rate_30d: yoyReturnRate30d,
        impressions_30d: impressions30d,
        prev_impressions_30d: prevImpressions30d,
        yoy_impressions_30d: yoyImpressions30d,
        clicks_30d: clicks30d,
        prev_clicks_30d: prevClicks30d,
        yoy_clicks_30d: yoyClicks30d,
        ad_orders_30d: adOrders30d,
        prev_ad_orders_30d: prevAdOrders30d,
        yoy_ad_orders_30d: yoyAdOrders30d,
        ad_units_30d: adUnits30d,
        prev_ad_units_30d: prevAdUnits30d,
        yoy_ad_units_30d: yoyAdUnits30d,
        ad_sales_30d: adSales30d,
        prev_ad_sales_30d: prevAdSales30d,
        yoy_ad_sales_30d: yoyAdSales30d,
        ctr_30d: ctr30d,
        ad_cvr_30d: adCvr30d,
        cpc_30d: cpc30d,
        ad_acos_30d: adAcos30d,
        roas_30d: roas30d,
        rating: ratings.length ? Math.max(...ratings) : null,
        review_count: reviews.length ? Math.max(...reviews) : null,
        bsr_rank: rankRow ? Number(rankRow.bsr_rank) : null,
        bsr_category: rankRow ? (rankRow.bsr_category || '') : '',
        bsr_rank_delta: rankRow ? rankRow.bsr_rank_delta : null,
        sub_bsr_rank: subRankRow ? Number(subRankRow.sub_bsr_rank) : null,
        sub_bsr_category: subRankRow ? (subRankRow.sub_bsr_category || '') : '',
        sub_bsr_rank_delta: subRankRow ? subRankRow.sub_bsr_rank_delta : null,
        open_date: openDates[0] || '',
        age_days: ages.length ? Math.max(...ages) : null,
        lifecycle,
        owner: owners[0] || '',
        note: notes.length ? (notes.length === 1 ? notes[0] : `${notes.length} 条备注`) : '',
        sp_synced_at: spTimes[spTimes.length - 1] || '',
        lx_synced_at: lxTimes[lxTimes.length - 1] || '',
      });
    }
    return result;
  }

  function computeSimulatedFinance(item) {
    const key = `${item.marketplace}::${item.msku}`;
    const simPrice = !item.is_parent_group ? catalogState.simulatedPrices.get(key) : undefined;
    if (simPrice == null || !(Number(simPrice) > 0)) {
      return {
        isSim: false,
        price: item.price,
        referral_fee: item.referral_fee,
        est_profit: item.est_profit,
        est_margin_pct: item.est_margin_pct,
      };
    }
    const p = Number(simPrice);
    const commRate = (item.price && item.price > 0 && item.referral_fee != null)
      ? (Number(item.referral_fee) / Number(item.price))
      : 0.15;
    const newRefFee = Number((p * commRate).toFixed(2));
    let newProfit = null;
    let newMargin = null;
    if (item.cost_rmb != null) {
      const rate = Number(item.rmb_rate || (item.currency === 'GBP' ? 8.6 : item.currency === 'EUR' ? 7.2 : 6.8));
      const costLocal = Number(item.cost_rmb) / rate;
      const freightLocal = item.freight_usd != null
        ? (item.currency === 'USD' ? Number(item.freight_usd) : Number(item.freight_usd) * (6.8 / rate))
        : 0;
      const fbaFee = item.fba_fee != null ? Number(item.fba_fee) : 0;
      newProfit = Number((p - costLocal - freightLocal - fbaFee - newRefFee).toFixed(2));
      newMargin = Number(((newProfit / p) * 100).toFixed(1));
    }
    return {
      isSim: true,
      price: p,
      referral_fee: newRefFee,
      est_profit: newProfit,
      est_margin_pct: newMargin,
    };
  }

  const CURRENCY_SYMBOLS = {
    USD: '$',
    GBP: '£',
    EUR: '€',
    CNY: '¥',
    RMB: '¥',
    JPY: '¥',
  };

  function currencySymbol(cur) {
    if (!cur) return '';
    return CURRENCY_SYMBOLS[String(cur).toUpperCase()] || (cur + ' ');
  }

  function renderReferralCell(td, sim, currency) {
    td.replaceChildren();
    td.textContent = sim.referral_fee != null ? `${currencySymbol(currency)}${Number(sim.referral_fee).toFixed(2)}` : '—';
    if (sim.isSim) td.append(el('span', 'sim-badge', '试算'));
  }

  function renderProfitCell(td, sim, currency) {
    td.replaceChildren();
    if (sim.est_profit == null) {
      td.textContent = '—';
      return;
    }
    const m = sim.est_margin_pct;
    const cls = m >= 25 ? 'margin-good' : m >= 15 ? 'margin-mid' : 'margin-low';
    const wrap = el('div', cls, `${currencySymbol(currency)}${Number(sim.est_profit).toFixed(2)} (${m}%)`);
    if (sim.isSim) wrap.append(el('span', 'sim-badge', '试算'));
    td.append(wrap);
  }

  function buildCatalogCell(colKey, item) {
    const td = document.createElement('td');
    td.dataset.col = colKey;
    const fmtMoney = (v, cur) => (v == null ? '—' : `${currencySymbol(cur)}${Number(v).toFixed(2)}`);
    const fmtMoneyRange = (minVal, maxVal, fallbackVal, cur) => {
      if (minVal != null && maxVal != null && Math.abs(Number(minVal) - Number(maxVal)) >= 0.005) {
        const sym = currencySymbol(cur);
        return `${sym}${Number(minVal).toFixed(2)}–${sym}${Number(maxVal).toFixed(2)}`;
      }
      return fmtMoney(minVal != null ? minVal : fallbackVal, cur);
    };

    if (colKey === 'local_name') {
      if (item.is_parent_group) return td;
      const txt = item.local_name || '—';
      const node = el('div', 'local-name-text title-clamp', txt);
      node.title = txt;
      td.append(node);
      return td;
    }
    if (colKey === 'title') {
      const t = el('div', 'proj-name title-clamp', item.title || item.local_name || '—');
      t.title = item.title || item.local_name || '';
      td.append(t);
      return td;
    }
    if (colKey === 'variant') {
      if (item.is_parent_group) {
        const isStandalone = item.child_count === 1 && (!item.parent_asin || item.asin === item.parent_asin);
        const vTxt = isStandalone ? '独立单品' : `${item.active_count} 在售 / ${item.child_count} 子体`;
        td.append(el('div', 'variant-text', vTxt));
        return td;
      }
      let v = [item.color, item.size, item.style].filter(Boolean).join(' / ');
      if (!v && item.local_name && item.local_name.length <= 45) {
        const parts = item.local_name.trim().split(/\s+/);
        v = (item.product_line && parts[0] === item.product_line) ? parts.slice(1).join(' ') : item.local_name;
      }
      const vNode = el('div', 'variant-text', v || '—');
      if (v) vNode.title = v;
      td.append(vNode);
      return td;
    }
    if (colKey === 'status') {
      if (item.is_parent_group) {
        const isActive = item.active_count > 0;
        const label = isActive ? `Active (${item.active_count}/${item.child_count})` : `Inactive (${item.child_count})`;
        td.append(el('span', 'tag ' + (isActive ? 'tag-api' : ''), label));
        return td;
      }
      const isActive = (item.listing_status || '').toLowerCase() === 'active';
      td.append(el('span', 'tag ' + (isActive ? 'tag-api' : ''), item.listing_status || '—'));
      return td;
    }
    if (colKey === 'original_price') {
      td.className = 'tabular';
      td.textContent = item.is_parent_group
        ? fmtMoneyRange(item.original_price_min, item.original_price_max, item.original_price, item.currency)
        : fmtMoney(item.original_price, item.currency);
      return td;
    }
    if (colKey === 'price') {
      td.className = 'tabular';
      if (item.is_parent_group) {
        td.append(el('div', '', fmtMoneyRange(item.price_min, item.price_max, item.price, item.currency)));
        return td;
      }
      const key = `${item.marketplace}::${item.msku}`;
      const sim = computeSimulatedFinance(item);
      const wrap = el('div', 'sim-price-wrap');
      const curSym = currencySymbol(item.currency);
      if (curSym) wrap.append(el('span', 'sim-cur', curSym));
      const inp = document.createElement('input');
      inp.type = 'number';
      inp.step = '0.01';
      inp.min = '0';
      inp.className = 'sim-price-input' + (sim.isSim ? ' is-sim' : '');
      inp.value = sim.price != null ? Number(sim.price).toFixed(2) : '';
      inp.placeholder = '—';
      inp.title = '修改售价实时试算毛利（仅本地试算）';

      const resetBtn = el('button', 'sim-reset-btn', '↺');
      resetBtn.type = 'button';
      resetBtn.title = '恢复原售价';
      resetBtn.hidden = !sim.isSim;

      const syncRowDom = () => {
        const nextSim = computeSimulatedFinance(item);
        inp.classList.toggle('is-sim', nextSim.isSim);
        resetBtn.hidden = !nextSim.isSim;
        const tr = td.closest('tr');
        if (tr) {
          const refTd = tr.querySelector('td[data-col="referral_fee"]');
          if (refTd) renderReferralCell(refTd, nextSim, item.currency);
          const profTd = tr.querySelector('td[data-col="profit"]');
          if (profTd) renderProfitCell(profTd, nextSim, item.currency);
        }
      };

      inp.addEventListener('input', () => {
        const val = parseFloat(inp.value);
        if (!Number.isFinite(val) || val <= 0 || (item.price != null && Math.abs(val - Number(item.price)) < 0.005)) {
          catalogState.simulatedPrices.delete(key);
        } else {
          catalogState.simulatedPrices.set(key, val);
        }
        syncRowDom();
      });

      resetBtn.addEventListener('click', () => {
        catalogState.simulatedPrices.delete(key);
        inp.value = item.price != null ? Number(item.price).toFixed(2) : '';
        syncRowDom();
      });

      wrap.append(inp, resetBtn);
      td.append(wrap);
      return td;
    }
    if (colKey === 'sale_price') {
      td.className = 'tabular';
      if (item.is_parent_group) {
        if (item.sale_price_min == null) {
          td.textContent = '—';
        } else {
          td.append(el('div', '', fmtMoneyRange(item.sale_price_min, item.sale_price_max, item.sale_price, item.currency)));
          const s1 = (item.sale_start_date || '').slice(0, 10);
          const s2 = (item.sale_end_date || '').slice(0, 10);
          if (s1 || s2) td.append(el('div', 'proj-sub', `${s1 || '?'} ~ ${s2 || '?'}`));
        }
        return td;
      }
      if (item.sale_price == null) {
        td.textContent = '—';
      } else {
        td.append(el('div', '', fmtMoney(item.sale_price, item.currency)));
        const s1 = (item.sale_start_date || '').slice(0, 10);
        const s2 = (item.sale_end_date || '').slice(0, 10);
        if (s1 || s2) td.append(el('div', 'proj-sub', `${s1 || '?'} ~ ${s2 || '?'}`));
      }
      return td;
    }
    if (colKey === 'cost_rmb') {
      td.className = 'tabular';
      td.textContent = item.is_parent_group
        ? fmtMoneyRange(item.cost_min, item.cost_max, item.cost_rmb, 'RMB')
        : (item.cost_rmb != null ? `¥${Number(item.cost_rmb).toFixed(2)}` : '—');
      return td;
    }
    if (colKey === 'freight_usd') {
      td.className = 'tabular';
      td.textContent = item.is_parent_group
        ? fmtMoneyRange(item.freight_min, item.freight_max, item.freight_usd, 'USD')
        : (item.freight_usd != null ? `$${Number(item.freight_usd).toFixed(2)}` : '—');
      return td;
    }
    if (colKey === 'fba_fee') {
      td.className = 'tabular';
      td.textContent = item.is_parent_group
        ? fmtMoneyRange(item.fba_fee_min, item.fba_fee_max, item.fba_fee, item.currency)
        : fmtMoney(item.fba_fee, item.currency);
      return td;
    }
    if (colKey === 'referral_fee') {
      td.className = 'tabular';
      if (item.is_parent_group) {
        td.textContent = fmtMoneyRange(item.referral_fee_min, item.referral_fee_max, item.referral_fee, item.currency);
      } else {
        renderReferralCell(td, computeSimulatedFinance(item), item.currency);
      }
      return td;
    }
    if (colKey === 'profit') {
      td.className = 'tabular';
      if (
        item.is_parent_group
        && item.est_profit_min != null
        && item.est_profit_max != null
        && Math.abs(Number(item.est_profit_min) - Number(item.est_profit_max)) >= 0.005
      ) {
        const sym = currencySymbol(item.currency);
        const m = item.est_margin_pct ?? 0;
        const cls = m >= 25 ? 'margin-good' : m >= 15 ? 'margin-mid' : 'margin-low';
        td.append(el('div', cls, `${sym}${Number(item.est_profit_min).toFixed(2)}–${sym}${Number(item.est_profit_max).toFixed(2)}`));
        if (item.est_margin_min != null && item.est_margin_max != null) {
          const mText = Math.abs(Number(item.est_margin_min) - Number(item.est_margin_max)) >= 0.05
            ? `(${Number(item.est_margin_min).toFixed(1)}%–${Number(item.est_margin_max).toFixed(1)}%)`
            : `(${Number(item.est_margin_min).toFixed(1)}%)`;
          td.append(el('div', 'proj-sub', mText));
        }
      } else {
        renderProfitCell(td, computeSimulatedFinance(item), item.currency);
      }
      return td;
    }
    if (colKey === 'fba_available') {
      td.className = 'tabular ' + (item.fba_available < 50 ? 'stock-low' : 'stock-ok');
      td.textContent = String(item.fba_available ?? 0);
      return td;
    }
    if (colKey === 'fba_inbound') {
      td.className = 'tabular';
      td.textContent = String(item.fba_inbound ?? 0);
      return td;
    }
    if (colKey === 'fba_reserved') {
      td.className = 'tabular';
      td.textContent = String(item.fba_reserved ?? 0);
      return td;
    }
    if (colKey === 'fba_unfulfillable') {
      td.className = 'tabular';
      td.textContent = String(item.fba_unfulfillable ?? 0);
      return td;
    }
    if (colKey === 'total_inventory') {
      td.className = 'tabular';
      td.textContent = String(item.total_inventory ?? 0);
      return td;
    }
    if (colKey === 'lx_local_stock') {
      td.className = 'tabular';
      td.textContent = item.lx_local_stock != null ? String(item.lx_local_stock) : '—';
      return td;
    }
    if (colKey === 'dos') {
      td.className = 'tabular';
      if (item.daily_sales_30d == null && item.dos_days == null) {
        td.textContent = '—';
      } else {
        const dText = item.daily_sales_30d != null ? `${item.daily_sales_30d}/天` : '—';
        const dos = item.dos_days;
        const dosCls = dos == null ? '' : dos < 15 ? 'margin-low' : dos < 30 ? 'margin-mid' : 'margin-good';
        td.append(el('div', '', dText));
        if (dos != null) td.append(el('div', dosCls, `${dos} 天`));
      }
      return td;
    }
    const buildCompareBadges = (curr, prev, yoy, opts = {}) => {
      const { mode = 'pct', invertGood = false, neutral = false, fmtBase = (v) => String(v), prevLabel = '上期', yoyLabel = '去年同期' } = opts;
      const items = [];
      const addOne = (prefix, baseVal, label) => {
        if (curr == null || baseVal == null) return;
        const c = Number(curr);
        const b = Number(baseVal);
        if (!Number.isFinite(c) || !Number.isFinite(b)) return;
        let diff = null;
        let text = '';
        if (mode === 'pp') {
          diff = (c - b) * 100;
          const sign = diff > 0 ? '+' : '';
          text = `${prefix} ${sign}${diff.toFixed(1)}pp`;
        } else {
          if (b <= 0) return;
          diff = ((c - b) / b) * 100;
          const sign = diff > 0 ? '+' : '';
          text = `${prefix} ${sign}${diff.toFixed(1)}%`;
        }
        let cls = 'cmp-flat';
        if (!neutral && Math.abs(diff) >= 0.05) {
          const isGood = invertGood ? diff < 0 : diff > 0;
          cls = isGood ? 'cmp-up' : 'cmp-down';
        }
        const badge = el('span', `cmp-badge ${cls}`, text);
        badge.title = `${label}: ${fmtBase(b)}`;
        items.push(badge);
      };
      addOne('环', prev, prevLabel);
      addOne('同', yoy, yoyLabel);
      if (!items.length) return null;
      const row = el('div', 'cmp-row');
      row.append(...items);
      return row;
    };

    if (colKey === 'sales') {
      td.className = 'tabular';
      const p = catalogState.catalogPeriod || '30d';
      const pl = PERIOD_LABELS[p] || '30D';
      const s7 = item.sales_7d != null ? item.sales_7d : '—';
      const sPer = item.sales_30d != null ? item.sales_30d : '—';
      if (p !== '30d') {
        if (!catalogState.showCompare) {
          td.textContent = String(sPer);
          return td;
        }
        td.append(el('div', '', String(sPer)));
        const bPer = buildCompareBadges(item.sales_30d, item.prev_sales_30d, item.yoy_sales_30d, {
          prevLabel: `上${pl}`,
          yoyLabel: `去年同${pl}`,
        });
        if (bPer) td.append(bPer);
        return td;
      }
      if (!catalogState.showCompare) {
        td.textContent = `${s7} / ${sPer}`;
        return td;
      }
      td.append(el('div', '', `7D: ${s7}`));
      const b7 = buildCompareBadges(item.sales_7d, item.prev_sales_7d, item.yoy_sales_7d, { prevLabel: '上7D', yoyLabel: '去年同7D' });
      if (b7) td.append(b7);
      td.append(el('div', '', `30D: ${sPer}`));
      const b30 = buildCompareBadges(item.sales_30d, item.prev_sales_30d, item.yoy_sales_30d, { prevLabel: '上30D', yoyLabel: '去年同30D' });
      if (b30) td.append(b30);
      return td;
    }
    const pLabel = PERIOD_LABELS[catalogState.catalogPeriod || '30d'] || '30D';
    const renderCmpCell = (mainText, curr, prev, yoy, opts = {}) => {
      td.className = 'tabular';
      td.append(el('div', '', mainText));
      if (catalogState.showCompare) {
        const b = buildCompareBadges(curr, prev, yoy, {
          prevLabel: opts.prevLabel || `上${pLabel}`,
          yoyLabel: opts.yoyLabel || `去年同${pLabel}`,
          ...opts,
        });
        if (b) td.append(b);
      }
      return td;
    };
    const safeRatio = (num, den) => (num != null && den != null && Number(den) > 0 ? Number(num) / Number(den) : null);

    if (colKey === 'revenue_30d') {
      return renderCmpCell(fmtMoney(item.revenue_30d, item.currency), item.revenue_30d, item.prev_revenue_30d, item.yoy_revenue_30d, {
        fmtBase: (v) => fmtMoney(v, item.currency),
      });
    }
    const fmtPct = (v, digits = 1) => {
      if (v == null) return '—';
      const n = Number(v);
      const pct = Math.abs(n) <= 1 ? n * 100 : n;
      return `${pct.toFixed(digits)}%`;
    };
    const fmtInt = (v) => (v == null ? '—' : Number(v).toLocaleString());

    if (colKey === 'orders_30d') {
      return renderCmpCell(fmtInt(item.orders_30d), item.orders_30d, item.prev_orders_30d, item.yoy_orders_30d, { fmtBase: fmtInt });
    }
    if (colKey === 'promo_amount_30d') {
      return renderCmpCell(fmtMoney(item.promo_amount_30d, item.currency), item.promo_amount_30d, item.prev_promo_amount_30d, item.yoy_promo_amount_30d, {
        neutral: true,
        fmtBase: (v) => fmtMoney(v, item.currency),
      });
    }
    if (colKey === 'sessions_30d') {
      return renderCmpCell(fmtInt(item.sessions_30d), item.sessions_30d, item.prev_sessions_30d, item.yoy_sessions_30d, { fmtBase: fmtInt });
    }
    if (colKey === 'mobile_sessions_30d') {
      return renderCmpCell(fmtInt(item.mobile_sessions_30d), item.mobile_sessions_30d, item.prev_mobile_sessions_30d, item.yoy_mobile_sessions_30d, { fmtBase: fmtInt });
    }
    if (colKey === 'pc_sessions_30d') {
      return renderCmpCell(fmtInt(item.pc_sessions_30d), item.pc_sessions_30d, item.prev_pc_sessions_30d, item.yoy_pc_sessions_30d, { fmtBase: fmtInt });
    }
    if (colKey === 'cvr_30d') {
      return renderCmpCell(
        fmtPct(item.cvr_30d, 2),
        item.cvr_30d,
        safeRatio(item.prev_orders_30d, item.prev_sessions_30d),
        safeRatio(item.yoy_orders_30d, item.yoy_sessions_30d),
        { mode: 'pp', fmtBase: (v) => fmtPct(v, 2), prevLabel: `上${pLabel} 转化率`, yoyLabel: `去年同${pLabel} 转化率` }
      );
    }
    if (colKey === 'acoas_30d') {
      return renderCmpCell(
        fmtPct(item.acoas_30d, 1),
        item.acoas_30d,
        safeRatio(item.prev_ad_spend_30d, item.prev_net_revenue_30d),
        safeRatio(item.yoy_ad_spend_30d, item.yoy_net_revenue_30d),
        { mode: 'pp', invertGood: true, fmtBase: (v) => fmtPct(v, 1), prevLabel: `上${pLabel} ACoAS`, yoyLabel: `去年同${pLabel} ACoAS` }
      );
    }
    if (colKey === 'adv_order_rate_30d') {
      return renderCmpCell(
        fmtPct(item.adv_order_rate_30d, 1),
        item.adv_order_rate_30d,
        safeRatio(item.prev_ad_orders_30d, item.prev_orders_30d),
        safeRatio(item.yoy_ad_orders_30d, item.yoy_orders_30d),
        { mode: 'pp', neutral: true, fmtBase: (v) => fmtPct(v, 1), prevLabel: `上${pLabel} 占比`, yoyLabel: `去年同${pLabel} 占比` }
      );
    }
    if (colKey === 'return_rate_30d') {
      return renderCmpCell(fmtPct(item.return_rate_30d, 1), item.return_rate_30d, item.prev_return_rate_30d, item.yoy_return_rate_30d, {
        mode: 'pp',
        invertGood: true,
        fmtBase: (v) => fmtPct(v, 1),
        prevLabel: `上${pLabel} 退货率`,
        yoyLabel: `去年同${pLabel} 退货率`,
      });
    }
    if (colKey === 'impressions_30d') {
      return renderCmpCell(fmtInt(item.impressions_30d), item.impressions_30d, item.prev_impressions_30d, item.yoy_impressions_30d, {
        neutral: true,
        fmtBase: fmtInt,
      });
    }
    if (colKey === 'clicks_30d') {
      return renderCmpCell(fmtInt(item.clicks_30d), item.clicks_30d, item.prev_clicks_30d, item.yoy_clicks_30d, {
        neutral: true,
        fmtBase: fmtInt,
      });
    }
    if (colKey === 'ctr_30d') {
      return renderCmpCell(
        fmtPct(item.ctr_30d, 2),
        item.ctr_30d,
        safeRatio(item.prev_clicks_30d, item.prev_impressions_30d),
        safeRatio(item.yoy_clicks_30d, item.yoy_impressions_30d),
        { mode: 'pp', fmtBase: (v) => fmtPct(v, 2), prevLabel: `上${pLabel} CTR`, yoyLabel: `去年同${pLabel} CTR` }
      );
    }
    if (colKey === 'cpc_30d') {
      return renderCmpCell(
        fmtMoney(item.cpc_30d, item.currency),
        item.cpc_30d,
        safeRatio(item.prev_ad_spend_30d, item.prev_clicks_30d),
        safeRatio(item.yoy_ad_spend_30d, item.yoy_clicks_30d),
        { invertGood: true, fmtBase: (v) => fmtMoney(v, item.currency), prevLabel: `上${pLabel} CPC`, yoyLabel: `去年同${pLabel} CPC` }
      );
    }
    if (colKey === 'ad_sales_30d') {
      return renderCmpCell(fmtMoney(item.ad_sales_30d, item.currency), item.ad_sales_30d, item.prev_ad_sales_30d, item.yoy_ad_sales_30d, {
        fmtBase: (v) => fmtMoney(v, item.currency),
      });
    }
    if (colKey === 'ad_orders_30d') {
      return renderCmpCell(fmtInt(item.ad_orders_30d), item.ad_orders_30d, item.prev_ad_orders_30d, item.yoy_ad_orders_30d, { fmtBase: fmtInt });
    }
    if (colKey === 'ad_units_30d') {
      return renderCmpCell(fmtInt(item.ad_units_30d), item.ad_units_30d, item.prev_ad_units_30d, item.yoy_ad_units_30d, { fmtBase: fmtInt });
    }
    if (colKey === 'ad_cvr_30d') {
      return renderCmpCell(
        fmtPct(item.ad_cvr_30d, 1),
        item.ad_cvr_30d,
        safeRatio(item.prev_ad_orders_30d, item.prev_clicks_30d),
        safeRatio(item.yoy_ad_orders_30d, item.yoy_clicks_30d),
        { mode: 'pp', fmtBase: (v) => fmtPct(v, 1), prevLabel: `上${pLabel} 广告转化`, yoyLabel: `去年同${pLabel} 广告转化` }
      );
    }
    if (colKey === 'ad_acos_30d') {
      return renderCmpCell(
        fmtPct(item.ad_acos_30d, 1),
        item.ad_acos_30d,
        safeRatio(item.prev_ad_spend_30d, item.prev_ad_sales_30d),
        safeRatio(item.yoy_ad_spend_30d, item.yoy_ad_sales_30d),
        { mode: 'pp', invertGood: true, fmtBase: (v) => fmtPct(v, 1), prevLabel: `上${pLabel} ACOS`, yoyLabel: `去年同${pLabel} ACOS` }
      );
    }
    if (colKey === 'roas_30d') {
      return renderCmpCell(
        item.roas_30d != null ? Number(item.roas_30d).toFixed(2) : '—',
        item.roas_30d,
        safeRatio(item.prev_ad_sales_30d, item.prev_ad_spend_30d),
        safeRatio(item.yoy_ad_sales_30d, item.yoy_ad_spend_30d),
        { fmtBase: (v) => Number(v).toFixed(2), prevLabel: `上${pLabel} ROAS`, yoyLabel: `去年同${pLabel} ROAS` }
      );
    }

    if (colKey === 'ad_spend_30d') {
      td.className = 'tabular';
      if (item.ad_spend_30d == null) {
        td.textContent = '—';
        return td;
      }
      td.append(el('div', '', fmtMoney(item.ad_spend_30d, item.currency)));
      if (catalogState.showCompare) {
        const bs = buildCompareBadges(item.ad_spend_30d, item.prev_ad_spend_30d, item.yoy_ad_spend_30d, {
          neutral: true,
          fmtBase: (v) => fmtMoney(v, item.currency),
          prevLabel: `上${pLabel}花费`,
          yoyLabel: `去年同${pLabel}花费`,
        });
        if (bs) td.append(bs);
      }
      return td;
    }
    if (colKey === 'tacos_30d') {
      td.className = 'tabular';
      if (item.acos_30d == null) {
        td.textContent = '—';
        return td;
      }
      const pct = Number(item.acos_30d) <= 1 ? Number(item.acos_30d) * 100 : Number(item.acos_30d);
      td.append(el('div', '', `${pct.toFixed(1)}%`));
      if (catalogState.showCompare) {
        const currTacos = Number(item.acos_30d) <= 1 ? Number(item.acos_30d) : Number(item.acos_30d) / 100;
        const prevTacos = (item.prev_ad_spend_30d != null && item.prev_revenue_30d > 0)
          ? Number(item.prev_ad_spend_30d) / Number(item.prev_revenue_30d)
          : null;
        const yoyTacos = (item.yoy_ad_spend_30d != null && item.yoy_revenue_30d > 0)
          ? Number(item.yoy_ad_spend_30d) / Number(item.yoy_revenue_30d)
          : null;
        const bt = buildCompareBadges(currTacos, prevTacos, yoyTacos, {
          mode: 'pp',
          invertGood: true,
          fmtBase: (v) => `${(v * 100).toFixed(1)}%`,
          prevLabel: `上${pLabel} TACOS`,
          yoyLabel: `去年同${pLabel} TACOS`,
        });
        if (bt) td.append(bt);
      }
      return td;
    }
    if (colKey === 'rating') {
      td.className = 'tabular';
      if (item.rating == null && item.review_count == null) {
        td.textContent = '—';
      } else {
        td.textContent = `${item.rating != null ? Number(item.rating).toFixed(1) : '—'} (${item.review_count ?? '—'})`;
      }
      return td;
    }
    const renderRankCell = (rank, delta, catName) => {
      if (rank == null) {
        td.textContent = '—';
        return td;
      }
      const line = el('div', 'rank-line');
      line.append(el('span', '', `#${Number(rank).toLocaleString()}`));
      if (delta != null) {
        if (delta > 0) line.append(el('span', 'rank-delta rank-up', `↑${delta}`));
        else if (delta < 0) line.append(el('span', 'rank-delta rank-down', `↓${Math.abs(delta)}`));
        else line.append(el('span', 'rank-delta rank-flat', '→0'));
      }
      td.append(line);
      if (catName) {
        const sub = el('div', 'proj-sub title-clamp', catName);
        sub.title = catName;
        td.append(sub);
      }
      return td;
    };
    if (colKey === 'bsr_rank') {
      td.className = 'tabular';
      return renderRankCell(item.bsr_rank, item.bsr_rank_delta, item.bsr_category);
    }
    if (colKey === 'sub_bsr_rank') {
      td.className = 'tabular';
      return renderRankCell(item.sub_bsr_rank, item.sub_bsr_rank_delta, item.sub_bsr_category);
    }
    if (colKey === 'open_age') {
      td.className = 'tabular';
      td.append(el('div', '', item.open_date ? item.open_date.slice(0, 10) : '—'));
      if (item.age_days != null) td.append(el('div', 'proj-sub', `${item.age_days} 天`));
      return td;
    }
    if (colKey === 'lifecycle') {
      const lcText = LIFECYCLE_LABELS[item.lifecycle || ''] || item.lifecycle;
      td.append(el('span', 'tag', lcText));
      if (item.owner) td.append(el('div', 'proj-sub', item.owner));
      return td;
    }
    if (colKey === 'note') {
      const n = el('div', 'proj-sub note-clamp', item.note || '—');
      if (item.note) n.title = item.note;
      td.append(n);
      return td;
    }
    if (colKey === 'synced_at') {
      td.className = 'tabular';
      td.append(el('div', 'proj-sub', 'SP: ' + (item.sp_synced_at ? formatTime(item.sp_synced_at) : '—')));
      td.append(el('div', 'proj-sub', '领星: ' + (item.lx_synced_at ? formatTime(item.lx_synced_at) : '—')));
      return td;
    }
    return td;
  }

  const LIFECYCLE_COLORS = {
    mature: '#34d399',
    new: '#38bdf8',
    tail: '#fbbf24',
    clearance: '#f87171',
    '': '#94a3b8',
  };

  const DONUT_PALETTE = [
    '#38bdf8', '#34d399', '#a78bfa', '#fbbf24',
    '#fb923c', '#f472b6', '#60a5fa', '#94a3b8',
  ];

  function toUsdAmount(val, currency) {
    if (val == null || Number.isNaN(Number(val))) return null;
    const n = Number(val);
    const cur = String(currency || 'USD').toUpperCase();
    if (cur === 'GBP') return n * (8.6 / 6.8);
    if (cur === 'EUR') return n * (7.2 / 6.8);
    return n;
  }

  function fmtCompactMoney(val, cur) {
    if (val == null || Number.isNaN(Number(val))) return '—';
    const n = Number(val);
    const sym = currencySymbol(cur || 'USD');
    const sign = n < 0 ? '-' : '';
    const abs = Math.abs(n);
    if (abs >= 1000000) return `${sign}${sym}${(abs / 1000000).toFixed(2)}M`;
    if (abs >= 1000) return `${sign}${sym}${(abs / 1000).toFixed(abs >= 10000 ? 1 : 2)}k`;
    return `${sign}${sym}${abs.toFixed(abs >= 100 ? 0 : 1)}`;
  }

  function fmtCompactNum(val) {
    if (val == null || Number.isNaN(Number(val))) return '—';
    const n = Number(val);
    const abs = Math.abs(n);
    if (abs >= 1000000) return `${(n / 1000000).toFixed(1)}M`;
    if (abs >= 1000) return `${(n / 1000).toFixed(abs >= 10000 ? 1 : 2)}k`;
    return n.toLocaleString();
  }

  function getChartItemLabel(row, showMkt) {
    const base = row.local_name || row.product_line || row.parent_sku || row.msku || row.asin || '未命名';
    return showMkt && row.marketplace ? `[${row.marketplace}] ${base}` : base;
  }

  function getTacosPct(row) {
    if (row.acos_30d != null && Number.isFinite(Number(row.acos_30d))) {
      const v = Number(row.acos_30d);
      return v <= 1 ? v * 100 : v;
    }
    if (row.ad_spend_30d != null && row.revenue_30d != null && Number(row.revenue_30d) > 0) {
      return (Number(row.ad_spend_30d) / Number(row.revenue_30d)) * 100;
    }
    return null;
  }

  function getCvrPct(row) {
    if (row.cvr_30d != null && Number.isFinite(Number(row.cvr_30d))) {
      const v = Number(row.cvr_30d);
      return v <= 1 ? v * 100 : v;
    }
    if (row.orders_30d != null && row.sessions_30d != null && Number(row.sessions_30d) > 0) {
      return (Number(row.orders_30d) / Number(row.sessions_30d)) * 100;
    }
    return null;
  }

  function median(nums) {
    const arr = nums.filter((n) => Number.isFinite(n)).sort((a, b) => a - b);
    if (!arr.length) return 0;
    const mid = Math.floor(arr.length / 2);
    return arr.length % 2 === 1 ? arr[mid] : (arr[mid - 1] + arr[mid]) / 2;
  }

  function applyChartSearchFilter(term) {
    const next = String(term || '').trim();
    catalogState.catalogFilter.q = catalogState.catalogFilter.q === next ? '' : next;
    fetchCatalog();
  }

  function applyChartLifecycleFilter(lc) {
    const next = String(lc || '');
    catalogState.catalogFilter.lifecycle = catalogState.catalogFilter.lifecycle === next ? '' : next;
    fetchCatalog();
  }

  function positionChartTip(tipEl, hostCard, clientX, clientY) {
    const rect = hostCard.getBoundingClientRect();
    tipEl.hidden = false;
    const tipW = tipEl.offsetWidth || 230;
    const tipH = tipEl.offsetHeight || 130;
    let left = clientX - rect.left + 14;
    let top = clientY - rect.top - tipH / 2;
    if (left + tipW > hostCard.clientWidth - 8) {
      left = Math.max(8, clientX - rect.left - tipW - 14);
    }
    top = Math.max(8, Math.min(top, Math.max(8, hostCard.clientHeight - tipH - 8)));
    tipEl.style.left = `${left}px`;
    tipEl.style.top = `${top}px`;
  }

  function fillChartTooltip(tipEl, row, periodLabel) {
    tipEl.replaceChildren();
    const head = el('div', 'cat-tip-head');
    head.append(
      el('span', 'tag', row.marketplace || 'US'),
      el('span', 'cat-tip-title', row.local_name || row.parent_sku || row.asin || row.msku)
    );
    tipEl.append(head);
    const asinText = [row.asin || row.parent_asin, row.product_line].filter(Boolean).join(' · ');
    if (asinText) tipEl.append(el('div', 'cat-tip-sub', asinText));

    const grid = el('div', 'cat-tip-grid');
    const sym = currencySymbol(row.currency || 'USD');
    const tacos = getTacosPct(row);
    const cvr = getCvrPct(row);
    const rowsData = [
      [`${periodLabel} 销售额`, row.revenue_30d != null ? `${sym}${Number(row.revenue_30d).toFixed(2)}` : '—'],
      [`${periodLabel} 销量`, row.sales_30d != null ? Number(row.sales_30d).toLocaleString() : '—'],
      [`${periodLabel} 广告花费`, row.ad_spend_30d != null ? `${sym}${Number(row.ad_spend_30d).toFixed(2)}` : '—'],
      ['TACOS', tacos != null ? `${tacos.toFixed(1)}%` : '—'],
      ['会话 / CVR', `${row.sessions_30d != null ? Number(row.sessions_30d).toLocaleString() : '—'} / ${cvr != null ? cvr.toFixed(1) + '%' : '—'}`],
      ['毛利率 / 可售', `${row.est_margin_pct != null ? Number(row.est_margin_pct).toFixed(1) + '%' : '—'} / ${Number(row.fba_available || 0).toLocaleString()}`],
    ];
    for (const [k, v] of rowsData) {
      const r = el('div', 'cat-tip-row');
      r.append(el('span', 'cat-tip-k', k), el('span', 'cat-tip-v tabular', v));
      grid.append(r);
    }
    tipEl.append(grid);
  }

  function buildTopBarCard(rows, ctx) {
    const card = el('div', 'cat-chart-card');
    const head = el('div', 'cat-chart-card-head');
    const titleWrap = el('div', 'cat-chart-title-wrap');
    titleWrap.append(
      el('div', 'cat-chart-title', 'Top 10 业绩排行'),
      el('div', 'cat-chart-sub', `${ctx.periodLabel} · 点击条形可筛选该商品`)
    );
    const pills = el('div', 'cat-chart-pills');
    for (const [mKey, mLabel] of [
      ['revenue', '销售额 / 广告'],
      ['sales', '销量'],
      ['profit', '预估毛利额'],
    ]) {
      const btn = el('button', 'cat-pill' + (catalogState.chartBarMetric === mKey ? ' active' : ''), mLabel);
      btn.type = 'button';
      btn.addEventListener('click', () => {
        catalogState.chartBarMetric = mKey;
        saveStorageOption(CATALOG_CHART_BAR_METRIC_KEY, mKey);
        host.rerenderIfActive('catalog');
      });
      pills.append(btn);
    }
    head.append(titleWrap, pills);
    card.append(head);

    const metric = catalogState.chartBarMetric;
    const tipEl = el('div', 'cat-chart-tip');
    tipEl.hidden = true;

    const scored = [];
    for (const row of rows) {
      let primary = null;
      let secondary = null;
      if (metric === 'revenue') {
        primary = ctx.normMoney(row.revenue_30d, row.currency);
        secondary = ctx.normMoney(row.ad_spend_30d, row.currency);
      } else if (metric === 'sales') {
        primary = row.sales_30d != null ? Number(row.sales_30d) : null;
      } else {
        if (row.est_profit != null) {
          const rawTotal = row.sales_30d != null ? Number(row.est_profit) * Number(row.sales_30d) : Number(row.est_profit);
          primary = ctx.normMoney(rawTotal, row.currency);
        }
      }
      if (primary != null && primary > 0) {
        scored.push({ row, primary, secondary });
      }
    }
    scored.sort((a, b) => b.primary - a.primary);
    const topItems = scored.slice(0, 10);

    if (!topItems.length) {
      card.append(el('div', 'cat-chart-empty', '当前筛选条件下暂无可排行数据'));
      return card;
    }

    if (metric === 'revenue') {
      const leg = el('div', 'cat-bar-legend');
      const l1 = el('span', 'cat-bar-leg-item');
      l1.append(el('span', 'cat-dot-blue'), el('span', '', '总销售额'));
      const l2 = el('span', 'cat-bar-leg-item');
      l2.append(el('span', 'cat-dot-purple'), el('span', '', '广告花费'));
      leg.append(l1, l2);
      card.append(leg);
    }

    const maxVal = Math.max(...topItems.map((x) => x.primary), 1);
    const list = el('div', 'cat-bar-list');
    const activeQuery = (catalogState.catalogFilter.q || '').trim();

    topItems.forEach((entry, idx) => {
      const { row, primary, secondary } = entry;
      const filterTerm = row.asin || row.msku || '';
      const isActive = Boolean(activeQuery && filterTerm && activeQuery === filterTerm);
      const itemBtn = el('button', 'cat-bar-row' + (isActive ? ' active' : ''));
      itemBtn.type = 'button';

      const labelText = getChartItemLabel(row, ctx.showMkt);
      const rankEl = el('span', 'cat-bar-rank tabular', String(idx + 1));
      const nameEl = el('span', 'cat-bar-name', labelText);
      nameEl.title = `${labelText}${row.asin ? ' (' + row.asin + ')' : ''}`;

      const track = el('div', 'cat-bar-track');
      const fill = el('div', `cat-bar-fill-main is-${metric}`);
      fill.style.width = `${Math.max(3, (primary / maxVal) * 100).toFixed(1)}%`;
      track.append(fill);
      if (metric === 'revenue' && secondary != null && secondary > 0) {
        const subFill = el('div', 'cat-bar-fill-sub');
        subFill.style.width = `${Math.min(100, Math.max(1.5, (secondary / maxVal) * 100)).toFixed(1)}%`;
        track.append(subFill);
      }

      const valWrap = el('div', 'cat-bar-val tabular');
      if (metric === 'sales') {
        valWrap.append(el('span', 'cat-bar-num', fmtCompactNum(primary)));
        if (row.prev_sales_30d != null && Number(row.prev_sales_30d) > 0) {
          const pct = ((Number(row.sales_30d) - Number(row.prev_sales_30d)) / Number(row.prev_sales_30d)) * 100;
          const badge = el('span', `cat-bar-tag ${pct >= 0 ? 'is-up' : 'is-down'}`, `${pct >= 0 ? '+' : ''}${pct.toFixed(0)}%`);
          valWrap.append(badge);
        }
      } else if (metric === 'profit') {
        valWrap.append(el('span', 'cat-bar-num', fmtCompactMoney(primary, ctx.chartCurrency)));
        if (row.est_margin_pct != null) {
          const m = Number(row.est_margin_pct);
          valWrap.append(el('span', `cat-bar-tag ${m >= 20 ? 'is-up' : m < 10 ? 'is-down' : ''}`, `${m.toFixed(0)}%`));
        }
      } else {
        valWrap.append(el('span', 'cat-bar-num', fmtCompactMoney(primary, ctx.chartCurrency)));
        const tacos = getTacosPct(row);
        if (tacos != null) {
          valWrap.append(el('span', `cat-bar-tag ${tacos > 25 ? 'is-down' : ''}`, `T ${tacos.toFixed(0)}%`));
        }
      }

      itemBtn.append(rankEl, nameEl, track, valWrap);
      itemBtn.addEventListener('click', () => {
        if (filterTerm) applyChartSearchFilter(filterTerm);
      });
      itemBtn.addEventListener('mouseenter', (e) => {
        fillChartTooltip(tipEl, row, ctx.periodLabel);
        positionChartTip(tipEl, card, e.clientX, e.clientY);
      });
      itemBtn.addEventListener('mousemove', (e) => {
        if (!tipEl.hidden) positionChartTip(tipEl, card, e.clientX, e.clientY);
      });
      itemBtn.addEventListener('mouseleave', () => { tipEl.hidden = true; });
      list.append(itemBtn);
    });

    card.append(list, tipEl);
    return card;
  }

  function buildBreakdownDonutCard(rows, ctx) {
    const card = el('div', 'cat-chart-card');
    const head = el('div', 'cat-chart-card-head');
    const titleWrap = el('div', 'cat-chart-title-wrap');
    titleWrap.append(
      el('div', 'cat-chart-title', '经营结构分布'),
      el('div', 'cat-chart-sub', '点击生命周期或产品线图例可联动筛选')
    );
    const pills = el('div', 'cat-chart-pills');
    for (const [dKey, dLabel] of [
      ['dos', '库存健康'],
      ['lifecycle', '生命周期'],
      ['product_line', '产品线'],
    ]) {
      const btn = el('button', 'cat-pill' + (catalogState.chartDonutDim === dKey ? ' active' : ''), dLabel);
      btn.type = 'button';
      btn.addEventListener('click', () => {
        catalogState.chartDonutDim = dKey;
        saveStorageOption(CATALOG_CHART_DONUT_DIM_KEY, dKey);
        host.rerenderIfActive('catalog');
      });
      pills.append(btn);
    }
    head.append(titleWrap, pills);
    card.append(head);

    if (!rows.length) {
      card.append(el('div', 'cat-chart-empty', '暂无结构分布数据'));
      return card;
    }

    const dim = catalogState.chartDonutDim;
    let slices = [];
    let centerTop = '';
    let centerSub = '';
    let isMoney = false;

    if (dim === 'dos') {
      const buckets = [
        { key: 'oos', name: '已断货 (0件)', color: '#f87171', val: 0, count: 0 },
        { key: 'warn', name: '预警 (<15天)', color: '#fb923c', val: 0, count: 0 },
        { key: 'tight', name: '偏紧 (15-30天)', color: '#fbbf24', val: 0, count: 0 },
        { key: 'ok', name: '健康 (30-90天)', color: '#34d399', val: 0, count: 0 },
        { key: 'over', name: '偏高 (>90天)', color: '#38bdf8', val: 0, count: 0 },
        { key: 'idle', name: '无销有库', color: '#94a3b8', val: 0, count: 0 },
      ];
      const bMap = new Map(buckets.map((b) => [b.key, b]));
      let totalInv = 0;
      for (const r of rows) {
        const inv = Number(r.fba_available || 0);
        const dos = r.dos_days != null ? Number(r.dos_days) : null;
        totalInv += inv;
        let bk = 'idle';
        if (inv <= 0) bk = 'oos';
        else if (dos == null) bk = 'idle';
        else if (dos < 15) bk = 'warn';
        else if (dos < 30) bk = 'tight';
        else if (dos <= 90) bk = 'ok';
        else bk = 'over';
        const target = bMap.get(bk);
        target.count += 1;
        target.val += inv > 0 ? inv : 1;
      }
      slices = buckets.filter((b) => b.count > 0);
      centerTop = fmtCompactNum(totalInv);
      centerSub = `可售 · ${rows.length}项`;
    } else if (dim === 'lifecycle') {
      const order = ['mature', 'new', 'tail', 'clearance', ''];
      const map = new Map(order.map((k) => [k, { key: k, name: LIFECYCLE_LABELS[k] || '未分类', color: LIFECYCLE_COLORS[k] || '#94a3b8', rev: 0, count: 0 }]));
      let totalRev = 0;
      for (const r of rows) {
        const k = order.includes(r.lifecycle || '') ? (r.lifecycle || '') : '';
        const b = map.get(k);
        const rev = Math.max(0, Number(ctx.normMoney(r.revenue_30d, r.currency) || 0));
        b.rev += rev;
        b.count += 1;
        totalRev += rev;
      }
      isMoney = totalRev > 0;
      slices = [...map.values()]
        .filter((b) => b.count > 0)
        .map((b) => ({
          ...b,
          val: isMoney ? b.rev : b.count,
          active: catalogState.catalogFilter.lifecycle === b.key && b.key !== '',
          onClick: b.key !== '' ? () => applyChartLifecycleFilter(b.key) : null,
        }));
      centerTop = isMoney ? fmtCompactMoney(totalRev, ctx.chartCurrency) : String(rows.length);
      centerSub = isMoney ? `${ctx.periodLabel} 销售额` : '商品数';
    } else {
      const groups = new Map();
      let totalRev = 0;
      for (const r of rows) {
        const pl = (r.product_line || '').trim() || '未分类';
        if (!groups.has(pl)) groups.set(pl, { name: pl, rev: 0, count: 0 });
        const g = groups.get(pl);
        const rev = Math.max(0, Number(ctx.normMoney(r.revenue_30d, r.currency) || 0));
        g.rev += rev;
        g.count += 1;
        totalRev += rev;
      }
      isMoney = totalRev > 0;
      const sorted = [...groups.values()].sort((a, b) => (isMoney ? b.rev - a.rev : b.count - a.count));
      const headItems = sorted.slice(0, 7);
      const rest = sorted.slice(7);
      if (rest.length) {
        headItems.push({
          name: '其他',
          rev: rest.reduce((acc, x) => acc + x.rev, 0),
          count: rest.reduce((acc, x) => acc + x.count, 0),
          isOther: true,
        });
      }
      const activeQ = (catalogState.catalogFilter.q || '').trim();
      slices = headItems.map((g, i) => ({
        name: g.name,
        color: DONUT_PALETTE[i % DONUT_PALETTE.length],
        val: isMoney ? g.rev : g.count,
        count: g.count,
        active: !g.isOther && g.name !== '未分类' && activeQ === g.name,
        onClick: (!g.isOther && g.name !== '未分类') ? () => applyChartSearchFilter(g.name) : null,
      }));
      centerTop = isMoney ? fmtCompactMoney(totalRev, ctx.chartCurrency) : String(rows.length);
      centerSub = isMoney ? `${ctx.periodLabel} 销售额` : '产品线分布';
    }

    const totalSliceVal = slices.reduce((acc, s) => acc + Math.max(Number(s.val || 0), 0), 0);
    const donut = el('div', 'cat-donut');
    if (totalSliceVal > 0) {
      const stops = [];
      let acc = 0;
      for (const s of slices) {
        const pct = (Math.max(Number(s.val || 0), 0) / totalSliceVal) * 100;
        if (pct <= 0) continue;
        const next = acc + pct;
        stops.push(`${s.color} ${acc.toFixed(2)}% ${next.toFixed(2)}%`);
        acc = next;
      }
      donut.style.background = stops.length ? `conic-gradient(${stops.join(', ')})` : 'var(--inset)';
    } else {
      donut.style.background = 'var(--inset)';
    }
    const hole = el('div', 'cat-donut-hole');
    hole.append(el('div', 'cat-donut-val tabular', centerTop), el('div', 'cat-donut-sub', centerSub));
    donut.append(hole);

    const legend = el('div', 'cat-donut-legend');
    for (const s of slices) {
      const clickable = typeof s.onClick === 'function';
      const rowEl = el(clickable ? 'button' : 'div', 'cat-leg-row' + (clickable ? '' : ' is-static') + (s.active ? ' active' : ''));
      if (clickable) {
        rowEl.type = 'button';
        rowEl.addEventListener('click', s.onClick);
      }
      const left = el('span', 'cat-leg-left');
      const dot = el('span', 'cat-leg-dot');
      dot.style.background = s.color;
      left.append(dot, el('span', 'cat-leg-name', s.name));

      const pct = totalSliceVal > 0 ? ((s.val / totalSliceVal) * 100).toFixed(1) : '0.0';
      const amtText = dim === 'dos'
        ? `${s.count} 项`
        : (isMoney ? fmtCompactMoney(s.val, ctx.chartCurrency) : `${s.count} 项`);
      const right = el('span', 'cat-leg-right tabular');
      right.append(el('span', 'cat-leg-amt', amtText), el('span', 'cat-leg-pct', `${pct}%`));
      rowEl.append(left, right);
      legend.append(rowEl);
    }

    const body = el('div', 'cat-donut-layout');
    body.append(donut, legend);
    card.append(body);
    return card;
  }

  function buildQuadrantCard(rows, ctx) {
    const card = el('div', 'cat-chart-card cat-quad-card');
    const head = el('div', 'cat-chart-card-head');
    const titleWrap = el('div', 'cat-chart-title-wrap');
    titleWrap.append(
      el('div', 'cat-chart-title', '四象限诊断气泡图'),
      el('div', 'cat-chart-sub', '虚线为当前样本中位数 · 气泡大小映射销量/库存/花费 · 点击气泡可筛选')
    );

    const pills = el('div', 'cat-chart-pills');
    for (const [qKey, qLabel] of [
      ['traffic', '流量效率 (会话×转化率)'],
      ['profit', '盈利健康 (销售额×毛利率)'],
      ['ads', '广告效率 (销售额×TACOS)'],
    ]) {
      const btn = el('button', 'cat-pill' + (catalogState.chartQuadMode === qKey ? ' active' : ''), qLabel);
      btn.type = 'button';
      btn.addEventListener('click', () => {
        catalogState.chartQuadMode = qKey;
        saveStorageOption(CATALOG_CHART_QUAD_MODE_KEY, qKey);
        host.rerenderIfActive('catalog');
      });
      pills.append(btn);
    }
    head.append(titleWrap, pills);
    card.append(head);

    const mode = catalogState.chartQuadMode;
    const modeCfg = {
      traffic: {
        xLabel: '会话数 (Sessions)',
        yLabel: '转化率 (CVR %)',
        clampYZero: true,
        fmtX: (v) => fmtCompactNum(Math.round(v)),
        fmtY: (v) => `${v.toFixed(1)}%`,
        corners: ['潜力扩量', '明星主力', '长尾观察', 'Listing待优'],
      },
      profit: {
        xLabel: `销售额 (${ctx.chartCurrency})`,
        yLabel: '预估毛利率 (%)',
        clampYZero: false,
        fmtX: (v) => fmtCompactMoney(v, ctx.chartCurrency),
        fmtY: (v) => `${v.toFixed(0)}%`,
        corners: ['高利待推', '现金牛', '低效瘦狗', '薄利走量'],
      },
      ads: {
        xLabel: `销售额 (${ctx.chartCurrency})`,
        yLabel: 'TACOS (%)',
        clampYZero: true,
        fmtX: (v) => fmtCompactMoney(v, ctx.chartCurrency),
        fmtY: (v) => `${v.toFixed(0)}%`,
        corners: ['烧钱预警', '高投推量', '轻投潜力', '自然强劲'],
      },
    }[mode];

    const points = [];
    for (const row of rows) {
      let x = null;
      let y = null;
      let rVal = 1;
      if (mode === 'traffic') {
        x = row.sessions_30d != null ? Number(row.sessions_30d) : null;
        y = getCvrPct(row);
        rVal = Math.max(1, Number(row.sales_30d || 1));
      } else if (mode === 'profit') {
        x = ctx.normMoney(row.revenue_30d, row.currency);
        y = row.est_margin_pct != null ? Number(row.est_margin_pct) : null;
        rVal = Math.max(1, Number(row.fba_available || 1));
      } else {
        x = ctx.normMoney(row.revenue_30d, row.currency);
        y = getTacosPct(row);
        rVal = Math.max(1, Number(ctx.normMoney(row.ad_spend_30d, row.currency) || 1));
      }
      if (x != null && y != null && Number.isFinite(x) && Number.isFinite(y)) {
        points.push({ row, x, y, rVal });
      }
    }

    const lcLeg = el('div', 'cat-quad-legend');
    for (const lcKey of ['mature', 'new', 'tail', 'clearance', '']) {
      const item = el('span', 'cat-quad-leg-item');
      const dot = el('span', 'cat-leg-dot');
      dot.style.background = LIFECYCLE_COLORS[lcKey];
      item.append(dot, el('span', '', LIFECYCLE_LABELS[lcKey]));
      lcLeg.append(item);
    }
    card.append(lcLeg);

    if (!points.length) {
      card.append(el('div', 'cat-chart-empty', '当前周期或筛选条件下暂无足够指标绘制四象限图'));
      return card;
    }

    const W = 880;
    const H = 290;
    const pad = { l: 64, r: 24, t: 20, b: 38 };
    const pw = W - pad.l - pad.r;
    const ph = H - pad.t - pad.b;

    const xs = points.map((p) => p.x);
    const ys = points.map((p) => p.y);
    let xMin = Math.min(...xs);
    let xMax = Math.max(...xs);
    let yMin = Math.min(...ys);
    let yMax = Math.max(...ys);

    const xSpan = xMax - xMin || Math.max(Math.abs(xMax) * 0.2, 10);
    const ySpan = yMax - yMin || Math.max(Math.abs(yMax) * 0.2, 5);
    xMin = Math.max(0, xMin - xSpan * 0.08);
    xMax = xMax + xSpan * 0.08;
    yMin = modeCfg.clampYZero ? Math.max(0, yMin - ySpan * 0.08) : (yMin - ySpan * 0.08);
    yMax = yMax + ySpan * 0.1;

    const mapX = (v) => pad.l + ((v - xMin) / (xMax - xMin || 1)) * pw;
    const mapY = (v) => pad.t + ph - ((v - yMin) / (yMax - yMin || 1)) * ph;

    const medX = median(xs);
    const medY = median(ys);
    const maxR = Math.max(...points.map((p) => p.rVal), 1);
    const minR = Math.min(...points.map((p) => p.rVal), maxR);

    const svgNS = 'http://www.w3.org/2000/svg';
    const svg = document.createElementNS(svgNS, 'svg');
    svg.setAttribute('viewBox', `0 0 ${W} ${H}`);
    svg.setAttribute('preserveAspectRatio', 'xMidYMid meet');
    svg.setAttribute('class', 'cat-quad-svg');

    const makeSvgEl = (tag, attrs) => {
      const node = document.createElementNS(svgNS, tag);
      for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, String(v));
      return node;
    };

    for (let i = 0; i <= 4; i++) {
      const frac = i / 4;
      const gy = pad.t + ph - frac * ph;
      const yVal = yMin + frac * (yMax - yMin);
      svg.append(makeSvgEl('line', { x1: pad.l, y1: gy.toFixed(1), x2: W - pad.r, y2: gy.toFixed(1), class: 'cat-svg-grid' }));
      const yt = makeSvgEl('text', { x: pad.l - 8, y: (gy + 4).toFixed(1), 'text-anchor': 'end', class: 'cat-svg-tick' });
      yt.textContent = modeCfg.fmtY(yVal);
      svg.append(yt);

      const gx = pad.l + frac * pw;
      const xVal = xMin + frac * (xMax - xMin);
      svg.append(makeSvgEl('line', { x1: gx.toFixed(1), y1: pad.t, x2: gx.toFixed(1), y2: H - pad.b, class: 'cat-svg-grid' }));
      const xt = makeSvgEl('text', { x: gx.toFixed(1), y: H - pad.b + 16, 'text-anchor': 'middle', class: 'cat-svg-tick' });
      xt.textContent = modeCfg.fmtX(xVal);
      svg.append(xt);
    }

    const mxPx = mapX(medX);
    const myPx = mapY(medY);
    svg.append(makeSvgEl('line', { x1: mxPx.toFixed(1), y1: pad.t, x2: mxPx.toFixed(1), y2: H - pad.b, class: 'cat-svg-median' }));
    svg.append(makeSvgEl('line', { x1: pad.l, y1: myPx.toFixed(1), x2: W - pad.r, y2: myPx.toFixed(1), class: 'cat-svg-median' }));

    const cornerCoords = [
      [pad.l + 10, pad.t + 16, 'start', modeCfg.corners[0]],
      [W - pad.r - 10, pad.t + 16, 'end', modeCfg.corners[1]],
      [pad.l + 10, H - pad.b - 8, 'start', modeCfg.corners[2]],
      [W - pad.r - 10, H - pad.b - 8, 'end', modeCfg.corners[3]],
    ];
    for (const [cx, cy, anchor, txt] of cornerCoords) {
      const cText = makeSvgEl('text', { x: cx, y: cy, 'text-anchor': anchor, class: 'cat-svg-corner' });
      cText.textContent = txt;
      svg.append(cText);
    }

    const medLabelX = makeSvgEl('text', { x: Math.min(W - pad.r - 4, mxPx + 6), y: pad.t + 12, 'text-anchor': 'start', class: 'cat-svg-med-label' });
    medLabelX.textContent = `中位 ${modeCfg.fmtX(medX)}`;
    const medLabelY = makeSvgEl('text', { x: W - pad.r - 6, y: Math.max(pad.t + 14, myPx - 5), 'text-anchor': 'end', class: 'cat-svg-med-label' });
    medLabelY.textContent = `中位 ${modeCfg.fmtY(medY)}`;
    svg.append(medLabelX, medLabelY);

    const xAxisTitle = makeSvgEl('text', { x: pad.l + pw / 2, y: H - 4, 'text-anchor': 'middle', class: 'cat-svg-axis-title' });
    xAxisTitle.textContent = modeCfg.xLabel;
    const yAxisTitle = makeSvgEl('text', { x: 14, y: pad.t + ph / 2, 'text-anchor': 'middle', transform: `rotate(-90 14 ${pad.t + ph / 2})`, class: 'cat-svg-axis-title' });
    yAxisTitle.textContent = modeCfg.yLabel;
    svg.append(xAxisTitle, yAxisTitle);

    const tipEl = el('div', 'cat-chart-tip');
    tipEl.hidden = true;
    const activeQ = (catalogState.catalogFilter.q || '').trim();

    const sortedPts = [...points].sort((a, b) => b.rVal - a.rVal);
    for (const pt of sortedPts) {
      const ratio = maxR > minR ? (Math.sqrt(pt.rVal) - Math.sqrt(minR)) / (Math.sqrt(maxR) - Math.sqrt(minR)) : 0.4;
      const rPx = 6 + ratio * 16;
      const cx = mapX(pt.x);
      const cy = mapY(pt.y);
      const color = LIFECYCLE_COLORS[pt.row.lifecycle || ''] || LIFECYCLE_COLORS[''];
      const filterTerm = pt.row.asin || pt.row.msku || '';
      const isActive = Boolean(activeQ && filterTerm && activeQ === filterTerm);

      const circle = makeSvgEl('circle', {
        cx: cx.toFixed(1),
        cy: cy.toFixed(1),
        r: rPx.toFixed(1),
        fill: color,
        'fill-opacity': isActive ? '0.92' : '0.68',
        stroke: isActive ? '#ffffff' : color,
        'stroke-width': isActive ? '2.5' : '1.4',
        class: 'cat-quad-bubble' + (isActive ? ' active' : ''),
      });
      circle.addEventListener('click', () => {
        if (filterTerm) applyChartSearchFilter(filterTerm);
      });
      circle.addEventListener('mouseenter', (e) => {
        fillChartTooltip(tipEl, pt.row, ctx.periodLabel);
        positionChartTip(tipEl, card, e.clientX, e.clientY);
      });
      circle.addEventListener('mousemove', (e) => {
        if (!tipEl.hidden) positionChartTip(tipEl, card, e.clientX, e.clientY);
      });
      circle.addEventListener('mouseleave', () => { tipEl.hidden = true; });
      svg.append(circle);
    }

    const wrap = el('div', 'cat-quad-wrap');
    wrap.append(svg);
    card.append(wrap, tipEl);
    return card;
  }

  function buildCatalogChartsSection(cat, parentGroups) {
    const rows = catalogState.catalogGroupByParent ? parentGroups : (cat.items || []);
    const currencies = new Set(rows.map((r) => r.currency).filter(Boolean));
    const isMixedCurrency = !catalogState.catalogFilter.marketplace && currencies.size > 1;
    const chartCurrency = isMixedCurrency ? 'USD' : (currencies.size === 1 ? [...currencies][0] : 'USD');
    const periodLabel = PERIOD_LABELS[catalogState.catalogPeriod || '30d'] || '30D';
    const ctx = {
      periodLabel,
      showMkt: !catalogState.catalogFilter.marketplace,
      isMixedCurrency,
      chartCurrency,
      normMoney: (val, cur) => (val == null ? null : (isMixedCurrency ? toUsdAmount(val, cur) : Number(val))),
    };

    const panel = el('section', 'catalog-charts-panel');
    const head = el('div', 'cat-charts-head');
    const left = el('div', 'cat-charts-head-left');
    const levelText = catalogState.catalogGroupByParent ? '按父体' : '按子体';
    const mktText = catalogState.catalogFilter.marketplace || (isMixedCurrency ? '全站点(折算USD)' : '全站点');
    left.append(
      el('h2', 'section-title', '商品运营可视化'),
      el('span', 'tag', `${levelText} · ${periodLabel} · ${mktText}`)
    );

    const right = el('div', 'cat-charts-head-right');
    if (catalogState.chartsOpen) {
      const seg = el('div', 'segmented');
      for (const [tKey, tLabel] of [
        ['all', '全部'],
        ['overview', '业绩与结构'],
        ['quadrant', '四象限诊断'],
      ]) {
        const b = el('button', 'seg-btn' + (catalogState.chartsTab === tKey ? ' active' : ''), tLabel);
        b.type = 'button';
        b.addEventListener('click', () => {
          catalogState.chartsTab = tKey;
          saveStorageOption(CATALOG_CHARTS_TAB_KEY, tKey);
          host.rerenderIfActive('catalog');
        });
        seg.append(b);
      }
      right.append(seg);
    }

    const toggleBtn = el('button', 'btn', catalogState.chartsOpen ? '收起图表' : '展开图表');
    toggleBtn.type = 'button';
    toggleBtn.addEventListener('click', () => {
      catalogState.chartsOpen = !catalogState.chartsOpen;
      saveStorageOption(CATALOG_CHARTS_OPEN_KEY, catalogState.chartsOpen ? '1' : '0');
      host.rerenderIfActive('catalog');
    });
    right.append(toggleBtn);
    head.append(left, right);
    panel.append(head);

    if (!catalogState.chartsOpen) return panel;

    const body = el('div', 'cat-charts-body');
    const tab = catalogState.chartsTab;
    if (tab === 'all' || tab === 'overview') {
      const rowA = el('div', 'cat-charts-row-a');
      rowA.append(buildTopBarCard(rows, ctx), buildBreakdownDonutCard(rows, ctx));
      body.append(rowA);
    }
    if (tab === 'all' || tab === 'quadrant') {
      body.append(buildQuadrantCard(rows, ctx));
    }
    panel.append(body);
    return panel;
  }

  function buildCatalogView() {
    const frag = document.createDocumentFragment();
    const cat = catalogState.catalog;
    if (!cat) {
      frag.append(el('div', 'empty-state', '正在加载商品运营数据…'));
      return frag;
    }

    const s = cat.summary || {};
    const byMkt = s.by_marketplace || {};
    const parentGroups = groupCatalogByParent(cat.items || []);
    const bar = el('section', 'kpi-bar');
    for (const c of [
      { label: '父体 / SKU 总数', val: `${parentGroups.length} / ${s.total ?? 0}`, warn: false },
      { label: '在售 Active', val: String(s.active ?? 0), warn: false },
      { label: '低库存预警 (<50)', val: String(s.low_stock ?? 0), warn: (s.low_stock ?? 0) > 0 },
      { label: 'US / UK / DE', val: `${byMkt.US ?? 0} / ${byMkt.UK ?? 0} / ${byMkt.DE ?? 0}`, warn: false },
    ]) {
      const cell = el('div', 'kpi-cell');
      cell.append(el('div', 'kpi-label', c.label), el('div', 'kpi-val' + (c.warn ? ' is-warn' : ''), c.val));
      bar.append(cell);
    }
    frag.append(bar);
    frag.append(buildCatalogChartsSection(cat, parentGroups));

    const section = el('section', 'table-section');
    const secBar = el('div', 'section-bar');
    const tw = el('div', 'section-title-wrap');
    tw.append(el('h2', 'section-title', 'SKU 主数据底表'), el('span', 'section-desc', 'Amazon SP-API 官方事实 + 领星成本/销售补齐 + 人工运营标签（左右固定列，可横向滚动）'));
    secBar.append(tw);
    if (cat.sync?.running) secBar.append(el('span', 'tag tag-warn', '同步进行中…'));
    section.append(secBar);

    const controls = el('div', 'catalog-controls');
    const filters = el('div', 'catalog-filters');

    const modeSeg = el('div', 'segmented view-mode-switch');
    modeSeg.setAttribute('role', 'group');
    modeSeg.setAttribute('aria-label', '展示层级');
    for (const [isParent, label] of [[true, '按父体'], [false, '按子体']]) {
      const mBtn = el('button', 'seg-btn' + (catalogState.catalogGroupByParent === isParent ? ' active' : ''), label);
      mBtn.type = 'button';
      mBtn.addEventListener('click', () => {
        if (catalogState.catalogGroupByParent === isParent) return;
        catalogState.catalogGroupByParent = isParent;
        saveCatalogGroupMode(isParent);
        host.rerenderIfActive('catalog');
      });
      modeSeg.append(mBtn);
    }

    const stSel = el('select', 'ctrl-select');
    stSel.setAttribute('aria-label', '状态筛选');
    for (const [val, text] of [['', '全部状态'], ['Active', 'Active 在售'], ['Inactive', 'Inactive 停售']]) {
      const opt = el('option', '', text);
      opt.value = val;
      stSel.append(opt);
    }
    stSel.value = catalogState.catalogFilter.status;
    stSel.addEventListener('change', () => { catalogState.catalogFilter.status = stSel.value; fetchCatalog(); });

    const lcSel = el('select', 'ctrl-select');
    lcSel.setAttribute('aria-label', '生命周期筛选');
    for (const [val, text] of [['', '全部阶段'], ['new', '新品'], ['mature', '成熟老品'], ['tail', '尾部产品'], ['clearance', '清仓']]) {
      const opt = el('option', '', text);
      opt.value = val;
      lcSel.append(opt);
    }
    lcSel.value = catalogState.catalogFilter.lifecycle;
    lcSel.addEventListener('change', () => { catalogState.catalogFilter.lifecycle = lcSel.value; fetchCatalog(); });

    const lowLabel = el('label', 'ctrl-check');
    const lowCb = document.createElement('input');
    lowCb.type = 'checkbox';
    lowCb.checked = catalogState.catalogFilter.low_stock;
    lowCb.addEventListener('change', () => { catalogState.catalogFilter.low_stock = lowCb.checked; fetchCatalog(); });
    lowLabel.append(lowCb, el('span', '', '仅看低库存'));

    const qInput = el('input', 'ctrl-input');
    qInput.type = 'search';
    qInput.placeholder = '搜 ASIN / MSKU / 款号 / 品牌…';
    qInput.value = catalogState.catalogFilter.q;
    qInput.addEventListener('keydown', (e) => {
      if (e.key === 'Enter') { catalogState.catalogFilter.q = qInput.value.trim(); fetchCatalog(); }
    });
    qInput.addEventListener('search', () => { catalogState.catalogFilter.q = qInput.value.trim(); fetchCatalog(); });

    const cmpBtn = el('button', 'btn' + (catalogState.showCompare ? ' btn-solid' : ''), '同环比');
    cmpBtn.type = 'button';
    cmpBtn.title = '切换显示/隐藏 7D/30D 销量、销售额、广告花费与 TACOS 的同比/环比';
    cmpBtn.addEventListener('click', () => {
      catalogState.showCompare = !catalogState.showCompare;
      saveShowCompare(catalogState.showCompare);
      host.rerenderIfActive('catalog');
    });

    filters.append(modeSeg, cmpBtn, stSel, lcSel, lowLabel, qInput);

    const actions = el('div', 'catalog-actions');
    if (catalogState.catalogGroupByParent && parentGroups.length) {
      const allExpanded = parentGroups.every((pg) => catalogState.expandedParents.has(pg.group_key));
      const expandAllBtn = el('button', 'btn', allExpanded ? '全部收起' : '全部展开');
      expandAllBtn.type = 'button';
      expandAllBtn.addEventListener('click', () => {
        if (allExpanded) catalogState.expandedParents.clear();
        else parentGroups.forEach((pg) => catalogState.expandedParents.add(pg.group_key));
        host.rerenderIfActive('catalog');
      });
      actions.append(expandAllBtn);
    }
    const pickerWrap = el('div', 'col-picker-wrap');
    const pickerBtn = el('button', 'btn', `自定义列 (${catalogState.visibleCols.size}/${CATALOG_COLUMNS.length})`);
    pickerBtn.type = 'button';
    pickerBtn.addEventListener('click', (e) => {
      e.stopPropagation();
      catalogState.colPickerOpen = !catalogState.colPickerOpen;
      host.rerenderIfActive('catalog');
    });
    pickerWrap.append(pickerBtn);

    if (catalogState.colPickerOpen) {
      const pop = el('div', 'col-picker-popover');
      pop.addEventListener('click', (e) => e.stopPropagation());
      const pHead = el('div', 'col-picker-head');
      pHead.append(el('span', 'col-picker-title', '自定义列与排序'));
      const presets = el('div', 'col-picker-presets');

      const btnAll = el('button', 'btn', '全选');
      btnAll.type = 'button';
      btnAll.addEventListener('click', () => {
        catalogState.visibleCols = new Set(CATALOG_COLUMNS.map((c) => c.key));
        saveVisibleCols(catalogState.visibleCols);
        host.rerenderIfActive('catalog');
      });

      const btnCore = el('button', 'btn' + (catalogState.userCorePreset ? ' btn-solid' : ''), catalogState.userCorePreset ? '我的精选' : '核心精简');
      btnCore.type = 'button';
      btnCore.title = catalogState.userCorePreset ? '应用当前账号保存的个人核心精选' : '应用系统默认核心列';
      btnCore.addEventListener('click', () => {
        if (catalogState.userCorePreset) {
          catalogState.visibleCols = reconcileVisibleCols(catalogState.userCorePreset.visible_cols);
          catalogState.catalogLayout = reconcileCatalogLayout(catalogState.userCorePreset.layout);
          saveCatalogLayout(catalogState.catalogLayout);
        } else {
          catalogState.visibleCols = new Set(CATALOG_COLUMNS.filter((c) => c.defaultOn).map((c) => c.key));
        }
        saveVisibleCols(catalogState.visibleCols);
        host.rerenderIfActive('catalog');
      });

      const btnSaveCore = el('button', 'btn', '存为精选');
      btnSaveCore.type = 'button';
      btnSaveCore.title = '把当前勾选列与分组顺序保存为当前登录账号的个人精选';
      btnSaveCore.addEventListener('click', saveUserCorePreset);

      const btnReset = el('button', 'btn', '恢复默认');
      btnReset.type = 'button';
      btnReset.addEventListener('click', () => {
        catalogState.catalogLayout = defaultCatalogLayout();
        catalogState.visibleCols = new Set(CATALOG_COLUMNS.filter((c) => c.defaultOn).map((c) => c.key));
        saveCatalogLayout(catalogState.catalogLayout);
        saveVisibleCols(catalogState.visibleCols);
        host.rerenderIfActive('catalog');
      });

      presets.append(btnAll, btnCore, btnSaveCore, btnReset);
      pHead.append(presets);
      pop.append(pHead);
      const acctName = catalogState.presetUsername || host.getUsername() || '当前账号';
      const presetState = catalogState.userCorePreset ? '已保存个人精选' : '未保存个人精选';
      pop.append(el('div', 'col-picker-hint', `${acctName}（${presetState}）· 拖拽或点 ↑↓ 调整顺序`));

      const groupDefMap = new Map(CATALOG_COLUMN_GROUPS.map((g) => [g.id, g]));
      const colDefMap = new Map(CATALOG_COLUMNS.map((c) => [c.key, c]));
      const groupOrder = catalogState.catalogLayout.groupOrder;
      const groupsGrid = el('div', 'col-groups-grid');

      groupOrder.forEach((gid, gIdx) => {
        const grp = groupDefMap.get(gid);
        if (!grp) return;
        const gBox = el('div', `col-group col-group-tint-${grp.id}`);
        gBox.draggable = true;

        gBox.addEventListener('dragstart', (e) => {
          catalogState.dragContext = { type: 'group', groupId: grp.id };
          gBox.classList.add('is-dragging');
          if (e.dataTransfer) {
            e.dataTransfer.effectAllowed = 'move';
            e.dataTransfer.setData('text/plain', grp.id);
          }
        });
        gBox.addEventListener('dragover', (e) => {
          if (catalogState.dragContext?.type !== 'group' || catalogState.dragContext.groupId === grp.id) return;
          e.preventDefault();
          gBox.classList.add('is-drag-over');
        });
        gBox.addEventListener('dragleave', () => gBox.classList.remove('is-drag-over'));
        gBox.addEventListener('drop', (e) => {
          gBox.classList.remove('is-drag-over');
          if (catalogState.dragContext?.type !== 'group') return;
          e.preventDefault();
          const fromIdx = groupOrder.indexOf(catalogState.dragContext.groupId);
          const toIdx = groupOrder.indexOf(grp.id);
          catalogState.dragContext = null;
          if (moveArrayItem(groupOrder, fromIdx, toIdx)) {
            saveCatalogLayout(catalogState.catalogLayout);
            host.rerenderIfActive('catalog');
          }
        });
        gBox.addEventListener('dragend', () => {
          catalogState.dragContext = null;
          gBox.classList.remove('is-dragging');
        });

        const colKeys = catalogState.catalogLayout.colOrderByGroup[grp.id] || [];
        const checkedCount = colKeys.filter((k) => catalogState.visibleCols.has(k)).length;
        const allChecked = colKeys.length > 0 && checkedCount === colKeys.length;
        const someChecked = checkedCount > 0 && !allChecked;

        const gHead = el('div', 'col-group-head');
        const gHeadLeft = el('div', 'col-group-head-left');
        const gCheck = document.createElement('input');
        gCheck.type = 'checkbox';
        gCheck.className = 'col-group-check';
        gCheck.checked = allChecked;
        gCheck.indeterminate = someChecked;
        gCheck.title = allChecked ? '取消全选该分组' : '全选该分组';
        gCheck.addEventListener('change', () => {
          if (gCheck.checked) {
            colKeys.forEach((k) => catalogState.visibleCols.add(k));
          } else {
            colKeys.forEach((k) => catalogState.visibleCols.delete(k));
          }
          saveVisibleCols(catalogState.visibleCols);
          host.rerenderIfActive('catalog');
        });
        const isCollapsed = catalogState.collapsedColGroups.has(grp.id);
        const gToggle = el('button', 'col-group-toggle', isCollapsed ? '▸' : '▾');
        gToggle.type = 'button';
        gToggle.title = isCollapsed ? '展开该分组' : '折叠该分组';
        gToggle.addEventListener('click', (e) => {
          e.stopPropagation();
          if (catalogState.collapsedColGroups.has(grp.id)) catalogState.collapsedColGroups.delete(grp.id);
          else catalogState.collapsedColGroups.add(grp.id);
          host.rerenderIfActive('catalog');
        });
        gHeadLeft.append(
          el('span', 'drag-handle', '⋮⋮'),
          gToggle,
          gCheck,
          el('span', 'col-group-dot'),
          el('span', 'col-group-name', grp.name),
          el('span', 'col-group-count', `${checkedCount}/${colKeys.length}`)
        );

        const gOrderBtns = el('div', 'col-order-btns');
        const gUp = el('button', 'col-move-btn', '↑');
        gUp.type = 'button';
        gUp.title = '分组上移（表格左移）';
        gUp.disabled = gIdx === 0;
        gUp.addEventListener('click', () => {
          if (moveArrayItem(groupOrder, gIdx, gIdx - 1)) {
            saveCatalogLayout(catalogState.catalogLayout);
            host.rerenderIfActive('catalog');
          }
        });
        const gDown = el('button', 'col-move-btn', '↓');
        gDown.type = 'button';
        gDown.title = '分组下移（表格右移）';
        gDown.disabled = gIdx === groupOrder.length - 1;
        gDown.addEventListener('click', () => {
          if (moveArrayItem(groupOrder, gIdx, gIdx + 1)) {
            saveCatalogLayout(catalogState.catalogLayout);
            host.rerenderIfActive('catalog');
          }
        });
        gOrderBtns.append(gUp, gDown);
        gHead.append(gHeadLeft, gOrderBtns);
        gBox.append(gHead);

        const gItems = el('div', 'col-group-items');
        gItems.hidden = isCollapsed;
        colKeys.forEach((colKey, cIdx) => {
          const col = colDefMap.get(colKey);
          if (!col) return;
          const row = el('div', 'col-check-row');
          row.draggable = true;

          row.addEventListener('dragstart', (e) => {
            e.stopPropagation();
            catalogState.dragContext = { type: 'col', groupId: grp.id, key: col.key };
            row.classList.add('is-dragging');
            if (e.dataTransfer) {
              e.dataTransfer.effectAllowed = 'move';
              e.dataTransfer.setData('text/plain', col.key);
            }
          });
          row.addEventListener('dragover', (e) => {
            if (catalogState.dragContext?.type !== 'col' || catalogState.dragContext.groupId !== grp.id || catalogState.dragContext.key === col.key) return;
            e.preventDefault();
            e.stopPropagation();
            row.classList.add('is-drag-over');
          });
          row.addEventListener('dragleave', () => row.classList.remove('is-drag-over'));
          row.addEventListener('drop', (e) => {
            row.classList.remove('is-drag-over');
            if (catalogState.dragContext?.type !== 'col' || catalogState.dragContext.groupId !== grp.id) return;
            e.preventDefault();
            e.stopPropagation();
            const fromIdx = colKeys.indexOf(catalogState.dragContext.key);
            const toIdx = colKeys.indexOf(col.key);
            catalogState.dragContext = null;
            if (moveArrayItem(colKeys, fromIdx, toIdx)) {
              saveCatalogLayout(catalogState.catalogLayout);
              host.rerenderIfActive('catalog');
            }
          });
          row.addEventListener('dragend', () => {
            catalogState.dragContext = null;
            row.classList.remove('is-dragging');
          });

          const lbl = el('label', 'col-check-item');
          if (col.sourceTip) lbl.title = col.sourceTip;
          const cb = document.createElement('input');
          cb.type = 'checkbox';
          cb.checked = catalogState.visibleCols.has(col.key);
          cb.addEventListener('change', () => {
            if (cb.checked) catalogState.visibleCols.add(col.key);
            else catalogState.visibleCols.delete(col.key);
            saveVisibleCols(catalogState.visibleCols);
            host.rerenderIfActive('catalog');
          });
          lbl.append(el('span', 'drag-handle', '⋮⋮'), cb, el('span', '', col.label));

          const cOrderBtns = el('div', 'col-order-btns');
          const cUp = el('button', 'col-move-btn', '↑');
          cUp.type = 'button';
          cUp.title = '列上移（表格左移）';
          cUp.disabled = cIdx === 0;
          cUp.addEventListener('click', () => {
            if (moveArrayItem(colKeys, cIdx, cIdx - 1)) {
              saveCatalogLayout(catalogState.catalogLayout);
              host.rerenderIfActive('catalog');
            }
          });
          const cDown = el('button', 'col-move-btn', '↓');
          cDown.type = 'button';
          cDown.title = '列下移（表格右移）';
          cDown.disabled = cIdx === colKeys.length - 1;
          cDown.addEventListener('click', () => {
            if (moveArrayItem(colKeys, cIdx, cIdx + 1)) {
              saveCatalogLayout(catalogState.catalogLayout);
              host.rerenderIfActive('catalog');
            }
          });
          cOrderBtns.append(cUp, cDown);
          row.append(lbl, cOrderBtns);
          gItems.append(row);
        });
        gBox.append(gItems);
        groupsGrid.append(gBox);
      });
      pop.append(groupsGrid);
      pickerWrap.append(pop);
    }

    const qs = buildCatalogQueryParams();
    const expBtn = el('a', 'btn', '导出 CSV');
    expBtn.href = '../api/catalog/export' + (qs ? '?' + qs : '');
    actions.append(pickerWrap, expBtn);

    if (catalogState.catalogUpdatePending) {
      const pendingBtn = el('button', 'pending-refresh-pill', '有新数据 · 点击刷新');
      pendingBtn.id = 'catalog-pending-refresh';
      pendingBtn.type = 'button';
      pendingBtn.addEventListener('click', () => refreshCatalogSilently());
      actions.append(pendingBtn);
    }

    const autoSync = cat.sync?.auto_sync;
    if (autoSync) {
      const isEnabled = autoSync.enabled !== false;
      const nextHHMM = formatAutoSyncClock(autoSync.next_run_at);
      const chipText = isEnabled ? `自动同步 · 下次 ${nextHHMM}` : '自动同步已暂停';
      const chip = el('button', 'auto-sync-chip' + (isEnabled ? '' : ' paused'), chipText);
      chip.type = 'button';
      chip.title = isEnabled
        ? '北京时间 09:00–23:00 每2小时、夜间 03:00 / 06:00 自动同步（前端每60秒检测刷新）'
        : '后端定时同步已暂停';
      if (host.isAdmin()) {
        chip.title += '；点击可暂停/恢复';
        chip.addEventListener('click', toggleCatalogAutoSync);
      } else {
        chip.disabled = true;
      }
      actions.append(chip);
    }

    if (host.isAdmin()) {
      const mktLabel = catalogState.catalogFilter.marketplace ? `同步 ${catalogState.catalogFilter.marketplace}` : '同步全部 (US/UK/DE)';
      const syncBtn = el('button', 'btn btn-solid', cat.sync?.running ? '同步中…' : mktLabel);
      syncBtn.type = 'button';
      syncBtn.disabled = Boolean(cat.sync?.running);
      syncBtn.addEventListener('click', triggerCatalogSync);
      actions.append(syncBtn);
    }

    controls.append(filters, actions);
    section.append(controls);

    const presetBar = el('div', 'view-preset-bar');
    const presetGroup = el('div', 'preset-group');
    presetGroup.append(el('span', 'preset-label', '场景视角：'));
    const sameColSet = (arr) => arr.length === catalogState.visibleCols.size && arr.every((k) => catalogState.visibleCols.has(k));
    for (const p of CATALOG_VIEW_PRESETS) {
      const btn = el('button', 'preset-pill' + (sameColSet(p.cols) ? ' active' : ''), `${p.label} (${p.cols.length})`);
      btn.type = 'button';
      btn.addEventListener('click', () => {
        catalogState.visibleCols = new Set(p.cols);
        saveVisibleCols(catalogState.visibleCols);
        host.rerenderIfActive('catalog');
      });
      presetGroup.append(btn);
    }
    if (catalogState.userCorePreset && Array.isArray(catalogState.userCorePreset.visible_cols)) {
      const userCols = [...reconcileVisibleCols(catalogState.userCorePreset.visible_cols)];
      const uBtn = el('button', 'preset-pill' + (sameColSet(userCols) ? ' active' : ''), `我的精选 (${userCols.length})`);
      uBtn.type = 'button';
      uBtn.addEventListener('click', () => {
        catalogState.visibleCols = reconcileVisibleCols(catalogState.userCorePreset.visible_cols);
        catalogState.catalogLayout = reconcileCatalogLayout(catalogState.userCorePreset.layout);
        saveVisibleCols(catalogState.visibleCols);
        saveCatalogLayout(catalogState.catalogLayout);
        host.rerenderIfActive('catalog');
      });
      presetGroup.append(uBtn);
    }
    const allKeys = CATALOG_COLUMNS.map((c) => c.key);
    const allBtn = el('button', 'preset-pill' + (sameColSet(allKeys) ? ' active' : ''), `全部列 (${allKeys.length})`);
    allBtn.type = 'button';
    allBtn.addEventListener('click', () => {
      catalogState.visibleCols = new Set(allKeys);
      saveVisibleCols(catalogState.visibleCols);
      host.rerenderIfActive('catalog');
    });
    presetGroup.append(allBtn);

    const periodGroup = el('div', 'period-group');
    periodGroup.append(el('span', 'preset-label', '统计周期：'));
    for (const [pkey, plabel] of [
      ['1d', '昨天'], ['7d', '近7天'], ['14d', '近14天'], ['30d', '近30天'],
      ['this_week', '本周'], ['last_week', '上周'], ['this_month', '本月'], ['last_month', '上月'],
    ]) {
      const pBtn = el('button', 'preset-pill' + (catalogState.catalogPeriod === pkey ? ' active' : ''), plabel);
      pBtn.type = 'button';
      pBtn.addEventListener('click', () => {
        catalogState.catalogPeriod = pkey;
        saveCatalogPeriod(pkey);
        fetchCatalog();
      });
      periodGroup.append(pBtn);
    }
    const rangesObj = cat.period_ranges && Object.keys(cat.period_ranges).length
      ? cat.period_ranges
      : (cat.period_range?.start_date ? { '': cat.period_range } : null);
    if (rangesObj) {
      const grouped = new Map();
      for (const [mkt, rng] of Object.entries(rangesObj)) {
        if (!rng?.start_date) continue;
        const txt = rng.start_date === rng.end_date ? rng.start_date : `${rng.start_date} ~ ${rng.end_date}`;
        if (!grouped.has(txt)) grouped.set(txt, []);
        if (mkt) grouped.get(txt).push(mkt);
      }
      const parts = [];
      for (const [txt, mkts] of grouped.entries()) {
        parts.push(mkts.length ? `${mkts.join('/')}: ${txt}` : txt);
      }
      if (parts.length) periodGroup.append(el('span', 'period-range-tag', parts.join(' | ')));
    }
    presetBar.append(presetGroup, periodGroup);
    section.append(presetBar);

    const activeCols = getOrderedCatalogColumns().filter((c) => catalogState.visibleCols.has(c.key));
    const wrap = el('div', 'data-table-wrap erp-table-wrap');
    const table = el('table', 'data-table erp-table');
    const thead = document.createElement('thead');
    const hr = document.createElement('tr');

    const thId = el(
      'th',
      'is-sticky-left has-tip',
      catalogState.catalogGroupByParent ? '父体身份（站点 / 父ASIN / 子体数）' : '商品身份（站点 / ASIN / MSKU）'
    );
    thId.title = '来源：Amazon SP-API（站点 / ASIN / MSKU / FNSKU）+ 领星 ERP（父ASIN / 主图缩略图 / 本地SKU）';
    hr.append(thId);

    activeCols.forEach((col, idx) => {
      const th = document.createElement('th');
      th.dataset.col = col.key;
      th.classList.add('col-grp-' + col.group);
      if (idx === 0 || activeCols[idx - 1].group !== col.group) th.classList.add('col-grp-start');
      if (col.sourceTip) {
        th.classList.add('has-tip');
        th.title = col.sourceTip;
      }
      const dispLabel = formatColLabelForPeriod(col);
      if (col.sortKey) {
        const isSorted = catalogState.catalogSort.key === col.sortKey;
        const arrow = isSorted ? (catalogState.catalogSort.dir === 'asc' ? ' ↑' : ' ↓') : ' ↕';
        const sBtn = el('button', 'sort-btn' + (isSorted ? ' active' : ''), dispLabel + arrow);
        sBtn.type = 'button';
        if (col.sourceTip) sBtn.title = col.sourceTip;
        sBtn.addEventListener('click', () => {
          if (catalogState.catalogSort.key === col.sortKey) {
            catalogState.catalogSort.dir = catalogState.catalogSort.dir === 'desc' ? 'asc' : 'desc';
          } else {
            catalogState.catalogSort.key = col.sortKey;
            catalogState.catalogSort.dir = 'desc';
          }
          host.rerenderIfActive('catalog');
        });
        th.append(sBtn);
      } else {
        th.textContent = dispLabel;
      }
      hr.append(th);
    });

    const thAct = el('th', 'is-sticky-right', '操作');
    thAct.style.textAlign = 'right';
    hr.append(thAct);
    thead.append(hr);
    table.append(thead);

    const tbody = document.createElement('tbody');
    const sortComparator = (a, b) => {
      const k = catalogState.catalogSort.key;
      if (!k) return 0;
      const mult = catalogState.catalogSort.dir === 'asc' ? 1 : -1;
      const va = a[k];
      const vb = b[k];
      if (va == null && vb == null) return 0;
      if (va == null) return 1;
      if (vb == null) return -1;
      return (Number(va) - Number(vb)) * mult;
    };

    const appendChildRow = (item, isChild) => {
      const tr = el('tr', 'project-row' + (isChild ? ' sku-child-row' : ''));
      const tdId = el('td', 'is-sticky-left');
      const idCell = el('div', 'sku-id-cell');
      if (item.image_url) {
        const img = el('img', 'sku-thumb');
        img.src = item.image_url;
        img.alt = '';
        idCell.append(img);
      } else {
        idCell.append(el('div', 'sku-thumb', item.marketplace));
      }

      const idText = el('div', 'sku-id-text');
      const topLine = el('div', 'proj-name');
      topLine.append(el('span', 'tag', item.marketplace));
      if (item.asin && item.storefront_url) {
        const a = el('a', 'asin-link', item.asin);
        a.href = item.storefront_url;
        a.target = '_blank';
        a.rel = 'noopener';
        topLine.append(a);
      } else {
        topLine.append(el('span', 'tabular', item.asin || '—'));
      }
      idText.append(topLine);
      if (!isChild && item.parent_asin) idText.append(el('div', 'proj-sub', '父: ' + item.parent_asin));
      const mskuEl = el('div', 'proj-mcp-code', item.msku + (item.fnsku ? ' · ' + item.fnsku : ''));
      mskuEl.title = mskuEl.textContent;
      idText.append(mskuEl);
      if (item.local_name || item.local_sku) {
        const subText = item.local_name || ('本地: ' + item.local_sku);
        const subEl = el('div', 'proj-sub', subText);
        subEl.title = subText;
        idText.append(subEl);
      }
      idCell.append(idText);
      tdId.append(idCell);
      tr.append(tdId);

      activeCols.forEach((col, idx) => {
        const td = buildCatalogCell(col.key, item);
        td.classList.add('col-grp-' + col.group);
        if (idx === 0 || activeCols[idx - 1].group !== col.group) td.classList.add('col-grp-start');
        tr.append(td);
      });

      const tdAct = el('td', 'is-sticky-right');
      const actWrap = el('div', 'row-actions');
      if (host.canEdit()) {
        const editBtn = el('button', 'btn', '编辑');
        editBtn.type = 'button';
        editBtn.addEventListener('click', () => openSkuDialog(item));
        actWrap.append(editBtn);
      }
      tdAct.append(actWrap);
      tr.append(tdAct);
      tbody.append(tr);
    };

    if (catalogState.catalogGroupByParent) {
      const sortedParents = [...parentGroups];
      if (catalogState.catalogSort.key) sortedParents.sort(sortComparator);

      if (!sortedParents.length) {
        const tr = document.createElement('tr');
        const td = el('td', 'empty-state', '暂无匹配的父体商品数据（管理员可点击右上「同步数据」从 SP-API 与领星拉取）');
        td.colSpan = activeCols.length + 2;
        tr.append(td);
        tbody.append(tr);
      } else {
        for (const pg of sortedParents) {
          const isExpanded = catalogState.expandedParents.has(pg.group_key);
          const tr = el('tr', 'project-row sku-parent-row');
          const toggleParent = () => {
            if (catalogState.expandedParents.has(pg.group_key)) catalogState.expandedParents.delete(pg.group_key);
            else catalogState.expandedParents.add(pg.group_key);
            host.rerenderIfActive('catalog');
          };

          const tdId = el('td', 'is-sticky-left');
          const idCell = el('div', 'sku-id-cell');
          const toggleBtn = el('button', 'parent-toggle-btn', isExpanded ? '▾' : '▸');
          toggleBtn.type = 'button';
          toggleBtn.title = isExpanded ? '收起子体' : '展开子体';
          toggleBtn.setAttribute('aria-expanded', isExpanded ? 'true' : 'false');
          toggleBtn.addEventListener('click', toggleParent);
          idCell.append(toggleBtn);

          if (pg.image_url) {
            const img = el('img', 'sku-thumb');
            img.src = pg.image_url;
            img.alt = '';
            idCell.append(img);
          } else {
            idCell.append(el('div', 'sku-thumb', pg.marketplace));
          }

          const idText = el('div', 'sku-id-text');
          const topLine = el('div', 'proj-name');
          topLine.append(el('span', 'tag', pg.marketplace));
          if (pg.asin && pg.storefront_url) {
            const a = el('a', 'asin-link', pg.asin);
            a.href = pg.storefront_url;
            a.target = '_blank';
            a.rel = 'noopener';
            topLine.append(a);
          } else {
            topLine.append(el('span', 'tabular', pg.asin || '—'));
          }
          topLine.append(el('span', 'tag child-count-badge', `${pg.child_count} 子体`));
          idText.append(topLine);
          const subParts = [pg.product_line, pg.parent_sku].filter(Boolean);
          if (subParts.length) {
            const subEl = el('div', 'proj-sub', subParts.join(' · '));
            subEl.title = subParts.join(' · ');
            idText.append(subEl);
          }
          idCell.append(idText);
          tdId.append(idCell);
          tr.append(tdId);

          activeCols.forEach((col, idx) => {
            const td = buildCatalogCell(col.key, pg);
            td.classList.add('col-grp-' + col.group);
            if (idx === 0 || activeCols[idx - 1].group !== col.group) td.classList.add('col-grp-start');
            tr.append(td);
          });

          const tdAct = el('td', 'is-sticky-right');
          const actWrap = el('div', 'row-actions');
          const expBtn = el('button', 'btn', isExpanded ? '收起' : `展开 (${pg.child_count})`);
          expBtn.type = 'button';
          expBtn.addEventListener('click', toggleParent);
          actWrap.append(expBtn);
          tdAct.append(actWrap);
          tr.append(tdAct);
          tbody.append(tr);

          if (isExpanded) {
            for (const child of pg.children) appendChildRow(child, true);
          }
        }
      }
    } else {
      let items = [...(cat.items || [])];
      if (catalogState.catalogSort.key) items.sort(sortComparator);

      if (!items.length) {
        const tr = document.createElement('tr');
        const td = el('td', 'empty-state', '暂无匹配的 SKU 数据（管理员可点击右上「同步数据」从 SP-API 与领星拉取）');
        td.colSpan = activeCols.length + 2;
        tr.append(td);
        tbody.append(tr);
      } else {
        for (const item of items) appendChildRow(item, false);
      }
    }

    table.append(tbody);
    wrap.append(table);
    section.append(wrap);
    frag.append(section);
    return frag;
  }

  function bindCatalogEvents() {
    const skuDialog = document.getElementById('sku-edit-dialog');
    if (skuDialog) {
      document.getElementById('sku-dialog-cancel')?.addEventListener('click', () => skuDialog.close());
      document.getElementById('sku-edit-form')?.addEventListener('submit', async (e) => {
        e.preventDefault();
        const sku = catalogState.editingSku;
        if (!sku) return;
        const form = e.target;
        const payload = {};
        for (const field of ['lifecycle', 'note']) {
          payload[field] = form.elements[field].value.trim();
        }
        try {
          const res = await fetch(`../api/catalog/skus/${encodeURIComponent(sku.marketplace)}/${encodeURIComponent(sku.msku)}`, {
            method: 'PATCH',
            headers: { 'Content-Type': 'application/json', 'X-Portal-Control': '1' },
            body: JSON.stringify(payload),
          });
          if (res.status === 401) { redirectToLogin(); return; }
          const body = await res.json().catch(() => ({}));
          if (!res.ok) {
            showToast(body.detail || '保存失败');
            return;
          }
          skuDialog.close();
          await Promise.all([fetchCatalog(), host.refreshOverview()]);
        } catch (err) {
          showToast('请求失败：' + (err.message || '网络异常'));
        }
      });
    }

    document.addEventListener('click', () => {
      if (catalogState.colPickerOpen) {
        catalogState.colPickerOpen = false;
        if (host.isActiveView('catalog')) host.rerenderIfActive('catalog');
      }
    });

    setInterval(checkCatalogAutoRefresh, 60000);
    document.addEventListener('visibilitychange', () => {
      if (document.visibilityState === 'visible' && host.isActiveView('catalog')) {
        checkCatalogAutoRefresh();
      }
    });
  }

  window.CatalogView = {
    init(h) {
      host = h;
      catalogState.catalogFilter.marketplace = h.getMarketplace?.() || '';
      h.onMarketplaceChange?.((mkt) => {
        catalogState.catalogFilter.marketplace = mkt;
        fetchCatalog();
      });
      bindCatalogEvents();
      fetchUserPresets();
      fetchCatalog();
    },
    buildView: buildCatalogView,
    onActivate: () => fetchCatalog(),
    fetchCatalog,
    setFilterQuery: (q) => {
      catalogState.catalogFilter = { marketplace: host?.getMarketplace?.() || '', status: '', lifecycle: '', low_stock: false, q: q || '' };
    },
    getData: () => catalogState.catalog,
    getCount: () => catalogState.catalog?.summary?.total ?? 0,
  };
})();
