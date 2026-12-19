(() => {
  const COLORS = ['#0ea5e9', '#10b981', '#f59e0b', '#8b5cf6'];
  const STORAGE_COLS_KEY = 'amz_portal_ffc_cols_v1';
  const SUPPORTED_GLOBAL_MARKETS = new Set(['US', 'UK', 'DE']);

  const METRIC_DEFS = [
    { key: 'impressions', label: '展示量', fmt: 'int', cat: 'traffic' },
    { key: 'viewable_impressions', label: '可见展示量', fmt: 'int', cat: 'traffic' },
    { key: 'vtr', label: '可见率 VTR', fmt: 'pct', cat: 'traffic' },
    { key: 'clicks', label: '点击量', fmt: 'int', cat: 'traffic' },
    { key: 'ctr', label: '点击率 CTR', fmt: 'pct', cat: 'traffic' },
    { key: 'total_cost', label: '总成本', fmt: 'money', cat: 'spend' },
    { key: 'cpc', label: '单次点击成本 CPC', fmt: 'money', cat: 'spend' },
    { key: 'vcpm', label: '千次可见成本 VCPM', fmt: 'money', cat: 'spend' },
    { key: 'sales', label: '销售额', fmt: 'money', cat: 'spend' },
    { key: 'long_term_sales', label: '长期销售额', fmt: 'money', cat: 'spend' },
    { key: 'purchases', label: '购买量', fmt: 'int', cat: 'spend' },
    { key: 'units_sold', label: '售出件数', fmt: 'int', cat: 'spend' },
    { key: 'roas', label: 'ROAS', fmt: 'num2', cat: 'spend' },
    { key: 'long_term_roas', label: '长期 ROAS', fmt: 'num2', cat: 'spend' },
    { key: 'acos', label: 'ACOS', fmt: 'pct', cat: 'spend' },
    { key: 'cpa', label: '单次购买成本 CPA', fmt: 'money', cat: 'spend' },
    { key: 'cvr', label: '转化率 CVR', fmt: 'pct', cat: 'spend' },
    { key: 'new_to_brand_purchases', label: '新客购买量', fmt: 'int', cat: 'ntb' },
    { key: 'new_to_brand_sales', label: '新客销售额', fmt: 'money', cat: 'ntb' },
    { key: 'ntb_purchase_rate', label: '新客购买占比', fmt: 'pct', cat: 'ntb' },
    { key: 'ntb_sales_rate', label: '新客销售占比', fmt: 'pct', cat: 'ntb' },
    { key: 'branded_searches', label: '品牌搜索量', fmt: 'int', cat: 'ntb' },
    { key: 'brand_store_page_views', label: '品牌旗舰店浏览', fmt: 'int', cat: 'ntb' },
    { key: 'detail_page_views', label: '详情页浏览量', fmt: 'int', cat: 'detail' },
    { key: 'add_to_cart', label: '加购量', fmt: 'int', cat: 'detail' },
  ];

  const DEFAULT_COLS = [
    'impressions',
    'clicks',
    'ctr',
    'total_cost',
    'cpc',
    'purchases',
    'sales',
    'roas',
    'acos',
    'new_to_brand_purchases',
    'detail_page_views',
    'add_to_cart',
  ];

  const DATE_PRESETS = [
    { key: 'yesterday', label: '昨天' },
    { key: 'last7', label: '最近 7 天' },
    { key: 'this_week', label: '本周' },
    { key: 'last_week', label: '上周' },
    { key: 'last30', label: '最近 30 天' },
    { key: 'this_month', label: '本月' },
    { key: 'last_month', label: '上月' },
    { key: 'full', label: '全量 (10-01至今)' },
    { key: 'custom', label: '自定义范围' },
  ];

  function loadSelectedCols() {
    try {
      const raw = JSON.parse(localStorage.getItem(STORAGE_COLS_KEY) || 'null');
      if (Array.isArray(raw) && raw.length) {
        return raw.filter((k) => METRIC_DEFS.some((m) => m.key === k));
      }
    } catch (_) {}
    return [...DEFAULT_COLS];
  }

  function saveSelectedCols(cols) {
    try {
      localStorage.setItem(STORAGE_COLS_KEY, JSON.stringify(cols));
    } catch (_) {}
  }

  function isoDate(d) {
    const yyyy = d.getFullYear();
    const mm = String(d.getMonth() + 1).padStart(2, '0');
    const dd = String(d.getDate()).padStart(2, '0');
    return `${yyyy}-${mm}-${dd}`;
  }

  function computePresetRange(preset) {
    const now = new Date();
    const yesterday = new Date(now.getFullYear(), now.getMonth(), now.getDate() - 1);
    if (preset === 'yesterday') {
      const s = isoDate(yesterday);
      return { start: s, end: s };
    }
    if (preset === 'last7') {
      const st = new Date(yesterday);
      st.setDate(st.getDate() - 6);
      return { start: isoDate(st), end: isoDate(yesterday) };
    }
    if (preset === 'this_week') {
      const day = yesterday.getDay() || 7;
      const st = new Date(yesterday);
      st.setDate(st.getDate() - (day - 1));
      return { start: isoDate(st), end: isoDate(yesterday) };
    }
    if (preset === 'last_week') {
      const day = yesterday.getDay() || 7;
      const end = new Date(yesterday);
      end.setDate(end.getDate() - day);
      const st = new Date(end);
      st.setDate(st.getDate() - 6);
      return { start: isoDate(st), end: isoDate(end) };
    }
    if (preset === 'this_month') {
      const st = new Date(yesterday.getFullYear(), yesterday.getMonth(), 1);
      return { start: isoDate(st), end: isoDate(yesterday) };
    }
    if (preset === 'last_month') {
      const st = new Date(yesterday.getFullYear(), yesterday.getMonth() - 1, 1);
      const end = new Date(yesterday.getFullYear(), yesterday.getMonth(), 0);
      return { start: isoDate(st), end: isoDate(end) };
    }
    if (preset === 'full') {
      return { start: '2026-10-01', end: isoDate(yesterday) };
    }
    const st = new Date(yesterday);
    st.setDate(st.getDate() - 29);
    return { start: isoDate(st), end: isoDate(yesterday) };
  }

  const state = {
    host: null,
    listenerAttached: false,
    country: 'US',
    datePreset: 'last30',
    startDate: '',
    endDate: '',
    search: '',
    stateFilter: 'ALL',
    productLine: '',
    parentAsin: '',
    viewMode: 'campaigns',
    pageMode: 'list',
    detailCampaignId: null,
    detailProductScope: 'all',
    detailPromoStatus: 'all',
    detailViewMode: 'products',
    detailProducts: null,
    expandedDetailParents: new Set(),
    chartMetrics: ['total_cost', 'sales', 'purchases', 'roas'],
    chartMetricEnabled: [true, true, true, true],
    selectedCols: loadSelectedCols(),
    draftCols: null,
    prefsLoaded: false,
    dragColIndex: null,
    expandedParents: new Set(),
    summary: null,
    campaigns: null,
    parentAsins: null,
    detail: null,
    fullProducts: null,
    loading: false,
    error: null,
    colModalOpen: false,
    colCatTab: 'all',
    colSearch: '',
    canEdit: false,
    editModal: null,
  };

  const initRange = computePresetRange('last30');
  state.startDate = initRange.start;
  state.endDate = initRange.end;

  function resolveCountryFromGlobal(mkt) {
    const code = String(mkt || '').trim().toUpperCase();
    return SUPPORTED_GLOBAL_MARKETS.has(code) ? code : 'US';
  }

  function el(tag, cls, text) {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  function currencySymbol() {
    if (state.country === 'UK') return '£';
    if (state.country === 'DE') return '€';
    return '$';
  }

  function fmtVal(val, fmt) {
    if (val === null || val === undefined || Number.isNaN(Number(val))) return '—';
    const num = Number(val);
    if (fmt === 'int') return Math.round(num).toLocaleString('en-US');
    if (fmt === 'money') return `${currencySymbol()}${num.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
    if (fmt === 'pct') return `${(num * 100).toFixed(2)}%`;
    return num.toFixed(2);
  }

  function fmtAxisTick(val, fmt) {
    const num = Number(val || 0);
    if (fmt === 'pct') return `${(num * 100).toFixed(1)}%`;
    const prefix = fmt === 'money' ? currencySymbol() : '';
    if (Math.abs(num) >= 1000000) return `${prefix}${(num / 1000000).toFixed(1)}M`;
    if (Math.abs(num) >= 1000) return `${prefix}${(num / 1000).toFixed(1)}k`;
    if (fmt === 'int') return `${prefix}${Math.round(num)}`;
    return `${prefix}${num.toFixed(1)}`;
  }

  function metricDef(key) {
    return METRIC_DEFS.find((m) => m.key === key) || METRIC_DEFS[0];
  }

  function buildParams(extra = {}) {
    const p = new URLSearchParams();
    p.set('country_code', state.country);
    if (state.startDate) p.set('start_date', state.startDate);
    if (state.endDate) p.set('end_date', state.endDate);
    if (state.search) p.set('search', state.search);
    if (state.stateFilter && state.stateFilter !== 'ALL') p.set('state', state.stateFilter);
    if (state.productLine) p.set('product_line', state.productLine);
    if (state.parentAsin) p.set('parent_asin', state.parentAsin);
    Object.entries(extra).forEach(([k, v]) => {
      if (v !== undefined && v !== null && v !== '') p.set(k, String(v));
    });
    return p.toString();
  }

  async function apiGet(path) {
    const resp = await fetch(path, { credentials: 'same-origin' });
    if (resp.status === 401) {
      window.location.href = '../login';
      throw new Error('Unauthorized');
    }
    if (!resp.ok) {
      const txt = await resp.text();
      throw new Error(txt || `HTTP ${resp.status}`);
    }
    return resp.json();
  }

  async function loadData() {
    state.loading = true;
    state.error = null;
    rerender();
    try {
      if (state.pageMode === 'list') {
        const qs = buildParams();
        const [summary, listData] = await Promise.all([
          apiGet(`../api/ffc/summary?${qs}`),
          state.viewMode === 'parent_asins'
            ? apiGet(`../api/ffc/parent-asins?${qs}`)
            : apiGet(`../api/ffc/campaigns?${qs}`),
        ]);
        state.summary = summary;
        if (typeof summary?.can_edit === 'boolean') state.canEdit = summary.can_edit;
        if (state.viewMode === 'parent_asins') state.parentAsins = listData;
        else state.campaigns = listData;
      } else if (state.pageMode === 'detail' && state.detailCampaignId) {
        const qs = buildParams();
        const prodQs = buildParams({
          scope: state.detailProductScope,
          promo_status: state.detailPromoStatus,
        });
        const [detail, products] = await Promise.all([
          apiGet(`../api/ffc/campaigns/${encodeURIComponent(state.detailCampaignId)}?${qs}`),
          apiGet(`../api/ffc/campaigns/${encodeURIComponent(state.detailCampaignId)}/products?${prodQs}`),
        ]);
        state.detail = detail;
        state.detailProducts = products;
      } else if (state.pageMode === 'adv_full' && state.detailCampaignId) {
        const qs = buildParams();
        state.fullProducts = await apiGet(
          `../api/ffc/campaigns/${encodeURIComponent(state.detailCampaignId)}/advertised-products?${qs}`
        );
      } else if (state.pageMode === 'conv_full' && state.detailCampaignId) {
        const qs = buildParams();
        state.fullProducts = await apiGet(
          `../api/ffc/campaigns/${encodeURIComponent(state.detailCampaignId)}/converted-products?${qs}`
        );
      }
    } catch (err) {
      state.error = err?.message || String(err);
    } finally {
      state.loading = false;
      rerender();
    }
  }

  function rerender() {
    state.host?.rerenderIfActive?.('ads');
  }

  function drawResponsiveSvg(wrap, svg, tooltip, series) {
    const W = Math.max(640, Math.floor(wrap.clientWidth || 1000));
    const H = 260;
    const padL = 56;
    const padR = 56;
    const padT = 16;
    const padB = 30;
    const plotW = W - padL - padR;
    const plotH = H - padT - padB;
    const svgNS = 'http://www.w3.org/2000/svg';

    svg.innerHTML = '';
    svg.setAttribute('viewBox', `0 0 ${W} ${H}`);

    const enabledIndices = state.chartMetrics
      .map((_, i) => i)
      .filter((i) => state.chartMetricEnabled[i] !== false);

    const defs = document.createElementNS(svgNS, 'defs');
    const primaryIdx = enabledIndices[0] ?? 0;
    const grad = document.createElementNS(svgNS, 'linearGradient');
    grad.setAttribute('id', 'ffcAreaGrad0');
    grad.setAttribute('x1', '0');
    grad.setAttribute('x2', '0');
    grad.setAttribute('y1', '0');
    grad.setAttribute('y2', '1');
    const s1 = document.createElementNS(svgNS, 'stop');
    s1.setAttribute('offset', '0%');
    s1.setAttribute('stop-color', COLORS[primaryIdx]);
    s1.setAttribute('stop-opacity', '0.18');
    const s2 = document.createElementNS(svgNS, 'stop');
    s2.setAttribute('offset', '100%');
    s2.setAttribute('stop-color', COLORS[primaryIdx]);
    s2.setAttribute('stop-opacity', '0.01');
    grad.append(s1, s2);
    defs.append(grad);
    svg.appendChild(defs);

    const leftIdx = enabledIndices[0];
    const rightIdx = enabledIndices[1];
    const m0Def = leftIdx !== undefined ? metricDef(state.chartMetrics[leftIdx]) : null;
    const m1Def = rightIdx !== undefined ? metricDef(state.chartMetrics[rightIdx]) : null;
    const vals0 = leftIdx !== undefined ? series.map((pt) => Number(pt[state.chartMetrics[leftIdx]] ?? 0)) : [0];
    const vals1 = rightIdx !== undefined ? series.map((pt) => Number(pt[state.chartMetrics[rightIdx]] ?? 0)) : [0];
    const max0 = Math.max(...vals0, 1e-6);
    const max1 = Math.max(...vals1, 1e-6);

    for (let i = 0; i <= 4; i++) {
      const y = padT + (plotH * i) / 4;
      const line = document.createElementNS(svgNS, 'line');
      line.setAttribute('x1', String(padL));
      line.setAttribute('x2', String(W - padR));
      line.setAttribute('y1', String(y));
      line.setAttribute('y2', String(y));
      line.setAttribute('stroke', 'currentColor');
      line.setAttribute('stroke-opacity', i === 4 ? '0.2' : '0.1');
      if (i < 4) line.setAttribute('stroke-dasharray', '3 3');
      svg.appendChild(line);

      const ratio = 1 - i / 4;
      if (m0Def) {
        const lTxt = document.createElementNS(svgNS, 'text');
        lTxt.setAttribute('x', String(padL - 8));
        lTxt.setAttribute('y', String(y + 4));
        lTxt.setAttribute('text-anchor', 'end');
        lTxt.setAttribute('font-size', '11');
        lTxt.setAttribute('fill', COLORS[leftIdx]);
        lTxt.textContent = fmtAxisTick(max0 * ratio, m0Def.fmt);
        svg.appendChild(lTxt);
      }

      if (m1Def) {
        const rTxt = document.createElementNS(svgNS, 'text');
        rTxt.setAttribute('x', String(W - padR + 8));
        rTxt.setAttribute('y', String(y + 4));
        rTxt.setAttribute('text-anchor', 'start');
        rTxt.setAttribute('font-size', '11');
        rTxt.setAttribute('fill', COLORS[rightIdx]);
        rTxt.textContent = fmtAxisTick(max1 * ratio, m1Def.fmt);
        svg.appendChild(rTxt);
      }
    }

    const n = series.length;
    const xAt = (i) => (n === 1 ? padL + plotW / 2 : padL + (plotW * i) / (n - 1));
    const maxTicks = Math.min(9, n);
    const step = Math.max(1, Math.ceil(n / maxTicks));
    for (let i = 0; i < n; i += step) {
      const txt = document.createElementNS(svgNS, 'text');
      txt.setAttribute('x', String(xAt(i)));
      txt.setAttribute('y', String(H - 8));
      txt.setAttribute('text-anchor', 'middle');
      txt.setAttribute('font-size', '11');
      txt.setAttribute('fill', '#64748b');
      txt.textContent = series[i].date.slice(5);
      svg.appendChild(txt);
    }

    const seriesCoords = state.chartMetrics.map((mKey, idx) => {
      if (state.chartMetricEnabled[idx] === false) return null;
      const vals = series.map((pt) => Number(pt[mKey] ?? 0));
      const maxVal = Math.max(...vals, 1e-6);
      const pts = vals.map((v, i) => ({
        x: xAt(i),
        y: padT + plotH - (v / maxVal) * (plotH * 0.94),
      }));
      if (idx === primaryIdx && pts.length > 1) {
        const areaPts = [
          `${pts[0].x.toFixed(1)},${(padT + plotH).toFixed(1)}`,
          ...pts.map((p) => `${p.x.toFixed(1)},${p.y.toFixed(1)}`),
          `${pts[pts.length - 1].x.toFixed(1)},${(padT + plotH).toFixed(1)}`,
        ];
        const area = document.createElementNS(svgNS, 'polygon');
        area.setAttribute('fill', 'url(#ffcAreaGrad0)');
        area.setAttribute('points', areaPts.join(' '));
        svg.appendChild(area);
      }
      const poly = document.createElementNS(svgNS, 'polyline');
      poly.setAttribute('fill', 'none');
      poly.setAttribute('stroke', COLORS[idx]);
      poly.setAttribute('stroke-width', idx === primaryIdx ? '2.2' : '1.9');
      poly.setAttribute('stroke-linejoin', 'round');
      poly.setAttribute('stroke-linecap', 'round');
      poly.setAttribute('points', pts.map((p) => `${p.x.toFixed(1)},${p.y.toFixed(1)}`).join(' '));
      svg.appendChild(poly);
      return pts;
    });

    const hoverLine = document.createElementNS(svgNS, 'line');
    hoverLine.setAttribute('y1', String(padT));
    hoverLine.setAttribute('y2', String(padT + plotH));
    hoverLine.setAttribute('stroke', '#94a3b8');
    hoverLine.setAttribute('stroke-width', '1');
    hoverLine.setAttribute('stroke-dasharray', '3 3');
    hoverLine.setAttribute('visibility', 'hidden');
    svg.appendChild(hoverLine);

    const dots = COLORS.map((c) => {
      const dot = document.createElementNS(svgNS, 'circle');
      dot.setAttribute('r', '4');
      dot.setAttribute('fill', c);
      dot.setAttribute('stroke', '#ffffff');
      dot.setAttribute('stroke-width', '1.5');
      dot.setAttribute('visibility', 'hidden');
      svg.appendChild(dot);
      return dot;
    });

    svg.onmousemove = (ev) => {
      const rect = svg.getBoundingClientRect();
      const relX = ((ev.clientX - rect.left) / rect.width) * W;
      const idx = Math.max(0, Math.min(n - 1, Math.round(((relX - padL) / plotW) * Math.max(n - 1, 1))));
      const pt = series[idx];
      const cx = xAt(idx);
      hoverLine.setAttribute('x1', String(cx));
      hoverLine.setAttribute('x2', String(cx));
      hoverLine.setAttribute('visibility', 'visible');

      dots.forEach((dot, dIdx) => {
        const coord = seriesCoords[dIdx]?.[idx];
        if (coord) {
          dot.setAttribute('cx', coord.x.toFixed(1));
          dot.setAttribute('cy', coord.y.toFixed(1));
          dot.setAttribute('visibility', 'visible');
        } else {
          dot.setAttribute('visibility', 'hidden');
        }
      });

      tooltip.innerHTML = '';
      const dateEl = el('div', '', pt.date);
      dateEl.style.fontWeight = '700';
      dateEl.style.marginBottom = '3px';
      tooltip.append(dateEl);
      state.chartMetrics.forEach((mKey, mIdx) => {
        if (state.chartMetricEnabled[mIdx] === false) return;
        const d = metricDef(mKey);
        const row = el('div', '', `● ${d.label}: ${fmtVal(pt[mKey], d.fmt)}`);
        row.style.color = mIdx === 0 ? '#7dd3fc' : mIdx === 1 ? '#6ee7b7' : mIdx === 2 ? '#fcd34d' : '#c4b5fd';
        tooltip.append(row);
      });
      tooltip.hidden = false;
      const leftPx = Math.min(rect.width - 195, Math.max(padL, ((cx / W) * rect.width) + 12));
      tooltip.style.left = `${leftPx}px`;
      tooltip.style.top = '12px';
    };

    svg.onmouseleave = () => {
      hoverLine.setAttribute('visibility', 'hidden');
      dots.forEach((d) => d.setAttribute('visibility', 'hidden'));
      tooltip.hidden = true;
    };
  }

  function renderMultiChart(series, totals) {
    const card = el('section', 'ffc-card');
    const head = el('div', 'ffc-chart-header');
    head.append(el('span', 'ffc-chart-title', '效果趋势'));
    head.append(el('span', 'ffc-chart-sub', `统计区间：${state.startDate} ~ ${state.endDate} · 站点：${state.country}`));
    card.append(head);

    const slots = el('div', 'ffc-metric-slots');
    state.chartMetrics.forEach((mKey, idx) => {
      const def = metricDef(mKey);
      const isEnabled = state.chartMetricEnabled[idx] !== false;
      const slot = el('div', `ffc-metric-slot${isEnabled ? '' : ' is-muted'}`);
      slot.style.borderTopColor = isEnabled ? COLORS[idx] : 'var(--line)';
      slot.title = isEnabled ? '点击隐藏该指标曲线' : '点击显示该指标曲线';
      slot.addEventListener('click', () => {
        state.chartMetricEnabled[idx] = !isEnabled;
        rerender();
      });
      const top = el('div', 'ffc-metric-slot-top');
      const dot = el('span', 'ffc-dot');
      dot.style.background = isEnabled ? COLORS[idx] : 'var(--muted)';
      const sel = el('select', 'ffc-metric-select');
      sel.ariaLabel = `趋势图指标 ${idx + 1}`;
      METRIC_DEFS.forEach((d) => {
        const opt = el('option', '', d.label);
        opt.value = d.key;
        if (d.key === mKey) opt.selected = true;
        sel.append(opt);
      });
      sel.addEventListener('click', (e) => e.stopPropagation());
      sel.addEventListener('change', () => {
        state.chartMetrics[idx] = sel.value;
        state.chartMetricEnabled[idx] = true;
        rerender();
      });
      top.append(dot, sel);
      slot.append(top, el('div', 'ffc-metric-val', fmtVal(totals?.[mKey], def.fmt)));
      slots.append(slot);
    });
    card.append(slots);

    const wrap = el('div', 'ffc-chart-wrap');
    if (!series || !series.length) {
      wrap.append(el('div', 'ffc-empty', '当前筛选条件下暂无日级趋势数据'));
      card.append(wrap);
      return card;
    }
    if (!state.chartMetricEnabled.some((v) => v !== false)) {
      wrap.append(el('div', 'ffc-empty', '已取消全部指标显示，单击上方任意指标卡即可恢复显示'));
      card.append(wrap);
      return card;
    }

    const svgNS = 'http://www.w3.org/2000/svg';
    const svg = document.createElementNS(svgNS, 'svg');
    svg.setAttribute('class', 'ffc-chart-svg');
    const tooltip = el('div', 'ffc-chart-tooltip');
    tooltip.hidden = true;
    wrap.append(svg, tooltip);
    card.append(wrap);

    requestAnimationFrame(() => drawResponsiveSvg(wrap, svg, tooltip, series));
    if (typeof ResizeObserver !== 'undefined') {
      let rafId = 0;
      const ro = new ResizeObserver(() => {
        cancelAnimationFrame(rafId);
        rafId = requestAnimationFrame(() => {
          if (wrap.isConnected) drawResponsiveSvg(wrap, svg, tooltip, series);
          else ro.disconnect();
        });
      });
      ro.observe(wrap);
    }
    return card;
  }

  function renderSparkline(series, mKey, color) {
    const svgNS = 'http://www.w3.org/2000/svg';
    const svg = document.createElementNS(svgNS, 'svg');
    svg.setAttribute('viewBox', '0 0 100 24');
    svg.style.width = '100%';
    svg.style.height = '24px';
    if (!series || !series.length) return svg;
    const vals = series.map((pt) => Number(pt[mKey] ?? 0));
    const maxV = Math.max(...vals, 0);
    const minV = Math.min(...vals, 0);
    const span = maxV - minV || 1;
    const pts = vals.map((v, i) => {
      const x = vals.length === 1 ? 50 : (100 * i) / (vals.length - 1);
      const y = 21 - ((v - minV) / span) * 18;
      return `${x.toFixed(1)},${y.toFixed(1)}`;
    });
    const poly = document.createElementNS(svgNS, 'polyline');
    poly.setAttribute('fill', 'none');
    poly.setAttribute('stroke', color);
    poly.setAttribute('stroke-width', '1.8');
    poly.setAttribute('points', pts.join(' '));
    svg.appendChild(poly);
    return svg;
  }

  function renderToolbar() {
    const card = el('section', 'ffc-card');
    const bar = el('div', 'ffc-toolbar');

    const left = el('div', 'ffc-toolbar-group');

    const presetSel = el('select', 'ffc-select');
    presetSel.ariaLabel = '日期预设';
    DATE_PRESETS.forEach((p) => {
      const opt = el('option', '', p.label);
      opt.value = p.key;
      if (p.key === state.datePreset) opt.selected = true;
      presetSel.append(opt);
    });
    presetSel.addEventListener('change', () => {
      state.datePreset = presetSel.value;
      if (state.datePreset !== 'custom') {
        const r = computePresetRange(state.datePreset);
        state.startDate = r.start;
        state.endDate = r.end;
        loadData();
      } else {
        rerender();
      }
    });

    const startInp = el('input', 'ffc-input ffc-date-input');
    startInp.type = 'date';
    startInp.value = state.startDate;
    startInp.addEventListener('change', () => {
      state.datePreset = 'custom';
      state.startDate = startInp.value;
      loadData();
    });

    const endInp = el('input', 'ffc-input ffc-date-input');
    endInp.type = 'date';
    endInp.value = state.endDate;
    endInp.addEventListener('change', () => {
      state.datePreset = 'custom';
      state.endDate = endInp.value;
      loadData();
    });

    const searchInp = el('input', 'ffc-input');
    searchInp.type = 'search';
    searchInp.placeholder = '搜索活动名称 / ASIN / SKU…';
    searchInp.value = state.search;
    searchInp.addEventListener('keydown', (e) => {
      if (e.key === 'Enter') {
        state.search = searchInp.value.trim();
        loadData();
      }
    });

    const stateSel = el('select', 'ffc-select');
    [
      { value: 'ALL', label: '全部状态' },
      { value: 'ENABLED', label: '投放中' },
      { value: 'PAUSED', label: '已暂停' },
      { value: 'ARCHIVED', label: '已归档' },
    ].forEach((optItem) => {
      const opt = el('option', '', optItem.label);
      opt.value = optItem.value;
      if (state.stateFilter === optItem.value) opt.selected = true;
      stateSel.append(opt);
    });
    stateSel.addEventListener('change', () => {
      state.stateFilter = stateSel.value;
      loadData();
    });

    const plSel = el('select', 'ffc-select');
    const plOpt0 = el('option', '', '全部产品线');
    plOpt0.value = '';
    plSel.append(plOpt0);
    (state.summary?.filter_options?.product_lines || []).forEach((pl) => {
      const opt = el('option', '', pl);
      opt.value = pl;
      if (state.productLine === pl) opt.selected = true;
      plSel.append(opt);
    });
    plSel.addEventListener('change', () => {
      state.productLine = plSel.value;
      loadData();
    });

    const paSel = el('select', 'ffc-select');
    const paOpt0 = el('option', '', '全部父体 ASIN');
    paOpt0.value = '';
    paSel.append(paOpt0);
    (state.summary?.filter_options?.parent_asins || []).forEach((pa) => {
      const opt = el('option', '', pa.label);
      opt.value = pa.parent_asin;
      if (state.parentAsin === pa.parent_asin) opt.selected = true;
      paSel.append(opt);
    });
    paSel.addEventListener('change', () => {
      state.parentAsin = paSel.value;
      loadData();
    });

    const queryBtn = el('button', 'btn btn-solid', '查询');
    queryBtn.type = 'button';
    queryBtn.addEventListener('click', () => {
      state.search = searchInp.value.trim();
      loadData();
    });

    const dateSep = el('span', 'ffc-date-sep', '~');

    left.append(searchInp, stateSel, plSel, paSel, queryBtn);

    const right = el('div', 'ffc-toolbar-group');
    const seg = el('div', 'ffc-segmented');
    [
      { key: 'campaigns', label: '按活动查看' },
      { key: 'parent_asins', label: '按父体 ASIN 分组' },
    ].forEach((m) => {
      const btn = el('button', `ffc-seg-btn${state.viewMode === m.key ? ' is-active' : ''}`, m.label);
      btn.type = 'button';
      btn.addEventListener('click', () => {
        if (state.viewMode !== m.key) {
          state.viewMode = m.key;
          loadData();
        }
      });
      seg.append(btn);
    });

    const colsBtn = el('button', 'btn', '列设置');
    colsBtn.type = 'button';
    colsBtn.addEventListener('click', () => {
      state.draftCols = [...state.selectedCols];
      state.colModalOpen = true;
      rerender();
    });

    const exportBtn = el('button', 'btn', '导出 CSV');
    exportBtn.type = 'button';
    exportBtn.addEventListener('click', () => {
      const qs = buildParams({ view: state.viewMode });
      window.open(`../api/ffc/export?${qs}`, '_blank', 'noopener');
    });

    right.append(presetSel, startInp, dateSep, endInp, seg, colsBtn, exportBtn);
    bar.append(left, right);
    card.append(bar);
    return card;
  }

  function formatStatusBadge(st) {
    if (st === 'ENABLED') return el('span', 'ffc-badge is-enabled', '● 投放中');
    if (st === 'PAUSED') return el('span', 'ffc-badge is-paused', '● 已暂停');
    return el('span', 'ffc-badge', st || '—');
  }

  function formatBudgetCell(item) {
    if (item.budget_amount == null) return '—';
    const unit = item.budget_type === 'DAILY' ? '/天' : '';
    return `${fmtVal(item.budget_amount, 'money')}${unit}`;
  }

  function renderCampaignsTable() {
    const wrap = el('div', 'ffc-table-wrap');
    const items = state.campaigns?.items || [];
    if (!items.length) {
      wrap.append(
        el(
          'div',
          'ffc-empty',
          state.country === 'US'
            ? '当前筛选条件下暂无全流域广告活动'
            : `${state.country} 站点全流域广告入口已预留，Amazon 开放该站点后将自动同步展示`
        )
      );
      return wrap;
    }

    const table = el('table', 'ffc-table');
    const thead = el('thead');
    const hr = el('tr');
    hr.append(
      el('th', '', '广告活动'),
      el('th', '', '状态'),
      el('th', 'is-num', '预算'),
      el('th', '', '涉及产品线')
    );
    state.selectedCols.forEach((k) => hr.append(el('th', 'is-num', metricDef(k).label)));
    if (state.canEdit) hr.append(el('th', '', '操作'));
    thead.append(hr);
    table.append(thead);

    const tbody = el('tbody');
    items.forEach((item) => {
      const tr = el('tr');
      const nameTd = el('td');
      const link = el('button', 'ffc-link-btn', item.campaign_name);
      link.type = 'button';
      link.addEventListener('click', () => {
        state.pageMode = 'detail';
        state.detailCampaignId = item.campaign_id;
        state.detailProductScope = 'all';
        state.detailPromoStatus = 'all';
        state.detailViewMode = 'products';
        state.search = '';
        loadData();
      });
      nameTd.append(link);

      const stTd = el('td');
      stTd.append(formatStatusBadge(item.state));

      const budTd = el('td', 'is-num', formatBudgetCell(item));
      const plTd = el('td');
      const lines = item.product_lines || [];
      lines.slice(0, 3).forEach((pl) => plTd.append(el('span', 'ffc-badge is-line', pl)));
      if (lines.length > 3) {
        const more = el('span', 'ffc-badge is-line', `+${lines.length - 3}`);
        more.title = lines.join('、');
        plTd.append(more);
      }
      if (!lines.length) plTd.textContent = '—';

      tr.append(nameTd, stTd, budTd, plTd);
      state.selectedCols.forEach((k) => {
        tr.append(el('td', 'is-num', fmtVal(item[k], metricDef(k).fmt)));
      });
      if (state.canEdit) {
        const actTd = el('td');
        const editBtn = el('button', 'ffc-col-mini-btn', '编辑');
        editBtn.type = 'button';
        editBtn.addEventListener('click', () => openEditModal(item));
        actTd.append(editBtn);
        tr.append(actTd);
      }
      tbody.append(tr);
    });
    table.append(tbody);

    const tfoot = el('tfoot');
    const fr = el('tr');
    fr.append(el('td', '', `总计: ${items.length} 个活动`), el('td', '', ''), el('td', '', ''), el('td', '', ''));
    const totals = state.summary?.totals || {};
    state.selectedCols.forEach((k) => {
      fr.append(el('td', 'is-num', fmtVal(totals[k], metricDef(k).fmt)));
    });
    if (state.canEdit) fr.append(el('td', '', ''));
    tfoot.append(fr);
    table.append(tfoot);

    wrap.append(table);
    return wrap;
  }

  function renderParentAsinsTable() {
    const wrap = el('div', 'ffc-table-wrap');
    const items = state.parentAsins?.items || [];
    if (!items.length) {
      wrap.append(el('div', 'ffc-empty', '当前筛选条件下暂无父体 ASIN 分组数据'));
      return wrap;
    }

    const table = el('table', 'ffc-table');
    const thead = el('thead');
    const hr = el('tr');
    hr.append(
      el('th', '', '父体 ASIN'),
      el('th', '', '产品线'),
      el('th', 'is-num', '子 ASIN 数'),
      el('th', 'is-num', '关联活动数')
    );
    state.selectedCols.forEach((k) => hr.append(el('th', 'is-num', metricDef(k).label)));
    thead.append(hr);
    table.append(thead);

    const tbody = el('tbody');
    items.forEach((grp) => {
      const tr = el('tr');
      const expanded = state.expandedParents.has(grp.parent_asin);
      const paTd = el('td');
      const toggleBtn = el('button', 'ffc-link-btn', `${expanded ? '▾ ' : '▸ '}${grp.parent_label}`);
      toggleBtn.type = 'button';
      toggleBtn.addEventListener('click', () => {
        if (expanded) state.expandedParents.delete(grp.parent_asin);
        else state.expandedParents.add(grp.parent_asin);
        rerender();
      });
      paTd.append(toggleBtn);

      const plTd = el('td');
      plTd.append(el('span', 'ffc-badge is-line', grp.product_line));
      tr.append(paTd, plTd, el('td', 'is-num', String(grp.child_count)), el('td', 'is-num', String(grp.campaign_count)));
      state.selectedCols.forEach((k) => {
        tr.append(el('td', 'is-num', fmtVal(grp[k], metricDef(k).fmt)));
      });
      tbody.append(tr);

      if (expanded) {
        const expTr = el('tr', 'ffc-child-row');
        const expTd = el('td');
        expTd.colSpan = 4 + state.selectedCols.length;
        const sub = el('table', 'ffc-subtable');
        const sh = el('thead');
        const shr = el('tr');
        shr.append(
          el('th', '', '子 ASIN'),
          el('th', '', 'SKU'),
          el('th', '', '品名'),
          el('th', 'is-num', '展示量'),
          el('th', 'is-num', '点击量'),
          el('th', 'is-num', '总成本'),
          el('th', 'is-num', '销售额'),
          el('th', 'is-num', '购买量'),
          el('th', 'is-num', 'ROAS')
        );
        sh.append(shr);
        sub.append(sh);
        const sb = el('tbody');
        (grp.children || []).forEach((ch) => {
          const ctr = el('tr');
          ctr.append(
            el('td', '', ch.display_asin),
            el('td', '', ch.sku || '—'),
            el('td', '', (ch.title || '—').slice(0, 48)),
            el('td', 'is-num', fmtVal(ch.impressions, 'int')),
            el('td', 'is-num', fmtVal(ch.clicks, 'int')),
            el('td', 'is-num', fmtVal(ch.total_cost, 'money')),
            el('td', 'is-num', fmtVal(ch.sales, 'money')),
            el('td', 'is-num', fmtVal(ch.purchases, 'int')),
            el('td', 'is-num', fmtVal(ch.roas, 'num2'))
          );
          sb.append(ctr);
        });
        sub.append(sb);
        expTd.append(sub);
        expTr.append(expTd);
        tbody.append(expTr);
      }
    });
    table.append(tbody);
    wrap.append(table);
    return wrap;
  }

  async function loadServerColumnsPref() {
    if (state.prefsLoaded) return;
    state.prefsLoaded = true;
    try {
      const res = await apiGet('../api/ffc/preferences/columns');
      if (Array.isArray(res?.columns) && res.columns.length) {
        const valid = res.columns.filter((k) => METRIC_DEFS.some((m) => m.key === k));
        if (valid.length) {
          state.selectedCols = valid;
          saveSelectedCols(valid);
          rerender();
        }
      }
    } catch (_) {}
  }

  async function saveServerColumnsPref(cols) {
    try {
      await fetch('../api/ffc/preferences/columns', {
        method: 'PUT',
        credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ columns: cols }),
      });
    } catch (_) {}
  }

  function moveDraftCol(fromIdx, toIdx) {
    const list = state.draftCols || [];
    if (fromIdx < 0 || toIdx < 0 || fromIdx >= list.length || toIdx >= list.length || fromIdx === toIdx) return;
    const [moved] = list.splice(fromIdx, 1);
    list.splice(toIdx, 0, moved);
    rerender();
  }

  function renderColumnsModal() {
    if (!state.colModalOpen) return null;
    if (!Array.isArray(state.draftCols)) state.draftCols = [...state.selectedCols];
    const working = state.draftCols;

    const backdrop = el('div', 'ffc-modal-backdrop');
    const modal = el('div', 'ffc-modal');

    const head = el('div', 'ffc-modal-head');
    head.append(el('strong', '', '自定义指标列（可拖拽排序，应用后永久保存）'));
    const closeBtn = el('button', 'btn', '关闭');
    closeBtn.type = 'button';
    closeBtn.addEventListener('click', () => {
      state.colModalOpen = false;
      state.draftCols = null;
      rerender();
    });
    head.append(closeBtn);

    const body = el('div', 'ffc-modal-body');
    const left = el('div');
    const tabs = el('div', 'ffc-toolbar-group');
    tabs.style.marginBottom = '8px';
    [
      { key: 'all', label: '全部' },
      { key: 'traffic', label: '流量' },
      { key: 'spend', label: '花费/转化' },
      { key: 'ntb', label: '新客/品牌' },
      { key: 'detail', label: '详情/加购' },
    ].forEach((t) => {
      const b = el('button', `ffc-seg-btn${state.colCatTab === t.key ? ' is-active' : ''}`, t.label);
      b.type = 'button';
      b.addEventListener('click', () => {
        state.colCatTab = t.key;
        rerender();
      });
      tabs.append(b);
    });

    const search = el('input', 'ffc-input');
    search.placeholder = '搜索指标…';
    search.value = state.colSearch;
    search.style.width = '100%';
    search.style.marginBottom = '8px';
    search.addEventListener('input', () => {
      state.colSearch = search.value.trim().toLowerCase();
      rerender();
    });

    const availList = el('div', 'ffc-col-list');
    METRIC_DEFS.filter((d) => {
      if (state.colCatTab !== 'all' && d.cat !== state.colCatTab) return false;
      if (state.colSearch && !d.label.toLowerCase().includes(state.colSearch) && !d.key.includes(state.colSearch)) return false;
      return true;
    }).forEach((d) => {
      const row = el('label', 'ffc-col-item');
      const cb = document.createElement('input');
      cb.type = 'checkbox';
      cb.checked = working.includes(d.key);
      cb.addEventListener('change', () => {
        if (cb.checked) {
          if (!working.includes(d.key)) working.push(d.key);
        } else {
          state.draftCols = working.filter((k) => k !== d.key);
        }
        rerender();
      });
      row.append(el('span', '', d.label), cb);
      availList.append(row);
    });
    left.append(tabs, search, availList);

    const right = el('div');
    right.append(el('div', 'ffc-kpi-label', `已选列 (${working.length}) · 拖动 ⋮⋮ 调整顺序`));
    const selList = el('div', 'ffc-col-list');
    selList.style.marginTop = '8px';
    working.forEach((k, idx) => {
      const item = el('div', 'ffc-col-item is-draggable');
      item.draggable = true;
      item.dataset.colIndex = String(idx);

      item.addEventListener('dragstart', (e) => {
        state.dragColIndex = idx;
        item.classList.add('is-dragging');
        if (e.dataTransfer) {
          e.dataTransfer.effectAllowed = 'move';
          e.dataTransfer.setData('text/plain', String(idx));
        }
      });
      item.addEventListener('dragover', (e) => {
        e.preventDefault();
        if (e.dataTransfer) e.dataTransfer.dropEffect = 'move';
        item.classList.add('is-drag-over');
      });
      item.addEventListener('dragleave', () => {
        item.classList.remove('is-drag-over');
      });
      item.addEventListener('drop', (e) => {
        e.preventDefault();
        item.classList.remove('is-drag-over');
        const from = state.dragColIndex;
        state.dragColIndex = null;
        if (from !== null && from !== idx) {
          moveDraftCol(from, idx);
        }
      });
      item.addEventListener('dragend', () => {
        state.dragColIndex = null;
        item.classList.remove('is-dragging', 'is-drag-over');
      });

      const labelWrap = el('span', 'ffc-col-item-label');
      labelWrap.append(el('span', 'ffc-drag-handle', '⋮⋮'), el('span', '', `${idx + 1}. ${metricDef(k).label}`));

      const actions = el('span', 'ffc-col-item-actions');
      const upBtn = el('button', 'ffc-col-mini-btn', '↑');
      upBtn.type = 'button';
      upBtn.title = '上移';
      upBtn.disabled = idx === 0;
      upBtn.addEventListener('click', () => moveDraftCol(idx, idx - 1));

      const downBtn = el('button', 'ffc-col-mini-btn', '↓');
      downBtn.type = 'button';
      downBtn.title = '下移';
      downBtn.disabled = idx === working.length - 1;
      downBtn.addEventListener('click', () => moveDraftCol(idx, idx + 1));

      const rm = el('button', 'ffc-col-mini-btn', '移除');
      rm.type = 'button';
      rm.addEventListener('click', () => {
        state.draftCols = working.filter((x) => x !== k);
        rerender();
      });

      actions.append(upBtn, downBtn, rm);
      item.append(labelWrap, actions);
      selList.append(item);
    });
    right.append(selList);

    body.append(left, right);

    const foot = el('div', 'ffc-modal-foot');
    const resetBtn = el('button', 'btn', '恢复默认');
    resetBtn.type = 'button';
    resetBtn.addEventListener('click', () => {
      state.draftCols = [...DEFAULT_COLS];
      rerender();
    });
    const doneBtn = el('button', 'btn btn-solid', '应用并保存');
    doneBtn.type = 'button';
    doneBtn.addEventListener('click', () => {
      if (!working.length) return;
      state.selectedCols = [...working];
      saveSelectedCols(state.selectedCols);
      saveServerColumnsPref(state.selectedCols);
      state.colModalOpen = false;
      state.draftCols = null;
      rerender();
    });
    foot.append(resetBtn, doneBtn);

    modal.append(head, body, foot);
    backdrop.append(modal);
    return backdrop;
  }

  function renderDetailToolbar() {
    const card = el('section', 'ffc-card');
    const bar = el('div', 'ffc-toolbar');
    const left = el('div', 'ffc-toolbar-group');

    const searchInp = el('input', 'ffc-input');
    searchInp.type = 'search';
    searchInp.placeholder = '搜索 ASIN / SKU / 品名…';
    searchInp.value = state.search;
    searchInp.addEventListener('keydown', (e) => {
      if (e.key === 'Enter') {
        state.search = searchInp.value.trim();
        loadData();
      }
    });

    const filterOpts = state.detail?.filter_options || {};
    const plSel = el('select', 'ffc-select');
    const plOpt0 = el('option', '', '全部产品线');
    plOpt0.value = '';
    plSel.append(plOpt0);
    (filterOpts.product_lines || []).forEach((pl) => {
      const opt = el('option', '', pl);
      opt.value = pl;
      if (state.productLine === pl) opt.selected = true;
      plSel.append(opt);
    });
    plSel.addEventListener('change', () => {
      state.productLine = plSel.value;
      loadData();
    });

    const paSel = el('select', 'ffc-select');
    const paOpt0 = el('option', '', '全部父体 ASIN');
    paOpt0.value = '';
    paSel.append(paOpt0);
    (filterOpts.parent_asins || []).forEach((pa) => {
      const opt = el('option', '', pa.label);
      opt.value = pa.parent_asin;
      if (state.parentAsin === pa.parent_asin) opt.selected = true;
      paSel.append(opt);
    });
    paSel.addEventListener('change', () => {
      state.parentAsin = paSel.value;
      loadData();
    });

    const queryBtn = el('button', 'btn btn-solid', '查询');
    queryBtn.type = 'button';
    queryBtn.addEventListener('click', () => {
      state.search = searchInp.value.trim();
      loadData();
    });

    left.append(searchInp, plSel, paSel, queryBtn);

    const right = el('div', 'ffc-toolbar-group');
    const presetSel = el('select', 'ffc-select');
    presetSel.ariaLabel = '日期预设';
    DATE_PRESETS.forEach((p) => {
      const opt = el('option', '', p.label);
      opt.value = p.key;
      if (p.key === state.datePreset) opt.selected = true;
      presetSel.append(opt);
    });
    presetSel.addEventListener('change', () => {
      state.datePreset = presetSel.value;
      if (state.datePreset !== 'custom') {
        const r = computePresetRange(state.datePreset);
        state.startDate = r.start;
        state.endDate = r.end;
        loadData();
      } else {
        rerender();
      }
    });

    const startInp = el('input', 'ffc-input ffc-date-input');
    startInp.type = 'date';
    startInp.value = state.startDate;
    startInp.addEventListener('change', () => {
      state.datePreset = 'custom';
      state.startDate = startInp.value;
      loadData();
    });

    const dateSep = el('span', 'ffc-date-sep', '~');

    const endInp = el('input', 'ffc-input ffc-date-input');
    endInp.type = 'date';
    endInp.value = state.endDate;
    endInp.addEventListener('change', () => {
      state.datePreset = 'custom';
      state.endDate = endInp.value;
      loadData();
    });

    const seg = el('div', 'ffc-segmented');
    [
      { key: 'products', label: '按商品查看' },
      { key: 'parent_asins', label: '按父体 ASIN 分组' },
    ].forEach((m) => {
      const btn = el('button', `ffc-seg-btn${state.detailViewMode === m.key ? ' is-active' : ''}`, m.label);
      btn.type = 'button';
      btn.addEventListener('click', () => {
        if (state.detailViewMode !== m.key) {
          state.detailViewMode = m.key;
          rerender();
        }
      });
      seg.append(btn);
    });

    const colsBtn = el('button', 'btn', '列设置');
    colsBtn.type = 'button';
    colsBtn.addEventListener('click', () => {
      state.draftCols = [...state.selectedCols];
      state.colModalOpen = true;
      rerender();
    });

    const exportBtn = el('button', 'btn', '导出 CSV');
    exportBtn.type = 'button';
    exportBtn.addEventListener('click', () => {
      const qs = buildParams({
        campaign_id: state.detailCampaignId,
        view: state.detailViewMode,
        scope: state.detailProductScope,
      });
      window.open(`../api/ffc/export?${qs}`, '_blank', 'noopener');
    });

    right.append(presetSel, startInp, dateSep, endInp, seg, colsBtn, exportBtn);
    bar.append(left, right);
    card.append(bar);
    return card;
  }

  function renderProductTypeBadge(code, text) {
    const cls = code === 'both' ? 'is-type-both' : code === 'advertised' ? 'is-type-adv' : 'is-type-conv';
    return el('span', `ffc-badge ${cls}`, text);
  }

  function groupDetailItemsByParent(items, scope) {
    const groups = new Map();
    items.forEach((r) => {
      const key = r.is_brand_or_multi ? '__BRAND_OR_MULTI__' : (r.parent_asin || r.display_asin);
      if (!groups.has(key)) {
        groups.set(key, {
          parent_asin: key,
          parent_label: r.is_brand_or_multi ? '— 品牌/多产品广告' : key,
          product_line: r.product_line || '未分组',
          is_brand_or_multi: Boolean(r.is_brand_or_multi),
          children: [],
          impressions: 0,
          viewable_impressions: 0,
          clicks: 0,
          total_cost: 0,
          sales: 0,
          long_term_sales: 0,
          purchases: 0,
          units_sold: 0,
          detail_page_views: 0,
          add_to_cart: 0,
          new_to_brand_purchases: 0,
          new_to_brand_sales: 0,
          converted_sales: 0,
          converted_purchases: 0,
          converted_ntb_sales: 0,
          sales_from_clicks: 0,
        });
      }
      const g = groups.get(key);
      g.children.push(r);
      g.impressions += Number(r.impressions || 0);
      g.viewable_impressions += Number(r.viewable_impressions || 0);
      g.clicks += Number(r.clicks || 0);
      g.total_cost += Number(r.total_cost || 0);
      g.sales += Number(r.sales || 0);
      g.long_term_sales += Number(r.long_term_sales || 0);
      g.purchases += Number(r.purchases || 0);
      g.units_sold += Number(r.units_sold || 0);
      g.detail_page_views += Number(r.detail_page_views || 0);
      g.add_to_cart += Number(r.add_to_cart || 0);
      g.new_to_brand_purchases += Number(r.new_to_brand_purchases || 0);
      g.new_to_brand_sales += Number(r.new_to_brand_sales || 0);
      g.converted_sales += Number(r.converted_sales || 0);
      g.converted_purchases += Number(r.converted_purchases || 0);
      g.converted_ntb_sales += Number(r.converted_ntb_sales || 0);
      g.sales_from_clicks += Number(r.sales_from_clicks || 0);
    });
    const out = Array.from(groups.values()).map((g) => ({
      ...g,
      child_count: g.children.length,
      ctr: g.impressions > 0 ? g.clicks / g.impressions : null,
      cpc: g.clicks > 0 ? g.total_cost / g.clicks : null,
      roas: g.total_cost > 0 ? g.sales / g.total_cost : null,
      acos: g.sales > 0 ? g.total_cost / g.sales : null,
      cpa: g.purchases > 0 ? g.total_cost / g.purchases : null,
      cvr: g.clicks > 0 ? g.purchases / g.clicks : null,
      vcpm: g.viewable_impressions > 0 ? g.total_cost / (g.viewable_impressions / 1000) : null,
      vtr: g.impressions > 0 ? g.viewable_impressions / g.impressions : null,
      long_term_roas: g.total_cost > 0 ? g.long_term_sales / g.total_cost : null,
      ntb_purchase_rate: g.purchases > 0 ? g.new_to_brand_purchases / g.purchases : null,
      ntb_sales_rate: g.sales > 0 ? g.new_to_brand_sales / g.sales : null,
    }));
    out.sort((a, b) => {
      if (a.is_brand_or_multi !== b.is_brand_or_multi) return a.is_brand_or_multi ? 1 : -1;
      return (b.total_cost - a.total_cost) || ((b.converted_sales || b.sales) - (a.converted_sales || a.sales));
    });
    return out;
  }

  function renderPromoStatusBadge(row) {
    if (row.is_currently_active === true) return el('span', 'ffc-badge is-enabled', '● 在投');
    if (row.is_currently_active === false) return el('span', 'ffc-badge', '已暂停/移除');
    if (row.is_brand_or_multi) return el('span', 'ffc-badge is-line', '品牌/多产品');
    return el('span', 'ffc-badge', '—');
  }

  function renderDetailView() {
    const shell = el('div', 'ffc-shell');
    const backCard = el('div', 'ffc-card ffc-toolbar');
    const leftHead = el('div', 'ffc-toolbar-group');
    const backBtn = el('button', 'btn', '← 返回活动列表');
    backBtn.type = 'button';
    backBtn.addEventListener('click', () => {
      state.pageMode = 'list';
      state.detailCampaignId = null;
      state.detailProducts = null;
      state.search = '';
      loadData();
    });
    const camp = state.detail?.campaign;
    const titleSpan = el('strong', '', camp ? `${camp.campaign_name} (${camp.campaign_id})` : '活动详情');
    leftHead.append(backBtn, titleSpan);
    if (camp) {
      leftHead.append(formatStatusBadge(camp.state));
      if (camp.budget_amount != null) {
        leftHead.append(el('span', 'ffc-badge is-line', `预算 ${formatBudgetCell(camp)}`));
      }
      if (state.detail.active_advertised_total != null) {
        leftHead.append(el('span', 'ffc-badge is-enabled', `当前在投 ${state.detail.active_advertised_total} 件`));
      }
    }
    backCard.append(leftHead);
    if (camp && state.canEdit) {
      const editBtn = el('button', 'btn btn-solid', '编辑活动');
      editBtn.type = 'button';
      editBtn.addEventListener('click', () => openEditModal(camp));
      backCard.append(editBtn);
    }
    shell.append(backCard);

    if (!camp) {
      if (state.loading) shell.append(el('div', 'ffc-card ffc-empty', '正在加载活动详情…'));
      return shell;
    }

    shell.append(renderDetailToolbar());

    const strip = el('div', 'ffc-overview-strip');
    const series = state.detail.series || [];
    [
      { key: 'impressions', label: '展示量', fmt: 'int', color: '#0ea5e9' },
      { key: 'viewable_impressions', label: '可见展示量', fmt: 'int', color: '#38bdf8' },
      { key: 'clicks', label: '点击量', fmt: 'int', color: '#6366f1' },
      { key: 'total_cost', label: '总成本', fmt: 'money', color: '#f59e0b' },
      { key: 'sales', label: '销售额', fmt: 'money', color: '#10b981' },
      { key: 'purchases', label: '购买量', fmt: 'int', color: '#16a34a' },
      { key: 'roas', label: 'ROAS', fmt: 'num2', color: '#8b5cf6' },
    ].forEach((cell) => {
      const box = el('div', 'ffc-kpi-cell');
      box.append(
        el('div', 'ffc-kpi-label', cell.label),
        el('div', 'ffc-kpi-val', fmtVal(camp[cell.key], cell.fmt)),
        renderSparkline(series, cell.key, cell.color)
      );
      strip.append(box);
    });
    shell.append(strip);

    shell.append(renderMultiChart(series, camp));

    const prodCard = el('section', 'ffc-card');
    const prodHead = el('div', 'ffc-chart-header');
    prodHead.append(el('span', 'ffc-chart-title', '商品效果明细'));

    const allTotal = state.detail.all_products_total ?? state.detailProducts?.all_total ?? 0;
    const advTotal = state.detail.advertised_products_total ?? state.detailProducts?.advertised_total ?? 0;
    const convTotal = state.detail.converted_products_total ?? state.detailProducts?.converted_total ?? 0;
    const activeAdvTotal = state.detail.active_advertised_total ?? state.detailProducts?.active_advertised_total ?? 0;
    const headControls = el('div', 'ffc-toolbar-group');
    if (state.detailProductScope !== 'converted') {
      const stSel = el('select', 'ffc-select');
      stSel.ariaLabel = '投放状态筛选';
      [
        { value: 'all', label: '全部投放状态（含历史）' },
        { value: 'active', label: `仅看当前在投 (${activeAdvTotal})` },
        { value: 'inactive', label: '仅看已暂停/移除' },
      ].forEach((o) => {
        const opt = el('option', '', o.label);
        opt.value = o.value;
        if (state.detailPromoStatus === o.value) opt.selected = true;
        stSel.append(opt);
      });
      stSel.addEventListener('change', () => {
        state.detailPromoStatus = stSel.value;
        loadData();
      });
      headControls.append(stSel);
    }
    const seg = el('div', 'ffc-segmented');
    [
      { key: 'all', label: `全部商品 (${allTotal})` },
      { key: 'advertised', label: `推广的商品 (${advTotal})` },
      { key: 'converted', label: `达成转化的商品 (${convTotal})` },
    ].forEach((opt) => {
      const btn = el('button', `ffc-seg-btn${state.detailProductScope === opt.key ? ' is-active' : ''}`, opt.label);
      btn.type = 'button';
      btn.addEventListener('click', () => {
        if (state.detailProductScope !== opt.key) {
          state.detailProductScope = opt.key;
          if (opt.key === 'converted') state.detailPromoStatus = 'all';
          loadData();
        }
      });
      seg.append(btn);
    });
    headControls.append(seg);
    prodHead.append(headControls);
    prodCard.append(prodHead);

    if (state.detailProductScope !== 'converted') {
      const notice = el('div', 'ffc-notice', '全流域广告活动可能包含品牌级别广告及多产品广告。此类广告不会显示具体推广的商品（表格中以 — 标识）。');
      notice.style.marginBottom = '12px';
      prodCard.append(notice);
    }

    const items = state.detailProducts?.items || [];
    const wrap = el('div', 'ffc-table-wrap');
    if (!items.length) {
      wrap.append(el('div', 'ffc-empty', state.loading ? '正在加载商品明细…' : '当前筛选条件下暂无商品数据'));
      prodCard.append(wrap);
      shell.append(prodCard);
      return shell;
    }

    const tbl = el('table', 'ffc-table');
    const thead = el('thead');
    const hr = el('tr');
    const scope = state.detailProductScope;
    const isParentMode = state.detailViewMode === 'parent_asins';

    if (isParentMode) {
      const grouped = groupDetailItemsByParent(items, scope);
      if (scope === 'converted') {
        hr.append(
          el('th', '', '父体 ASIN'),
          el('th', '', '产品线'),
          el('th', 'is-num', '子 ASIN 数'),
          el('th', 'is-num', '已售商品数量'),
          el('th', 'is-num', '购买量'),
          el('th', 'is-num', '品牌新客购买量'),
          el('th', 'is-num', '销售额'),
          el('th', 'is-num', '品牌新客销售额'),
          el('th', 'is-num', '点击归因销售额')
        );
      } else {
        hr.append(el('th', '', '父体 ASIN'), el('th', '', '产品线'), el('th', 'is-num', '子 ASIN 数'));
        state.selectedCols.forEach((k) => hr.append(el('th', 'is-num', metricDef(k).label)));
        if (scope === 'all') {
          hr.append(el('th', 'is-num', '转化购买量'), el('th', 'is-num', '转化销售额'));
        }
      }
      thead.append(hr);
      tbl.append(thead);

      const tbody = el('tbody');
      grouped.forEach((grp) => {
        const tr = el('tr');
        const expanded = state.expandedDetailParents.has(grp.parent_asin);
        const paTd = el('td');
        const toggleBtn = el('button', 'ffc-link-btn', `${expanded ? '▾ ' : '▸ '}${grp.parent_label}`);
        toggleBtn.type = 'button';
        toggleBtn.addEventListener('click', () => {
          if (expanded) state.expandedDetailParents.delete(grp.parent_asin);
          else state.expandedDetailParents.add(grp.parent_asin);
          rerender();
        });
        paTd.append(toggleBtn);

        const plTd = el('td');
        plTd.append(el('span', 'ffc-badge is-line', grp.product_line));
        tr.append(paTd, plTd, el('td', 'is-num', String(grp.child_count)));

        if (scope === 'converted') {
          tr.append(
            el('td', 'is-num', fmtVal(grp.units_sold, 'int')),
            el('td', 'is-num', fmtVal(grp.purchases, 'int')),
            el('td', 'is-num', fmtVal(grp.new_to_brand_purchases, 'int')),
            el('td', 'is-num', fmtVal(grp.sales, 'money')),
            el('td', 'is-num', fmtVal(grp.new_to_brand_sales, 'money')),
            el('td', 'is-num', fmtVal(grp.sales_from_clicks, 'money'))
          );
        } else {
          state.selectedCols.forEach((k) => {
            tr.append(el('td', 'is-num', fmtVal(grp[k], metricDef(k).fmt)));
          });
          if (scope === 'all') {
            tr.append(
              el('td', 'is-num', fmtVal(grp.converted_purchases, 'int')),
              el('td', 'is-num', fmtVal(grp.converted_sales, 'money'))
            );
          }
        }
        tbody.append(tr);

        if (expanded) {
          const expTr = el('tr', 'ffc-child-row');
          const expTd = el('td');
          expTd.colSpan = hr.children.length;
          const sub = el('table', 'ffc-subtable');
          sub.innerHTML = scope === 'converted'
            ? '<thead><tr><th>子 ASIN</th><th>SKU</th><th>相关性</th><th class="is-num">已售件数</th><th class="is-num">购买量</th><th class="is-num">销售额</th><th class="is-num">新客销售额</th></tr></thead>'
            : '<thead><tr><th>子 ASIN</th><th>SKU</th><th>类型</th><th class="is-num">展示量</th><th class="is-num">点击量</th><th class="is-num">总成本</th><th class="is-num">推广销售额</th><th class="is-num">转化销售额</th></tr></thead>';
          const sb = el('tbody');
          grp.children.forEach((ch) => {
            const ctr = el('tr');
            if (scope === 'converted') {
              ctr.append(
                el('td', '', ch.display_asin),
                el('td', '', ch.sku || '—'),
                el('td', '', ch.product_relevance || '—'),
                el('td', 'is-num', fmtVal(ch.units_sold, 'int')),
                el('td', 'is-num', fmtVal(ch.purchases, 'int')),
                el('td', 'is-num', fmtVal(ch.sales, 'money')),
                el('td', 'is-num', fmtVal(ch.new_to_brand_sales, 'money'))
              );
            } else {
              const tTd = el('td');
              tTd.append(renderProductTypeBadge(ch.product_type_code || 'advertised', ch.product_type || '推广'));
              ctr.append(
                el('td', '', ch.display_asin),
                el('td', '', ch.sku || '—'),
                tTd,
                el('td', 'is-num', fmtVal(ch.impressions, 'int')),
                el('td', 'is-num', fmtVal(ch.clicks, 'int')),
                el('td', 'is-num', fmtVal(ch.total_cost, 'money')),
                el('td', 'is-num', fmtVal(ch.sales, 'money')),
                el('td', 'is-num', fmtVal(ch.converted_sales ?? 0, 'money'))
              );
            }
            sb.append(ctr);
          });
          sub.append(sb);
          expTd.append(sub);
          expTr.append(expTd);
          tbody.append(expTr);
        }
      });
      tbl.append(tbody);
      wrap.append(tbl);
      prodCard.append(wrap);
      shell.append(prodCard);
      const modal = renderColumnsModal();
      if (modal) shell.append(modal);
      const editM = renderEditModal();
      if (editM) shell.append(editM);
      return shell;
    }

    if (scope === 'all') {
      hr.append(
        el('th', '', 'ASIN'),
        el('th', '', 'SKU'),
        el('th', '', '父体 ASIN'),
        el('th', '', '产品线'),
        el('th', '', '商品类型'),
        el('th', '', '投放状态'),
        el('th', 'is-num', '展示量'),
        el('th', 'is-num', '点击量'),
        el('th', 'is-num', '总成本'),
        el('th', 'is-num', '推广销售额'),
        el('th', 'is-num', 'ROAS'),
        el('th', 'is-num', '转化购买量'),
        el('th', 'is-num', '转化销售额'),
        el('th', 'is-num', '新客转化销售'),
        el('th', '', '相关性')
      );
    } else if (scope === 'advertised') {
      hr.append(
        el('th', '', '推广 ASIN'),
        el('th', '', 'SKU'),
        el('th', '', '父体 ASIN'),
        el('th', '', '产品线'),
        el('th', '', '投放状态')
      );
      state.selectedCols.forEach((k) => hr.append(el('th', 'is-num', metricDef(k).label)));
    } else {
      hr.append(
        el('th', '', '转化 ASIN'),
        el('th', '', 'SKU'),
        el('th', '', '父体 ASIN'),
        el('th', '', '产品线'),
        el('th', '', '相关性'),
        el('th', 'is-num', '已售商品数量'),
        el('th', 'is-num', '购买量'),
        el('th', 'is-num', '品牌新客购买量'),
        el('th', 'is-num', '销售额'),
        el('th', 'is-num', '品牌新客销售额'),
        el('th', 'is-num', '点击归因销售额')
      );
    }
    thead.append(hr);
    tbl.append(thead);

    const tbody = el('tbody');
    items.forEach((r) => {
      const tr = el('tr');
      if (scope === 'all') {
        const typeTd = el('td');
        typeTd.append(renderProductTypeBadge(r.product_type_code, r.product_type));
        const promoTd = el('td');
        promoTd.append(renderPromoStatusBadge(r));
        tr.append(
          el('td', '', r.display_asin),
          el('td', '', r.sku || '—'),
          el('td', '', r.is_brand_or_multi ? '—' : r.parent_asin),
          el('td', '', r.product_line),
          typeTd,
          promoTd,
          el('td', 'is-num', fmtVal(r.impressions, 'int')),
          el('td', 'is-num', fmtVal(r.clicks, 'int')),
          el('td', 'is-num', fmtVal(r.total_cost, 'money')),
          el('td', 'is-num', fmtVal(r.sales, 'money')),
          el('td', 'is-num', fmtVal(r.roas, 'num2')),
          el('td', 'is-num', fmtVal(r.converted_purchases, 'int')),
          el('td', 'is-num', fmtVal(r.converted_sales, 'money')),
          el('td', 'is-num', fmtVal(r.converted_ntb_sales, 'money')),
          el('td', '', r.product_relevance || '—')
        );
      } else if (scope === 'advertised') {
        const promoTd = el('td');
        promoTd.append(renderPromoStatusBadge(r));
        tr.append(
          el('td', '', r.display_asin),
          el('td', '', r.sku || '—'),
          el('td', '', r.is_brand_or_multi ? '—' : r.parent_asin),
          el('td', '', r.product_line),
          promoTd
        );
        state.selectedCols.forEach((k) => tr.append(el('td', 'is-num', fmtVal(r[k], metricDef(k).fmt))));
      } else {
        tr.append(
          el('td', '', r.display_asin),
          el('td', '', r.sku || '—'),
          el('td', '', r.parent_asin || '—'),
          el('td', '', r.product_line),
          el('td', '', r.product_relevance || '—'),
          el('td', 'is-num', fmtVal(r.units_sold, 'int')),
          el('td', 'is-num', fmtVal(r.purchases, 'int')),
          el('td', 'is-num', fmtVal(r.new_to_brand_purchases, 'int')),
          el('td', 'is-num', fmtVal(r.sales, 'money')),
          el('td', 'is-num', fmtVal(r.new_to_brand_sales, 'money')),
          el('td', 'is-num', fmtVal(r.sales_from_clicks, 'money'))
        );
      }
      tbody.append(tr);
    });
    tbl.append(tbody);
    wrap.append(tbl);
    prodCard.append(wrap);
    shell.append(prodCard);
    const modal = renderColumnsModal();
    if (modal) shell.append(modal);
    const editM = renderEditModal();
    if (editM) shell.append(editM);
    return shell;
  }

  async function openEditModal(campaign) {
    let detailObj = state.detail && state.detail.campaign?.campaign_id === campaign.campaign_id ? state.detail : null;
    state.editModal = {
      campaign,
      tab: 'basic',
      loadingDetail: !detailObj,
      detail: detailObj,
      name: String(campaign.campaign_name || ''),
      state: String(campaign.state || 'ENABLED').toUpperCase(),
      budget_amount: campaign.budget_amount != null ? String(campaign.budget_amount) : '100',
      start_date: String(detailObj?.settings?.start_date || campaign.start_date || '').slice(0, 10),
      end_date: String(detailObj?.settings?.end_date || campaign.end_date || '').slice(0, 10),
      orig_end_date: String(detailObj?.settings?.end_date || campaign.end_date || '').slice(0, 10),
      goal: String(detailObj?.settings?.goal || campaign.goal || 'GROW_SALES'),
      orig_goal: String(detailObj?.settings?.goal || campaign.goal || 'GROW_SALES'),
      roas_threshold: detailObj?.settings?.roas_threshold != null ? String(detailObj.settings.roas_threshold) : '',
      orig_roas_threshold: detailObj?.settings?.roas_threshold != null ? String(detailObj.settings.roas_threshold) : '',
      activeProducts: detailObj?.settings?.active_products ? [...detailObj.settings.active_products] : [],
      origAsins: (detailObj?.settings?.active_products || []).map((x) => x.asin),
      addAsinQuery: '',
      catalogResults: [],
      creativeAssets: detailObj?.settings?.creative_assets || [],
      brandLogos: detailObj?.settings?.brand_logos || [],
      headlines: detailObj?.settings?.headlines || [],
      assetFilter: 'all',
      targets: detailObj?.targets || [],
      negInput: '',
      negMatchType: 'EXACT',
      reason: '',
      confirming: false,
      submitting: false,
      error: null,
    };
    rerender();

    if (!detailObj) {
      try {
        const qs = buildParams();
        detailObj = await apiGet(`../api/ffc/campaigns/${encodeURIComponent(campaign.campaign_id)}?${qs}`);
        if (state.editModal && state.editModal.campaign.campaign_id === campaign.campaign_id) {
          const m = state.editModal;
          m.loadingDetail = false;
          m.detail = detailObj;
          m.start_date = String(detailObj?.settings?.start_date || '').slice(0, 10);
          m.end_date = String(detailObj?.settings?.end_date || '').slice(0, 10);
          m.orig_end_date = m.end_date;
          m.goal = String(detailObj?.settings?.goal || 'GROW_SALES');
          m.orig_goal = m.goal;
          m.roas_threshold = detailObj?.settings?.roas_threshold != null ? String(detailObj.settings.roas_threshold) : '';
          m.orig_roas_threshold = m.roas_threshold;
          m.activeProducts = [...(detailObj?.settings?.active_products || [])];
          m.origAsins = m.activeProducts.map((x) => x.asin);
          m.creativeAssets = detailObj?.settings?.creative_assets || [];
          m.brandLogos = detailObj?.settings?.brand_logos || [];
          m.headlines = detailObj?.settings?.headlines || [];
          m.targets = detailObj?.targets || [];
          rerender();
        }
      } catch (err) {
        if (state.editModal) {
          state.editModal.loadingDetail = false;
          state.editModal.error = err?.message || String(err);
          rerender();
        }
      }
    }
  }

  function buildEditPayload(m) {
    const orig = m.campaign;
    const payload = { country_code: state.country, reason: m.reason.trim() };
    const newName = m.name.trim();
    if (newName !== orig.campaign_name) payload.name = newName;
    if (m.state !== orig.state) payload.state = m.state;
    const newBud = Number(m.budget_amount);
    if (Number.isFinite(newBud) && newBud !== Number(orig.budget_amount ?? -1)) {
      payload.budget_amount = newBud;
    }
    if (m.end_date !== m.orig_end_date) {
      if (!m.end_date) payload.clear_end_date = true;
      else payload.end_date = m.end_date;
    }
    if (m.goal !== m.orig_goal) {
      payload.goal = m.goal;
    }
    if (m.roas_threshold !== m.orig_roas_threshold) {
      if (!m.roas_threshold.trim()) payload.clear_roas_threshold = true;
      else payload.roas_threshold = Number(m.roas_threshold);
    }
    const currSet = new Set(m.activeProducts.map((x) => x.asin));
    const origSet = new Set(m.origAsins);
    const added = [...currSet].filter((a) => !origSet.has(a));
    const removed = [...origSet].filter((a) => !currSet.has(a));
    if (added.length) payload.add_asins = added;
    if (removed.length) payload.remove_asins = removed;
    return payload;
  }

  async function submitEditModal() {
    const m = state.editModal;
    if (!m || m.submitting) return;
    const payload = buildEditPayload(m);
    m.submitting = true;
    m.error = null;
    rerender();
    try {
      const resp = await fetch(`../api/ffc/campaigns/${encodeURIComponent(m.campaign.campaign_id)}`, {
        method: 'PATCH',
        credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok) throw new Error(data?.detail || `HTTP ${resp.status}`);
      state.editModal = null;
      await loadData();
    } catch (err) {
      m.submitting = false;
      m.error = err?.message || String(err);
      rerender();
    }
  }

  async function searchCatalogForEdit(q) {
    const m = state.editModal;
    if (!m) return;
    try {
      const res = await apiGet(`../api/ffc/catalog-asins?country_code=${encodeURIComponent(state.country)}&q=${encodeURIComponent(q)}&limit=25`);
      if (state.editModal) {
        state.editModal.catalogResults = res.items || [];
        rerender();
      }
    } catch (err) {
      if (state.editModal) {
        state.editModal.error = err?.message || String(err);
        rerender();
      }
    }
  }

  async function addNegativesInModal() {
    const m = state.editModal;
    if (!m || m.submitting) return;
    const lines = m.negInput.split(/\r?\n/).map((s) => s.trim()).filter(Boolean);
    if (!lines.length) {
      m.error = '请输入至少一个否定关键词';
      rerender();
      return;
    }
    m.submitting = true;
    m.error = null;
    rerender();
    try {
      const kws = lines.map((kw) => ({ keyword: kw, match_type: m.negMatchType }));
      const resp = await fetch(`../api/ffc/campaigns/${encodeURIComponent(m.campaign.campaign_id)}/negatives`, {
        method: 'POST',
        credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ country_code: state.country, keywords: kws }),
      });
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok) throw new Error(data?.detail || `HTTP ${resp.status}`);
      m.negInput = '';
      const qs = buildParams();
      const fresh = await apiGet(`../api/ffc/campaigns/${encodeURIComponent(m.campaign.campaign_id)}?${qs}`);
      m.targets = fresh.targets || [];
      m.submitting = false;
      rerender();
    } catch (err) {
      m.submitting = false;
      m.error = err?.message || String(err);
      rerender();
    }
  }

  async function deleteNegativeInModal(targetId) {
    const m = state.editModal;
    if (!m || m.submitting) return;
    m.submitting = true;
    m.error = null;
    rerender();
    try {
      const resp = await fetch(
        `../api/ffc/campaigns/${encodeURIComponent(m.campaign.campaign_id)}/negatives/${encodeURIComponent(targetId)}?country_code=${encodeURIComponent(state.country)}`,
        { method: 'DELETE', credentials: 'same-origin' }
      );
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok) throw new Error(data?.detail || `HTTP ${resp.status}`);
      m.targets = m.targets.filter((t) => t.target_id !== targetId);
      m.submitting = false;
      rerender();
    } catch (err) {
      m.submitting = false;
      m.error = err?.message || String(err);
      rerender();
    }
  }

  function renderEditModal() {
    const m = state.editModal;
    if (!m) return null;
    const orig = m.campaign;
    const backdrop = el('div', 'ffc-modal-backdrop');
    const modal = el('div', 'ffc-modal');
    modal.style.width = 'min(860px, 95vw)';

    const head = el('div', 'ffc-modal-head');
    head.append(el('strong', '', m.confirming ? '确认提交修改到亚马逊线上' : `广告活动设置 · ${orig.campaign_name}`));
    const closeBtn = el('button', 'btn', '关闭');
    closeBtn.type = 'button';
    closeBtn.disabled = m.submitting;
    closeBtn.addEventListener('click', () => {
      state.editModal = null;
      rerender();
    });
    head.append(closeBtn);
    modal.append(head);

    if (!m.confirming) {
      const tabs = el('div', 'ffc-edit-tabs');
      [
        { key: 'basic', label: '基础与目标设置' },
        { key: 'products', label: `在投商品管理 (${m.activeProducts.length})` },
        { key: 'assets', label: `广告素材预览 (${m.creativeAssets.length})` },
        { key: 'negatives', label: `否定关键词 (${m.targets.length})` },
      ].forEach((t) => {
        const b = el('button', `ffc-seg-btn${m.tab === t.key ? ' is-active' : ''}`, t.label);
        b.type = 'button';
        b.addEventListener('click', () => {
          m.tab = t.key;
          m.error = null;
          if (t.key === 'products' && !m.catalogResults.length) {
            searchCatalogForEdit('');
          } else {
            rerender();
          }
        });
        tabs.append(b);
      });
      modal.append(tabs);
    }

    const body = el('div', 'ffc-edit-scroll');
    if (m.loadingDetail) {
      body.append(el('div', 'ffc-empty', '正在加载活动完整设置…'));
    } else if (m.confirming) {
      const payload = buildEditPayload(m);
      const diffBox = el('div', 'ffc-diff-box');
      if (payload.name) {
        const r = el('div', 'ffc-diff-row');
        r.append(el('span', '', '活动名称'), el('strong', '', `${orig.campaign_name} → ${payload.name}`));
        diffBox.append(r);
      }
      if (payload.state) {
        const r = el('div', 'ffc-diff-row');
        r.append(el('span', '', '投放状态'), el('strong', '', `${orig.state} → ${payload.state}`));
        diffBox.append(r);
      }
      if (payload.budget_amount != null) {
        const r = el('div', 'ffc-diff-row');
        r.append(el('span', '', '每日预算'), el('strong', '', `${fmtVal(orig.budget_amount, 'money')} → ${fmtVal(payload.budget_amount, 'money')}`));
        diffBox.append(r);
      }
      if (payload.clear_end_date || payload.end_date) {
        const r = el('div', 'ffc-diff-row');
        r.append(el('span', '', '结束日期'), el('strong', '', `${m.orig_end_date || '无结束日期'} → ${payload.clear_end_date ? '无结束日期' : payload.end_date}`));
        diffBox.append(r);
      }
      if (payload.goal) {
        const r = el('div', 'ffc-diff-row');
        r.append(el('span', '', '优化目标'), el('strong', '', `${m.orig_goal} → ${payload.goal}`));
        diffBox.append(r);
      }
      if (payload.clear_roas_threshold || payload.roas_threshold != null) {
        const r = el('div', 'ffc-diff-row');
        r.append(el('span', '', 'ROAS 阈值'), el('strong', '', `${m.orig_roas_threshold || '无阈值'} → ${payload.clear_roas_threshold ? '无阈值' : payload.roas_threshold}`));
        diffBox.append(r);
      }
      if (payload.add_asins?.length) {
        const r = el('div', 'ffc-diff-row');
        r.append(el('span', '', '新增在投 ASIN'), el('strong', '', payload.add_asins.join(', ')));
        diffBox.append(r);
      }
      if (payload.remove_asins?.length) {
        const r = el('div', 'ffc-diff-row');
        r.append(el('span', '', '移除在投 ASIN'), el('strong', '', payload.remove_asins.join(', ')));
        diffBox.append(r);
      }
      body.append(diffBox);

      const origBud = Number(orig.budget_amount || 0);
      if (payload.state === 'PAUSED' && orig.state === 'ENABLED') {
        body.append(el('div', 'ffc-warn-box', '提示：暂停活动将立即停止该全流域活动的线上曝光与花费。'));
      } else if (origBud > 0 && payload.budget_amount != null && Math.abs(payload.budget_amount - origBud) / origBud > 0.5) {
        body.append(el('div', 'ffc-warn-box', '风控提示：本次预算调整幅度超过 50%，请确认后再提交。'));
      }
    } else if (m.tab === 'basic') {
      const grid = el('div', 'ffc-edit-grid');
      const nameWrap = el('label', 'ffc-edit-field');
      nameWrap.append(el('span', '', '活动名称'));
      const nameInp = el('input', 'ffc-input');
      nameInp.value = m.name;
      nameInp.addEventListener('input', () => { m.name = nameInp.value; });
      nameWrap.append(nameInp);

      const stWrap = el('label', 'ffc-edit-field');
      stWrap.append(el('span', '', '投放状态'));
      const stSel = el('select', 'ffc-select');
      [
        { value: 'ENABLED', label: '投放中 (ENABLED)' },
        { value: 'PAUSED', label: '已暂停 (PAUSED)' },
      ].forEach((o) => {
        const opt = el('option', '', o.label);
        opt.value = o.value;
        if (m.state === o.value) opt.selected = true;
        stSel.append(opt);
      });
      stSel.addEventListener('change', () => { m.state = stSel.value; });
      stWrap.append(stSel);

      const budWrap = el('label', 'ffc-edit-field');
      budWrap.append(el('span', '', `每日预算 (${currencySymbol()}，范围 1 ~ 5000)`));
      const budInp = el('input', 'ffc-input');
      budInp.type = 'number';
      budInp.step = '0.01';
      budInp.min = '1';
      budInp.max = '5000';
      budInp.value = m.budget_amount;
      budInp.addEventListener('input', () => { m.budget_amount = budInp.value; });
      budWrap.append(budInp);

      const endWrap = el('label', 'ffc-edit-field');
      endWrap.append(el('span', '', `结束日期（开始：${m.start_date || '—'}，留空为无结束日期）`));
      const endRow = el('div', 'ffc-toolbar-group');
      const endInp = el('input', 'ffc-input');
      endInp.type = 'date';
      endInp.value = m.end_date;
      endInp.style.flex = '1';
      endInp.addEventListener('change', () => { m.end_date = endInp.value; });
      const clrEnd = el('button', 'btn', '清空');
      clrEnd.type = 'button';
      clrEnd.addEventListener('click', () => { m.end_date = ''; rerender(); });
      endRow.append(endInp, clrEnd);
      endWrap.append(endRow);

      const goalWrap = el('label', 'ffc-edit-field');
      goalWrap.append(el('span', '', '优化目标 (Goal)'));
      const goalSel = el('select', 'ffc-select');
      [
        { value: 'GROW_SALES', label: '提升销售额 (GROW_SALES)' },
        { value: 'LAUNCH_NEW_PRODUCT', label: '推广新品 (LAUNCH_NEW_PRODUCT)' },
      ].forEach((o) => {
        const opt = el('option', '', o.label);
        opt.value = o.value;
        if (m.goal === o.value) opt.selected = true;
        goalSel.append(opt);
      });
      goalSel.addEventListener('change', () => { m.goal = goalSel.value; });
      goalWrap.append(goalSel);

      const roasWrap = el('label', 'ffc-edit-field');
      roasWrap.append(el('span', '', 'ROAS 阈值（留空表示无阈值）'));
      const roasInp = el('input', 'ffc-input');
      roasInp.type = 'number';
      roasInp.step = '0.01';
      roasInp.min = '0.1';
      roasInp.placeholder = '无阈值';
      roasInp.value = m.roas_threshold;
      roasInp.addEventListener('input', () => { m.roas_threshold = roasInp.value; });
      roasWrap.append(roasInp);

      grid.append(nameWrap, stWrap, budWrap, endWrap, goalWrap, roasWrap);
      body.append(grid);

      const reasonWrap = el('label', 'ffc-edit-field');
      reasonWrap.append(el('span', '', '变更备注（可选，写入审计日志）'));
      const reasonInp = el('input', 'ffc-input');
      reasonInp.placeholder = '例如：旺季放量上调预算 / 补充新品 ASIN';
      reasonInp.value = m.reason;
      reasonInp.addEventListener('input', () => { m.reason = reasonInp.value; });
      reasonWrap.append(reasonInp);
      body.append(reasonWrap);
    } else if (m.tab === 'products') {
      const addBar = el('div', 'ffc-toolbar-group');
      const qInp = el('input', 'ffc-input');
      qInp.placeholder = '搜索商品底表 ASIN / SKU / 产品线…';
      qInp.value = m.addAsinQuery;
      qInp.addEventListener('input', () => { m.addAsinQuery = qInp.value; });
      qInp.addEventListener('keydown', (e) => {
        if (e.key === 'Enter') searchCatalogForEdit(qInp.value);
      });
      const qBtn = el('button', 'btn', '搜索底表');
      qBtn.type = 'button';
      qBtn.addEventListener('click', () => searchCatalogForEdit(qInp.value));
      addBar.append(qInp, qBtn);
      body.append(addBar);

      if (m.catalogResults.length) {
        const resBox = el('div', 'ffc-diff-box');
        resBox.append(el('div', 'ffc-kpi-label', '点击「添加到本活动」：'));
        const currSet = new Set(m.activeProducts.map((x) => x.asin));
        m.catalogResults.slice(0, 8).forEach((c) => {
          const row = el('div', 'ffc-diff-row');
          row.append(el('span', '', `${c.asin} · ${c.msku || '—'} · ${c.product_line || '未分组'} · ${(c.title || '').slice(0, 28)}`));
          const btn = el('button', 'ffc-col-mini-btn', currSet.has(c.asin) ? '已在投' : '+ 添加');
          btn.type = 'button';
          btn.disabled = currSet.has(c.asin);
          btn.addEventListener('click', () => {
            m.activeProducts.push({
              asin: c.asin,
              sku: c.msku || '',
              title: c.title || '',
              parent_asin: c.parent_asin || c.asin,
              product_line: c.product_line || '未分组',
              asset_count: 0,
            });
            rerender();
          });
          row.append(btn);
          resBox.append(row);
        });
        body.append(resBox);
      }

      const tbl = el('table', 'ffc-subtable');
      tbl.innerHTML = '<thead><tr><th>在投 ASIN</th><th>SKU</th><th>父体 ASIN</th><th>产品线</th><th class="is-num">素材数</th><th>操作</th></tr></thead>';
      const tb = el('tbody');
      m.activeProducts.forEach((ap) => {
        const tr = el('tr');
        const actTd = el('td');
        const rmBtn = el('button', 'ffc-col-mini-btn', '移除');
        rmBtn.type = 'button';
        rmBtn.addEventListener('click', () => {
          m.activeProducts = m.activeProducts.filter((x) => x.asin !== ap.asin);
          rerender();
        });
        actTd.append(rmBtn);
        tr.append(
          el('td', '', ap.asin),
          el('td', '', ap.sku || '—'),
          el('td', '', ap.parent_asin || '—'),
          el('td', '', ap.product_line || '—'),
          el('td', 'is-num', String(ap.asset_count || 0)),
          actTd
        );
        tb.append(tr);
      });
      tbl.append(tb);
      body.append(tbl);
    } else if (m.tab === 'assets') {
      if (m.brandLogos.length || m.headlines.length) {
        const brandBox = el('div', 'ffc-diff-box');
        if (m.brandLogos.length) {
          const logoRow = el('div', 'ffc-toolbar-group');
          logoRow.append(el('span', 'ffc-kpi-label', '品牌徽标：'));
          m.brandLogos.forEach((lg) => {
            if (lg.file_url) {
              const img = document.createElement('img');
              img.src = lg.file_url;
              img.alt = lg.asset_name || 'Brand Logo';
              img.style.height = '42px';
              img.style.borderRadius = '6px';
              img.style.border = '1px solid var(--line)';
              logoRow.append(img);
            } else {
              logoRow.append(el('span', 'ffc-badge is-line', lg.asset_name || lg.asset_id));
            }
          });
          brandBox.append(logoRow);
        }
        if (m.headlines.length) {
          const hlRow = el('div', 'ffc-diff-row');
          hlRow.append(el('span', 'ffc-kpi-label', '广告标题：'), el('strong', '', m.headlines.join(' / ')));
          brandBox.append(hlRow);
        }
        body.append(brandBox);
      }

      const filterBar = el('div', 'ffc-toolbar-group');
      const seg = el('div', 'ffc-segmented');
      const imgCount = m.creativeAssets.filter((a) => a.media_type !== 'video').length;
      const vidCount = m.creativeAssets.filter((a) => a.media_type === 'video').length;
      [
        { key: 'all', label: `全部素材 (${m.creativeAssets.length})` },
        { key: 'image', label: `图片 (${imgCount})` },
        { key: 'video', label: `视频 (${vidCount})` },
      ].forEach((f) => {
        const b = el('button', `ffc-seg-btn${m.assetFilter === f.key ? ' is-active' : ''}`, f.label);
        b.type = 'button';
        b.addEventListener('click', () => { m.assetFilter = f.key; rerender(); });
        seg.append(b);
      });
      filterBar.append(seg);
      body.append(filterBar);

      const filteredAssets = m.creativeAssets.filter((a) => {
        if (m.assetFilter === 'image') return a.media_type !== 'video';
        if (m.assetFilter === 'video') return a.media_type === 'video';
        return true;
      });
      if (!filteredAssets.length) {
        body.append(el('div', 'ffc-empty', '当前分类下暂无已同步的创意素材'));
      } else {
        const grid = el('div', 'ffc-asset-grid');
        filteredAssets.forEach((a) => {
          const card = el('div', 'ffc-asset-card');
          if (a.file_url) {
            if (a.media_type === 'video') {
              const vid = document.createElement('video');
              vid.className = 'ffc-asset-thumb';
              vid.src = a.file_url;
              vid.controls = true;
              vid.preload = 'metadata';
              card.append(vid);
            } else {
              const img = document.createElement('img');
              img.className = 'ffc-asset-thumb';
              img.src = a.file_url;
              img.alt = a.asset_name || a.asset_id;
              img.loading = 'lazy';
              card.append(img);
            }
          }
          card.append(el('strong', '', (a.asset_name || a.asset_id).slice(0, 32)));
          card.append(el('span', 'ffc-kpi-label', `${a.asin || '品牌通用'} · ${a.media_type === 'video' ? '视频' : `${a.width || '?'}×${a.height || '?'}`}`));
          if (a.file_url) {
            const lnk = el('a', 'ffc-link-btn', '新窗口打开 ↗');
            lnk.href = a.file_url;
            lnk.target = '_blank';
            lnk.rel = 'noopener';
            card.append(lnk);
          }
          grid.append(card);
        });
        body.append(grid);
      }
    } else if (m.tab === 'negatives') {
      const addWrap = el('div', 'ffc-diff-box');
      addWrap.append(el('strong', '', '批量添加否定关键词（即时生效）'));
      const ta = el('textarea', 'ffc-textarea');
      ta.placeholder = '每行输入一个否定关键词，例如：\ncheap dog leash\ncat collar';
      ta.value = m.negInput;
      ta.addEventListener('input', () => { m.negInput = ta.value; });
      const actRow = el('div', 'ffc-toolbar-group');
      const mtSel = el('select', 'ffc-select');
      [
        { value: 'EXACT', label: '精准否定 (EXACT)' },
        { value: 'PHRASE', label: '词组否定 (PHRASE)' },
      ].forEach((o) => {
        const opt = el('option', '', o.label);
        opt.value = o.value;
        if (m.negMatchType === o.value) opt.selected = true;
        mtSel.append(opt);
      });
      mtSel.addEventListener('change', () => { m.negMatchType = mtSel.value; });
      const addNegBtn = el('button', 'btn btn-solid', m.submitting ? '提交中…' : '添加否定词');
      addNegBtn.type = 'button';
      addNegBtn.disabled = m.submitting;
      addNegBtn.addEventListener('click', addNegativesInModal);
      actRow.append(mtSel, addNegBtn);
      addWrap.append(ta, actRow);
      body.append(addWrap);

      const tbl = el('table', 'ffc-subtable');
      tbl.innerHTML = '<thead><tr><th>否定关键词</th><th>匹配类型</th><th>层级</th><th>状态</th><th>操作</th></tr></thead>';
      const tb = el('tbody');
      m.targets.forEach((t) => {
        const tr = el('tr');
        const actTd = el('td');
        const delBtn = el('button', 'ffc-col-mini-btn', '删除');
        delBtn.type = 'button';
        delBtn.disabled = m.submitting;
        delBtn.addEventListener('click', () => deleteNegativeInModal(t.target_id));
        actTd.append(delBtn);
        tr.append(
          el('td', '', t.target_value || '—'),
          el('td', '', t.match_type || '—'),
          el('td', '', t.target_level || '—'),
          el('td', '', t.state || '—'),
          actTd
        );
        tb.append(tr);
      });
      tbl.append(tb);
      body.append(tbl);
    }

    if (m.error) {
      body.append(el('div', 'ffc-warn-box', m.error));
    }
    modal.append(body);

    const foot = el('div', 'ffc-modal-foot');
    if (m.tab === 'assets' || m.tab === 'negatives') {
      const doneBtn = el('button', 'btn btn-solid', '完成');
      doneBtn.type = 'button';
      doneBtn.addEventListener('click', () => {
        state.editModal = null;
        loadData();
      });
      foot.append(el('span', 'ffc-kpi-label', '素材为只读预览；否定词添加/删除即时提交到亚马逊'), doneBtn);
    } else if (!m.confirming) {
      const cancelBtn = el('button', 'btn', '取消');
      cancelBtn.type = 'button';
      cancelBtn.addEventListener('click', () => {
        state.editModal = null;
        rerender();
      });
      const nextBtn = el('button', 'btn btn-solid', '下一步：核对变更');
      nextBtn.type = 'button';
      nextBtn.addEventListener('click', () => {
        const newName = m.name.trim();
        const newBud = Number(m.budget_amount);
        if (!newName) { m.error = '活动名称不能为空'; rerender(); return; }
        if (!Number.isFinite(newBud) || newBud < 1 || newBud > 5000) { m.error = '每日预算需在 1.00 ~ 5000.00 之间'; rerender(); return; }
        const payload = buildEditPayload(m);
        const hasDiff = Object.keys(payload).some((k) => k !== 'country_code' && k !== 'reason');
        if (!hasDiff) { m.error = '未检测到任何字段或在投商品修改'; rerender(); return; }
        m.error = null;
        m.confirming = true;
        rerender();
      });
      foot.append(cancelBtn, nextBtn);
    } else {
      const backBtn = el('button', 'btn', '返回修改');
      backBtn.type = 'button';
      backBtn.disabled = m.submitting;
      backBtn.addEventListener('click', () => { m.confirming = false; m.error = null; rerender(); });
      const confirmBtn = el('button', 'btn btn-solid', m.submitting ? '正在提交…' : '确认提交到亚马逊');
      confirmBtn.type = 'button';
      confirmBtn.disabled = m.submitting;
      confirmBtn.addEventListener('click', submitEditModal);
      foot.append(backBtn, confirmBtn);
    }

    modal.append(foot);
    backdrop.append(modal);
    return backdrop;
  }

  function renderFullProductsView() {
    const isAdv = state.pageMode === 'adv_full';
    const shell = el('div', 'ffc-shell');
    const headCard = el('div', 'ffc-card ffc-toolbar');
    const backBtn = el('button', 'btn', '← 返回活动详情');
    backBtn.type = 'button';
    backBtn.addEventListener('click', () => {
      state.pageMode = 'detail';
      loadData();
    });
    headCard.append(backBtn, el('strong', '', isAdv ? '推广的商品完整明细' : '达成转化的商品完整明细'));
    shell.append(headCard);

    if (isAdv) {
      shell.append(el('div', 'ffc-notice', '全流域广告活动可能包含品牌级别广告及多产品广告。此类广告不会显示具体推广的商品（表格中以 — 标识）。'));
    }

    const wrap = el('div', 'ffc-table-wrap');
    const items = state.fullProducts?.items || [];
    if (!items.length) {
      wrap.append(el('div', 'ffc-empty', '暂无商品明细数据'));
      shell.append(wrap);
      return shell;
    }

    const tbl = el('table', 'ffc-table');
    const thead = el('thead');
    const hr = el('tr');
    if (isAdv) {
      hr.append(
        el('th', '', 'ASIN'),
        el('th', '', 'SKU'),
        el('th', '', '父体 ASIN'),
        el('th', '', '产品线'),
        el('th', 'is-num', '展示量'),
        el('th', 'is-num', '点击量'),
        el('th', 'is-num', '总成本'),
        el('th', 'is-num', '销售额'),
        el('th', 'is-num', '购买量'),
        el('th', 'is-num', 'ROAS')
      );
    } else {
      hr.append(
        el('th', '', '转化 ASIN'),
        el('th', '', '产品线'),
        el('th', '', '相关性'),
        el('th', 'is-num', '销售额'),
        el('th', 'is-num', '点击归因销售'),
        el('th', 'is-num', '购买量'),
        el('th', 'is-num', '售出件数'),
        el('th', 'is-num', '新客购买'),
        el('th', 'is-num', '新客销售')
      );
    }
    thead.append(hr);
    tbl.append(thead);

    const tbody = el('tbody');
    items.forEach((r) => {
      const tr = el('tr');
      if (isAdv) {
        tr.append(
          el('td', '', r.display_asin),
          el('td', '', r.sku || '—'),
          el('td', '', r.is_brand_or_multi ? '—' : r.parent_asin),
          el('td', '', r.product_line),
          el('td', 'is-num', fmtVal(r.impressions, 'int')),
          el('td', 'is-num', fmtVal(r.clicks, 'int')),
          el('td', 'is-num', fmtVal(r.total_cost, 'money')),
          el('td', 'is-num', fmtVal(r.sales, 'money')),
          el('td', 'is-num', fmtVal(r.purchases, 'int')),
          el('td', 'is-num', fmtVal(r.roas, 'num2'))
        );
      } else {
        tr.append(
          el('td', '', r.display_asin),
          el('td', '', r.product_line),
          el('td', '', r.product_relevance || '—'),
          el('td', 'is-num', fmtVal(r.sales, 'money')),
          el('td', 'is-num', fmtVal(r.sales_from_clicks, 'money')),
          el('td', 'is-num', fmtVal(r.purchases, 'int')),
          el('td', 'is-num', fmtVal(r.units_sold, 'int')),
          el('td', 'is-num', fmtVal(r.new_to_brand_purchases, 'int')),
          el('td', 'is-num', fmtVal(r.new_to_brand_sales, 'money'))
        );
      }
      tbody.append(tr);
    });
    tbl.append(tbody);
    wrap.append(tbl);
    shell.append(wrap);
    return shell;
  }

  function buildView(consoleHost) {
    if (consoleHost) state.host = consoleHost;
    if (state.pageMode === 'detail') return renderDetailView();
    if (state.pageMode === 'adv_full' || state.pageMode === 'conv_full') return renderFullProductsView();

    const shell = el('div', 'ffc-shell');
    shell.append(renderToolbar());

    if (state.error) {
      shell.append(el('div', 'ffc-card ffc-empty', `加载失败：${state.error}`));
      return shell;
    }

    shell.append(renderMultiChart(state.summary?.series || [], state.summary?.totals || {}));
    shell.append(state.viewMode === 'parent_asins' ? renderParentAsinsTable() : renderCampaignsTable());

    const modal = renderColumnsModal();
    if (modal) shell.append(modal);
    const editM = renderEditModal();
    if (editM) shell.append(editM);
    return shell;
  }

  async function openEditModal(campaign) {
    let detailObj = state.detail && state.detail.campaign?.campaign_id === campaign.campaign_id ? state.detail : null;
    state.editModal = {
      campaign,
      tab: 'basic',
      loadingDetail: !detailObj,
      detail: detailObj,
      name: String(campaign.campaign_name || ''),
      state: String(campaign.state || 'ENABLED').toUpperCase(),
      budget_amount: campaign.budget_amount != null ? String(campaign.budget_amount) : '100',
      start_date: String(detailObj?.settings?.start_date || campaign.start_date || '').slice(0, 10),
      end_date: String(detailObj?.settings?.end_date || campaign.end_date || '').slice(0, 10),
      orig_end_date: String(detailObj?.settings?.end_date || campaign.end_date || '').slice(0, 10),
      goal: String(detailObj?.settings?.goal || campaign.goal || 'GROW_SALES'),
      orig_goal: String(detailObj?.settings?.goal || campaign.goal || 'GROW_SALES'),
      roas_threshold: detailObj?.settings?.roas_threshold != null ? String(detailObj.settings.roas_threshold) : '',
      orig_roas_threshold: detailObj?.settings?.roas_threshold != null ? String(detailObj.settings.roas_threshold) : '',
      activeProducts: detailObj?.settings?.active_products ? [...detailObj.settings.active_products] : [],
      origAsins: (detailObj?.settings?.active_products || []).map((x) => x.asin),
      addAsinQuery: '',
      catalogResults: [],
      creativeAssets: detailObj?.settings?.creative_assets || [],
      brandLogos: detailObj?.settings?.brand_logos || [],
      headlines: detailObj?.settings?.headlines || [],
      assetFilter: 'all',
      targets: detailObj?.targets || [],
      negInput: '',
      negMatchType: 'EXACT',
      reason: '',
      confirming: false,
      submitting: false,
      error: null,
    };
    rerender();

    if (!detailObj) {
      try {
        const qs = buildParams();
        detailObj = await apiGet(`../api/ffc/campaigns/${encodeURIComponent(campaign.campaign_id)}?${qs}`);
        if (state.editModal && state.editModal.campaign.campaign_id === campaign.campaign_id) {
          const m = state.editModal;
          m.loadingDetail = false;
          m.detail = detailObj;
          m.start_date = String(detailObj?.settings?.start_date || '').slice(0, 10);
          m.end_date = String(detailObj?.settings?.end_date || '').slice(0, 10);
          m.orig_end_date = m.end_date;
          m.goal = String(detailObj?.settings?.goal || 'GROW_SALES');
          m.orig_goal = m.goal;
          m.roas_threshold = detailObj?.settings?.roas_threshold != null ? String(detailObj.settings.roas_threshold) : '';
          m.orig_roas_threshold = m.roas_threshold;
          m.activeProducts = [...(detailObj?.settings?.active_products || [])];
          m.origAsins = m.activeProducts.map((x) => x.asin);
          m.creativeAssets = detailObj?.settings?.creative_assets || [];
          m.brandLogos = detailObj?.settings?.brand_logos || [];
          m.headlines = detailObj?.settings?.headlines || [];
          m.targets = detailObj?.targets || [];
          rerender();
        }
      } catch (err) {
        if (state.editModal) {
          state.editModal.loadingDetail = false;
          state.editModal.error = err?.message || String(err);
          rerender();
        }
      }
    }
  }

  function buildEditPayload(m) {
    const orig = m.campaign;
    const payload = { country_code: state.country, reason: m.reason.trim() };
    const newName = m.name.trim();
    if (newName !== orig.campaign_name) payload.name = newName;
    if (m.state !== orig.state) payload.state = m.state;
    const newBud = Number(m.budget_amount);
    if (Number.isFinite(newBud) && newBud !== Number(orig.budget_amount ?? -1)) {
      payload.budget_amount = newBud;
    }
    if (m.end_date !== m.orig_end_date) {
      if (!m.end_date) payload.clear_end_date = true;
      else payload.end_date = m.end_date;
    }
    if (m.goal !== m.orig_goal) {
      payload.goal = m.goal;
    }
    if (m.roas_threshold !== m.orig_roas_threshold) {
      if (!m.roas_threshold.trim()) payload.clear_roas_threshold = true;
      else payload.roas_threshold = Number(m.roas_threshold);
    }
    const currSet = new Set(m.activeProducts.map((x) => x.asin));
    const origSet = new Set(m.origAsins);
    const added = [...currSet].filter((a) => !origSet.has(a));
    const removed = [...origSet].filter((a) => !currSet.has(a));
    if (added.length) payload.add_asins = added;
    if (removed.length) payload.remove_asins = removed;
    return payload;
  }

  async function submitEditModal() {
    const m = state.editModal;
    if (!m || m.submitting) return;
    const payload = buildEditPayload(m);
    m.submitting = true;
    m.error = null;
    rerender();
    try {
      const resp = await fetch(`../api/ffc/campaigns/${encodeURIComponent(m.campaign.campaign_id)}`, {
        method: 'PATCH',
        credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok) throw new Error(data?.detail || `HTTP ${resp.status}`);
      state.editModal = null;
      await loadData();
    } catch (err) {
      m.submitting = false;
      m.error = err?.message || String(err);
      rerender();
    }
  }

  async function searchCatalogForEdit(q) {
    const m = state.editModal;
    if (!m) return;
    try {
      const res = await apiGet(`../api/ffc/catalog-asins?country_code=${encodeURIComponent(state.country)}&q=${encodeURIComponent(q)}&limit=25`);
      if (state.editModal) {
        state.editModal.catalogResults = res.items || [];
        rerender();
      }
    } catch (err) {
      if (state.editModal) {
        state.editModal.error = err?.message || String(err);
        rerender();
      }
    }
  }

  async function addNegativesInModal() {
    const m = state.editModal;
    if (!m || m.submitting) return;
    const lines = m.negInput.split(/\r?\n/).map((s) => s.trim()).filter(Boolean);
    if (!lines.length) {
      m.error = '请输入至少一个否定关键词';
      rerender();
      return;
    }
    m.submitting = true;
    m.error = null;
    rerender();
    try {
      const kws = lines.map((kw) => ({ keyword: kw, match_type: m.negMatchType }));
      const resp = await fetch(`../api/ffc/campaigns/${encodeURIComponent(m.campaign.campaign_id)}/negatives`, {
        method: 'POST',
        credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ country_code: state.country, keywords: kws }),
      });
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok) throw new Error(data?.detail || `HTTP ${resp.status}`);
      m.negInput = '';
      const qs = buildParams();
      const fresh = await apiGet(`../api/ffc/campaigns/${encodeURIComponent(m.campaign.campaign_id)}?${qs}`);
      m.targets = fresh.targets || [];
      m.submitting = false;
      rerender();
    } catch (err) {
      m.submitting = false;
      m.error = err?.message || String(err);
      rerender();
    }
  }

  async function deleteNegativeInModal(targetId) {
    const m = state.editModal;
    if (!m || m.submitting) return;
    m.submitting = true;
    m.error = null;
    rerender();
    try {
      const resp = await fetch(
        `../api/ffc/campaigns/${encodeURIComponent(m.campaign.campaign_id)}/negatives/${encodeURIComponent(targetId)}?country_code=${encodeURIComponent(state.country)}`,
        { method: 'DELETE', credentials: 'same-origin' }
      );
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok) throw new Error(data?.detail || `HTTP ${resp.status}`);
      m.targets = m.targets.filter((t) => t.target_id !== targetId);
      m.submitting = false;
      rerender();
    } catch (err) {
      m.submitting = false;
      m.error = err?.message || String(err);
      rerender();
    }
  }

  function renderEditModal() {
    const m = state.editModal;
    if (!m) return null;
    const orig = m.campaign;
    const backdrop = el('div', 'ffc-modal-backdrop');
    const modal = el('div', 'ffc-modal');
    modal.style.width = 'min(860px, 95vw)';

    const head = el('div', 'ffc-modal-head');
    head.append(el('strong', '', m.confirming ? '确认提交修改到亚马逊线上' : `广告活动设置 · ${orig.campaign_name}`));
    const closeBtn = el('button', 'btn', '关闭');
    closeBtn.type = 'button';
    closeBtn.disabled = m.submitting;
    closeBtn.addEventListener('click', () => {
      state.editModal = null;
      rerender();
    });
    head.append(closeBtn);
    modal.append(head);

    if (!m.confirming) {
      const tabs = el('div', 'ffc-edit-tabs');
      [
        { key: 'basic', label: '基础与目标设置' },
        { key: 'products', label: `在投商品管理 (${m.activeProducts.length})` },
        { key: 'assets', label: `广告素材预览 (${m.creativeAssets.length})` },
        { key: 'negatives', label: `否定关键词 (${m.targets.length})` },
      ].forEach((t) => {
        const b = el('button', `ffc-seg-btn${m.tab === t.key ? ' is-active' : ''}`, t.label);
        b.type = 'button';
        b.addEventListener('click', () => {
          m.tab = t.key;
          m.error = null;
          if (t.key === 'products' && !m.catalogResults.length) {
            searchCatalogForEdit('');
          } else {
            rerender();
          }
        });
        tabs.append(b);
      });
      modal.append(tabs);
    }

    const body = el('div', 'ffc-edit-scroll');
    if (m.loadingDetail) {
      body.append(el('div', 'ffc-empty', '正在加载活动完整设置…'));
    } else if (m.confirming) {
      const payload = buildEditPayload(m);
      const diffBox = el('div', 'ffc-diff-box');
      if (payload.name) {
        const r = el('div', 'ffc-diff-row');
        r.append(el('span', '', '活动名称'), el('strong', '', `${orig.campaign_name} → ${payload.name}`));
        diffBox.append(r);
      }
      if (payload.state) {
        const r = el('div', 'ffc-diff-row');
        r.append(el('span', '', '投放状态'), el('strong', '', `${orig.state} → ${payload.state}`));
        diffBox.append(r);
      }
      if (payload.budget_amount != null) {
        const r = el('div', 'ffc-diff-row');
        r.append(el('span', '', '每日预算'), el('strong', '', `${fmtVal(orig.budget_amount, 'money')} → ${fmtVal(payload.budget_amount, 'money')}`));
        diffBox.append(r);
      }
      if (payload.clear_end_date || payload.end_date) {
        const r = el('div', 'ffc-diff-row');
        r.append(el('span', '', '结束日期'), el('strong', '', `${m.orig_end_date || '无结束日期'} → ${payload.clear_end_date ? '无结束日期' : payload.end_date}`));
        diffBox.append(r);
      }
      if (payload.goal) {
        const r = el('div', 'ffc-diff-row');
        r.append(el('span', '', '优化目标'), el('strong', '', `${m.orig_goal} → ${payload.goal}`));
        diffBox.append(r);
      }
      if (payload.clear_roas_threshold || payload.roas_threshold != null) {
        const r = el('div', 'ffc-diff-row');
        r.append(el('span', '', 'ROAS 阈值'), el('strong', '', `${m.orig_roas_threshold || '无阈值'} → ${payload.clear_roas_threshold ? '无阈值' : payload.roas_threshold}`));
        diffBox.append(r);
      }
      if (payload.add_asins?.length) {
        const r = el('div', 'ffc-diff-row');
        r.append(el('span', '', '新增在投 ASIN'), el('strong', '', payload.add_asins.join(', ')));
        diffBox.append(r);
      }
      if (payload.remove_asins?.length) {
        const r = el('div', 'ffc-diff-row');
        r.append(el('span', '', '移除在投 ASIN'), el('strong', '', payload.remove_asins.join(', ')));
        diffBox.append(r);
      }
      body.append(diffBox);

      const origBud = Number(orig.budget_amount || 0);
      if (payload.state === 'PAUSED' && orig.state === 'ENABLED') {
        body.append(el('div', 'ffc-warn-box', '提示：暂停活动将立即停止该全流域活动的线上曝光与花费。'));
      } else if (origBud > 0 && payload.budget_amount != null && Math.abs(payload.budget_amount - origBud) / origBud > 0.5) {
        body.append(el('div', 'ffc-warn-box', '风控提示：本次预算调整幅度超过 50%，请确认后再提交。'));
      }
    } else if (m.tab === 'basic') {
      const grid = el('div', 'ffc-edit-grid');
      const nameWrap = el('label', 'ffc-edit-field');
      nameWrap.append(el('span', '', '活动名称'));
      const nameInp = el('input', 'ffc-input');
      nameInp.value = m.name;
      nameInp.addEventListener('input', () => { m.name = nameInp.value; });
      nameWrap.append(nameInp);

      const stWrap = el('label', 'ffc-edit-field');
      stWrap.append(el('span', '', '投放状态'));
      const stSel = el('select', 'ffc-select');
      [
        { value: 'ENABLED', label: '投放中 (ENABLED)' },
        { value: 'PAUSED', label: '已暂停 (PAUSED)' },
      ].forEach((o) => {
        const opt = el('option', '', o.label);
        opt.value = o.value;
        if (m.state === o.value) opt.selected = true;
        stSel.append(opt);
      });
      stSel.addEventListener('change', () => { m.state = stSel.value; });
      stWrap.append(stSel);

      const budWrap = el('label', 'ffc-edit-field');
      budWrap.append(el('span', '', `每日预算 (${currencySymbol()}，范围 1 ~ 5000)`));
      const budInp = el('input', 'ffc-input');
      budInp.type = 'number';
      budInp.step = '0.01';
      budInp.min = '1';
      budInp.max = '5000';
      budInp.value = m.budget_amount;
      budInp.addEventListener('input', () => { m.budget_amount = budInp.value; });
      budWrap.append(budInp);

      const endWrap = el('label', 'ffc-edit-field');
      endWrap.append(el('span', '', `结束日期（开始：${m.start_date || '—'}，留空为无结束日期）`));
      const endRow = el('div', 'ffc-toolbar-group');
      const endInp = el('input', 'ffc-input');
      endInp.type = 'date';
      endInp.value = m.end_date;
      endInp.style.flex = '1';
      endInp.addEventListener('change', () => { m.end_date = endInp.value; });
      const clrEnd = el('button', 'btn', '清空');
      clrEnd.type = 'button';
      clrEnd.addEventListener('click', () => { m.end_date = ''; rerender(); });
      endRow.append(endInp, clrEnd);
      endWrap.append(endRow);

      const goalWrap = el('label', 'ffc-edit-field');
      goalWrap.append(el('span', '', '优化目标 (Goal)'));
      const goalSel = el('select', 'ffc-select');
      [
        { value: 'GROW_SALES', label: '提升销售额 (GROW_SALES)' },
        { value: 'LAUNCH_NEW_PRODUCT', label: '推广新品 (LAUNCH_NEW_PRODUCT)' },
      ].forEach((o) => {
        const opt = el('option', '', o.label);
        opt.value = o.value;
        if (m.goal === o.value) opt.selected = true;
        goalSel.append(opt);
      });
      goalSel.addEventListener('change', () => { m.goal = goalSel.value; });
      goalWrap.append(goalSel);

      const roasWrap = el('label', 'ffc-edit-field');
      roasWrap.append(el('span', '', 'ROAS 阈值（留空表示无阈值）'));
      const roasInp = el('input', 'ffc-input');
      roasInp.type = 'number';
      roasInp.step = '0.01';
      roasInp.min = '0.1';
      roasInp.placeholder = '无阈值';
      roasInp.value = m.roas_threshold;
      roasInp.addEventListener('input', () => { m.roas_threshold = roasInp.value; });
      roasWrap.append(roasInp);

      grid.append(nameWrap, stWrap, budWrap, endWrap, goalWrap, roasWrap);
      body.append(grid);

      const reasonWrap = el('label', 'ffc-edit-field');
      reasonWrap.append(el('span', '', '变更备注（可选，写入审计日志）'));
      const reasonInp = el('input', 'ffc-input');
      reasonInp.placeholder = '例如：旺季放量上调预算 / 补充新品 ASIN';
      reasonInp.value = m.reason;
      reasonInp.addEventListener('input', () => { m.reason = reasonInp.value; });
      reasonWrap.append(reasonInp);
      body.append(reasonWrap);
    } else if (m.tab === 'products') {
      const addBar = el('div', 'ffc-toolbar-group');
      const qInp = el('input', 'ffc-input');
      qInp.placeholder = '搜索商品底表 ASIN / SKU / 产品线…';
      qInp.value = m.addAsinQuery;
      qInp.addEventListener('input', () => { m.addAsinQuery = qInp.value; });
      qInp.addEventListener('keydown', (e) => {
        if (e.key === 'Enter') searchCatalogForEdit(qInp.value);
      });
      const qBtn = el('button', 'btn', '搜索底表');
      qBtn.type = 'button';
      qBtn.addEventListener('click', () => searchCatalogForEdit(qInp.value));
      addBar.append(qInp, qBtn);
      body.append(addBar);

      if (m.catalogResults.length) {
        const resBox = el('div', 'ffc-diff-box');
        resBox.append(el('div', 'ffc-kpi-label', '点击「添加到本活动」：'));
        const currSet = new Set(m.activeProducts.map((x) => x.asin));
        m.catalogResults.slice(0, 8).forEach((c) => {
          const row = el('div', 'ffc-diff-row');
          row.append(el('span', '', `${c.asin} · ${c.msku || '—'} · ${c.product_line || '未分组'} · ${(c.title || '').slice(0, 28)}`));
          const btn = el('button', 'ffc-col-mini-btn', currSet.has(c.asin) ? '已在投' : '+ 添加');
          btn.type = 'button';
          btn.disabled = currSet.has(c.asin);
          btn.addEventListener('click', () => {
            m.activeProducts.push({
              asin: c.asin,
              sku: c.msku || '',
              title: c.title || '',
              parent_asin: c.parent_asin || c.asin,
              product_line: c.product_line || '未分组',
              asset_count: 0,
            });
            rerender();
          });
          row.append(btn);
          resBox.append(row);
        });
        body.append(resBox);
      }

      const tbl = el('table', 'ffc-subtable');
      tbl.innerHTML = '<thead><tr><th>在投 ASIN</th><th>SKU</th><th>父体 ASIN</th><th>产品线</th><th class="is-num">素材数</th><th>操作</th></tr></thead>';
      const tb = el('tbody');
      m.activeProducts.forEach((ap) => {
        const tr = el('tr');
        const actTd = el('td');
        const rmBtn = el('button', 'ffc-col-mini-btn', '移除');
        rmBtn.type = 'button';
        rmBtn.addEventListener('click', () => {
          m.activeProducts = m.activeProducts.filter((x) => x.asin !== ap.asin);
          rerender();
        });
        actTd.append(rmBtn);
        tr.append(
          el('td', '', ap.asin),
          el('td', '', ap.sku || '—'),
          el('td', '', ap.parent_asin || '—'),
          el('td', '', ap.product_line || '—'),
          el('td', 'is-num', String(ap.asset_count || 0)),
          actTd
        );
        tb.append(tr);
      });
      tbl.append(tb);
      body.append(tbl);
    } else if (m.tab === 'assets') {
      if (m.brandLogos.length || m.headlines.length) {
        const brandBox = el('div', 'ffc-diff-box');
        if (m.brandLogos.length) {
          const logoRow = el('div', 'ffc-toolbar-group');
          logoRow.append(el('span', 'ffc-kpi-label', '品牌徽标：'));
          m.brandLogos.forEach((lg) => {
            if (lg.file_url) {
              const img = document.createElement('img');
              img.src = lg.file_url;
              img.alt = lg.asset_name || 'Brand Logo';
              img.style.height = '42px';
              img.style.borderRadius = '6px';
              img.style.border = '1px solid var(--line)';
              logoRow.append(img);
            } else {
              logoRow.append(el('span', 'ffc-badge is-line', lg.asset_name || lg.asset_id));
            }
          });
          brandBox.append(logoRow);
        }
        if (m.headlines.length) {
          const hlRow = el('div', 'ffc-diff-row');
          hlRow.append(el('span', 'ffc-kpi-label', '广告标题：'), el('strong', '', m.headlines.join(' / ')));
          brandBox.append(hlRow);
        }
        body.append(brandBox);
      }

      const filterBar = el('div', 'ffc-toolbar-group');
      const seg = el('div', 'ffc-segmented');
      const imgCount = m.creativeAssets.filter((a) => a.media_type !== 'video').length;
      const vidCount = m.creativeAssets.filter((a) => a.media_type === 'video').length;
      [
        { key: 'all', label: `全部素材 (${m.creativeAssets.length})` },
        { key: 'image', label: `图片 (${imgCount})` },
        { key: 'video', label: `视频 (${vidCount})` },
      ].forEach((f) => {
        const b = el('button', `ffc-seg-btn${m.assetFilter === f.key ? ' is-active' : ''}`, f.label);
        b.type = 'button';
        b.addEventListener('click', () => { m.assetFilter = f.key; rerender(); });
        seg.append(b);
      });
      filterBar.append(seg);
      body.append(filterBar);

      const filteredAssets = m.creativeAssets.filter((a) => {
        if (m.assetFilter === 'image') return a.media_type !== 'video';
        if (m.assetFilter === 'video') return a.media_type === 'video';
        return true;
      });
      if (!filteredAssets.length) {
        body.append(el('div', 'ffc-empty', '当前分类下暂无已同步的创意素材'));
      } else {
        const grid = el('div', 'ffc-asset-grid');
        filteredAssets.forEach((a) => {
          const card = el('div', 'ffc-asset-card');
          if (a.file_url) {
            if (a.media_type === 'video') {
              const vid = document.createElement('video');
              vid.className = 'ffc-asset-thumb';
              vid.src = a.file_url;
              vid.controls = true;
              vid.preload = 'metadata';
              card.append(vid);
            } else {
              const img = document.createElement('img');
              img.className = 'ffc-asset-thumb';
              img.src = a.file_url;
              img.alt = a.asset_name || a.asset_id;
              img.loading = 'lazy';
              card.append(img);
            }
          }
          card.append(el('strong', '', (a.asset_name || a.asset_id).slice(0, 32)));
          card.append(el('span', 'ffc-kpi-label', `${a.asin || '品牌通用'} · ${a.media_type === 'video' ? '视频' : `${a.width || '?'}×${a.height || '?'}`}`));
          if (a.file_url) {
            const lnk = el('a', 'ffc-link-btn', '新窗口打开 ↗');
            lnk.href = a.file_url;
            lnk.target = '_blank';
            lnk.rel = 'noopener';
            card.append(lnk);
          }
          grid.append(card);
        });
        body.append(grid);
      }
    } else if (m.tab === 'negatives') {
      const addWrap = el('div', 'ffc-diff-box');
      addWrap.append(el('strong', '', '批量添加否定关键词（即时生效）'));
      const ta = el('textarea', 'ffc-textarea');
      ta.placeholder = '每行输入一个否定关键词，例如：\ncheap dog leash\ncat collar';
      ta.value = m.negInput;
      ta.addEventListener('input', () => { m.negInput = ta.value; });
      const actRow = el('div', 'ffc-toolbar-group');
      const mtSel = el('select', 'ffc-select');
      [
        { value: 'EXACT', label: '精准否定 (EXACT)' },
        { value: 'PHRASE', label: '词组否定 (PHRASE)' },
      ].forEach((o) => {
        const opt = el('option', '', o.label);
        opt.value = o.value;
        if (m.negMatchType === o.value) opt.selected = true;
        mtSel.append(opt);
      });
      mtSel.addEventListener('change', () => { m.negMatchType = mtSel.value; });
      const addNegBtn = el('button', 'btn btn-solid', m.submitting ? '提交中…' : '添加否定词');
      addNegBtn.type = 'button';
      addNegBtn.disabled = m.submitting;
      addNegBtn.addEventListener('click', addNegativesInModal);
      actRow.append(mtSel, addNegBtn);
      addWrap.append(ta, actRow);
      body.append(addWrap);

      const tbl = el('table', 'ffc-subtable');
      tbl.innerHTML = '<thead><tr><th>否定关键词</th><th>匹配类型</th><th>层级</th><th>状态</th><th>操作</th></tr></thead>';
      const tb = el('tbody');
      m.targets.forEach((t) => {
        const tr = el('tr');
        const actTd = el('td');
        const delBtn = el('button', 'ffc-col-mini-btn', '删除');
        delBtn.type = 'button';
        delBtn.disabled = m.submitting;
        delBtn.addEventListener('click', () => deleteNegativeInModal(t.target_id));
        actTd.append(delBtn);
        tr.append(
          el('td', '', t.target_value || '—'),
          el('td', '', t.match_type || '—'),
          el('td', '', t.target_level || '—'),
          el('td', '', t.state || '—'),
          actTd
        );
        tb.append(tr);
      });
      tbl.append(tb);
      body.append(tbl);
    }

    if (m.error) {
      body.append(el('div', 'ffc-warn-box', m.error));
    }
    modal.append(body);

    const foot = el('div', 'ffc-modal-foot');
    if (m.tab === 'assets' || m.tab === 'negatives') {
      const doneBtn = el('button', 'btn btn-solid', '完成');
      doneBtn.type = 'button';
      doneBtn.addEventListener('click', () => {
        state.editModal = null;
        loadData();
      });
      foot.append(el('span', 'ffc-kpi-label', '素材为只读预览；否定词添加/删除即时提交到亚马逊'), doneBtn);
    } else if (!m.confirming) {
      const cancelBtn = el('button', 'btn', '取消');
      cancelBtn.type = 'button';
      cancelBtn.addEventListener('click', () => {
        state.editModal = null;
        rerender();
      });
      const nextBtn = el('button', 'btn btn-solid', '下一步：核对变更');
      nextBtn.type = 'button';
      nextBtn.addEventListener('click', () => {
        const newName = m.name.trim();
        const newBud = Number(m.budget_amount);
        if (!newName) { m.error = '活动名称不能为空'; rerender(); return; }
        if (!Number.isFinite(newBud) || newBud < 1 || newBud > 5000) { m.error = '每日预算需在 1.00 ~ 5000.00 之间'; rerender(); return; }
        const payload = buildEditPayload(m);
        const hasDiff = Object.keys(payload).some((k) => k !== 'country_code' && k !== 'reason');
        if (!hasDiff) { m.error = '未检测到任何字段或在投商品修改'; rerender(); return; }
        m.error = null;
        m.confirming = true;
        rerender();
      });
      foot.append(cancelBtn, nextBtn);
    } else {
      const backBtn = el('button', 'btn', '返回修改');
      backBtn.type = 'button';
      backBtn.disabled = m.submitting;
      backBtn.addEventListener('click', () => { m.confirming = false; m.error = null; rerender(); });
      const confirmBtn = el('button', 'btn btn-solid', m.submitting ? '正在提交…' : '确认提交到亚马逊');
      confirmBtn.type = 'button';
      confirmBtn.disabled = m.submitting;
      confirmBtn.addEventListener('click', submitEditModal);
      foot.append(backBtn, confirmBtn);
    }

    modal.append(foot);
    backdrop.append(modal);
    return backdrop;
  }

  function resetMarketplaceContext(next) {
    state.country = next;
    state.pageMode = 'list';
    state.detailCampaignId = null;
    state.detailPromoStatus = 'all';
    state.detail = null;
    state.detailProducts = null;
    state.summary = null;
    state.campaigns = null;
    state.parentAsins = null;
    state.productLine = '';
    state.parentAsin = '';
    state.error = null;
  }

  window.FfcView = {
    onActivate(consoleHost) {
      if (consoleHost) state.host = consoleHost;
      if (state.host && !state.listenerAttached) {
        state.listenerAttached = true;
        state.host.onMarketplaceChange?.((mkt) => {
          const next = resolveCountryFromGlobal(mkt);
          if (next !== state.country) {
            resetMarketplaceContext(next);
            if (window.AdsView?.getTab?.() === 'ffc') {
              loadData();
            }
          }
        });
      }
      const next = resolveCountryFromGlobal(state.host?.getMarketplace?.());
      const changed = next !== state.country;
      if (changed) {
        resetMarketplaceContext(next);
      }
      loadServerColumnsPref();
      if ((!state.summary || changed) && !state.loading) {
        loadData();
      }
    },
    buildView,
  };
})();
