(() => {
  'use strict';

  let host = null;
  const el = (...args) => (host ? host.el(...args) : document.createElement(args[0]));
  const showToast = (msg) => host?.showToast?.(msg);
  const redirectToLogin = () => host?.redirectToLogin?.();

  const GOAL_ORDER = ['新客获取', '客户保留', '重新吸引', '交叉销售'];

  const GOAL_INFO = {
    '新客获取': {
      desc: '获取并转化对您的品牌感兴趣的客户',
      audiences: {
        '高意向客户': '在过去 60 天内将您的任何商品添加到购物车、愿望清单或保存以供日后购买，但在过去 1 年内未购买的客户',
        '未付款客户': '在过去 90 天内将任何您的品牌商品加入购物车但尚未购买的客户',
        '高潜力的新客户': '在过去的一年内，曾浏览过您的任何商品、品牌店铺或评论，具有较高购买倾向但未曾从您的品牌购买过商品的客户',
      },
    },
    '客户保留': {
      desc: '通过吸引现有客户来提高客户忠诚度和留存率',
      audiences: {
        '近期购买过的客户': '该品牌过去 12 个月内 5% 的客户抽样',
        '复购客户': '过去 12 个月内多次下单购买过该品牌商品的客户',
        '高潜力客户': '近期购买过商品、偶尔购买且消费高于平均水平的客户。为了让买家转化为忠实客户，可以鼓励买家参与营销活动进行购买',
        '高消费客户': '该品牌过去 12 个月内 5% 的高消费客户抽样',
        '品牌粉丝': '品牌关注者已在亚马逊上点击关注该品牌',
        '顶级客户': '这些是近期购买过商品且消费最多的客户。这些客户大多经常购买',
      },
    },
    '重新吸引': {
      desc: '赢回流失的客户',
      audiences: {
        '消费下降的潜在客户': '您品牌的潜在客户群中，预计明年在您的品牌上支出减少的客户',
        '有流失风险的客户': '近期未购买且购买频率不高的消费水平各异的客户。可以通过折扣、促销和其他激励机制吸引风险客户',
        '消费下降的顶级客户': '您品牌的顶级客户群中，预计明年在您的品牌上支出减少的客户',
      },
    },
    '交叉销售': {
      desc: '向互补关联商品买家交叉推荐品牌商品',
      audiences: {
        '互补商品再营销': '向近期浏览或购买过互补关联商品的买家定向推荐指定产品线',
      },
    },
  };

  function getAudienceDesc(goal, audience) {
    if (goal && GOAL_INFO[goal]?.audiences?.[audience]) {
      return GOAL_INFO[goal].audiences[audience];
    }
    for (const g of Object.values(GOAL_INFO)) {
      if (g.audiences?.[audience]) return g.audiences[audience];
    }
    return '';
  }

  const state = {
    tab: 'btp',
    subview: 'campaigns', // 'campaigns' | 'products' | 'analysis' | 'asins'
    marketplace: 'US',
    batch: '',
    goal: '',
    product: '',
    audience: '',
    search: '',
    chartGranularity: 'monthly', // 'monthly' | 'batch'
    chartMode: 'sales', // 'sales' | 'redemptions' | 'views'
    sortKey: 'batch',
    sortDir: 'desc',
    productSortKey: 'sales',
    productSortDir: 'desc',
    asinSearch: '',
    asinSortKey: 'sales',
    asinSortDir: 'desc',
    overview: null,
    loadingOverview: false,
    productSummary: null,
    loadingProducts: false,
    expandedProducts: new Set(),
    asinRanking: null,
    loadingRanking: false,
  };

  function fmtInt(n) {
    if (n === null || n === undefined || Number.isNaN(Number(n))) return '-';
    return Number(n).toLocaleString('en-US');
  }

  function currencySymbol() {
    return state.marketplace === 'UK' ? '£' : '$';
  }

  function fmtMoney(n) {
    if (n === null || n === undefined || Number.isNaN(Number(n))) return '-';
    return currencySymbol() + Number(n).toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  }

  function fmtPct(n, digits = 2) {
    if (n === null || n === undefined || Number.isNaN(Number(n))) return '-';
    return (Number(n) * 100).toFixed(digits) + '%';
  }

  function goalBadgeClass(goal) {
    if (goal === '新客获取') return 'promo-badge promo-badge-goal-acq';
    if (goal === '客户保留') return 'promo-badge promo-badge-goal-ret';
    if (goal === '重新吸引') return 'promo-badge promo-badge-goal-reeng';
    if (goal === '交叉销售') return 'promo-badge promo-badge-goal-cross';
    return 'promo-badge';
  }

  function buildFilterParams(includeAsinSearch = false) {
    const params = new URLSearchParams();
    params.set('marketplace', state.marketplace);
    if (state.batch) params.set('batch', state.batch);
    if (state.goal) params.set('goal', state.goal);
    if (state.product) params.set('product', state.product);
    if (state.audience) params.set('audience', state.audience);
    if (state.search) params.set('search', state.search);
    if (includeAsinSearch && state.asinSearch) params.set('asin_search', state.asinSearch);
    return params.toString();
  }

  async function fetchOverview(force = false) {
    if (state.loadingOverview && !force) return;
    state.loadingOverview = true;
    try {
      const res = await fetch(`../api/promotions/btp/overview?${buildFilterParams()}`, { cache: 'no-store' });
      if (res.status === 401) { redirectToLogin(); return; }
      if (!res.ok) {
        const body = await res.json().catch(() => ({}));
        showToast(body.detail || '加载品牌定制促销数据失败');
        return;
      }
      state.overview = await res.json();
      host?.updateSidebarCounts?.();
      host?.rerenderIfActive?.('promotions');
    } catch (err) {
      showToast('请求失败：' + (err.message || '网络异常'));
    } finally {
      state.loadingOverview = false;
    }
  }

  async function fetchAsinRanking(force = false) {
    if (state.loadingRanking && !force) return;
    state.loadingRanking = true;
    host?.rerenderIfActive?.('promotions');
    try {
      const res = await fetch(`../api/promotions/btp/asin-ranking?${buildFilterParams(true)}`, { cache: 'no-store' });
      if (res.status === 401) { redirectToLogin(); return; }
      if (!res.ok) {
        const body = await res.json().catch(() => ({}));
        showToast(body.detail || '加载 ASIN 排行失败');
        return;
      }
      state.asinRanking = await res.json();
      host?.rerenderIfActive?.('promotions');
    } catch (err) {
      showToast('请求失败：' + (err.message || '网络异常'));
    } finally {
      state.loadingRanking = false;
    }
  }

  async function fetchProductSummary(force = false) {
    if (state.loadingProducts && !force) return;
    state.loadingProducts = true;
    host?.rerenderIfActive?.('promotions');
    try {
      const res = await fetch(`../api/promotions/btp/product-summary?${buildFilterParams()}`, { cache: 'no-store' });
      if (res.status === 401) { redirectToLogin(); return; }
      if (!res.ok) {
        const body = await res.json().catch(() => ({}));
        showToast(body.detail || '加载产品汇总失败');
        return;
      }
      state.productSummary = await res.json();
      host?.rerenderIfActive?.('promotions');
    } catch (err) {
      showToast('请求失败：' + (err.message || '网络异常'));
    } finally {
      state.loadingProducts = false;
    }
  }

  async function reloadData() {
    try {
      const res = await fetch('../api/promotions/btp/reload', { method: 'POST' });
      if (res.status === 401) { redirectToLogin(); return; }
      await fetchOverview(true);
      if (state.subview === 'products') await fetchProductSummary(true);
      else state.productSummary = null;
      if (state.subview === 'asins') await fetchAsinRanking(true);
      else state.asinRanking = null;
      showToast('已重新加载最新品牌定制促销数据');
    } catch (err) {
      showToast('刷新失败：' + (err.message || '网络异常'));
    }
  }

  function applyFilterAndReload() {
    fetchOverview(true);
    if (state.subview === 'products') fetchProductSummary(true);
    else state.productSummary = null;
    if (state.subview === 'asins') fetchAsinRanking(true);
    else state.asinRanking = null;
  }

  function ensureAsinDialog() {
    let dlg = document.getElementById('promo-asin-dialog');
    if (dlg) return dlg;
    dlg = document.createElement('dialog');
    dlg.id = 'promo-asin-dialog';
    dlg.className = 'promo-dialog';
    dlg.innerHTML = `
      <div class="promo-dialog-head">
        <div>
          <div class="promo-dialog-title" id="promo-dialog-title">ASIN 明细</div>
          <div class="promo-dialog-sub" id="promo-dialog-sub"></div>
        </div>
        <button type="button" class="btn" id="promo-dialog-close">关闭</button>
      </div>
      <div class="promo-dialog-body" id="promo-dialog-body"></div>
    `;
    document.body.append(dlg);
    dlg.querySelector('#promo-dialog-close').addEventListener('click', () => dlg.close());
    dlg.addEventListener('click', (e) => {
      if (e.target === dlg) dlg.close();
    });
    return dlg;
  }

  async function openAsinDetail(row) {
    const dlg = ensureAsinDialog();
    const titleEl = dlg.querySelector('#promo-dialog-title');
    const subEl = dlg.querySelector('#promo-dialog-sub');
    const bodyEl = dlg.querySelector('#promo-dialog-body');
    titleEl.textContent = row.name || 'ASIN 明细';
    subEl.textContent = `文件夹: ${row.folder} · 报告: ${row.asin_report || '-'}`;
    bodyEl.replaceChildren(el('div', 'empty-state', '正在加载 ASIN 报告明细…'));
    if (!dlg.open) dlg.showModal();

    try {
      const qs = new URLSearchParams({ folder: row.folder, report: row.asin_report, marketplace: state.marketplace });
      const res = await fetch(`../api/promotions/btp/asin-detail?${qs.toString()}`, { cache: 'no-store' });
      if (res.status === 401) { dlg.close(); redirectToLogin(); return; }
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        bodyEl.replaceChildren(el('div', 'empty-state', data.detail || '加载失败'));
        return;
      }
      const tot = data.totals || {};
      subEl.textContent = `文件夹 ${data.folder} · ${tot.asin_count || 0} 个 ASIN · 浏览 ${fmtInt(tot.views)} · 兑换 ${fmtInt(tot.redemptions)} · 销售 ${fmtMoney(tot.sales)} · 花费 ${fmtMoney(tot.spend)}`;
      const wrap = el('div', 'promo-table-wrap');
      const table = el('table', 'promo-table');
      const thead = document.createElement('thead');
      const hr = document.createElement('tr');
      for (const [label, isNum] of [['ASIN', false], ['SKU', false], ['品名', false], ['浏览量', true], ['兑换次数', true], ['转化率', true], ['销售额', true], ['已用金额', true], ['客单价', true]]) {
        const th = el('th', isNum ? 'is-num' : '', label);
        hr.append(th);
      }
      thead.append(hr);
      table.append(thead);

      const tbody = document.createElement('tbody');
      if (!(data.asins || []).length) {
        const tr = document.createElement('tr');
        const td = el('td', 'empty-state', '该报告中暂无 ASIN 记录');
        td.colSpan = 9;
        tr.append(td);
        tbody.append(tr);
      } else {
        for (const item of data.asins) {
          const tr = document.createElement('tr');
          const tdAsin = el('td', '', item.asin);
          tdAsin.style.fontWeight = '600';
          const tdSku = el('td', '', item.sku || '-');
          const tdLocalName = el('td', 'promo-asin-title', item.local_name || '-');
          tdLocalName.title = item.local_name || item.asin_name || '';
          tr.append(
            tdAsin,
            tdSku,
            tdLocalName,
            el('td', 'is-num', fmtInt(item.views)),
            el('td', 'is-num', fmtInt(item.redemptions)),
            el('td', 'is-num', fmtPct(item.cvr)),
            el('td', 'is-num', fmtMoney(item.sales)),
            el('td', 'is-num', fmtMoney(item.spend)),
            el('td', 'is-num', fmtMoney(item.aov)),
          );
          tbody.append(tr);
        }
      }
      table.append(tbody);
      wrap.append(table);
      bodyEl.replaceChildren(wrap);
    } catch (err) {
      bodyEl.replaceChildren(el('div', 'empty-state', '加载异常：' + (err.message || '网络错误')));
    }
  }

  function buildToolbar(ov) {
    const card = el('section', 'promo-card promo-toolbar');
    const left = el('div', 'promo-toolbar-group');

    // Batch select
    const batchSel = el('select', 'promo-select');
    batchSel.setAttribute('aria-label', '筛选批次');
    batchSel.append(new Option('全部批次', ''));
    for (const b of (ov?.filters?.batches || [])) {
      const label = `第 ${b.batch} 批 (${b.folder || '-'} · ${b.count}条)`;
      const opt = new Option(label, String(b.batch));
      batchSel.append(opt);
    }
    batchSel.value = state.batch;
    batchSel.addEventListener('change', () => { state.batch = batchSel.value; applyFilterAndReload(); });
    left.append(batchSel);

    // Goal select
    const goalSel = el('select', 'promo-select');
    goalSel.setAttribute('aria-label', '筛选目标');
    goalSel.append(new Option('全部目标', ''));
    for (const g of (ov?.filters?.goals || [])) goalSel.append(new Option(g, g));
    goalSel.value = state.goal;
    goalSel.addEventListener('change', () => { state.goal = goalSel.value; applyFilterAndReload(); });
    left.append(goalSel);

    // Product select
    const prodSel = el('select', 'promo-select');
    prodSel.setAttribute('aria-label', '筛选商品');
    prodSel.append(new Option('全部商品', ''));
    for (const p of (ov?.filters?.products || [])) prodSel.append(new Option(p, p));
    prodSel.value = state.product;
    prodSel.addEventListener('change', () => { state.product = prodSel.value; applyFilterAndReload(); });
    left.append(prodSel);

    // Audience select
    const audSel = el('select', 'promo-select');
    audSel.setAttribute('aria-label', '筛选受众');
    audSel.append(new Option('全部受众', ''));
    for (const a of (ov?.filters?.audiences || [])) audSel.append(new Option(a, a));
    audSel.value = state.audience;
    audSel.addEventListener('change', () => { state.audience = audSel.value; applyFilterAndReload(); });
    left.append(audSel);

    // Search
    const searchInput = el('input', 'promo-input');
    searchInput.type = 'search';
    searchInput.placeholder = '搜索活动名 / 追踪编码…';
    searchInput.value = state.search;
    let timer = null;
    searchInput.addEventListener('input', () => {
      state.search = searchInput.value.trim();
      clearTimeout(timer);
      timer = setTimeout(() => applyFilterAndReload(), 220);
    });
    left.append(searchInput);

    const right = el('div', 'promo-toolbar-group');
    if (state.batch || state.goal || state.product || state.audience || state.search) {
      const resetBtn = el('button', 'btn', '重置筛选');
      resetBtn.type = 'button';
      resetBtn.addEventListener('click', () => {
        state.batch = '';
        state.goal = '';
        state.product = '';
        state.audience = '';
        state.search = '';
        applyFilterAndReload();
      });
      right.append(resetBtn);
    }

    const reloadBtn = el('button', 'btn btn-solid', '刷新数据');
    reloadBtn.type = 'button';
    reloadBtn.addEventListener('click', reloadData);
    right.append(reloadBtn);

    card.append(left, right);
    return card;
  }

  function buildKpiGrid(ov) {
    const s = ov?.summary || {};
    const grid = el('section', 'promo-kpi-grid');
    const items = [
      { label: '总销售额', val: fmtMoney(s.sales), sub: `共 ${fmtInt(s.count)} 个活动 · ${fmtInt(s.batch_count)} 批次` },
      { label: '总已用金额 (折扣)', val: fmtMoney(s.spend), sub: `实际折扣率 ${fmtPct(s.spend_rate)}` },
      { label: '总兑换次数', val: fmtInt(s.redemptions), sub: `应用 ${fmtInt(s.applies)} · 应用→兑换 ${fmtPct(s.apply_to_redeem, 1)}` },
      { label: '总浏览量', val: fmtInt(s.views), sub: `已归档 CSV ${fmtInt(s.csv_count)} / ${fmtInt(s.count)}` },
      { label: '加权转化率', val: fmtPct(s.cvr), sub: '兑换次数 / 浏览量' },
      { label: '平均客单价', val: fmtMoney(s.aov), sub: '销售额 / 兑换次数' },
    ];
    for (const it of items) {
      const box = el('div', 'promo-kpi-box');
      box.append(
        el('div', 'promo-kpi-label', it.label),
        el('div', 'promo-kpi-value', it.val),
        el('div', 'promo-kpi-sub', it.sub)
      );
      grid.append(box);
    }
    return grid;
  }

  function buildBatchTrendCard(ov) {
    const isMonthly = state.chartGranularity === 'monthly';
    const trend = isMonthly ? (ov?.monthly_trend || []) : (ov?.batch_trend || []);
    const card = el('section', 'promo-card');

    const head = el('div', 'promo-chart-head');
    const titleWrap = el('div');
    titleWrap.append(
      el('div', 'promo-chart-title', isMonthly ? '月度趋势对比（多月批次按月均分 · 点击柱状图筛选）' : '各批次趋势对比（点击柱状图筛选批次）'),
      el('div', 'promo-chart-sub', ov?.meta?.updated_at ? `数据源更新时间：${ov.meta.updated_at}` : '')
    );

    const controls = el('div', 'promo-chart-controls');
    const granBox = el('div', 'promo-segmented');
    for (const [key, label] of [['monthly', '按月均分'], ['batch', '按批次']]) {
      const btn = el('button', 'promo-seg-btn' + (state.chartGranularity === key ? ' is-active' : ''), label);
      btn.type = 'button';
      btn.addEventListener('click', () => { state.chartGranularity = key; host?.rerenderIfActive?.('promotions'); });
      granBox.append(btn);
    }

    const modeBox = el('div', 'promo-segmented');
    for (const [key, label] of [['sales', '销售额 & 花费'], ['engagement', '浏览量 · 兑换 · 转化率']]) {
      const btn = el('button', 'promo-seg-btn' + (state.chartMode === key ? ' is-active' : ''), label);
      btn.type = 'button';
      btn.addEventListener('click', () => { state.chartMode = key; host?.rerenderIfActive?.('promotions'); });
      modeBox.append(btn);
    }
    controls.append(granBox, modeBox);
    head.append(titleWrap, controls);
    card.append(head);

    if (!trend.length) {
      card.append(el('div', 'empty-state', '暂无趋势数据'));
      return card;
    }

    const isSalesMode = state.chartMode === 'sales';
    const legend = el('div', 'promo-chart-legend');
    legend.style.marginBottom = '8px';
    const legendItems = isSalesMode
      ? [['#22c55e', '销售额'], ['#f97316', '已用金额 (折扣)']]
      : [['#60a5fa', '上图左轴 · 浏览量'], ['#f59e0b', '上图右轴 · 转化率'], ['#22c55e', '下图 · 兑换次数']];
    for (const [color, text] of legendItems) {
      const item = el('span');
      const dot = el('span', 'promo-legend-dot');
      dot.style.background = color;
      item.append(dot, document.createTextNode(text));
      legend.append(item);
    }
    card.append(legend);

    const svgNS = 'http://www.w3.org/2000/svg';
    const bodyW = document.getElementById('content-body')?.clientWidth || window.innerWidth || 1280;
    const W = Math.max(920, Math.round(bodyW - 68));
    const H = isSalesMode ? 360 : 440;
    const padL = 62;
    const padR = isSalesMode ? 24 : 54;
    const plotW = W - padL - padR;

    const wrap = el('div', 'promo-svg-wrap');
    const svg = document.createElementNS(svgNS, 'svg');
    svg.setAttribute('viewBox', `0 0 ${W} ${H}`);
    svg.setAttribute('class', 'promo-svg');
    svg.style.height = `${H}px`;

    const tooltip = el('div', 'promo-tooltip');
    tooltip.hidden = true;

    function showTip(evt, d) {
      const bText = isMonthly
        ? (d.source_batches || []).map((b) => `第${b}批`).join(', ') + (d.is_split ? ` (${d.split_months}个月均分)` : '')
        : `${d.folder || '-'}`;
      const headText = isMonthly ? `${d.month} · ${bText}` : `第 ${d.batch} 批 (${bText})`;
      tooltip.replaceChildren();
      tooltip.append(
        el('div', 'promo-tooltip-head', headText),
        el('div', 'promo-tooltip-date', d.date_range || '')
      );
      const rows = [
        ['#22c55e', '销售额', fmtMoney(d.sales)],
        ['#f97316', '已用金额', fmtMoney(d.spend)],
        ['#60a5fa', '浏览量', fmtInt(d.views)],
        ['#22c55e', '兑换次数', fmtInt(d.redemptions)],
        ['#f59e0b', '转化率', fmtPct(d.cvr)],
      ];
      for (const [col, label, val] of rows) {
        const r = el('div', 'promo-tooltip-row');
        const lbl = el('span', 'promo-tooltip-lbl');
        const dot = el('span', 'promo-legend-dot');
        dot.style.background = col;
        dot.style.marginRight = '0';
        lbl.append(dot, document.createTextNode(label));
        const vEl = el('strong', '', val);
        r.append(lbl, vEl);
        tooltip.append(r);
      }
      tooltip.hidden = false;
      const rect = wrap.getBoundingClientRect();
      const relX = evt.clientX - rect.left + wrap.scrollLeft;
      const relY = evt.clientY - rect.top;
      const tipW = tooltip.offsetWidth || 220;
      const tipH = tooltip.offsetHeight || 150;
      const left = relX + 16 + tipW > wrap.clientWidth + wrap.scrollLeft ? Math.max(8, relX - tipW - 14) : relX + 14;
      const top = Math.max(8, Math.min(H - tipH - 8, relY - tipH / 2));
      tooltip.style.left = `${Math.round(left)}px`;
      tooltip.style.top = `${Math.round(top)}px`;
    }

    function hideTip() {
      tooltip.hidden = true;
    }

    function addGrid(yStart, height, maxV, ticks, formatFn, rightMaxV = null, rightFmt = null) {
      for (let i = 0; i <= ticks; i++) {
        const y = yStart + (height * i) / ticks;
        const line = document.createElementNS(svgNS, 'line');
        line.setAttribute('x1', String(padL));
        line.setAttribute('x2', String(W - padR));
        line.setAttribute('y1', String(y));
        line.setAttribute('y2', String(y));
        line.setAttribute('stroke', 'currentColor');
        line.setAttribute('stroke-opacity', i === ticks ? '0.24' : '0.12');
        svg.append(line);

        const val = maxV * (1 - i / ticks);
        const lbl = document.createElementNS(svgNS, 'text');
        lbl.setAttribute('x', String(padL - 8));
        lbl.setAttribute('y', String(y + 4));
        lbl.setAttribute('text-anchor', 'end');
        lbl.setAttribute('font-size', '11.5');
        lbl.setAttribute('fill', 'currentColor');
        lbl.setAttribute('opacity', '0.65');
        lbl.textContent = formatFn(val);
        svg.append(lbl);

        if (rightMaxV !== null && rightFmt) {
          const rVal = rightMaxV * (1 - i / ticks);
          const rLbl = document.createElementNS(svgNS, 'text');
          rLbl.setAttribute('x', String(W - padR + 8));
          rLbl.setAttribute('y', String(y + 4));
          rLbl.setAttribute('text-anchor', 'start');
          rLbl.setAttribute('font-size', '11.5');
          rLbl.setAttribute('fill', '#f59e0b');
          rLbl.setAttribute('opacity', '0.9');
          rLbl.textContent = rightFmt(rVal);
          svg.append(rLbl);
        }
      }
    }

    const slotW = plotW / trend.length;
    const barW = Math.min(44, Math.max(16, slotW * 0.56));

    if (isSalesMode) {
      const padT = 24;
      const plotH = H - padT - 48;
      const maxSales = Math.max(1, ...trend.map((d) => d.sales));
      addGrid(padT, plotH, maxSales, 4, (v) => currencySymbol() + Math.round(v).toLocaleString());

      trend.forEach((d, idx) => {
        const cx = padL + slotW * (idx + 0.5);
        const barH = Math.max(2, (d.sales / maxSales) * plotH);
        const y = padT + plotH - barH;
        const targetBatch = isMonthly ? (d.source_batches?.[0] ?? '') : d.batch;
        const isSelected = Boolean(state.batch) && (isMonthly ? (d.source_batches || []).map(String).includes(state.batch) : String(d.batch) === state.batch);

        const g = document.createElementNS(svgNS, 'g');
        g.setAttribute('class', 'promo-bar-hit');

        const hoverBg = document.createElementNS(svgNS, 'rect');
        hoverBg.setAttribute('class', 'promo-col-hover');
        hoverBg.setAttribute('x', String(padL + slotW * idx));
        hoverBg.setAttribute('y', String(padT));
        hoverBg.setAttribute('width', String(slotW));
        hoverBg.setAttribute('height', String(plotH));
        hoverBg.setAttribute('rx', '4');
        g.append(hoverBg);

        const rect = document.createElementNS(svgNS, 'rect');
        rect.setAttribute('x', String(cx - barW / 2));
        rect.setAttribute('y', String(y));
        rect.setAttribute('width', String(barW));
        rect.setAttribute('height', String(barH));
        rect.setAttribute('rx', '4');
        rect.setAttribute('fill', isSelected ? '#f59e0b' : '#22c55e');
        rect.setAttribute('opacity', state.batch && !isSelected ? '0.42' : '0.9');
        g.append(rect);

        if (d.spend > 0) {
          const spendH = Math.max(2, (d.spend / maxSales) * plotH);
          const sRect = document.createElementNS(svgNS, 'rect');
          sRect.setAttribute('x', String(cx - barW / 2));
          sRect.setAttribute('y', String(padT + plotH - spendH));
          sRect.setAttribute('width', String(barW));
          sRect.setAttribute('height', String(spendH));
          sRect.setAttribute('rx', '2');
          sRect.setAttribute('fill', '#f97316');
          sRect.setAttribute('opacity', '0.88');
          g.append(sRect);
        }

        const valTxt = document.createElementNS(svgNS, 'text');
        valTxt.setAttribute('x', String(cx));
        valTxt.setAttribute('y', String(Math.max(14, y - 5)));
        valTxt.setAttribute('text-anchor', 'middle');
        valTxt.setAttribute('font-size', '11.5');
        valTxt.setAttribute('font-weight', '600');
        valTxt.setAttribute('fill', 'currentColor');
        valTxt.setAttribute('opacity', '0.88');
        valTxt.textContent = d.sales >= 1000 ? currencySymbol() + (d.sales / 1000).toFixed(1) + 'k' : currencySymbol() + Math.round(d.sales);
        g.append(valTxt);

        const x1 = document.createElementNS(svgNS, 'text');
        x1.setAttribute('x', String(cx));
        x1.setAttribute('y', String(H - 25));
        x1.setAttribute('text-anchor', 'middle');
        x1.setAttribute('font-size', '12');
        x1.setAttribute('font-weight', isSelected ? '700' : '600');
        x1.setAttribute('fill', 'currentColor');
        x1.textContent = isMonthly ? d.label : `B${d.batch}`;
        g.append(x1);

        const x2 = document.createElementNS(svgNS, 'text');
        x2.setAttribute('x', String(cx));
        x2.setAttribute('y', String(H - 9));
        x2.setAttribute('text-anchor', 'middle');
        x2.setAttribute('font-size', '10.5');
        x2.setAttribute('fill', 'currentColor');
        x2.setAttribute('opacity', '0.55');
        x2.textContent = isMonthly
          ? ((d.source_batches || []).map((b) => `B${b}`).join('+') + (d.is_split ? `/${d.split_months}` : ''))
          : (d.folder || '');
        g.append(x2);

        g.addEventListener('mouseenter', (e) => showTip(e, d));
        g.addEventListener('mousemove', (e) => showTip(e, d));
        g.addEventListener('mouseleave', hideTip);
        g.addEventListener('click', () => {
          if (!targetBatch) return;
          state.batch = String(targetBatch) === state.batch ? '' : String(targetBatch);
          applyFilterAndReload();
        });
        svg.append(g);
      });
    } else {
      // 2-tier synchronized layout: Top = 浏览量 (bars) + 转化率 (line); Bottom = 兑换次数 (bars)
      const topY = 26;
      const topH = 200;
      const botY = 258;
      const botH = 128;

      const maxViews = Math.max(1, ...trend.map((d) => d.views));
      const maxCvr = Math.max(0.02, ...trend.map((d) => d.cvr || 0));
      const maxRed = Math.max(1, ...trend.map((d) => d.redemptions));

      addGrid(topY, topH, maxViews, 4, (v) => Math.round(v).toLocaleString(), maxCvr, (c) => (c * 100).toFixed(1) + '%');
      addGrid(botY, botH, maxRed, 3, (v) => Math.round(v).toLocaleString());

      // Tier titles
      const tTopLbl = document.createElementNS(svgNS, 'text');
      tTopLbl.setAttribute('x', String(padL + 4));
      tTopLbl.setAttribute('y', String(topY - 8));
      tTopLbl.setAttribute('font-size', '11');
      tTopLbl.setAttribute('font-weight', '600');
      tTopLbl.setAttribute('fill', 'currentColor');
      tTopLbl.setAttribute('opacity', '0.65');
      tTopLbl.textContent = '浏览量 & 转化率';
      svg.append(tTopLbl);

      const tBotLbl = document.createElementNS(svgNS, 'text');
      tBotLbl.setAttribute('x', String(padL + 4));
      tBotLbl.setAttribute('y', String(botY - 8));
      tBotLbl.setAttribute('font-size', '11');
      tBotLbl.setAttribute('font-weight', '600');
      tBotLbl.setAttribute('fill', '#22c55e');
      tBotLbl.textContent = '兑换次数';
      svg.append(tBotLbl);

      const cvrPoints = [];

      trend.forEach((d, idx) => {
        const cx = padL + slotW * (idx + 0.5);
        const targetBatch = isMonthly ? (d.source_batches?.[0] ?? '') : d.batch;
        const isSelected = Boolean(state.batch) && (isMonthly ? (d.source_batches || []).map(String).includes(state.batch) : String(d.batch) === state.batch);

        const g = document.createElementNS(svgNS, 'g');
        g.setAttribute('class', 'promo-bar-hit');

        const hoverBg = document.createElementNS(svgNS, 'rect');
        hoverBg.setAttribute('class', 'promo-col-hover');
        hoverBg.setAttribute('x', String(padL + slotW * idx));
        hoverBg.setAttribute('y', String(topY));
        hoverBg.setAttribute('width', String(slotW));
        hoverBg.setAttribute('height', String(botY + botH - topY));
        hoverBg.setAttribute('rx', '4');
        g.append(hoverBg);

        // Top: Views bar
        const vBarH = Math.max(2, (d.views / maxViews) * topH);
        const vRect = document.createElementNS(svgNS, 'rect');
        vRect.setAttribute('x', String(cx - barW / 2));
        vRect.setAttribute('y', String(topY + topH - vBarH));
        vRect.setAttribute('width', String(barW));
        vRect.setAttribute('height', String(vBarH));
        vRect.setAttribute('rx', '4');
        vRect.setAttribute('fill', isSelected ? '#f59e0b' : '#60a5fa');
        vRect.setAttribute('opacity', state.batch && !isSelected ? '0.25' : '0.45');
        g.append(vRect);

        // Bottom: Redemptions bar
        const rBarH = Math.max(2, (d.redemptions / maxRed) * botH);
        const rY = botY + botH - rBarH;
        const rRect = document.createElementNS(svgNS, 'rect');
        rRect.setAttribute('x', String(cx - barW / 2));
        rRect.setAttribute('y', String(rY));
        rRect.setAttribute('width', String(barW));
        rRect.setAttribute('height', String(rBarH));
        rRect.setAttribute('rx', '4');
        rRect.setAttribute('fill', isSelected ? '#f59e0b' : '#22c55e');
        rRect.setAttribute('opacity', state.batch && !isSelected ? '0.42' : '0.9');
        g.append(rRect);

        const rTxt = document.createElementNS(svgNS, 'text');
        rTxt.setAttribute('x', String(cx));
        rTxt.setAttribute('y', String(Math.max(botY + 12, rY - 5)));
        rTxt.setAttribute('text-anchor', 'middle');
        rTxt.setAttribute('font-size', '11');
        rTxt.setAttribute('font-weight', '600');
        rTxt.setAttribute('fill', 'currentColor');
        rTxt.setAttribute('opacity', '0.88');
        rTxt.textContent = String(d.redemptions);
        g.append(rTxt);

        // Shared X-axis
        const x1 = document.createElementNS(svgNS, 'text');
        x1.setAttribute('x', String(cx));
        x1.setAttribute('y', String(H - 25));
        x1.setAttribute('text-anchor', 'middle');
        x1.setAttribute('font-size', '12');
        x1.setAttribute('font-weight', isSelected ? '700' : '600');
        x1.setAttribute('fill', 'currentColor');
        x1.textContent = isMonthly ? d.label : `B${d.batch}`;
        g.append(x1);

        const x2 = document.createElementNS(svgNS, 'text');
        x2.setAttribute('x', String(cx));
        x2.setAttribute('y', String(H - 9));
        x2.setAttribute('text-anchor', 'middle');
        x2.setAttribute('font-size', '10.5');
        x2.setAttribute('fill', 'currentColor');
        x2.setAttribute('opacity', '0.55');
        x2.textContent = isMonthly
          ? ((d.source_batches || []).map((b) => `B${b}`).join('+') + (d.is_split ? `/${d.split_months}` : ''))
          : (d.folder || '');
        g.append(x2);

        const cy = topY + topH - ((d.cvr || 0) / maxCvr) * topH;
        cvrPoints.push({ cx, cy, cvr: d.cvr || 0 });

        g.addEventListener('mouseenter', (e) => showTip(e, d));
        g.addEventListener('mousemove', (e) => showTip(e, d));
        g.addEventListener('mouseleave', hideTip);
        g.addEventListener('click', () => {
          if (!targetBatch) return;
          state.batch = String(targetBatch) === state.batch ? '' : String(targetBatch);
          applyFilterAndReload();
        });
        svg.append(g);
      });

      if (cvrPoints.length) {
        const poly = document.createElementNS(svgNS, 'polyline');
        poly.setAttribute('fill', 'none');
        poly.setAttribute('stroke', '#f59e0b');
        poly.setAttribute('stroke-width', '2.5');
        poly.setAttribute('stroke-linejoin', 'round');
        poly.setAttribute('points', cvrPoints.map((p) => `${p.cx},${p.cy}`).join(' '));
        poly.setAttribute('pointer-events', 'none');
        svg.append(poly);

        for (const p of cvrPoints) {
          const dot = document.createElementNS(svgNS, 'circle');
          dot.setAttribute('cx', String(p.cx));
          dot.setAttribute('cy', String(p.cy));
          dot.setAttribute('r', '4');
          dot.setAttribute('fill', '#f59e0b');
          dot.setAttribute('stroke', 'var(--panel)');
          dot.setAttribute('stroke-width', '1.8');
          dot.setAttribute('pointer-events', 'none');
          svg.append(dot);

          const cLbl = document.createElementNS(svgNS, 'text');
          cLbl.setAttribute('x', String(p.cx));
          cLbl.setAttribute('y', String(Math.max(topY + 12, p.cy - 8)));
          cLbl.setAttribute('text-anchor', 'middle');
          cLbl.setAttribute('font-size', '11');
          cLbl.setAttribute('font-weight', '600');
          cLbl.setAttribute('fill', '#f59e0b');
          cLbl.setAttribute('pointer-events', 'none');
          cLbl.textContent = (p.cvr * 100).toFixed(1) + '%';
          svg.append(cLbl);
        }
      }
    }

    wrap.append(svg, tooltip);
    card.append(wrap);
    return card;
  }

  function sortList(list, key, dir) {
    const mult = dir === 'asc' ? 1 : -1;
    return [...list].sort((a, b) => {
      const va = a[key];
      const vb = b[key];
      if (va === null || va === undefined) return 1;
      if (vb === null || vb === undefined) return -1;
      if (typeof va === 'number' && typeof vb === 'number') return (va - vb) * mult;
      return String(va).localeCompare(String(vb), 'zh-CN') * mult;
    });
  }

  function buildCampaignsTable(ov) {
    const card = el('section', 'promo-card');
    const rows = sortList(ov?.rows || [], state.sortKey, state.sortDir);
    const wrap = el('div', 'promo-table-wrap');
    const table = el('table', 'promo-table');
    const thead = document.createElement('thead');
    const hr = document.createElement('tr');

    const cols = [
      { key: 'batch', label: '批次', num: false },
      { key: 'goal', label: '目标', num: false },
      { key: 'product', label: '商品', num: false },
      { key: 'audience', label: '受众群体', num: false },
      { key: 'name', label: '促销活动名称', num: false },
      { key: 'date_range', label: '促销日期', num: false },
      { key: 'discount', label: '折扣', num: true },
      { key: 'views', label: '浏览量', num: true },
      { key: 'applies', label: '应用', num: true },
      { key: 'redemptions', label: '兑换', num: true },
      { key: 'cvr', label: '转化率', num: true },
      { key: 'sales', label: '销售额', num: true },
      { key: 'spend', label: '已用金额', num: true },
      { key: 'aov', label: '客单价', num: true },
      { key: null, label: '操作', num: true },
    ];

    for (const c of cols) {
      const th = el('th', (c.num ? 'is-num ' : '') + (c.key ? 'is-sortable' : ''), c.label + (state.sortKey === c.key ? (state.sortDir === 'asc' ? ' ↑' : ' ↓') : ''));
      if (c.key) {
        th.addEventListener('click', () => {
          if (state.sortKey === c.key) state.sortDir = state.sortDir === 'asc' ? 'desc' : 'asc';
          else { state.sortKey = c.key; state.sortDir = 'desc'; }
          host?.rerenderIfActive?.('promotions');
        });
      }
      hr.append(th);
    }
    thead.append(hr);
    table.append(thead);

    const tbody = document.createElement('tbody');
    if (!rows.length) {
      const tr = document.createElement('tr');
      const td = el('td', 'empty-state', '当前筛选条件下无品牌定制促销记录');
      td.colSpan = cols.length;
      tr.append(td);
      tbody.append(tr);
    } else {
      for (const r of rows) {
        const tr = document.createElement('tr');
        const tdGoal = document.createElement('td');
        tdGoal.append(el('span', goalBadgeClass(r.goal), r.goal || '-'));
        const tdName = el('td', 'promo-name-cell', r.name);
        tdName.title = `${r.name}\n追踪编码: ${r.tracking_id || '-'}\n使用者: ${r.audience_detail || '-'}`;
        const tdAction = el('td', 'is-num');
        if (r.has_csv) {
          const btn = el('button', 'btn', 'ASIN 明细');
          btn.type = 'button';
          btn.addEventListener('click', () => openAsinDetail(r));
          tdAction.append(btn);
        } else {
          tdAction.append(el('span', 'promo-meta-line', '无报告'));
        }
        const tdAud = el('td', '', r.audience || '-');
        const audDesc = getAudienceDesc(r.goal, r.audience);
        if (audDesc) tdAud.title = audDesc;
        tr.append(
          el('td', '', `第 ${r.batch} 批`),
          tdGoal,
          el('td', '', r.product || '-'),
          tdAud,
          tdName,
          el('td', '', r.date_range || '-'),
          el('td', 'is-num', fmtPct(r.discount, 0)),
          el('td', 'is-num', fmtInt(r.views)),
          el('td', 'is-num', fmtInt(r.applies)),
          el('td', 'is-num', fmtInt(r.redemptions)),
          el('td', 'is-num', fmtPct(r.cvr)),
          el('td', 'is-num', fmtMoney(r.sales)),
          el('td', 'is-num', fmtMoney(r.spend)),
          el('td', 'is-num', fmtMoney(r.aov)),
          tdAction
        );
        tbody.append(tr);
      }
    }
    table.append(tbody);
    wrap.append(table);
    card.append(wrap);
    return card;
  }

  function buildProductSummaryView() {
    const card = el('section', 'promo-card');
    const head = el('div', 'promo-chart-head');
    const tot = state.productSummary?.totals || {};
    const titleWrap = el('div');
    titleWrap.append(
      el('div', 'promo-chart-title', '按产品线汇总（点击行可展开查看各 ASIN 明细）'),
      el('div', 'promo-chart-sub', state.loadingProducts ? '正在汇总各产品线数据…' : `已聚合 ${fmtInt(tot.promo_csv_count)} 份 CSV · 共 ${fmtInt(tot.product_count)} 条产品线 · 总销售额 ${fmtMoney(tot.sales)} · 总花费 ${fmtMoney(tot.spend)}`)
    );

    const list = sortList(state.productSummary?.products || [], state.productSortKey, state.productSortDir);
    const controls = el('div', 'promo-chart-controls');
    if (list.length) {
      const allExpanded = list.every((it) => state.expandedProducts.has(it.product_line));
      const toggleAllBtn = el('button', 'btn', allExpanded ? '全部收起' : '全部展开');
      toggleAllBtn.type = 'button';
      toggleAllBtn.addEventListener('click', () => {
        if (allExpanded) state.expandedProducts.clear();
        else list.forEach((it) => state.expandedProducts.add(it.product_line));
        host?.rerenderIfActive?.('promotions');
      });
      controls.append(toggleAllBtn);
    }

    head.append(titleWrap, controls);
    card.append(head);

    if (state.loadingProducts && !state.productSummary) {
      card.append(el('div', 'empty-state', '正在汇总各产品线数据…'));
      return card;
    }

    const wrap = el('div', 'promo-table-wrap');
    const table = el('table', 'promo-table');
    const thead = document.createElement('thead');
    const hr = document.createElement('tr');
    const cols = [
      { key: 'product_line', label: '产品线 / ASIN', num: false },
      { key: null, label: 'SKU', num: false },
      { key: null, label: '品名', num: false },
      { key: 'asin_count', label: 'ASIN 数', num: true },
      { key: 'promo_count', label: '参与活动数', num: true },
      { key: 'views', label: '浏览量', num: true },
      { key: 'redemptions', label: '兑换次数', num: true },
      { key: 'cvr', label: '转化率', num: true },
      { key: 'sales', label: '销售额', num: true },
      { key: 'sales_share', label: '销售占比', num: true },
      { key: 'spend', label: '已用金额', num: true },
      { key: 'spend_rate', label: '实际折扣率', num: true },
      { key: 'aov', label: '客单价', num: true },
    ];
    for (const c of cols) {
      const th = el('th', (c.num ? 'is-num ' : '') + (c.key ? 'is-sortable' : ''), c.label + (state.productSortKey === c.key ? (state.productSortDir === 'asc' ? ' ↑' : ' ↓') : ''));
      if (c.key) {
        th.addEventListener('click', () => {
          if (state.productSortKey === c.key) state.productSortDir = state.productSortDir === 'asc' ? 'desc' : 'asc';
          else { state.productSortKey = c.key; state.productSortDir = 'desc'; }
          host?.rerenderIfActive?.('promotions');
        });
      }
      hr.append(th);
    }
    thead.append(hr);
    table.append(thead);

    const tbody = document.createElement('tbody');
    if (!list.length) {
      const tr = document.createElement('tr');
      const td = el('td', 'empty-state', '当前条件下暂无产品线汇总数据');
      td.colSpan = cols.length;
      tr.append(td);
      tbody.append(tr);
    } else {
      for (const item of list) {
        const isExpanded = state.expandedProducts.has(item.product_line);
        const tr = document.createElement('tr');
        tr.className = 'promo-expand-row';
        tr.addEventListener('click', () => {
          if (state.expandedProducts.has(item.product_line)) state.expandedProducts.delete(item.product_line);
          else state.expandedProducts.add(item.product_line);
          host?.rerenderIfActive?.('promotions');
        });

        const tdLine = el('td');
        tdLine.style.fontWeight = '700';
        tdLine.append(
          el('span', 'promo-expand-icon', isExpanded ? '▾' : '▸'),
          document.createTextNode(item.product_line)
        );
        const tdShare = el('td', 'is-num');
        const bar = el('div', 'promo-share-bar');
        const track = el('div', 'promo-share-track');
        const fill = el('div', 'promo-share-fill');
        fill.style.width = `${Math.round((item.sales_share || 0) * 100)}%`;
        track.append(fill);
        bar.append(track, el('span', '', fmtPct(item.sales_share, 1)));
        tdShare.append(bar);

        tr.append(
          tdLine,
          el('td', '', '—'),
          el('td', '', '—'),
          el('td', 'is-num', fmtInt(item.asin_count)),
          el('td', 'is-num', fmtInt(item.promo_count)),
          el('td', 'is-num', fmtInt(item.views)),
          el('td', 'is-num', fmtInt(item.redemptions)),
          el('td', 'is-num', fmtPct(item.cvr)),
          el('td', 'is-num', fmtMoney(item.sales)),
          tdShare,
          el('td', 'is-num', fmtMoney(item.spend)),
          el('td', 'is-num', fmtPct(item.spend_rate)),
          el('td', 'is-num', fmtMoney(item.aov))
        );
        tbody.append(tr);

        if (isExpanded) {
          for (const a of (item.asins || [])) {
            const ctr = document.createElement('tr');
            ctr.className = 'promo-child-row';
            const tdAsin = el('td', 'promo-child-asin', a.asin);
            tdAsin.style.fontWeight = '600';
            if (a.asin_name) tdAsin.title = a.asin_name;
            const tdSku = el('td', '', a.sku || '-');
            const tdLocalName = el('td', 'promo-asin-title', a.local_name || '-');
            tdLocalName.title = a.local_name || a.asin_name || '';

            const tdAShare = el('td', 'is-num');
            const abar = el('div', 'promo-share-bar');
            const atrack = el('div', 'promo-share-track');
            const afill = el('div', 'promo-share-fill');
            afill.style.width = `${Math.round((a.sales_share || 0) * 100)}%`;
            atrack.append(afill);
            abar.append(atrack, el('span', '', fmtPct(a.sales_share, 1)));
            tdAShare.append(abar);

            ctr.append(
              tdAsin,
              tdSku,
              tdLocalName,
              el('td', 'is-num', '—'),
              el('td', 'is-num', fmtInt(a.promo_count)),
              el('td', 'is-num', fmtInt(a.views)),
              el('td', 'is-num', fmtInt(a.redemptions)),
              el('td', 'is-num', fmtPct(a.cvr)),
              el('td', 'is-num', fmtMoney(a.sales)),
              tdAShare,
              el('td', 'is-num', fmtMoney(a.spend)),
              el('td', 'is-num', fmtPct(a.spend_rate)),
              el('td', 'is-num', fmtMoney(a.aov))
            );
            tbody.append(ctr);
          }
        }
      }
    }
    table.append(tbody);
    wrap.append(table);
    card.append(wrap);
    return card;
  }

  function buildAnalysisView(ov) {
    const container = el('div', 'promo-goal-group');

    // Top: Goal summary table with official goal descriptions
    const goalCard = el('section', 'promo-card');
    goalCard.append(el('div', 'promo-chart-title', '按营销目标汇总（目标体系与说明）'));
    const gWrap = el('div', 'promo-table-wrap');
    gWrap.style.marginTop = '10px';
    const gTable = el('table', 'promo-table');
    gTable.innerHTML = '<thead><tr><th>营销目标与说明</th><th class="is-num">活动数</th><th class="is-num">浏览量</th><th class="is-num">兑换</th><th class="is-num">转化率</th><th class="is-num">销售额</th><th class="is-num">销售占比</th><th class="is-num">已用金额</th></tr></thead>';
    const gBody = document.createElement('tbody');
    const goalByName = {};
    for (const g of (ov?.by_goal || [])) goalByName[g.goal] = g;
    const orderedGoals = [...GOAL_ORDER.filter((g) => goalByName[g]), ...(ov?.by_goal || []).map((x) => x.goal).filter((g) => !GOAL_ORDER.includes(g))];

    for (const gName of orderedGoals) {
      const g = goalByName[gName];
      const tr = document.createElement('tr');
      const tdGoal = document.createElement('td');
      tdGoal.append(el('span', goalBadgeClass(g.goal), g.goal));
      const gDesc = GOAL_INFO[g.goal]?.desc || '';
      if (gDesc) tdGoal.append(el('div', 'promo-desc-sub', gDesc));

      const tdShare = el('td', 'is-num');
      const bar = el('div', 'promo-share-bar');
      const track = el('div', 'promo-share-track');
      const fill = el('div', 'promo-share-fill');
      fill.style.width = `${Math.round((g.sales_share || 0) * 100)}%`;
      track.append(fill);
      bar.append(track, el('span', '', fmtPct(g.sales_share, 1)));
      tdShare.append(bar);
      tr.append(
        tdGoal,
        el('td', 'is-num', fmtInt(g.count)),
        el('td', 'is-num', fmtInt(g.views)),
        el('td', 'is-num', fmtInt(g.redemptions)),
        el('td', 'is-num', fmtPct(g.cvr)),
        el('td', 'is-num', fmtMoney(g.sales)),
        tdShare,
        el('td', 'is-num', fmtMoney(g.spend))
      );
      gBody.append(tr);
    }
    gTable.append(gBody);
    gWrap.append(gTable);
    goalCard.append(gWrap);
    container.append(goalCard);

    // Bottom: Goal -> Audience grouped hierarchy with official descriptions
    const audByGoal = {};
    for (const a of (ov?.by_audience || [])) {
      const gName = a.goal || '未分类';
      if (!audByGoal[gName]) audByGoal[gName] = [];
      audByGoal[gName].push(a);
    }
    const groupOrder = [...GOAL_ORDER.filter((g) => audByGoal[g]), ...Object.keys(audByGoal).filter((g) => !GOAL_ORDER.includes(g))];

    for (const gName of groupOrder) {
      const gCard = el('section', 'promo-goal-card');
      const gHead = el('div', 'promo-goal-head');
      const gLeft = el('div', 'promo-goal-head-left');
      gLeft.append(el('span', goalBadgeClass(gName), gName));
      const gDesc = GOAL_INFO[gName]?.desc || '';
      if (gDesc) gLeft.append(el('span', 'promo-goal-desc', gDesc));
      const gStat = goalByName[gName];
      const gSub = el('div', 'promo-goal-subtotal', gStat ? `小计：${fmtInt(gStat.count)} 场 · 兑换 ${fmtInt(gStat.redemptions)} · 销售 ${fmtMoney(gStat.sales)} · 花费 ${fmtMoney(gStat.spend)}` : '');
      gHead.append(gLeft, gSub);
      gCard.append(gHead);

      const aWrap = el('div', 'promo-table-wrap');
      const aTable = el('table', 'promo-table');
      aTable.innerHTML = '<thead><tr><th>受众群体与适用范围说明</th><th class="is-num">活动数</th><th class="is-num">浏览量</th><th class="is-num">兑换</th><th class="is-num">转化率</th><th class="is-num">销售额</th><th class="is-num">花费</th><th class="is-num">客单价</th></tr></thead>';
      const aBody = document.createElement('tbody');
      for (const a of audByGoal[gName]) {
        const tr = document.createElement('tr');
        const tdAud = document.createElement('td');
        const audTitle = el('div', '', a.audience);
        audTitle.style.fontWeight = '600';
        tdAud.append(audTitle);
        const aDesc = getAudienceDesc(gName, a.audience);
        if (aDesc) tdAud.append(el('div', 'promo-desc-sub', aDesc));
        tr.append(
          tdAud,
          el('td', 'is-num', fmtInt(a.count)),
          el('td', 'is-num', fmtInt(a.views)),
          el('td', 'is-num', fmtInt(a.redemptions)),
          el('td', 'is-num', fmtPct(a.cvr)),
          el('td', 'is-num', fmtMoney(a.sales)),
          el('td', 'is-num', fmtMoney(a.spend)),
          el('td', 'is-num', fmtMoney(a.aov))
        );
        aBody.append(tr);
      }
      aTable.append(aBody);
      aWrap.append(aTable);
      gCard.append(aWrap);
      container.append(gCard);
    }

    return container;
  }

  function buildAsinRankingView() {
    const card = el('section', 'promo-card');
    const head = el('div', 'promo-chart-head');
    const tot = state.asinRanking?.totals || {};
    const titleWrap = el('div');
    titleWrap.append(
      el('div', 'promo-chart-title', 'ASIN 维度汇总排行'),
      el('div', 'promo-chart-sub', state.loadingRanking ? '正在聚合筛选范围内的 ASIN 报告…' : `已聚合 ${fmtInt(tot.promo_csv_count)} 份 CSV · 共 ${fmtInt(tot.asin_count)} 个 ASIN · 总销售额 ${fmtMoney(tot.sales)}`)
    );

    const searchBox = el('input', 'promo-input');
    searchBox.type = 'search';
    searchBox.placeholder = '按 ASIN / SKU / 品名 / 产品线筛选…';
    searchBox.value = state.asinSearch;
    let timer = null;
    searchBox.addEventListener('input', () => {
      state.asinSearch = searchBox.value.trim();
      clearTimeout(timer);
      timer = setTimeout(() => fetchAsinRanking(true), 240);
    });

    head.append(titleWrap, searchBox);
    card.append(head);

    if (state.loadingRanking && !state.asinRanking) {
      card.append(el('div', 'empty-state', '正在读取各批次 ASIN 报告…'));
      return card;
    }

    const list = sortList(state.asinRanking?.asins || [], state.asinSortKey, state.asinSortDir);
    const wrap = el('div', 'promo-table-wrap');
    const table = el('table', 'promo-table');
    const thead = document.createElement('thead');
    const hr = document.createElement('tr');
    const cols = [
      { key: 'asin', label: 'ASIN', num: false },
      { key: 'product_line', label: '产品线', num: false },
      { key: 'sku', label: 'SKU', num: false },
      { key: 'local_name', label: '品名', num: false },
      { key: 'promo_count', label: '参与活动数', num: true },
      { key: 'views', label: '浏览量', num: true },
      { key: 'redemptions', label: '兑换次数', num: true },
      { key: 'cvr', label: '转化率', num: true },
      { key: 'sales', label: '销售额', num: true },
      { key: 'spend', label: '已用金额', num: true },
      { key: 'aov', label: '客单价', num: true },
    ];
    for (const c of cols) {
      const th = el('th', (c.num ? 'is-num ' : '') + 'is-sortable', c.label + (state.asinSortKey === c.key ? (state.asinSortDir === 'asc' ? ' ↑' : ' ↓') : ''));
      th.addEventListener('click', () => {
        if (state.asinSortKey === c.key) state.asinSortDir = state.asinSortDir === 'asc' ? 'desc' : 'asc';
        else { state.asinSortKey = c.key; state.asinSortDir = 'desc'; }
        host?.rerenderIfActive?.('promotions');
      });
      hr.append(th);
    }
    thead.append(hr);
    table.append(thead);

    const tbody = document.createElement('tbody');
    if (!list.length) {
      const tr = document.createElement('tr');
      const td = el('td', 'empty-state', '当前条件下暂无 ASIN 报告数据');
      td.colSpan = cols.length;
      tr.append(td);
      tbody.append(tr);
    } else {
      for (const item of list) {
        const tr = document.createElement('tr');
        const tdAsin = el('td', '', item.asin);
        tdAsin.style.fontWeight = '600';
        const tdSku = el('td', '', item.sku || '-');
        const tdLocalName = el('td', 'promo-asin-title', item.local_name || '-');
        tdLocalName.title = item.local_name || item.asin_name || '';
        tr.append(
          tdAsin,
          el('td', '', item.product_line || '未归类'),
          tdSku,
          tdLocalName,
          el('td', 'is-num', fmtInt(item.promo_count)),
          el('td', 'is-num', fmtInt(item.views)),
          el('td', 'is-num', fmtInt(item.redemptions)),
          el('td', 'is-num', fmtPct(item.cvr)),
          el('td', 'is-num', fmtMoney(item.sales)),
          el('td', 'is-num', fmtMoney(item.spend)),
          el('td', 'is-num', fmtMoney(item.aov))
        );
        tbody.append(tr);
      }
    }
    table.append(tbody);
    wrap.append(table);
    card.append(wrap);
    return card;
  }

  function buildView() {
    if (window.PromotionsCatalogView?.isCatalogTab?.(state.tab)) {
      return window.PromotionsCatalogView.buildView();
    }
    const shell = el('div', 'promo-shell');
    const ov = state.overview;

    if (!ov && !state.loadingOverview) {
      fetchOverview();
    }

    shell.append(buildToolbar(ov));

    if (!ov) {
      shell.append(el('div', 'promo-card empty-state', '正在加载品牌定制促销数据…'));
      return shell;
    }

    if (ov.meta && ov.meta.available === false) {
      const empty = el('section', 'promo-card');
      empty.append(
        el('div', 'promo-chart-title', '未找到品牌定制促销数据表'),
        el('div', 'promo-meta-line', `期望路径：${ov.meta.excel_path}`)
      );
      shell.append(empty);
      return shell;
    }

    shell.append(buildKpiGrid(ov));
    shell.append(buildBatchTrendCard(ov));

    // Subview switcher
    const tabBar = el('section', 'promo-card promo-subtab-bar');
    const seg = el('div', 'promo-segmented');
    for (const [k, label] of [['campaigns', '活动明细'], ['analysis', '受众与目标分析'], ['products', '按产品汇总'], ['asins', 'ASIN 汇总排行']]) {
      const btn = el('button', 'promo-seg-btn' + (state.subview === k ? ' is-active' : ''), label);
      btn.type = 'button';
      btn.addEventListener('click', () => {
        state.subview = k;
        if (k === 'products' && !state.productSummary) fetchProductSummary();
        if (k === 'asins' && !state.asinRanking) fetchAsinRanking();
        host?.rerenderIfActive?.('promotions');
      });
      seg.append(btn);
    }
    tabBar.append(seg, el('div', 'promo-meta-line', `当前展示 ${fmtInt((ov.rows || []).length)} 条活动`));
    shell.append(tabBar);

    if (state.subview === 'campaigns') {
      shell.append(buildCampaignsTable(ov));
    } else if (state.subview === 'products') {
      shell.append(buildProductSummaryView());
    } else if (state.subview === 'analysis') {
      shell.append(buildAnalysisView(ov));
    } else {
      shell.append(buildAsinRankingView());
    }

    return shell;
  }

  window.PromotionsView = {
    init(h) {
      host = h;
      const mkt = String(host?.getMarketplace?.() || '').toUpperCase();
      if (mkt === 'US' || mkt === 'UK') state.marketplace = mkt;
      host?.onMarketplaceChange?.((nextMkt) => {
        const norm = String(nextMkt || '').trim().toUpperCase();
        if (window.PromotionsCatalogView?.isCatalogTab?.(state.tab)) {
          if (norm && norm !== 'US' && host?.isActiveView?.('promotions')) {
            showToast('SP-API 促销目录当前仅支持 US 站');
          }
          return;
        }
        if (norm === 'DE') {
          if (host?.isActiveView?.('promotions')) {
            showToast('品牌定制促销暂仅支持 US / UK 站点');
          }
          return;
        }
        const targetMkt = (norm === 'US' || norm === 'UK') ? norm : 'US';
        if (state.marketplace !== targetMkt) {
          state.marketplace = targetMkt;
          state.batch = '';
          state.goal = '';
          state.product = '';
          state.audience = '';
          state.productSummary = null;
          state.asinRanking = null;
          if (host?.isActiveView?.('promotions')) {
            applyFilterAndReload();
          } else {
            state.overview = null;
          }
        }
      });
      window.PromotionsCatalogView?.init?.(h);
      fetchOverview();
    },
    onActivate() {
      if (window.PromotionsCatalogView?.isCatalogTab?.(state.tab)) {
        window.PromotionsCatalogView.setTab(state.tab);
        window.PromotionsCatalogView.onActivate?.();
        return;
      }
      if (!state.overview) fetchOverview();
    },
    buildView,
    getTab() { return state.tab; },
    setTab(t) {
      if (!t) return;
      state.tab = t;
      if (window.PromotionsCatalogView?.isCatalogTab?.(t)) {
        window.PromotionsCatalogView.setTab(t);
      }
    },
    getCount() {
      return (state.overview?.summary?.count ?? 0) + (window.PromotionsCatalogView?.getTotalCount?.() ?? 0);
    },
  };
})();
