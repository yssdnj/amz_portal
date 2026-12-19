(() => {
  'use strict';

  const SIDEBAR_COLLAPSED_STORAGE_KEY = 'amazon-portal-sidebar-collapsed';
  const GLOBAL_MARKETPLACE_STORAGE_KEY = 'amazon-portal-global-marketplace';
  const ALLOWED_GLOBAL_MARKETPLACES = ['', 'US', 'UK', 'DE'];

  function loadGlobalMarketplace() {
    try {
      const v = localStorage.getItem(GLOBAL_MARKETPLACE_STORAGE_KEY) || '';
      return ALLOWED_GLOBAL_MARKETPLACES.includes(v) ? v : '';
    } catch (_) {
      return '';
    }
  }

  function saveGlobalMarketplace(mkt) {
    try { localStorage.setItem(GLOBAL_MARKETPLACE_STORAGE_KEY, mkt); } catch (_) {}
  }

  const VIEW_TITLES = {
    overview: '总览',
    catalog: '商品运营',
    inventory: '库存管理',
    launch: '新品上新',
    ads: '广告管理',
    ads_tools: '广告工具',
    promotions: '促销管理',
    store_data: '店铺授权数据',
    public_data: '第三方公共数据',
    apps: '自研业务工具',
    audit: '运维与审计',
    roadmap: '规划路线',
    settings: '设置中心',
  };


  const HARNESS_AGENT_ROADMAP = [
    { title: 'Skill 库管理', desc: '纳管 .agents/skills 亚马逊运营 SOP，记录 Git 版本与最近调用状态' },
    { title: '第三方与 MCP 额度监控', desc: '统一查询 Sorftime、SIF、西柚、卖家精灵剩余积分与消耗预警' },
    { title: '每日巡检日报（只读）', desc: '定时汇总销售波动、广告异常与库存预警，推送控制台与飞书' },
    { title: '三级授权治理', desc: '查询分析 → 草稿提案 → 经营写入（负责人确认 + 回读校验 + 可回滚）' },
  ];

  const LAST_VIEW_STORAGE_KEY = 'amazon-portal-last-view';

  function loadLastView() {
    if (window.InventoryView?.getTab?.() === 'carriers') return 'inventory';
    try {
      const v = localStorage.getItem(LAST_VIEW_STORAGE_KEY) || '';
      return Object.prototype.hasOwnProperty.call(VIEW_TITLES, v) ? v : 'overview';
    } catch (_) {
      return 'overview';
    }
  }

  function saveLastView(v, subtab = window.InventoryView?.getTab?.()) {
    try { localStorage.setItem(LAST_VIEW_STORAGE_KEY, v); } catch (_) {}
    const url = new URL(location.href);
    if (v === 'inventory' && subtab === 'carriers') url.searchParams.set('inventory', 'carriers');
    else if (url.searchParams.get('inventory') === 'carriers') url.searchParams.delete('inventory');
    if (url.href !== location.href) history.replaceState(history.state, '', url);
  }

  const pageScrollMap = new Map();

  function currentPageKey() {
    if (state.view === 'ads_tools') return `ads_tools:${window.AdsToolsView?.getTab?.() || ''}`;
    if (state.view === 'inventory') return `inventory:${window.InventoryView?.getTab?.() || ''}`;
    if (state.view === 'ads') return `ads:${window.AdsView?.getTab?.() || ''}`;
    if (state.view === 'promotions') return `promotions:${window.PromotionsView?.getTab?.() || ''}`;
    return state.view;
  }

  function restoreCurrentPageScroll() {
    const y = pageScrollMap.get(currentPageKey()) || 0;
    requestAnimationFrame(() => window.scrollTo(0, y));
  }

  const state = {
    view: loadLastView(),
    platform: 'all',
    marketplace: loadGlobalMarketplace(),
    query: '',
    data: null,
    pending: new Set(),
    expandedOutputs: new Set(),
    toastTimer: null,
  };

  function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  function isLocalDirect() {
    const hostOk = location.hostname === '127.0.0.1' || location.hostname === 'localhost';
    return hostOk && location.port === '5000' && !location.pathname.startsWith('/amazon/');
  }

  function resolveUrl(entry, localUrl) {
    if (isLocalDirect() && localUrl) return localUrl;
    return entry ? '../' + entry : '#';
  }

  function formatBytes(size) {
    if (typeof size !== 'number') return '';
    if (size < 1024) return size + ' B';
    if (size < 1024 * 1024) return (size / 1024).toFixed(1) + ' KB';
    return (size / (1024 * 1024)).toFixed(1) + ' MB';
  }

  function formatTime(iso) {
    if (!iso) return '';
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return iso;
    const pad = (n) => String(n).padStart(2, '0');
    return `${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
  }

  function showToast(msg) {
    const toast = document.getElementById('toast');
    toast.textContent = msg;
    toast.hidden = false;
    clearTimeout(state.toastTimer);
    state.toastTimer = setTimeout(() => { toast.hidden = true; }, 4500);
  }

  function redirectToLogin() {
    const next = encodeURIComponent(location.pathname + location.search);
    location.assign('../login?next=' + next);
  }

  function closeMobileSidebar() {
    document.getElementById('sidebar').classList.remove('open');
    document.getElementById('sidebar-backdrop').hidden = true;
  }

  function platformMap() {
    const map = {};
    for (const p of (state.data?.platforms || [])) map[p.id] = p.name;
    return map;
  }

  function matchesFilter(proj) {
    if (state.platform !== 'all' && proj.platform !== state.platform) return false;
    if (!state.query) return true;
    const q = state.query.toLowerCase();
    const fields = [
      proj.name,
      proj.id,
      proj.port ? String(proj.port) : '',
      proj.usage_hint || '',
      proj.status_note || '',
      proj.mcp_server || '',
      ...(proj.mcp_servers || []),
      ...(proj.data_sources || []),
      ...(proj.capabilities || []),
    ];
    return fields.some((v) => String(v).toLowerCase().includes(q));
  }

  function updateSidebarCounts() {
    const data = state.data;
    if (!data) return;
    const projects = data.projects || [];
    document.getElementById('count-overview').textContent = String(projects.length);
    document.getElementById('count-catalog').textContent = String(window.CatalogView?.getCount?.() ?? 0);
    const invCountEl = document.getElementById('count-inventory');
    if (invCountEl) {
      invCountEl.textContent = String(window.InventoryView?.getCount?.() ?? 0);
    }
    const launchCountEl = document.getElementById('count-launch');
    if (launchCountEl) {
      launchCountEl.textContent = String(window.LaunchView?.getCount?.() ?? 0);
    }
    const adsCountEl = document.getElementById('count-ads');
    if (adsCountEl) {
      adsCountEl.textContent = String(window.AdsView?.getCount?.() ?? 0);
    }
    const adsToolsCountEl = document.getElementById('count-ads_tools');
    if (adsToolsCountEl) {
      adsToolsCountEl.textContent = String(window.AdsToolsView?.getCount?.() ?? 5);
    }
    const promoCountEl = document.getElementById('count-promotions');
    if (promoCountEl) {
      promoCountEl.textContent = String(window.PromotionsView?.getCount?.() ?? 0);
    }
    for (const id of ['store_data', 'public_data', 'apps']) {
      const n = projects.filter((p) => p.layer === id).length;
      document.getElementById('count-' + id).textContent = String(n);
    }
    document.getElementById('count-audit').textContent = String((data.audit || []).length);
    const plannedPlatforms = (data.platforms || []).filter((p) => p.planned).length;
    document.getElementById('count-roadmap').textContent = String(plannedPlatforms + HARNESS_AGENT_ROADMAP.length);

    document.querySelectorAll('.side-nav-item').forEach((btn) => {
      btn.classList.toggle('active', btn.dataset.view === state.view);
    });
    syncBranchSubmenus();
    const invSubTitles = { overview: '库存全景与库龄预警', restock: 'FBA 补货测算', storage_fees: '月度仓储费与 UMSF', carriers: '物流商' };
    const adsSubTitles = { funnel: '广告漏斗分析', ffc: '全流域广告FFC' };
    const adsToolsSubTitles = {
      campaign_lookup: '广告活动 ID 查询',
      campaign_bidding: '广告活动竞价策略',
      spv_status: 'SPV 状态查询',
      spv_batch_add: 'SPV 批量添加',
      creative_assets: '创意素材管理',
    };
    if (state.view === 'inventory') {
      const sub = window.InventoryView?.getTab?.() || 'overview';
      document.getElementById('view-title').textContent = `库存管理 · ${invSubTitles[sub] || '库存全景与库龄预警'}`;
    } else if (state.view === 'ads') {
      const sub = window.AdsView?.getTab?.() || 'funnel';
      document.getElementById('view-title').textContent = `广告管理 · ${adsSubTitles[sub] || '广告漏斗分析'}`;
    } else if (state.view === 'ads_tools') {
      const sub = window.AdsToolsView?.getTab?.() || 'campaign_lookup';
      document.getElementById('view-title').textContent = `广告工具 · ${adsToolsSubTitles[sub] || '广告活动 ID 查询'}`;
    } else if (state.view === 'promotions') {
      const promoSubTitles = {
        btp: '品牌定制',
        standard_coupon: 'Standard Coupon',
        best_deal: 'Best Deal',
        lightning_deal: 'Lightning Deal',
        fixed_price_discount: 'Fixed Price Discount',
        buy_x_get_y: 'Buy X, Get Y',
      };
      const sub = window.PromotionsView?.getTab?.() || 'btp';
      document.getElementById('view-title').textContent = `促销管理 · ${promoSubTitles[sub] || '品牌定制'}`;
    } else {
      document.getElementById('view-title').textContent = VIEW_TITLES[state.view] || '中台控制台';
    }
  }

  const branchSubmenuOpen = {
    inventory: state.view === 'inventory',
    ads: state.view === 'ads',
    ads_tools: state.view === 'ads_tools',
    promotions: state.view === 'promotions',
  };
  function syncBranchSubmenus() {
    const subConfigs = [
      { view: 'inventory', submenuId: 'submenu-inventory', getTab: () => window.InventoryView?.getTab?.() || 'overview' },
      { view: 'ads', submenuId: 'submenu-ads', getTab: () => window.AdsView?.getTab?.() || 'funnel' },
      { view: 'ads_tools', submenuId: 'submenu-ads-tools', getTab: () => window.AdsToolsView?.getTab?.() || 'campaign_lookup' },
      { view: 'promotions', submenuId: 'submenu-promotions', getTab: () => window.PromotionsView?.getTab?.() || 'btp' },
    ];
    for (const cfg of subConfigs) {
      const submenu = document.getElementById(cfg.submenuId);
      const parentBtn = document.querySelector(`.side-nav-parent[data-view="${cfg.view}"]`);
      if (!submenu || !parentBtn) continue;
      const expanded = Boolean(branchSubmenuOpen[cfg.view]);
      submenu.hidden = !expanded;
      parentBtn.setAttribute('aria-expanded', expanded ? 'true' : 'false');
      const activeTab = cfg.getTab();
      submenu.querySelectorAll('.side-nav-subitem').forEach((subBtn) => {
        subBtn.classList.toggle('active', state.view === cfg.view && subBtn.dataset.subtab === activeTab);
      });
    }
  }

  function renderToolbarFilters() {
    const data = state.data;
    if (!data) return;
    const seg = document.getElementById('platform-filter');
    seg.replaceChildren();
    const adsPopout = document.getElementById('ads-open-new-tab');
    if (adsPopout) adsPopout.hidden = state.view !== 'ads' || (window.AdsView?.getTab?.() === 'ffc');
    const showFilter = ['overview', 'store_data', 'public_data', 'apps'].includes(state.view);
    seg.hidden = !showFilter;
    document.querySelector('.search-box').hidden = !showFilter;
    if (!showFilter) return;

    const allBtn = el('button', 'seg-btn' + (state.platform === 'all' ? ' active' : ''), '全部');
    allBtn.type = 'button';
    allBtn.addEventListener('click', () => { state.platform = 'all'; renderContent(); renderToolbarFilters(); });
    seg.append(allBtn);

    for (const p of data.platforms.filter((item) => !item.planned)) {
      const btn = el('button', 'seg-btn' + (state.platform === p.id ? ' active' : ''), p.name);
      btn.type = 'button';
      btn.addEventListener('click', () => { state.platform = p.id; renderContent(); renderToolbarFilters(); });
      seg.append(btn);
    }
  }

  async function controlService(proj, action) {
    if (state.pending.has(proj.id)) return;
    state.pending.add(proj.id);
    renderContent();
    try {
      const res = await fetch(`../api/services/${encodeURIComponent(proj.id)}/${action}`, {
        method: 'POST',
        headers: { 'X-Portal-Control': '1' },
      });
      if (res.status === 401) { redirectToLogin(); return; }
      const body = await res.json().catch(() => ({}));
      if (!res.ok) showToast(body.detail || '操作失败');
    } catch (err) {
      showToast('请求失败：' + (err.message || '网络异常'));
    } finally {
      state.pending.delete(proj.id);
      await fetchOverview();
    }
  }

  function buildKpiBar() {
    const s = state.data.summary || {};
    const bar = el('section', 'kpi-bar');
    bar.setAttribute('aria-label', '核心指标');

    const cells = [
      { label: 'Web 服务在线', val: `${s.web_online ?? 0} / ${s.web_total ?? 0}`, warn: false },
      { label: '客户端 / MCP 源', val: `${s.client_total ?? 0} + ${s.mcp_total ?? 0}`, warn: false },
      { label: '已接入平台', val: String(s.platforms_active ?? 0), warn: false },
      { label: '规划平台', val: String(s.planned_platforms ?? 0), warn: false },
    ];
    if (state.data.schedules && state.data.schedules.summary) {
      const failed = state.data.schedules.summary.failed ?? 0;
      cells.push({ label: '计划任务异常', val: String(failed), warn: failed > 0 });
    }

    for (const c of cells) {
      const cell = el('div', 'kpi-cell');
      cell.append(
        el('div', 'kpi-label', c.label),
        el('div', 'kpi-val' + (c.warn ? ' is-warn' : ''), c.val)
      );
      bar.append(cell);
    }
    return bar;
  }

  function buildLayerTable(layer, projects, platMap, defaultExpandOutputs) {
    const section = el('section', 'table-section');
    const bar = el('div', 'section-bar');
    const titleWrap = el('div', 'section-title-wrap');
    titleWrap.append(el('h2', 'section-title', layer.name), el('span', 'section-desc', layer.desc));
    bar.append(titleWrap);
    section.append(bar);

    const wrap = el('div', 'data-table-wrap');
    const table = el('table', 'data-table');
    const thead = document.createElement('thead');
    const hRow = document.createElement('tr');
    for (const h of ['项目 / 数据来源', '平台', '接入方式', '状态', '操作']) {
      const th = el('th', '', h);
      if (h === '操作') th.style.textAlign = 'right';
      hRow.append(th);
    }
    thead.append(hRow);
    table.append(thead);

    const tbody = document.createElement('tbody');
    if (!projects.length) {
      const tr = document.createElement('tr');
      const td = el('td', 'empty-state', '当前筛选条件下无匹配项目');
      td.colSpan = 5;
      tr.append(td);
      tbody.append(tr);
    } else {
      for (const proj of projects) {
        const tr = el('tr', 'project-row');
        tr.dataset.projectId = proj.id;

        const tdName = document.createElement('td');
        const nameLine = el('div', 'proj-name', proj.name);
        if (proj.status_note) nameLine.append(el('span', 'tag tag-warn', proj.status_note));
        tdName.append(nameLine);

        const subParts = [];
        if (proj.usage_hint) subParts.push(proj.usage_hint);
        if (proj.data_sources && proj.data_sources.length) subParts.push('来源：' + proj.data_sources.join(' + '));
        if (subParts.length) tdName.append(el('div', 'proj-sub', subParts.join(' · ')));

        if (proj.mcp_servers && proj.mcp_servers.length) {
          tdName.append(el('div', 'proj-mcp-code', 'MCP: ' + proj.mcp_servers.join(' · ')));
        } else if (proj.mcp_server && proj.type === 'mcp') {
          tdName.append(el('div', 'proj-mcp-code', 'MCP Server: ' + proj.mcp_server));
        }
        if (proj.error) tdName.append(el('div', 'proj-error', proj.error));
        tr.append(tdName);

        const tdPlat = document.createElement('td');
        tdPlat.append(el('span', 'tag', platMap[proj.platform] || proj.platform));
        tr.append(tdPlat);

        const tdAccess = document.createElement('td');
        const accWrap = el('div', 'tags-cell');
        const accessList = proj.access && proj.access.length
          ? proj.access
          : [proj.type === 'web' ? 'Web' : proj.type === 'mcp' ? 'MCP' : '客户端'];
        for (const acc of accessList) {
          const cls = acc === 'API' ? 'tag-api' : acc === 'MCP' ? 'tag-mcp' : '';
          accWrap.append(el('span', 'tag ' + cls, acc));
        }
        tdAccess.append(accWrap);
        tr.append(tdAccess);

        const tdStatus = document.createElement('td');
        const statusWrap = el('span', 'status-cell');
        const dot = el('span', 'dot');
        const busy = Boolean(proj.busy || state.pending.has(proj.id));
        let statusText = '';
        if (proj.type === 'web') {
          if (busy) {
            dot.classList.add('dot-busy');
            statusText = proj.action === 'stop' ? '暂停中' : '启动中';
          } else if (proj.online) {
            dot.classList.add('dot-online');
            statusText = '运行中';
          } else {
            dot.classList.add('dot-offline');
            statusText = '未启动';
          }
        } else if (proj.type === 'mcp') {
          dot.classList.add('dot-mcp');
          statusText = '已接入';
        } else {
          dot.classList.add(proj.dir_exists ? 'dot-online' : 'dot-offline');
          statusText = proj.dir_exists ? '目录就绪' : '目录缺失';
        }
        statusWrap.append(dot, el('span', '', statusText));
        if (proj.port) statusWrap.append(el('span', 'port-label', ':' + proj.port));
        tdStatus.append(statusWrap);
        tr.append(tdStatus);

        const tdAct = document.createElement('td');
        const actWrap = el('div', 'row-actions');
        if (proj.type === 'web') {
          const openLink = el('a', 'btn btn-solid', '打开');
          openLink.href = resolveUrl(proj.entry, proj.local_url);
          openLink.target = '_blank';
          openLink.rel = 'noopener';
          actWrap.append(openLink);

          for (const extra of (proj.links || [])) {
            const link = el('a', 'btn', extra.name);
            link.href = resolveUrl(extra.entry, extra.local_url);
            link.target = '_blank';
            link.rel = 'noopener';
            actWrap.append(link);
          }

          if (state.data.controls?.enabled) {
            const nextAction = proj.online ? 'stop' : 'start';
            const btn = el('button', 'btn ' + (proj.online ? 'btn-stop' : ''), proj.online ? '停止' : '启动');
            btn.type = 'button';
            btn.disabled = busy || (!proj.online && !proj.can_start);
            btn.addEventListener('click', () => controlService(proj, nextAction));
            actWrap.append(btn);
          }
        } else if (proj.type === 'client') {
          const outs = proj.outputs || [];
          const expanded = defaultExpandOutputs || state.expandedOutputs.has(proj.id);
          const toggleOut = el('button', 'btn', `${expanded ? '收起' : '产出报表'} (${outs.length})`);
          toggleOut.type = 'button';
          toggleOut.addEventListener('click', () => {
            if (state.expandedOutputs.has(proj.id)) state.expandedOutputs.delete(proj.id);
            else state.expandedOutputs.add(proj.id);
            renderContent();
          });
          actWrap.append(toggleOut);
        } else {
          actWrap.append(el('span', 'port-label', '按需调用'));
        }
        tdAct.append(actWrap);
        tr.append(tdAct);
        tbody.append(tr);

        if (proj.type === 'client' && (defaultExpandOutputs || state.expandedOutputs.has(proj.id))) {
          const outTr = el('tr', 'outputs-row');
          const outTd = document.createElement('td');
          outTd.colSpan = 5;
          const panel = el('div', 'outputs-panel');
          const outs = proj.outputs || [];
          panel.append(el('div', 'outputs-panel-head', proj.dir_exists ? '最近产出文件（仅列元信息）' : '未检测到本地项目目录'));
          if (outs.length) {
            const grid = el('div', 'outputs-grid');
            for (const o of outs) {
              const line = el('div', 'outputs-line');
              const fname = el('span', 'outputs-fname', o.name);
              fname.title = o.name;
              line.append(fname, el('span', 'outputs-fmeta', `${formatTime(o.mtime)} · ${formatBytes(o.size)}`));
              grid.append(line);
            }
            panel.append(grid);
          }
          outTd.append(panel);
          outTr.append(outTd);
          tbody.append(outTr);
        }
      }
    }

    table.append(tbody);
    wrap.append(table);
    section.append(wrap);

    if (layer.id === 'public_data') {
      section.append(el('div', 'section-foot', '选型原则：大批量定时落库走 API（稳定分页）｜ AI 分析 · 临时查数 · 查积分额度走 MCP'));
    }
    return section;
  }

  function buildAuditSection(limit) {
    const entries = (state.data.audit || []).slice(0, limit || 20);
    const section = el('section', 'table-section');
    const bar = el('div', 'section-bar');
    const titleWrap = el('div', 'section-title-wrap');
    titleWrap.append(
      el('h2', 'section-title', '最近操作审计'),
      el('span', 'section-desc', state.data.user?.admin ? '全部账号写操作记录' : '我的写操作记录')
    );
    bar.append(titleWrap);
    if (limit && (state.data.audit || []).length > limit) {
      const more = el('button', 'section-right-link', '查看全部');
      more.type = 'button';
      more.addEventListener('click', () => { state.view = 'audit'; renderAll(); });
      bar.append(more);
    }
    section.append(bar);

    if (!entries.length) {
      section.append(el('div', 'empty-state', '暂无启停或运维操作记录，执行控制操作后将在此留痕。'));
      return section;
    }

    const actionLabels = { start: '启动', stop: '停止', restart: '重启' };
    const resultLabels = { submitted: '已提交', rejected: '已拒绝' };

    const wrap = el('div', 'data-table-wrap');
    const table = el('table', 'data-table');
    const thead = document.createElement('thead');
    const hRow = document.createElement('tr');
    for (const h of ['时间', '账号', '目标服务', '动作', '结果', '说明']) hRow.append(el('th', '', h));
    thead.append(hRow);
    table.append(thead);

    const tbody = document.createElement('tbody');
    for (const item of entries) {
      const tr = document.createElement('tr');
      tr.append(
        el('td', 'tabular', formatTime(item.ts)),
        el('td', '', item.username),
        el('td', '', item.target),
        el('td', '', actionLabels[item.action] || item.action)
      );
      const tdRes = document.createElement('td');
      tdRes.append(el('span', 'tag ' + (item.result === 'rejected' ? 'tag-danger' : 'tag-api'), resultLabels[item.result] || item.result));
      tr.append(tdRes, el('td', 'proj-sub', item.detail || '—'));
      tbody.append(tr);
    }
    table.append(tbody);
    wrap.append(table);
    section.append(wrap);
    return section;
  }

  function buildRoadmapView() {
    const frag = document.createDocumentFragment();
    const plannedPlatforms = (state.data.platforms || []).filter((p) => p.planned);

    const pSec = el('section', 'table-section');
    const pBar = el('div', 'section-bar');
    const pw = el('div', 'section-title-wrap');
    pw.append(el('h2', 'section-title', '扩展平台接入规划'), el('span', 'section-desc', '按注册中心协议直接扩展'));
    pBar.append(pw);
    pSec.append(pBar);
    const pList = el('div', 'roadmap-list');
    for (const plat of plannedPlatforms) {
      const item = el('div', 'roadmap-item');
      const head = el('div', 'roadmap-item-title', plat.name);
      head.append(el('span', 'tag tag-warn', '规划中'));
      item.append(head, el('div', 'roadmap-item-desc', `预留 ${plat.name} 店铺授权数据与经营指标接入`));
      pList.append(item);
    }
    pSec.append(pList);
    frag.append(pSec);

    const hSec = el('section', 'table-section');
    const hBar = el('div', 'section-bar');
    const hw = el('div', 'section-title-wrap');
    hw.append(el('h2', 'section-title', 'Harness 与 Agent 底座规划'), el('span', 'section-desc', '在数据底表统一后逐步落地'));
    hBar.append(hw);
    hSec.append(hBar);
    const hList = el('div', 'roadmap-list');
    for (const r of HARNESS_AGENT_ROADMAP) {
      const item = el('div', 'roadmap-item');
      const head = el('div', 'roadmap-item-title', r.title);
      head.append(el('span', 'tag', '待建设'));
      item.append(head, el('div', 'roadmap-item-desc', r.desc));
      hList.append(item);
    }
    hSec.append(hList);
    frag.append(hSec);
    return frag;
  }



  function renderContent() {
    const body = document.getElementById('content-body');
    const prevPopScroll = body.querySelector('.col-picker-popover')?.scrollTop || 0;
    const prevTableScrollLeft = body.querySelector('.erp-table-wrap')?.scrollLeft || 0;
    body.replaceChildren();
    if (!state.data) return;

    const platMap = platformMap();
    const layersById = {};
    for (const l of state.data.layers) layersById[l.id] = l;

    if (state.view === 'overview') {
      body.append(buildKpiBar());
      for (const layerId of ['store_data', 'public_data', 'apps']) {
        const layer = layersById[layerId];
        if (!layer) continue;
        const rows = state.data.projects.filter((p) => p.layer === layerId && matchesFilter(p));
        body.append(buildLayerTable(layer, rows, platMap, false));
      }
      body.append(buildAuditSection(5));
    } else if (state.view === 'catalog') {
      body.append(window.CatalogView ? window.CatalogView.buildView() : el('div', 'empty-state', '商品运营模块未加载'));
    } else if (state.view === 'inventory') {
      body.append(window.InventoryView ? window.InventoryView.buildView() : el('div', 'empty-state', '库存管理模块未加载'));
    } else if (state.view === 'launch') {
      body.append(window.LaunchView ? window.LaunchView.buildView() : el('div', 'empty-state', '新品上新模块未加载'));
    } else if (state.view === 'ads') {
      body.append(window.AdsView ? window.AdsView.buildView() : el('div', 'empty-state', '广告管理模块未加载'));
    } else if (state.view === 'ads_tools') {
      body.append(window.AdsToolsView ? window.AdsToolsView.buildView() : el('div', 'empty-state', '广告工具模块未加载'));
    } else if (state.view === 'promotions') {
      body.append(window.PromotionsView ? window.PromotionsView.buildView() : el('div', 'empty-state', '促销管理模块未加载'));
    } else if (['store_data', 'public_data', 'apps'].includes(state.view)) {
      const layer = layersById[state.view];
      if (layer) {
        const rows = state.data.projects.filter((p) => p.layer === state.view && matchesFilter(p));
        body.append(buildLayerTable(layer, rows, platMap, state.view === 'store_data'));
      }
    } else if (state.view === 'audit') {
      body.append(buildAuditSection(20));
    } else if (state.view === 'roadmap') {
      body.append(buildRoadmapView());
    } else if (state.view === 'settings') {
      body.append(window.SettingsView ? window.SettingsView.buildView() : el('div', 'empty-state', '设置中心模块未加载'));
    }

    if (prevPopScroll > 0) {
      const newPop = body.querySelector('.col-picker-popover');
      if (newPop) newPop.scrollTop = prevPopScroll;
    }
    if (prevTableScrollLeft > 0) {
      const newWrap = body.querySelector('.erp-table-wrap');
      if (newWrap) newWrap.scrollLeft = prevTableScrollLeft;
    }
  }

  function renderAll() {
    if (!state.data) return;
    updateSidebarCounts();
    renderToolbarFilters();
    renderContent();
  }

  async function fetchOverview() {
    const indicator = document.getElementById('sync-indicator');
    try {
      const isFirstLoad = !state.data;
      const res = await fetch('../api/console/overview', { cache: 'no-store' });
      if (res.status === 401) { redirectToLogin(); return; }
      if (!res.ok) { if (indicator) indicator.textContent = '同步异常'; return; }
      state.data = await res.json();
      if (indicator) {
        const now = new Date();
        const pad = (n) => String(n).padStart(2, '0');
        indicator.textContent = `${pad(now.getHours())}:${pad(now.getMinutes())}:${pad(now.getSeconds())}`;
      }
      if (!isFirstLoad && (state.view === 'catalog' || state.view === 'launch' || state.view === 'inventory' || state.view === 'ads' || state.view === 'ads_tools' || state.view === 'promotions' || state.view === 'settings')) {
        updateSidebarCounts();
      } else {
        renderAll();
      }
    } catch (_) {
      if (indicator) indicator.textContent = '连接中断';
    }
  }

  document.querySelectorAll('.side-nav-item').forEach((btn) => {
    const labelText = btn.querySelector('.side-nav-label')?.textContent?.trim() || '';
    if (labelText) btn.title = labelText;
    btn.addEventListener('click', (e) => {
      if (isDesktopCollapsed() && btn.classList.contains('side-nav-parent')) {
        e.stopPropagation();
        const branch = btn.closest('.side-nav-branch');
        if (branch) {
          if (branch.classList.contains('flyout-open')) closeAllFlyouts();
          else openBranchFlyout(branch);
        }
        return;
      }
      const nextView = btn.dataset.view;
      if (window.innerWidth <= 900 && btn.classList.contains('side-nav-parent')) {
        branchSubmenuOpen[nextView] = !branchSubmenuOpen[nextView];
        syncBranchSubmenus();
        return;
      }
      if (nextView === 'inventory' || nextView === 'ads' || nextView === 'ads_tools' || nextView === 'promotions') {
        if (state.view === nextView) {
          branchSubmenuOpen[nextView] = !branchSubmenuOpen[nextView];
          syncBranchSubmenus();
          return;
        }
        branchSubmenuOpen[nextView] = true;
      }
      pageScrollMap.set(currentPageKey(), window.scrollY);
      state.view = nextView;
      saveLastView(state.view);
      closeMobileSidebar();
      if (state.view === 'catalog') window.CatalogView?.onActivate?.();
      else if (state.view === 'inventory') window.InventoryView?.onActivate?.();
      else if (state.view === 'launch') window.LaunchView?.onActivate?.();
      else if (state.view === 'ads') window.AdsView?.onActivate?.();
      else if (state.view === 'ads_tools') window.AdsToolsView?.onActivate?.();
      else if (state.view === 'promotions') window.PromotionsView?.onActivate?.();
      else if (state.view === 'settings') window.SettingsView?.onActivate?.();
      renderAll();
      restoreCurrentPageScroll();
    });
  });

  document.querySelectorAll('.side-nav-subitem').forEach((subBtn) => {
    subBtn.addEventListener('click', () => {
      const targetView = subBtn.dataset.view || 'inventory';
      const subtab = subBtn.dataset.subtab;
      pageScrollMap.set(currentPageKey(), window.scrollY);
      branchSubmenuOpen[targetView] = true;
      state.view = targetView;
      saveLastView(state.view, subtab);
      if (targetView === 'inventory') {
        window.InventoryView?.setTab?.(subtab);
      } else if (targetView === 'ads') {
        window.AdsView?.setTab?.(subtab);
        window.AdsView?.onActivate?.();
      } else if (targetView === 'ads_tools') {
        window.AdsToolsView?.setTab?.(subtab);
        window.AdsToolsView?.onActivate?.();
      } else if (targetView === 'promotions') {
        window.PromotionsView?.setTab?.(subtab);
        window.PromotionsView?.onActivate?.();
      }
      closeAllFlyouts();
      closeMobileSidebar();
      renderAll();
      restoreCurrentPageScroll();
    });
  });

  const appShell = document.querySelector('.app-shell');
  const sidebarCollapseBtn = document.getElementById('sidebar-collapse-btn');
  let flyoutCloseTimer = null;

  function isDesktopCollapsed() {
    return Boolean(appShell?.classList.contains('sidebar-collapsed')) && window.innerWidth >= 901;
  }

  function closeAllFlyouts() {
    clearTimeout(flyoutCloseTimer);
    document.querySelectorAll('.side-nav-branch.flyout-open').forEach((b) => {
      b.classList.remove('flyout-open');
      const sub = b.querySelector('.side-nav-submenu');
      if (sub) {
        sub.style.top = '';
        sub.style.left = '';
      }
    });
  }

  function openBranchFlyout(branch) {
    if (!branch || !isDesktopCollapsed()) return;
    clearTimeout(flyoutCloseTimer);
    document.querySelectorAll('.side-nav-branch.flyout-open').forEach((b) => {
      if (b !== branch) b.classList.remove('flyout-open');
    });
    const parentBtn = branch.querySelector('.side-nav-parent');
    const sub = branch.querySelector('.side-nav-submenu');
    if (!parentBtn || !sub) return;
    const rect = parentBtn.getBoundingClientRect();
    branch.classList.add('flyout-open');
    sub.style.left = `${Math.round(rect.right + 4)}px`;
    const subH = sub.offsetHeight || 120;
    const maxTop = Math.max(8, window.innerHeight - subH - 12);
    sub.style.top = `${Math.min(Math.round(rect.top), maxTop)}px`;
  }

  document.querySelectorAll('.side-nav-branch').forEach((branch) => {
    const sub = branch.querySelector('.side-nav-submenu');
    const scheduleClose = () => {
      clearTimeout(flyoutCloseTimer);
      flyoutCloseTimer = setTimeout(closeAllFlyouts, 150);
    };
    branch.addEventListener('mouseenter', () => {
      if (isDesktopCollapsed()) openBranchFlyout(branch);
    });
    branch.addEventListener('mouseleave', scheduleClose);
    if (sub) {
      sub.addEventListener('mouseenter', () => {
        if (isDesktopCollapsed()) clearTimeout(flyoutCloseTimer);
      });
      sub.addEventListener('mouseleave', scheduleClose);
    }
  });

  document.addEventListener('click', (e) => {
    if (isDesktopCollapsed() && !e.target.closest('.side-nav-branch')) {
      closeAllFlyouts();
    }
  });

  function applySidebarCollapsed(collapsed) {
    if (!appShell) return;
    appShell.classList.toggle('sidebar-collapsed', collapsed);
    if (!collapsed) closeAllFlyouts();
    if (sidebarCollapseBtn) {
      const label = collapsed ? '展开导航栏' : '收起导航栏';
      sidebarCollapseBtn.title = label;
      sidebarCollapseBtn.setAttribute('aria-label', label);
      sidebarCollapseBtn.setAttribute('aria-pressed', collapsed ? 'true' : 'false');
    }
    try { localStorage.setItem(SIDEBAR_COLLAPSED_STORAGE_KEY, collapsed ? '1' : '0'); } catch (_) {}
  }
  try {
    applySidebarCollapsed(localStorage.getItem(SIDEBAR_COLLAPSED_STORAGE_KEY) === '1');
  } catch (_) {}
  if (sidebarCollapseBtn) {
    sidebarCollapseBtn.addEventListener('click', () => {
      applySidebarCollapsed(!appShell?.classList.contains('sidebar-collapsed'));
    });
  }



  document.getElementById('menu-toggle').addEventListener('click', () => {
    document.getElementById('sidebar').classList.add('open');
    document.getElementById('sidebar-backdrop').hidden = false;
  });
  document.getElementById('sidebar-backdrop').addEventListener('click', closeMobileSidebar);

  const searchInput = document.getElementById('search-input');
  searchInput.addEventListener('input', () => {
    state.query = searchInput.value.trim();
    renderContent();
  });

  document.addEventListener('keydown', (e) => {
    if (e.key === '/' && document.activeElement !== searchInput && !['INPUT', 'TEXTAREA'].includes(document.activeElement?.tagName)) {
      if (!document.querySelector('.search-box').hidden) {
        e.preventDefault();
        searchInput.focus();
      }
    }
  });



  document.getElementById('logout-btn').addEventListener('click', async () => {
    const res = await fetch('../api/auth/logout', { method: 'POST' });
    if (res.ok) {
      const body = await res.json();
      location.assign(body.redirect || '../login');
    }
  });

  function initWorldClocks() {
    const nodes = Array.from(document.querySelectorAll('#world-clock-bar [data-tz]'));
    if (!nodes.length) return;
    const formatters = nodes.map((node) => ({
      node,
      fmt: new Intl.DateTimeFormat('en-US', {
        timeZone: node.dataset.tz,
        year: 'numeric',
        month: '2-digit',
        day: '2-digit',
        hour: '2-digit',
        minute: '2-digit',
        second: '2-digit',
        hour12: false,
        timeZoneName: 'short',
      }),
    }));
    const tick = () => {
      const now = new Date();
      for (const { node, fmt } of formatters) {
        const parts = {};
        for (const p of fmt.formatToParts(now)) {
          if (p.type !== 'literal') parts[p.type] = p.value;
        }
        const hh = parts.hour === '24' ? '00' : parts.hour;
        node.textContent = `${parts.year}-${parts.month}-${parts.day} ${hh}:${parts.minute}:${parts.second} ${parts.timeZoneName || ''}`.trim();
      }
    };
    tick();
    setInterval(tick, 1000);
  }

  const mktListeners = new Set();

  function renderGlobalMarketplaceSwitcher() {
    const box = document.getElementById('global-marketplace-filter');
    if (!box) return;
    box.replaceChildren();
    for (const [val, label] of [['', '全部'], ['US', 'US'], ['UK', 'UK'], ['DE', 'DE']]) {
      const btn = el('button', 'seg-btn' + (state.marketplace === val ? ' active' : ''), label);
      btn.type = 'button';
      btn.addEventListener('click', () => setGlobalMarketplace(val));
      box.append(btn);
    }
  }

  function setGlobalMarketplace(nextMkt) {
    const mkt = ALLOWED_GLOBAL_MARKETPLACES.includes(nextMkt) ? nextMkt : '';
    if (state.marketplace === mkt) return;
    state.marketplace = mkt;
    saveGlobalMarketplace(mkt);
    renderGlobalMarketplaceSwitcher();
    window.InventoryView?.setMarketplace?.(mkt);
    for (const fn of mktListeners) {
      try { fn(mkt); } catch (_) {}
    }
  }

  const consoleHost = {
    el,
    showToast,
    redirectToLogin,
    formatTime,
    formatBytes,
    isAdmin: () => Boolean(state.data?.user?.admin),
    canEdit: () => Boolean(state.data?.controls?.enabled),
    getUsername: () => state.data?.user?.username || state.data?.user?.name || '',
    getUser: () => state.data?.user || null,
    getOverviewData: () => state.data,
    getMarketplace: () => state.marketplace,
    setMarketplace: setGlobalMarketplace,
    onMarketplaceChange: (fn) => {
      if (typeof fn === 'function') mktListeners.add(fn);
      return () => mktListeners.delete(fn);
    },
    isActiveView: (v) => state.view === v,
    switchView: (nextView) => {
      pageScrollMap.set(currentPageKey(), window.scrollY);
      state.view = nextView;
      saveLastView(state.view);
      renderAll();
      restoreCurrentPageScroll();
    },
    rerenderIfActive: (v) => { if (state.view === v) renderContent(); },
    updateSidebarCounts,
    refreshOverview: fetchOverview,
  };
  window.ConsoleHost = consoleHost;

  renderGlobalMarketplaceSwitcher();
  initWorldClocks();
  fetchOverview();
  window.InventoryView?.setMarketplace?.(state.marketplace);
  if (window.InventoryView?.getTab?.() === 'carriers') window.InventoryView.onActivate();
  window.CatalogView?.init?.(consoleHost);
  window.LaunchView?.init?.(consoleHost);
  window.AdsView?.init?.(consoleHost);
  window.AdsToolsView?.init?.(consoleHost);
  window.PromotionsView?.init?.(consoleHost);
  window.SettingsView?.init?.(consoleHost);
  setInterval(fetchOverview, 5000);
})();
