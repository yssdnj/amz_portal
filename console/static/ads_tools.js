(() => {
  'use strict';

  let host = null;
  const el = (tag, className, text) => (
    host ? host.el(tag, className, text) : (() => {
      const node = document.createElement(tag);
      if (className) node.className = className;
      if (text !== undefined && text !== null) node.textContent = String(text);
      return node;
    })()
  );
  const showToast = (msg) => host?.showToast?.(msg);
  const redirectToLogin = () => host?.redirectToLogin?.();

  const SUBTABS = [
    { id: 'campaign_lookup', label: '广告活动 ID 查询' },
    { id: 'campaign_bidding', label: '广告活动竞价策略' },
    { id: 'spv_status', label: 'SPV 状态查询' },
    { id: 'spv_batch_add', label: 'SPV 批量添加' },
    { id: 'creative_assets', label: '创意素材管理' },
  ];

  const NA_CODES = new Set(['US', 'CA', 'MX', 'BR']);
  const EU_CODES = new Set(['UK', 'DE', 'FR', 'IT', 'ES', 'NL', 'SE', 'PL', 'BE', 'IE', 'TR', 'SA', 'AE', 'IN']);
  const STORAGE_KEYS = {
    region: 'adsToolsSelectedRegion',
    country: 'adsToolsSelectedCountry',
    profileId: 'adsToolsSelectedProfileId',
    lookup: 'adsToolsCampaignLookupState',
    bidding: 'adsToolsCampaignBiddingState',
    spvStatus: 'adsToolsSpvStatusState',
    spvBatch: 'adsToolsSpvBatchAddState',
    tab: 'adsToolsActiveTab',
    creativeAssets: 'adsToolsCreativeAssetsState',
  };

  const STATUS_LABELS = {
    MATCHED: '已匹配',
    MULTIPLE: '多条匹配',
    NOT_FOUND: '未找到',
    EXACT: '精确匹配',
    NORMALIZED_PREFIX: '标准化前缀匹配',
    ENABLED: '已启用',
    PAUSED: '已暂停',
    ARCHIVED: '已归档',
    MANUAL: '固定竞价',
    LEGACY_FOR_SALES: '动态竞价 - 仅降低',
    AUTO_FOR_SALES: '动态竞价 - 提高和降低',
    RULE_BASED: '基于规则的竞价',
    DELIVERING: '投放中',
    NOT_DELIVERING: '未投放',
    OK: '成功',
    ERROR: '失败',
    PENDING: '待处理',
    SKIPPED: '已跳过',
    VERIFIED: '已验证',
    FAILED: '失败',
    PENDING_VERIFICATION: '待核验',
    COMPLETED: '已完成',
    INTERRUPTED: '中断（需核验）',
    QUEUED: '排队中',
    RUNNING: '执行中',
  };

  const state = {
    tab: (() => {
      try {
        const saved = localStorage.getItem(STORAGE_KEYS.tab) || '';
        return SUBTABS.some((t) => t.id === saved) ? saved : 'campaign_lookup';
      } catch (_) {
        return 'campaign_lookup';
      }
    })(),
    region: (() => {
      try {
        const v = localStorage.getItem(STORAGE_KEYS.region) || 'NA';
        return ['NA', 'EU', 'FE'].includes(v) ? v : 'NA';
      } catch (_) {
        return 'NA';
      }
    })(),
    country: (() => {
      try { return localStorage.getItem(STORAGE_KEYS.country) || 'US'; } catch (_) { return 'US'; }
    })(),
    profileId: (() => {
      try { return localStorage.getItem(STORAGE_KEYS.profileId) || ''; } catch (_) { return ''; }
    })(),
    profiles: [],
    loadingProfiles: false,
    profileError: '',
  };

  const lookupState = {
    campaignNames: '',
    rows: [],
    rawText: '{}',
    statusText: '请输入广告活动名称并点击查询。',
    loading: false,
  };

  const biddingState = {
    campaignIds: '',
    targetStrategy: 'RULE_BASED',
    roas: '',
    rulePrefix: 'RuleROAS',
    otherStrategy: 'MANUAL',
    confirmText: '',
    rows: [],
    rawText: '{}',
    statusText: '请先预览广告活动当前竞价状态，再执行批量更新。',
    loading: false,
  };

  const spvStatusState = {
    campaigns: '',
    onlyEnabled: true,
    rows: [],
    rawText: '{}',
    statusText: '仅返回广告活动级别汇总结果。',
    loading: false,
    runSeq: 0,
    scannedCampaigns: 0,
    totalCampaigns: null,
    hasMore: false,
    nextToken: null,
    resolvedIds: null,
    offset: 0,
    metricsDays: 14,
    metricsLoading: false,
    metricsError: '',
    metricsData: null,
    metricsSeq: 0,
    sortKey: 'cost',
    sortDir: 'desc',
  };

  const spvBatchState = {
    campaigns: '',
    asins: '',
    videos: [{ asset_link: '', headline: '', description: '', existing_video_handling: 'skip' }],
    confirmText: '',
    rows: [],
    rawText: '{}',
    statusText: '请先预览匹配的广告，确认后再提交批量添加。',
    loading: false,
  };

  const caState = {
    mode: 'update',
    rows: [],
    selected: new Set(),
    page: 0,
    busy: false,
    applying: false,
    searching: false,
    previewKey: '',
    upload: null,
    job: null,
    nonce: null,
    timer: null,
    epoch: 0,
    scope: '',
    brands: [],
    brandsLoaded: false,
    brandsError: '',
    searchText: '',
    searchTag: '',
    searchType: '',
    assetName: '',
    brandEntityId: '',
    asins: '',
    tags: '',
    confirmText: '',
    statusText: '请选择操作并先预览变更。',
    statusError: false,
    resultTitle: '预览 / 任务结果',
    resultRows: [],
    resultPreview: false,
    selectedFile: null,
    viewMode: 'grid',
    categoryFilter: 'ALL',
    hideAutoImported: true,
    onlyUntagged: false,
    onlyNoAsin: false,
    sortBy: 'newest',
    totalRecords: null,
    nextToken: null,
    pageNumber: 1,
    hasMore: false,
    loadingMore: false,
    manageCollapsed: true,
    sourceMode: 'live',
    syncState: null,
    syncTimer: null,
    userTags: [],
    showAllUserTags: false,
  };

  function statusText(code) {
    return STATUS_LABELS[code] || code || '';
  }

  function loadJsonStorage(key, fallback) {
    try {
      const raw = localStorage.getItem(key);
      return raw ? { ...fallback, ...JSON.parse(raw) } : fallback;
    } catch (_) {
      return fallback;
    }
  }

  function saveJsonStorage(key, value) {
    try {
      localStorage.setItem(key, JSON.stringify(value));
    } catch (_) {}
  }

  (() => {
    const l = loadJsonStorage(STORAGE_KEYS.lookup, {});
    if (typeof l.campaignNames === 'string') lookupState.campaignNames = l.campaignNames;
    if (Array.isArray(l.rows)) lookupState.rows = l.rows;
    if (typeof l.rawText === 'string') lookupState.rawText = l.rawText;
    if (typeof l.statusText === 'string') lookupState.statusText = l.statusText;

    const b = loadJsonStorage(STORAGE_KEYS.bidding, {});
    if (typeof b.campaignIds === 'string') biddingState.campaignIds = b.campaignIds;
    if (b.targetStrategy === 'RULE_BASED' || b.targetStrategy === 'OTHER') biddingState.targetStrategy = b.targetStrategy;
    if (typeof b.roas === 'string') biddingState.roas = b.roas;
    if (typeof b.rulePrefix === 'string') biddingState.rulePrefix = b.rulePrefix;
    if (typeof b.otherStrategy === 'string') biddingState.otherStrategy = b.otherStrategy;
    if (Array.isArray(b.rows)) biddingState.rows = b.rows;
    if (typeof b.rawText === 'string') biddingState.rawText = b.rawText;
    if (typeof b.statusText === 'string') biddingState.statusText = b.statusText;

    const s = loadJsonStorage(STORAGE_KEYS.spvStatus, {});
    if (typeof s.campaigns === 'string') spvStatusState.campaigns = s.campaigns;
    if (typeof s.onlyEnabled === 'boolean') spvStatusState.onlyEnabled = s.onlyEnabled;
    if (Array.isArray(s.rows)) spvStatusState.rows = s.rows;
    if (typeof s.rawText === 'string') spvStatusState.rawText = s.rawText;
    if (typeof s.statusText === 'string') spvStatusState.statusText = s.statusText;
    if (typeof s.scannedCampaigns === 'number') spvStatusState.scannedCampaigns = s.scannedCampaigns;
    if (typeof s.totalCampaigns === 'number') spvStatusState.totalCampaigns = s.totalCampaigns;
    if (typeof s.hasMore === 'boolean') spvStatusState.hasMore = s.hasMore;
    if (typeof s.nextToken === 'string') spvStatusState.nextToken = s.nextToken;
    if (typeof s.resolvedIds === 'object' && Array.isArray(s.resolvedIds)) spvStatusState.resolvedIds = s.resolvedIds;
    if (typeof s.offset === 'number') spvStatusState.offset = s.offset;
    if ([7, 14, 30, 60].includes(Number(s.metricsDays))) spvStatusState.metricsDays = Number(s.metricsDays);
    if (typeof s.sortKey === 'string' && s.sortKey) spvStatusState.sortKey = s.sortKey;
    if (s.sortDir === 'asc' || s.sortDir === 'desc') spvStatusState.sortDir = s.sortDir;

    const sb = loadJsonStorage(STORAGE_KEYS.spvBatch, {});
    if (typeof sb.campaigns === 'string') spvBatchState.campaigns = sb.campaigns;
    if (typeof sb.asins === 'string') spvBatchState.asins = sb.asins;
    if (Array.isArray(sb.videos) && sb.videos.length) {
      spvBatchState.videos = sb.videos.slice(0, 5).map((v) => ({
        asset_link: String(v.asset_link || ''),
        headline: String(v.headline || ''),
        description: String(v.description || ''),
        existing_video_handling: v.existing_video_handling === 'update_text' ? 'update_text' : 'skip',
      }));
    }
    if (Array.isArray(sb.rows)) spvBatchState.rows = sb.rows;
    if (typeof sb.rawText === 'string') spvBatchState.rawText = sb.rawText;
    if (typeof sb.statusText === 'string') spvBatchState.statusText = sb.statusText;

    const ca = loadJsonStorage(STORAGE_KEYS.creativeAssets, {});
    if (ca.mode === 'update' || ca.mode === 'create') caState.mode = ca.mode;
    if (typeof ca.searchText === 'string') caState.searchText = ca.searchText;
    if (typeof ca.searchTag === 'string') caState.searchTag = ca.searchTag;
    if (typeof ca.searchType === 'string') caState.searchType = ca.searchType;
    if (typeof ca.assetName === 'string') caState.assetName = ca.assetName;
    if (typeof ca.asins === 'string') caState.asins = ca.asins;
    if (typeof ca.tags === 'string') caState.tags = ca.tags;
    if (ca.viewMode === 'grid' || ca.viewMode === 'list') caState.viewMode = ca.viewMode;
    if (typeof ca.categoryFilter === 'string' && ca.categoryFilter) caState.categoryFilter = ca.categoryFilter;
    if (typeof ca.hideAutoImported === 'boolean') caState.hideAutoImported = ca.hideAutoImported;
    if (typeof ca.onlyUntagged === 'boolean') caState.onlyUntagged = ca.onlyUntagged;
    if (typeof ca.onlyNoAsin === 'boolean') caState.onlyNoAsin = ca.onlyNoAsin;
    if (typeof ca.sortBy === 'string' && ca.sortBy) caState.sortBy = ca.sortBy;
    if (typeof ca.manageCollapsed === 'boolean') caState.manageCollapsed = ca.manageCollapsed;
  })();

  function saveCaState() {
    saveJsonStorage(STORAGE_KEYS.creativeAssets, {
      mode: caState.mode,
      searchText: caState.searchText,
      searchTag: caState.searchTag,
      searchType: caState.searchType,
      assetName: caState.assetName,
      asins: caState.asins,
      tags: caState.tags,
      viewMode: caState.viewMode,
      categoryFilter: caState.categoryFilter,
      hideAutoImported: caState.hideAutoImported,
      onlyUntagged: caState.onlyUntagged,
      onlyNoAsin: caState.onlyNoAsin,
      sortBy: caState.sortBy,
      manageCollapsed: caState.manageCollapsed,
    });
  }

  function saveActiveTab(tab) {
    try { localStorage.setItem(STORAGE_KEYS.tab, tab); } catch (_) {}
  }

  function regionForCountry(countryCode) {
    const cc = String(countryCode || '').trim().toUpperCase();
    if (NA_CODES.has(cc)) return 'NA';
    if (EU_CODES.has(cc)) return 'EU';
    return 'FE';
  }

  function groupedProfiles() {
    const groups = { NA: [], EU: [], FE: [] };
    for (const p of state.profiles) {
      const cc = String(p.countryCode || '').toUpperCase();
      groups[regionForCountry(cc)].push(p);
    }
    for (const k of ['NA', 'EU', 'FE']) {
      groups[k].sort((a, b) => String(a.countryCode || '').localeCompare(String(b.countryCode || '')));
    }
    return groups;
  }

  function saveProfilePrefs() {
    try {
      localStorage.setItem(STORAGE_KEYS.region, state.region);
      localStorage.setItem(STORAGE_KEYS.country, state.country);
      localStorage.setItem(STORAGE_KEYS.profileId, state.profileId);
    } catch (_) {}
  }

  function syncSelectionInRegion({ preferCountry = '' } = {}) {
    const groups = groupedProfiles();
    const list = groups[state.region] || [];
    if (!list.length) {
      state.profileId = '';
      if (preferCountry) state.country = preferCountry;
      saveProfilePrefs();
      return;
    }
    let chosen = null;
    if (preferCountry) {
      chosen = list.find((p) => String(p.countryCode || '').toUpperCase() === preferCountry);
    }
    if (!chosen && state.profileId) {
      chosen = list.find((p) => String(p.profileId) === String(state.profileId));
    }
    if (!chosen && state.country) {
      chosen = list.find((p) => String(p.countryCode || '').toUpperCase() === state.country);
    }
    if (!chosen) chosen = list[0];
    state.country = String(chosen.countryCode || '').toUpperCase();
    state.profileId = String(chosen.profileId || '');
    saveProfilePrefs();
    onProfileContextChanged();
  }

  function applyGlobalMarketplace(mkt) {
    const cc = String(mkt || '').trim().toUpperCase();
    if (!cc) return;
    const nextRegion = regionForCountry(cc);
    state.region = nextRegion;
    state.country = cc;
    if (state.profiles.length) {
      syncSelectionInRegion({ preferCountry: cc });
    } else {
      saveProfilePrefs();
      onProfileContextChanged();
    }
    host?.rerenderIfActive?.('ads_tools');
  }

  async function fetchProfiles(refresh = false) {
    if (state.loadingProfiles && !refresh) return;
    state.loadingProfiles = true;
    state.profileError = '';
    try {
      const url = refresh ? '../api/ads-tools/profiles?refresh=1' : '../api/ads-tools/profiles';
      const res = await fetch(url, { cache: 'no-store' });
      if (res.status === 401) { redirectToLogin(); return; }
      const body = await res.json().catch(() => ({}));
      if (!res.ok) {
        state.profileError = body.error || '加载广告账户列表失败';
        if (refresh) showToast(state.profileError);
        return;
      }
      state.profiles = Array.isArray(body.data) ? body.data : [];
      const globalMkt = String(host?.getMarketplace?.() || '').trim().toUpperCase();
      if (globalMkt) {
        state.region = regionForCountry(globalMkt);
        syncSelectionInRegion({ preferCountry: globalMkt });
      } else {
        syncSelectionInRegion();
      }
    } catch (err) {
      state.profileError = '加载广告账户列表失败：' + (err.message || '网络异常');
    } finally {
      state.loadingProfiles = false;
      if (state.tab === 'spv_status' && state.profileId && spvStatusState.rows.length && !spvStatusState.metricsData && !spvStatusState.metricsLoading && !spvStatusState.metricsError) {
        loadSpvMetrics();
      }
      if (state.tab === 'creative_assets' && state.profileId && !caState.rows.length && !caState.searching && !caState.loadingMore) {
        caLoadInitial();
      }
      host?.rerenderIfActive?.('ads_tools');
    }
  }

  function askRecentChanges(changes) {
    return new Promise((resolve) => {
      const dialog = el('dialog', 'ads-tools-ack-dialog');
      const head = el('h3', '', '这些广告对象最近 7 天被修改过');
      head.style.marginBottom = '6px';
      const sub = el('p', 'ads-tools-hint', '请核对以下调整明细，勾选确认并填写原因后再继续提交。');
      sub.style.marginBottom = '10px';

      const wrap = el('div', 'ads-tools-table-wrap');
      const table = el('table', 'ads-tools-table');
      const thead = document.createElement('thead');
      const trH = document.createElement('tr');
      for (const h of ['对象', '来源', '操作方', '时间 (UTC)', '调整内容', '目的']) {
        trH.append(el('th', '', h));
      }
      thead.append(trH);
      table.append(thead);

      const tbody = document.createElement('tbody');
      const shortVal = (v) => (v === null || v === undefined || v === '' ? '—' : typeof v === 'string' ? v : JSON.stringify(v));
      const changeText = (row) => {
        if (row.source === 'non_gateway') return `${shortVal(row.changed_field)}: ${shortVal(row.old_value)} → ${shortVal(row.new_value)}`;
        const before = row.before || {};
        const after = row.after || {};
        const keys = Object.keys(after).filter((k) => JSON.stringify(before[k]) !== JSON.stringify(after[k]));
        return keys.length ? keys.map((k) => `${k}: ${shortVal(before[k])} → ${shortVal(after[k])}`).join('；') : shortVal(after);
      };
      for (const row of changes || []) {
        const tr = document.createElement('tr');
        for (const v of [
          row.entity_key,
          row.source === 'gateway' ? '网关' : '非网关（后台/其他工具）',
          row.caller_id || '未知',
          shortVal(row.at),
          changeText(row),
          row.purpose || '—',
        ]) {
          tr.append(el('td', '', shortVal(v)));
        }
        tbody.append(tr);
      }
      table.append(tbody);
      wrap.append(table);

      const checkLabel = el('label', 'ads-tools-checkbox-row');
      checkLabel.style.marginTop = '12px';
      const check = document.createElement('input');
      check.type = 'checkbox';
      checkLabel.append(check, el('span', '', '我已核对以上明细，确认继续本次修改'));

      const reason = el('textarea', 'ads-tools-textarea ads-tools-textarea-sm');
      reason.style.marginTop = '8px';
      reason.placeholder = '填写继续修改的原因（必填，将记入日志）';

      const actions = el('div', 'ads-tools-actions');
      actions.style.justifyContent = 'flex-end';
      const cancelBtn = el('button', 'btn', '取消，不修改');
      cancelBtn.type = 'button';
      const okBtn = el('button', 'btn btn-solid', '确认并提交');
      okBtn.type = 'button';
      okBtn.disabled = true;

      const syncBtn = () => { okBtn.disabled = !(check.checked && reason.value.trim()); };
      check.addEventListener('change', syncBtn);
      reason.addEventListener('input', syncBtn);

      const close = (val) => {
        dialog.close();
        dialog.remove();
        resolve(val);
      };
      cancelBtn.addEventListener('click', () => close(null));
      okBtn.addEventListener('click', () => close(reason.value.trim()));
      dialog.addEventListener('cancel', (e) => { e.preventDefault(); close(null); });

      actions.append(cancelBtn, okBtn);
      dialog.append(head, sub, wrap, checkLabel, reason, actions);
      document.body.append(dialog);
      dialog.showModal();
    });
  }

  async function apiRequest(path, { method = 'POST', body = undefined, isFormData = false } = {}) {
    const headers = {
      'X-Country-Code': state.country || '',
      'X-Profile-Id': state.profileId || '',
    };
    const opts = { method, headers, cache: 'no-store' };
    if (isFormData) {
      opts.body = body;
    } else if (body !== undefined) {
      headers['Content-Type'] = 'application/json';
      opts.body = JSON.stringify(body);
    }

    let res = await fetch(`../api/ads-tools/${path}`, opts);
    if (res.status === 401) { redirectToLogin(); throw new Error('登录已过期，请重新登录。'); }

    if (res.status === 409 && !isFormData && body && typeof body === 'object') {
      const conflict = await res.clone().json().catch(() => null);
      if (conflict && conflict.error_code === 'RECENT_CHANGES_NEED_ACK') {
        const reason = await askRecentChanges(conflict.recent_changes || []);
        if (!reason) {
          throw new Error(conflict.error || '已取消提交');
        }
        opts.body = JSON.stringify({ ...body, ack_recent_changes: true, override_reason: reason });
        res = await fetch(`../api/ads-tools/${path}`, opts);
        if (res.status === 401) { redirectToLogin(); throw new Error('登录已过期，请重新登录。'); }
      }
    }

    const payload = await res.json().catch(() => null);
    if (!payload) {
      if ([500, 502, 503, 504].includes(res.status)) {
        throw new Error(`接口返回非 JSON 响应（HTTP ${res.status}），服务可能正在重启或上游超时，请稍后重试。`);
      }
      throw new Error(`接口返回非 JSON 响应（HTTP ${res.status}）`);
    }
    if (!res.ok || payload.error) {
      const msg = typeof payload.error === 'string'
        ? payload.error
        : JSON.stringify(payload.error || payload, null, 2);
      const err = new Error(msg);
      err.status = res.status;
      err.data = payload;
      throw err;
    }
    return payload.data;
  }

  async function copyText(text) {
    if (!text) return false;
    if (navigator.clipboard && window.isSecureContext) {
      await navigator.clipboard.writeText(text);
      return true;
    }
    const ta = document.createElement('textarea');
    ta.value = text;
    ta.style.position = 'fixed';
    ta.style.left = '-9999px';
    document.body.appendChild(ta);
    ta.focus();
    ta.select();
    const ok = document.execCommand('copy');
    ta.remove();
    return ok;
  }

  function makeJsonPanel(rawText, onCopy) {
    const panel = el('section', 'ads-tools-panel');
    const head = el('div', 'ads-tools-panel-head');
    head.append(el('div', 'ads-tools-panel-title', '原始返回结果（JSON）'));
    const copyBtn = el('button', 'btn', '复制原始 JSON');
    copyBtn.type = 'button';
    copyBtn.addEventListener('click', onCopy);
    head.append(copyBtn);
    const body = el('div', 'ads-tools-panel-body');
    body.append(el('pre', 'ads-tools-pre', rawText));
    panel.append(head, body);
    return panel;
  }

  function buildContextBar() {
    const bar = el('section', 'ads-tools-context-bar');

    const tabs = el('div', 'ads-tools-subtabs');
    for (const item of SUBTABS) {
      const btn = el('button', 'ads-tools-subtab' + (state.tab === item.id ? ' active' : ''), item.label);
      btn.type = 'button';
      btn.addEventListener('click', () => {
        state.tab = item.id;
        saveActiveTab(state.tab);
        syncSidebarSubmenu();
        host?.updateSidebarCounts?.();
        host?.rerenderIfActive?.('ads_tools');
      });
      tabs.append(btn);
    }

    const pBar = el('div', 'ads-tools-profile-bar');
    pBar.append(el('span', 'ads-tools-profile-label', '站点 / 广告账户：'));

    const regionSel = el('select', 'ads-tools-select');
    regionSel.setAttribute('aria-label', '地区');
    for (const [val, label] of [['NA', '北美区'], ['EU', '欧洲区'], ['FE', '远东区']]) {
      const opt = el('option', '', label);
      opt.value = val;
      if (state.region === val) opt.selected = true;
      regionSel.append(opt);
    }
    regionSel.addEventListener('change', () => {
      state.region = regionSel.value;
      syncSelectionInRegion();
      host?.rerenderIfActive?.('ads_tools');
    });

    const profileSel = el('select', 'ads-tools-select');
    profileSel.setAttribute('aria-label', '广告账户 Profile');
    const groups = groupedProfiles();
    const list = groups[state.region] || [];
    if (state.loadingProfiles && !state.profiles.length) {
      const opt = el('option', '', '正在加载账户…');
      opt.value = '';
      profileSel.append(opt);
    } else if (!list.length) {
      const opt = el('option', '', state.profileError || '暂无可用账户');
      opt.value = '';
      profileSel.append(opt);
    } else {
      for (const item of list) {
        const cc = String(item.countryCode || '').toUpperCase();
        const pid = String(item.profileId || '');
        const opt = el('option', '', `${cc} · ${pid}`);
        opt.value = pid;
        opt.dataset.country = cc;
        if (pid === state.profileId) opt.selected = true;
        profileSel.append(opt);
      }
    }
    profileSel.addEventListener('change', () => {
      const selectedOpt = profileSel.selectedOptions[0];
      state.profileId = profileSel.value;
      state.country = selectedOpt?.dataset?.country || state.country;
      saveProfilePrefs();
      onProfileContextChanged();
      host?.rerenderIfActive?.('ads_tools');
    });

    const refreshBtn = el('button', 'btn', state.loadingProfiles ? '刷新中…' : '刷新账户');
    refreshBtn.type = 'button';
    refreshBtn.disabled = state.loadingProfiles;
    refreshBtn.addEventListener('click', () => fetchProfiles(true));

    pBar.append(regionSel, profileSel, refreshBtn);
    bar.append(tabs, pBar);
    return bar;
  }

  // ── 1. Campaign ID Lookup ───────────────────────────────────────────────────

  function saveLookup() {
    saveJsonStorage(STORAGE_KEYS.lookup, {
      campaignNames: lookupState.campaignNames,
      rows: lookupState.rows,
      rawText: lookupState.rawText,
      statusText: lookupState.statusText,
    });
  }

  function buildLookupView() {
    const frag = document.createDocumentFragment();
    const grid = el('div', 'ads-tools-grid-lookup');

    const left = el('section', 'ads-tools-panel');
    const lHead = el('div', 'ads-tools-panel-head');
    lHead.append(el('div', 'ads-tools-panel-title', '广告活动名称列表'));
    const lBody = el('div', 'ads-tools-panel-body');
    const field = el('div', 'ads-tools-field');
    field.append(el('label', 'ads-tools-label', '广告活动名称（每行一个）'));
    const ta = el('textarea', 'ads-tools-textarea ads-tools-textarea-tall');
    ta.placeholder = 'DL_1_double dog leash_强相关_RS4.0\nSL_1_slip leads for dogs_强相关';
    ta.value = lookupState.campaignNames;
    ta.addEventListener('input', () => { lookupState.campaignNames = ta.value; saveLookup(); });
    field.append(
      ta,
      el('div', 'ads-tools-hint', '每行输入一个广告活动名称。优先执行精确匹配；未找到时自动按标准化前缀匹配。')
    );

    const actions = el('div', 'ads-tools-actions');
    const queryBtn = el('button', 'btn btn-solid', lookupState.loading ? '查询中…' : '查询广告活动 ID');
    queryBtn.type = 'button';
    queryBtn.disabled = lookupState.loading;
    queryBtn.addEventListener('click', async () => {
      lookupState.loading = true;
      lookupState.statusText = '正在查询…';
      host?.rerenderIfActive?.('ads_tools');
      try {
        const data = await apiRequest('campaign-lookup', { body: { campaign_names: lookupState.campaignNames } });
        lookupState.rows = data.rows || [];
        lookupState.rawText = JSON.stringify(data, null, 2);
        lookupState.statusText = `查询完成，共处理 ${lookupState.rows.length} 条记录。`;
      } catch (err) {
        lookupState.statusText = '查询失败。';
        lookupState.rawText = JSON.stringify({ error: err.message }, null, 2);
      } finally {
        lookupState.loading = false;
        saveLookup();
        host?.rerenderIfActive?.('ads_tools');
      }
    });

    const copyIdsBtn = el('button', 'btn', '复制已匹配 ID');
    copyIdsBtn.type = 'button';
    copyIdsBtn.addEventListener('click', async () => {
      const ids = lookupState.rows
        .filter((r) => r.status === 'MATCHED' && r.matches && r.matches[0])
        .map((r) => r.matches[0].campaignId)
        .join('\n');
      if (!ids) {
        lookupState.statusText = '没有可复制的唯一匹配 ID。';
        host?.rerenderIfActive?.('ads_tools');
        return;
      }
      const ok = await copyText(ids).catch(() => false);
      lookupState.statusText = ok ? '已复制匹配到的广告活动 ID。' : '复制失败，请手动复制。';
      host?.rerenderIfActive?.('ads_tools');
    });

    actions.append(queryBtn, copyIdsBtn, el('span', 'ads-tools-hint', lookupState.statusText));
    lBody.append(field, actions);
    left.append(lHead, lBody);

    const right = el('section', 'ads-tools-panel');
    const rHead = el('div', 'ads-tools-panel-head');
    rHead.append(el('div', 'ads-tools-panel-title', '查询结果'));
    const rBody = el('div', 'ads-tools-panel-body');
    if (!lookupState.rows.length) {
      rBody.append(el('div', 'ads-tools-hint', '粘贴广告活动名称后点击「查询广告活动 ID」。'));
    } else {
      const wrap = el('div', 'ads-tools-table-wrap');
      const table = el('table', 'ads-tools-table');
      const thead = document.createElement('thead');
      const hr = document.createElement('tr');
      for (const h of ['状态', '输入名称', '标准化名称', '匹配方式', '广告活动 ID', '匹配到的广告活动']) hr.append(el('th', '', h));
      thead.append(hr);
      table.append(thead);
      const tbody = document.createElement('tbody');
      for (const row of lookupState.rows) {
        const tr = document.createElement('tr');
        const tdS = document.createElement('td');
        const pillCls = row.status === 'MATCHED' ? 'is-ok' : (row.status === 'MULTIPLE' ? 'is-warn' : 'is-err');
        tdS.append(el('span', `ads-tools-pill ${pillCls}`, statusText(row.status)));
        tr.append(tdS);
        tr.append(el('td', '', row.inputName || ''));
        tr.append(el('td', '', row.normalizedName || ''));
        tr.append(el('td', '', statusText(row.matchType)));
        const first = (row.matches || [])[0] || {};
        tr.append(el('td', 'tabular', first.campaignId || ''));
        const tdMatches = document.createElement('td');
        (row.matches || []).forEach((m, idx) => {
          if (idx > 0) tdMatches.append(document.createElement('br'));
          tdMatches.append(document.createTextNode(`${m.name} (${m.campaignId})`));
        });
        tr.append(tdMatches);
        tbody.append(tr);
      }
      table.append(tbody);
      wrap.append(table);
      rBody.append(wrap);
    }
    right.append(rHead, rBody);
    grid.append(left, right);
    frag.append(grid);
    frag.append(makeJsonPanel(lookupState.rawText, async () => {
      const ok = await copyText(lookupState.rawText).catch(() => false);
      lookupState.statusText = ok ? '已复制原始 JSON。' : '复制失败。';
      host?.rerenderIfActive?.('ads_tools');
    }));
    return frag;
  }

  // ── 2. Campaign Bidding Strategy ────────────────────────────────────────────

  function saveBidding() {
    saveJsonStorage(STORAGE_KEYS.bidding, {
      campaignIds: biddingState.campaignIds,
      targetStrategy: biddingState.targetStrategy,
      roas: biddingState.roas,
      rulePrefix: biddingState.rulePrefix,
      otherStrategy: biddingState.otherStrategy,
      rows: biddingState.rows,
      rawText: biddingState.rawText,
      statusText: biddingState.statusText,
    });
  }

  function buildBiddingView() {
    const frag = document.createDocumentFragment();
    const grid = el('div', 'ads-tools-grid-2');

    const left = el('section', 'ads-tools-panel');
    const lHead = el('div', 'ads-tools-panel-head');
    lHead.append(el('div', 'ads-tools-panel-title', '广告活动范围'));
    const lBody = el('div', 'ads-tools-panel-body');
    const idField = el('div', 'ads-tools-field');
    idField.append(el('label', 'ads-tools-label', '广告活动 ID 列表'));
    const idTa = el('textarea', 'ads-tools-textarea');
    idTa.placeholder = '409448873217663\n305977645017699';
    idTa.value = biddingState.campaignIds;
    idTa.addEventListener('input', () => { biddingState.campaignIds = idTa.value; saveBidding(); });
    idField.append(idTa, el('div', 'ads-tools-hint', '支持粘贴单个或多个广告活动 ID，可用逗号、空格或换行分隔。'));
    lBody.append(idField);
    left.append(lHead, lBody);

    const right = el('section', 'ads-tools-panel');
    const rHead = el('div', 'ads-tools-panel-head');
    rHead.append(el('div', 'ads-tools-panel-title', '目标竞价策略'));
    const rBody = el('div', 'ads-tools-panel-body');

    const isRule = biddingState.targetStrategy === 'RULE_BASED';

    const radioRuleLabel = el('label', 'ads-tools-mode-row');
    const radioRule = document.createElement('input');
    radioRule.type = 'radio';
    radioRule.name = 'adsToolsTargetStrategy';
    radioRule.value = 'RULE_BASED';
    radioRule.checked = isRule;
    radioRule.addEventListener('change', () => {
      biddingState.targetStrategy = 'RULE_BASED';
      saveBidding();
      host?.rerenderIfActive?.('ads_tools');
    });
    radioRuleLabel.append(radioRule, el('strong', '', '切换到 / 保持基于规则的竞价（ROAS 规则）'));

    const ruleGrid = el('div', 'ads-tools-form-grid-3');
    const roasField = el('div', 'ads-tools-field');
    roasField.append(el('label', 'ads-tools-label', '目标 ROAS'));
    const roasInput = el('input', 'ads-tools-input');
    roasInput.type = 'number';
    roasInput.min = '0';
    roasInput.step = '0.01';
    roasInput.placeholder = '4';
    roasInput.value = biddingState.roas;
    roasInput.disabled = !isRule;
    roasInput.addEventListener('input', () => { biddingState.roas = roasInput.value; saveBidding(); });
    roasField.append(roasInput);

    const prefixField = el('div', 'ads-tools-field');
    prefixField.append(el('label', 'ads-tools-label', '规则名称前缀'));
    const prefixInput = el('input', 'ads-tools-input');
    prefixInput.value = biddingState.rulePrefix;
    prefixInput.disabled = !isRule;
    prefixInput.addEventListener('input', () => { biddingState.rulePrefix = prefixInput.value; saveBidding(); });
    prefixField.append(prefixInput);

    ruleGrid.append(roasField, prefixField, el('div'));

    const radioOtherLabel = el('label', 'ads-tools-mode-row');
    const radioOther = document.createElement('input');
    radioOther.type = 'radio';
    radioOther.name = 'adsToolsTargetStrategy';
    radioOther.value = 'OTHER';
    radioOther.checked = !isRule;
    radioOther.addEventListener('change', () => {
      biddingState.targetStrategy = 'OTHER';
      saveBidding();
      host?.rerenderIfActive?.('ads_tools');
    });
    radioOtherLabel.append(radioOther, el('strong', '', '切换到 / 保持其他竞价策略'));

    const otherGrid = el('div', 'ads-tools-form-grid-3');
    const otherField = el('div', 'ads-tools-field');
    otherField.append(el('label', 'ads-tools-label', '竞价模式'));
    const otherSel = document.createElement('select');
    otherSel.disabled = isRule;
    for (const [val, label] of [
      ['MANUAL', '固定竞价（Fixed bids）'],
      ['LEGACY_FOR_SALES', '动态竞价 - 仅降低'],
      ['AUTO_FOR_SALES', '动态竞价 - 提高和降低'],
    ]) {
      const opt = el('option', '', label);
      opt.value = val;
      if (biddingState.otherStrategy === val) opt.selected = true;
      otherSel.append(opt);
    }
    otherSel.addEventListener('change', () => { biddingState.otherStrategy = otherSel.value; saveBidding(); });
    otherField.append(otherSel);
    otherGrid.append(otherField, el('div'), el('div'));

    const confirmField = el('div', 'ads-tools-field');
    confirmField.append(el('label', 'ads-tools-label', '生产操作确认'));
    const confirmInput = el('input', 'ads-tools-input ads-tools-input-confirm');
    confirmInput.placeholder = '确认';
    confirmInput.value = biddingState.confirmText;
    confirmInput.addEventListener('input', () => { biddingState.confirmText = confirmInput.value; });
    confirmField.append(confirmInput, el('div', 'ads-tools-hint', '执行批量写入前，请输入“确认”。'));

    const actions = el('div', 'ads-tools-actions');
    const previewBtn = el('button', 'btn', biddingState.loading ? '处理中…' : '预览当前状态');
    previewBtn.type = 'button';
    previewBtn.disabled = biddingState.loading;
    previewBtn.addEventListener('click', async () => {
      biddingState.loading = true;
      biddingState.statusText = '正在加载状态…';
      host?.rerenderIfActive?.('ads_tools');
      try {
        const data = await apiRequest('bidding-strategy/status', { body: { campaign_ids: biddingState.campaignIds } });
        biddingState.rows = data.rows || [];
        biddingState.rawText = JSON.stringify(data, null, 2);
        biddingState.statusText = '预览已加载。';
      } catch (err) {
        biddingState.statusText = '预览失败。';
        biddingState.rawText = JSON.stringify({ error: err.message }, null, 2);
      } finally {
        biddingState.loading = false;
        saveBidding();
        host?.rerenderIfActive?.('ads_tools');
      }
    });

    const applyBtn = el('button', 'btn btn-solid', biddingState.loading ? '应用中…' : '批量应用更新');
    applyBtn.type = 'button';
    applyBtn.disabled = biddingState.loading;
    applyBtn.addEventListener('click', async () => {
      biddingState.loading = true;
      biddingState.statusText = '正在批量应用更新…';
      host?.rerenderIfActive?.('ads_tools');
      try {
        const data = await apiRequest('bidding-strategy/batch-update', {
          body: {
            campaign_ids: biddingState.campaignIds,
            target_strategy: biddingState.targetStrategy,
            other_strategy: biddingState.otherStrategy,
            roas: String(biddingState.roas || '').trim(),
            rule_name_prefix: String(biddingState.rulePrefix || '').trim() || 'RuleROAS',
            confirm_text: String(biddingState.confirmText || '').trim(),
          },
        });
        biddingState.rows = data.finalRows || [];
        biddingState.rawText = JSON.stringify(data, null, 2);
        biddingState.statusText = '批量更新完成。';
        biddingState.confirmText = '';
      } catch (err) {
        biddingState.statusText = '批量更新失败。';
        biddingState.rawText = JSON.stringify({ error: err.message }, null, 2);
      } finally {
        biddingState.loading = false;
        saveBidding();
        host?.rerenderIfActive?.('ads_tools');
      }
    });

    actions.append(previewBtn, applyBtn, el('span', 'ads-tools-hint', biddingState.statusText));
    rBody.append(radioRuleLabel, ruleGrid, radioOtherLabel, otherGrid, confirmField, actions);
    right.append(rHead, rBody);
    grid.append(left, right);
    frag.append(grid);

    const statusPanel = el('section', 'ads-tools-panel');
    const sHead = el('div', 'ads-tools-panel-head');
    sHead.append(el('div', 'ads-tools-panel-title', '广告活动竞价状态'));
    const sBody = el('div', 'ads-tools-panel-body');
    if (!biddingState.rows.length) {
      sBody.append(el('div', 'ads-tools-hint', '请先点击「预览当前状态」查看广告活动竞价情况。'));
    } else {
      const wrap = el('div', 'ads-tools-table-wrap');
      const table = el('table', 'ads-tools-table');
      const thead = document.createElement('thead');
      const hr = document.createElement('tr');
      for (const h of ['广告活动 ID', '名称', '当前策略', '规则 ID / 状态', 'ROAS', '状态', '适用资格']) hr.append(el('th', '', h));
      thead.append(hr);
      table.append(thead);
      const tbody = document.createElement('tbody');
      for (const r of biddingState.rows) {
        const tr = document.createElement('tr');
        const tdId = document.createElement('td');
        tdId.append(el('span', 'ads-tools-pill', r.campaignId));
        tr.append(tdId);
        const tdName = document.createElement('td');
        if (r.name) tdName.textContent = r.name;
        else tdName.append(el('span', 'ads-tools-pill is-err', '未找到'));
        tr.append(tdName);
        tr.append(el('td', '', statusText(r.currentStrategy)));
        const tdRule = document.createElement('td');
        tdRule.append(document.createTextNode(r.campaignOptimizationId || ''));
        if (r.ruleState) {
          tdRule.append(document.createElement('br'), document.createTextNode(statusText(r.ruleState)));
        }
        tr.append(tdRule);
        tr.append(el('td', 'tabular', r.roas ?? ''));
        tr.append(el('td', '', statusText(r.state)));
        tr.append(el('td', '', r.eligibility ? JSON.stringify(r.eligibility) : ''));
        tbody.append(tr);
      }
      table.append(tbody);
      wrap.append(table);
      sBody.append(wrap);
    }
    statusPanel.append(sHead, sBody);
    frag.append(statusPanel);

    frag.append(makeJsonPanel(biddingState.rawText, async () => {
      const ok = await copyText(biddingState.rawText).catch(() => false);
      biddingState.statusText = ok ? '已复制原始 JSON。' : '复制失败。';
      host?.rerenderIfActive?.('ads_tools');
    }));
    return frag;
  }

  // ── 3. SPV Status Lookup ────────────────────────────────────────────────────

  function saveSpvStatus() {
    saveJsonStorage(STORAGE_KEYS.spvStatus, {
      campaigns: spvStatusState.campaigns,
      onlyEnabled: spvStatusState.onlyEnabled,
      rows: spvStatusState.rows,
      rawText: spvStatusState.rawText,
      statusText: spvStatusState.statusText,
      scannedCampaigns: spvStatusState.scannedCampaigns,
      totalCampaigns: spvStatusState.totalCampaigns,
      hasMore: spvStatusState.hasMore,
      nextToken: spvStatusState.nextToken,
      resolvedIds: spvStatusState.resolvedIds,
      offset: spvStatusState.offset,
      metricsDays: spvStatusState.metricsDays,
      sortKey: spvStatusState.sortKey,
      sortDir: spvStatusState.sortDir,
    });
  }

  function currencySymbolForCountry(cc) {
    const code = String(cc || '').trim().toUpperCase();
    if (code === 'UK' || code === 'GB') return '£';
    if (code === 'JP') return '¥';
    if (['DE', 'FR', 'IT', 'ES', 'NL', 'BE', 'IE'].includes(code)) return '€';
    return '$';
  }

  function fmtInt(v) {
    if (v === null || v === undefined || Number.isNaN(Number(v))) return '—';
    return Math.round(Number(v)).toLocaleString('en-US');
  }

  function fmtMoney(v, symbol) {
    if (v === null || v === undefined || Number.isNaN(Number(v))) return '—';
    const num = Number(v);
    const fixed = symbol === '¥' ? Math.round(num).toLocaleString('en-US') : num.toFixed(2);
    return `${symbol}${fixed}`;
  }

  function fmtPct(v) {
    if (v === null || v === undefined || Number.isNaN(Number(v))) return '—';
    return `${(Number(v) * 100).toFixed(2)}%`;
  }

  function fmtRatio(v) {
    if (v === null || v === undefined || Number.isNaN(Number(v))) return '—';
    return Number(v).toFixed(2);
  }

  async function loadSpvMetrics() {
    const ids = spvStatusState.rows.map((r) => r.campaignId).filter(Boolean);
    if (!ids.length || !state.profileId) return;
    const seq = ++spvStatusState.metricsSeq;
    spvStatusState.metricsLoading = true;
    spvStatusState.metricsError = '';
    host?.rerenderIfActive?.('ads_tools');
    try {
      const data = await apiRequest('spv/metrics', {
        body: {
          campaign_ids: ids,
          days: spvStatusState.metricsDays,
        },
      });
      if (seq !== spvStatusState.metricsSeq) return;
      spvStatusState.metricsData = data;
    } catch (err) {
      if (seq !== spvStatusState.metricsSeq) return;
      spvStatusState.metricsError = err.message || '拉取本地 SP 表现数据失败';
    } finally {
      if (seq === spvStatusState.metricsSeq) {
        spvStatusState.metricsLoading = false;
        host?.rerenderIfActive?.('ads_tools');
      }
    }
  }

  function sortedSpvRows() {
    const metricsMap = spvStatusState.metricsData?.metricsByCampaignId || {};
    const key = spvStatusState.sortKey || 'cost';
    const dir = spvStatusState.sortDir === 'asc' ? 1 : -1;
    return [...spvStatusState.rows].sort((a, b) => {
      const ma = metricsMap[String(a.campaignId || '')] || null;
      const mb = metricsMap[String(b.campaignId || '')] || null;
      let va;
      let vb;
      if (key === 'campaignName' || key === 'campaignId' || key === 'campaignState') {
        va = String(a[key] || '');
        vb = String(b[key] || '');
        const cmp = va.localeCompare(vb);
        return cmp !== 0 ? cmp * dir : String(a.campaignId || '').localeCompare(String(b.campaignId || ''));
      }
      if (key === 'spvAdCount') {
        va = Number(a.spvAdCount || 0);
        vb = Number(b.spvAdCount || 0);
      } else {
        va = ma && ma[key] !== null && ma[key] !== undefined ? Number(ma[key]) : null;
        vb = mb && mb[key] !== null && mb[key] !== undefined ? Number(mb[key]) : null;
      }
      if (va === null && vb === null) {
        return String(a.campaignName || '').localeCompare(String(b.campaignName || ''));
      }
      if (va === null) return 1;
      if (vb === null) return -1;
      if (va !== vb) return (va - vb) * dir;
      return String(a.campaignName || '').localeCompare(String(b.campaignName || ''));
    });
  }

  function exportSpvCsv() {
    const rows = sortedSpvRows();
    if (!rows.length) return;
    const metricsMap = spvStatusState.metricsData?.metricsByCampaignId || {};
    const headers = [
      '广告活动ID', '广告活动名称', '状态', 'SPV广告数', '投放状态',
      '曝光', '点击', 'CTR', '花费', '销售额(7天)', '订单(7天)', 'ACOS', 'ROAS',
    ];
    const esc = (v) => {
      const s = v === null || v === undefined ? '' : String(v);
      return /[",\n\r]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
    };
    const lines = [headers.map(esc).join(',')];
    for (const r of rows) {
      const m = metricsMap[String(r.campaignId || '')] || {};
      lines.push([
        r.campaignId || '',
        r.campaignName || '',
        statusText(r.campaignState),
        r.spvAdCount || 0,
        (r.deliveryStatuses || []).map(statusText).join(' / '),
        m.impressions ?? '',
        m.clicks ?? '',
        m.ctr !== null && m.ctr !== undefined ? `${(Number(m.ctr) * 100).toFixed(2)}%` : '',
        m.cost ?? '',
        m.sales7d ?? '',
        m.purchases7d ?? '',
        m.acos !== null && m.acos !== undefined ? `${(Number(m.acos) * 100).toFixed(2)}%` : '',
        m.roas ?? '',
      ].map(esc).join(','));
    }
    const blob = new Blob(['\uFEFF' + lines.join('\r\n')], { type: 'text/csv;charset=utf-8;' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `spv_campaigns_${state.country || 'US'}_${spvStatusState.metricsDays}d.csv`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
  }

  function mergeSpvStatusRows(existing, incoming) {
    const byId = new Map();
    for (const r of existing || []) {
      if (r && r.campaignId) byId.set(String(r.campaignId), r);
    }
    for (const r of incoming || []) {
      if (r && r.campaignId) byId.set(String(r.campaignId), r);
    }
    return [...byId.values()].sort((a, b) => {
      const na = String(a.campaignName || '');
      const nb = String(b.campaignName || '');
      return na !== nb ? na.localeCompare(nb) : String(a.campaignId || '').localeCompare(String(b.campaignId || ''));
    });
  }

  function buildSpvStatusView() {
    const frag = document.createDocumentFragment();
    const topPanel = el('section', 'ads-tools-panel');
    const tHead = el('div', 'ads-tools-panel-head');
    tHead.append(el('div', 'ads-tools-panel-title', '包含 SPV 视频的广告活动查询'));
    const tBody = el('div', 'ads-tools-panel-body');

    const field = el('div', 'ads-tools-field');
    field.style.maxWidth = '560px';
    field.append(el('label', 'ads-tools-label', '广告活动名称或 ID（可选）'));
    const ta = el('textarea', 'ads-tools-textarea ads-tools-textarea-sm');
    ta.placeholder = '可选（大账户建议指定以加快查询）\nSL_1_slip lead_FX_强相关_0714\n360935616173752';
    ta.value = spvStatusState.campaigns;
    ta.addEventListener('input', () => { spvStatusState.campaigns = ta.value; saveSpvStatus(); });
    field.append(ta, el('div', 'ads-tools-hint', '留空将分批扫描当前账户广告活动，先返回首批结果再后台继续加载；填写名称或 ID 可缩小查询范围。'));

    const scopeRow = el('label', 'ads-tools-checkbox-row');
    scopeRow.style.marginTop = '8px';
    const onlyEnabledCb = document.createElement('input');
    onlyEnabledCb.type = 'checkbox';
    onlyEnabledCb.checked = spvStatusState.onlyEnabled;
    onlyEnabledCb.disabled = spvStatusState.loading;
    onlyEnabledCb.addEventListener('change', () => {
      spvStatusState.onlyEnabled = onlyEnabledCb.checked;
      saveSpvStatus();
    });
    scopeRow.append(onlyEnabledCb, el('span', '', '仅扫描已启用（ENABLED）广告活动（跳过已暂停活动，速度更快）'));
    field.append(scopeRow);

    async function runSpvStatusScan({ resume = false } = {}) {
      const seq = ++spvStatusState.runSeq;
      spvStatusState.loading = true;
      if (!resume) {
        spvStatusState.rows = [];
        spvStatusState.scannedCampaigns = 0;
        spvStatusState.totalCampaigns = null;
        spvStatusState.hasMore = false;
        spvStatusState.nextToken = null;
        spvStatusState.resolvedIds = null;
        spvStatusState.offset = 0;
        spvStatusState.metricsData = null;
        spvStatusState.metricsError = '';
        spvStatusState.rawText = '{}';
        spvStatusState.statusText = '正在拉取第 1 批广告活动…';
      } else {
        spvStatusState.statusText = '正在从上次断点继续加载…';
      }
      saveSpvStatus();
      host?.rerenderIfActive?.('ads_tools');

      let prevToken = null;
      try {
        while (seq === spvStatusState.runSeq) {
          const reqBody = {
            campaigns: spvStatusState.campaigns,
            paginated: true,
            batch_size: 40,
            only_enabled: spvStatusState.onlyEnabled,
            offset: spvStatusState.offset,
          };
          if (spvStatusState.nextToken) reqBody.next_token = spvStatusState.nextToken;
          if (spvStatusState.resolvedIds) reqBody.campaign_ids = spvStatusState.resolvedIds;

          const data = await apiRequest('spv/status', { body: reqBody });
          if (seq !== spvStatusState.runSeq) break;

          spvStatusState.scannedCampaigns += Number(data.scannedCampaigns || 0);
          spvStatusState.totalCampaigns = data.totalCampaigns ?? null;
          spvStatusState.hasMore = Boolean(data.hasMore);
          spvStatusState.rows = mergeSpvStatusRows(spvStatusState.rows, data.rows || []);
          spvStatusState.rawText = JSON.stringify({
            scannedCampaigns: spvStatusState.scannedCampaigns,
            totalCampaigns: spvStatusState.totalCampaigns,
            hasMore: spvStatusState.hasMore,
            rows: spvStatusState.rows,
          }, null, 2);

          if (!spvStatusState.hasMore || (data.nextToken && data.nextToken === prevToken)) {
            spvStatusState.hasMore = false;
            spvStatusState.nextToken = null;
            spvStatusState.resolvedIds = null;
            spvStatusState.offset = 0;
            spvStatusState.statusText = `扫描完成（共扫描 ${spvStatusState.scannedCampaigns} 个广告活动），共找到 ${spvStatusState.rows.length} 个包含 SPV 的广告活动。`;
            break;
          }

          prevToken = spvStatusState.nextToken;
          spvStatusState.nextToken = data.nextToken || null;
          spvStatusState.resolvedIds = data.campaignIds || spvStatusState.resolvedIds;
          spvStatusState.offset = data.nextOffset || 0;

          const totalHint = spvStatusState.totalCampaigns ? `/${spvStatusState.totalCampaigns}` : '';
          spvStatusState.statusText = `已扫描 ${spvStatusState.scannedCampaigns}${totalHint} 个广告活动，已发现 ${spvStatusState.rows.length} 个包含 SPV，正在继续加载…`;
          saveSpvStatus();
          host?.rerenderIfActive?.('ads_tools');
        }
      } catch (err) {
        if (seq === spvStatusState.runSeq) {
          spvStatusState.statusText = spvStatusState.rows.length
            ? `加载中断（已展示 ${spvStatusState.rows.length} 个包含 SPV）：${err.message}`
            : '查询失败。';
          spvStatusState.rawText = JSON.stringify({ error: err.message, rows: spvStatusState.rows }, null, 2);
        }
      } finally {
        if (seq === spvStatusState.runSeq) {
          spvStatusState.loading = false;
          saveSpvStatus();
          host?.rerenderIfActive?.('ads_tools');
          if (spvStatusState.rows.length) {
            loadSpvMetrics();
          }
        }
      }
    }

    const actions = el('div', 'ads-tools-actions');
    const queryBtn = el('button', 'btn btn-solid', spvStatusState.loading ? '正在分批加载…' : '查询 SPV 广告活动');
    queryBtn.type = 'button';
    queryBtn.disabled = spvStatusState.loading;
    queryBtn.addEventListener('click', () => runSpvStatusScan({ resume: false }));

    const resumeBtn = el('button', 'btn', '继续加载');
    resumeBtn.type = 'button';
    resumeBtn.hidden = spvStatusState.loading || !spvStatusState.hasMore;
    resumeBtn.addEventListener('click', () => runSpvStatusScan({ resume: true }));

    const stopBtn = el('button', 'btn', '停止加载');
    stopBtn.type = 'button';
    stopBtn.hidden = !spvStatusState.loading;
    stopBtn.addEventListener('click', () => {
      spvStatusState.runSeq++;
      spvStatusState.loading = false;
      spvStatusState.statusText = `已停止加载（已扫描 ${spvStatusState.scannedCampaigns} 个广告活动，已展示 ${spvStatusState.rows.length} 个包含 SPV）。`;
      saveSpvStatus();
      host?.rerenderIfActive?.('ads_tools');
      if (spvStatusState.rows.length) {
        loadSpvMetrics();
      }
    });

    const copyNamesBtn = el('button', 'btn', '复制广告活动名称');
    copyNamesBtn.type = 'button';
    copyNamesBtn.addEventListener('click', async () => {
      const text = spvStatusState.rows.map((r) => r.campaignName).filter(Boolean).join('\n');
      if (!text) {
        spvStatusState.statusText = '暂无可复制的广告活动名称。';
        host?.rerenderIfActive?.('ads_tools');
        return;
      }
      const ok = await copyText(text).catch(() => false);
      spvStatusState.statusText = ok ? '已复制广告活动名称。' : '复制失败。';
      host?.rerenderIfActive?.('ads_tools');
    });

    actions.append(queryBtn, resumeBtn, stopBtn, copyNamesBtn, el('span', 'ads-tools-hint', spvStatusState.statusText));
    tBody.append(field, actions);
    if (spvStatusState.loading) {
      const prog = document.createElement('progress');
      prog.className = 'ca-progress';
      if (spvStatusState.totalCampaigns > 0) {
        prog.max = spvStatusState.totalCampaigns;
        prog.value = Math.min(spvStatusState.scannedCampaigns, spvStatusState.totalCampaigns);
      }
      tBody.append(prog);
    }
    topPanel.append(tHead, tBody);
    frag.append(topPanel);

    const resPanel = el('section', 'ads-tools-panel');
    const rHead = el('div', 'ads-tools-panel-head');
    rHead.append(el('div', 'ads-tools-panel-title', '查询结果'));

    const resTools = el('div', 'ads-tools-profile-bar');
    const daysSel = el('select', 'ads-tools-select');
    daysSel.setAttribute('aria-label', '表现数据时间范围');
    for (const [d, lbl] of [[7, '近 7 天'], [14, '近 14 天'], [30, '近 30 天']]) {
      const opt = el('option', '', lbl);
      opt.value = String(d);
      if (spvStatusState.metricsDays === d) opt.selected = true;
      daysSel.append(opt);
    }
    daysSel.disabled = spvStatusState.metricsLoading;
    daysSel.addEventListener('change', () => {
      spvStatusState.metricsDays = Number(daysSel.value) || 14;
      saveSpvStatus();
      if (spvStatusState.rows.length) loadSpvMetrics();
    });

    const refreshMetricsBtn = el('button', 'btn', spvStatusState.metricsLoading ? '拉取数据中…' : '刷新表现数据');
    refreshMetricsBtn.type = 'button';
    refreshMetricsBtn.disabled = spvStatusState.metricsLoading || !spvStatusState.rows.length;
    refreshMetricsBtn.addEventListener('click', () => loadSpvMetrics());

    const exportBtn = el('button', 'btn', '导出 CSV');
    exportBtn.type = 'button';
    exportBtn.disabled = !spvStatusState.rows.length;
    exportBtn.addEventListener('click', () => exportSpvCsv());

    resTools.append(daysSel, refreshMetricsBtn, exportBtn);
    rHead.append(resTools);

    const rBody = el('div', 'ads-tools-panel-body');
    if (!spvStatusState.rows.length) {
      rBody.append(el('div', 'ads-tools-hint', '点击「查询 SPV 广告活动」查看包含 SPV 的广告活动列表。'));
    } else {
      const curSym = currencySymbolForCountry(state.country);
      const md = spvStatusState.metricsData;
      if (spvStatusState.metricsError) {
        rBody.append(el('div', 'ads-tools-kpi-note is-warn', `本地表现数据加载提示：${spvStatusState.metricsError}`));
      } else if (md && md.available === false) {
        rBody.append(el('div', 'ads-tools-kpi-note is-warn', md.reason || '本地数据库暂无该账户的 SP 活动报表数据。'));
      } else if (md && md.available && md.summary) {
        const sm = md.summary;
        const bar = el('div', 'ads-tools-kpi-bar');
        const rangeText = md.dateRange ? `${md.dateRange.startDate} ~ ${md.dateRange.endDate}` : `近 ${spvStatusState.metricsDays} 天`;
        bar.append(el('div', 'ads-tools-kpi-meta', `${rangeText} · 本地 SP 活动整体报表（已匹配 ${md.matchedCampaigns}/${md.requestedCampaigns} 个活动）`));
        const items = [
          ['总曝光', fmtInt(sm.impressions)],
          ['总点击', fmtInt(sm.clicks)],
          ['CTR', fmtPct(sm.ctr)],
          ['总花费', fmtMoney(sm.cost, curSym)],
          ['总销售额', fmtMoney(sm.sales7d, curSym)],
          ['总订单', fmtInt(sm.purchases7d)],
          ['ACOS', fmtPct(sm.acos)],
          ['ROAS', fmtRatio(sm.roas)],
        ];
        const kpiGrid = el('div', 'ads-tools-kpi-grid');
        for (const [label, val] of items) {
          const item = el('div', 'ads-tools-kpi-item');
          item.append(el('span', 'ads-tools-kpi-label', label), el('strong', 'ads-tools-kpi-val tabular', val));
          kpiGrid.append(item);
        }
        bar.append(kpiGrid);
        rBody.append(bar);
      } else if (spvStatusState.metricsLoading) {
        rBody.append(el('div', 'ads-tools-kpi-note', '正在关联本地 MySQL 历史 SP 表现数据…'));
      }

      const wrap = el('div', 'ads-tools-table-wrap');
      const table = el('table', 'ads-tools-table');
      const thead = document.createElement('thead');
      const hr = document.createElement('tr');
      const cols = [
        { key: 'campaignId', label: '广告活动 ID' },
        { key: 'campaignName', label: '广告活动名称' },
        { key: 'campaignState', label: '状态' },
        { key: 'spvAdCount', label: 'SPV 广告数', num: true },
        { key: null, label: '投放状态' },
        { key: 'impressions', label: '曝光', num: true },
        { key: 'clicks', label: '点击', num: true },
        { key: 'ctr', label: 'CTR', num: true },
        { key: 'cost', label: '花费', num: true },
        { key: 'sales7d', label: '销售额', num: true },
        { key: 'purchases7d', label: '订单', num: true },
        { key: 'acos', label: 'ACOS', num: true },
        { key: 'roas', label: 'ROAS', num: true },
      ];
      for (const col of cols) {
        const th = el('th', col.num ? 'tabular' : '', '');
        if (!col.key) {
          th.textContent = col.label;
        } else {
          const btn = el('button', 'ads-tools-th-sort', '');
          btn.type = 'button';
          const arrow = spvStatusState.sortKey === col.key ? (spvStatusState.sortDir === 'asc' ? ' ↑' : ' ↓') : '';
          btn.textContent = `${col.label}${arrow}`;
          btn.addEventListener('click', () => {
            if (spvStatusState.sortKey === col.key) {
              spvStatusState.sortDir = spvStatusState.sortDir === 'asc' ? 'desc' : 'asc';
            } else {
              spvStatusState.sortKey = col.key;
              spvStatusState.sortDir = col.num ? 'desc' : 'asc';
            }
            saveSpvStatus();
            host?.rerenderIfActive?.('ads_tools');
          });
          th.append(btn);
        }
        hr.append(th);
      }
      thead.append(hr);
      table.append(thead);

      const metricsMap = md?.metricsByCampaignId || {};
      const tbody = document.createElement('tbody');
      for (const r of sortedSpvRows()) {
        const m = metricsMap[String(r.campaignId || '')] || null;
        const tr = document.createElement('tr');
        const tdId = document.createElement('td');
        tdId.append(el('span', 'ads-tools-pill', r.campaignId || ''));
        tr.append(tdId);
        tr.append(el('td', '', r.campaignName || ''));
        tr.append(el('td', '', statusText(r.campaignState)));
        tr.append(el('td', 'tabular', String(r.spvAdCount || 0)));
        tr.append(el('td', '', (r.deliveryStatuses || []).map(statusText).join('、')));
        tr.append(el('td', 'tabular', m ? fmtInt(m.impressions) : '—'));
        tr.append(el('td', 'tabular', m ? fmtInt(m.clicks) : '—'));
        tr.append(el('td', 'tabular', m ? fmtPct(m.ctr) : '—'));
        tr.append(el('td', 'tabular', m ? fmtMoney(m.cost, curSym) : '—'));
        tr.append(el('td', 'tabular', m ? fmtMoney(m.sales7d, curSym) : '—'));
        tr.append(el('td', 'tabular', m ? fmtInt(m.purchases7d) : '—'));
        tr.append(el('td', 'tabular', m ? fmtPct(m.acos) : '—'));
        tr.append(el('td', 'tabular', m ? fmtRatio(m.roas) : '—'));
        tbody.append(tr);
      }
      table.append(tbody);
      wrap.append(table);
      rBody.append(wrap);
    }
    resPanel.append(rHead, rBody);
    frag.append(resPanel);

    frag.append(makeJsonPanel(spvStatusState.rawText, async () => {
      const ok = await copyText(spvStatusState.rawText).catch(() => false);
      spvStatusState.statusText = ok ? '已复制原始 JSON。' : '复制失败。';
      host?.rerenderIfActive?.('ads_tools');
    }));
    return frag;
  }

  // ── 4. SPV Batch Add ────────────────────────────────────────────────────────

  function saveSpvBatch() {
    saveJsonStorage(STORAGE_KEYS.spvBatch, {
      campaigns: spvBatchState.campaigns,
      asins: spvBatchState.asins,
      videos: spvBatchState.videos,
      rows: spvBatchState.rows,
      rawText: spvBatchState.rawText,
      statusText: spvBatchState.statusText,
    });
  }

  function parsedAssetText(value) {
    const text = String(value || '').trim();
    if (!text) return '粘贴 Amazon Ads 创意素材预览链接，系统将自动解析 assetId 和版本。';
    const assetMatch = text.match(/(amzn1\.assetlibrary\.asset1\.[A-Za-z0-9]+)/);
    const versionMatch = text.match(/\/(version_[A-Za-z0-9_-]+)(?:[/?#]|$)/);
    if (assetMatch) return `已解析：${assetMatch[1]} / ${versionMatch ? versionMatch[1] : 'version_v1'}`;
    return '暂未在链接中检测到有效的 assetId。';
  }

  function buildSpvBatchView() {
    const frag = document.createDocumentFragment();
    const grid = el('div', 'ads-tools-grid-2');

    const left = el('section', 'ads-tools-panel');
    const lHead = el('div', 'ads-tools-panel-head');
    lHead.append(el('div', 'ads-tools-panel-title', '投放作用范围'));
    const lBody = el('div', 'ads-tools-panel-body');

    const campField = el('div', 'ads-tools-field');
    campField.append(el('label', 'ads-tools-label', '广告活动 ID 或名称'));
    const campTa = el('textarea', 'ads-tools-textarea');
    campTa.placeholder = '305977645017699\nSL_1_slip leads for dogs_强相关';
    campTa.value = spvBatchState.campaigns;
    campTa.addEventListener('input', () => { spvBatchState.campaigns = campTa.value; saveSpvBatch(); });
    campField.append(campTa, el('div', 'ads-tools-hint', '每行一个广告活动。填 ID 速度最快；填名称会自动精确/标准化匹配。'));

    const asinField = el('div', 'ads-tools-field');
    asinField.append(el('label', 'ads-tools-label', '目标 ASIN 列表'));
    const asinTa = el('textarea', 'ads-tools-textarea');
    asinTa.placeholder = 'B0BMQLT5LW\nB0D6G27DNH';
    asinTa.value = spvBatchState.asins;
    asinTa.addEventListener('input', () => { spvBatchState.asins = asinTa.value; saveSpvBatch(); });
    asinField.append(asinTa, el('div', 'ads-tools-hint', '该 ASIN 列表将统一应用到上述每个广告活动和广告组下匹配的商品广告。'));

    lBody.append(campField, asinField);
    left.append(lHead, lBody);

    const right = el('section', 'ads-tools-panel');
    const rHead = el('div', 'ads-tools-panel-head');
    rHead.append(el('div', 'ads-tools-panel-title', '共享 SPV 视频配置'));
    const rBody = el('div', 'ads-tools-panel-body');

    const videoList = el('div', 'ads-tools-video-list');
    spvBatchState.videos.forEach((video, index) => {
      const card = el('div', 'ads-tools-video-card');
      const vHead = el('div', 'ads-tools-video-head');
      vHead.append(el('span', '', `视频 ${index + 1}`));
      if (spvBatchState.videos.length > 1) {
        const rmBtn = el('button', 'btn', '移除');
        rmBtn.type = 'button';
        rmBtn.addEventListener('click', () => {
          spvBatchState.videos.splice(index, 1);
          saveSpvBatch();
          host?.rerenderIfActive?.('ads_tools');
        });
        vHead.append(rmBtn);
      }
      card.append(vHead);

      const linkField = el('div', 'ads-tools-field');
      linkField.append(el('label', 'ads-tools-label', '素材预览链接'));
      const linkIn = el('input', 'ads-tools-input');
      linkIn.placeholder = 'https://advertising.amazon.com/creative-assets/preview/amzn1.assetlibrary.asset1.xxx/version_v1?...';
      linkIn.value = video.asset_link || '';
      const linkHint = el('div', 'ads-tools-hint', parsedAssetText(linkIn.value));
      linkIn.addEventListener('input', () => {
        spvBatchState.videos[index].asset_link = linkIn.value;
        linkHint.textContent = parsedAssetText(linkIn.value);
        saveSpvBatch();
      });
      linkField.append(linkIn, linkHint);

      const titleField = el('div', 'ads-tools-field');
      titleField.append(el('label', 'ads-tools-label', '卖点标题（最多 15 字符）'));
      const titleIn = el('input', 'ads-tools-input');
      titleIn.maxLength = 15;
      titleIn.placeholder = 'Better Control';
      titleIn.value = video.headline || '';
      const titleCounter = el('div', 'ads-tools-counter', `还可输入 ${Math.max(0, 15 - titleIn.value.length)} 个字符`);
      titleIn.addEventListener('input', () => {
        spvBatchState.videos[index].headline = titleIn.value;
        titleCounter.textContent = `还可输入 ${Math.max(0, 15 - titleIn.value.length)} 个字符`;
        saveSpvBatch();
      });
      titleField.append(titleIn, titleCounter);

      const descField = el('div', 'ads-tools-field');
      descField.append(el('label', 'ads-tools-label', '卖点描述（最多 55 字符）'));
      const descIn = el('input', 'ads-tools-input');
      descIn.maxLength = 55;
      descIn.placeholder = '2 Handles for Flexible Control in Every Situation';
      descIn.value = video.description || '';
      const descCounter = el('div', 'ads-tools-counter', `还可输入 ${Math.max(0, 55 - descIn.value.length)} 个字符`);
      descIn.addEventListener('input', () => {
        spvBatchState.videos[index].description = descIn.value;
        descCounter.textContent = `还可输入 ${Math.max(0, 55 - descIn.value.length)} 个字符`;
        saveSpvBatch();
      });
      descField.append(descIn, descCounter);

      const handlingField = el('div', 'ads-tools-field');
      handlingField.append(el('label', 'ads-tools-label', '已有相同素材处理方式'));
      const cbRow = el('label', 'ads-tools-checkbox-row');
      const cb = document.createElement('input');
      cb.type = 'checkbox';
      cb.checked = video.existing_video_handling === 'update_text';
      cb.addEventListener('change', () => {
        spvBatchState.videos[index].existing_video_handling = cb.checked ? 'update_text' : 'skip';
        saveSpvBatch();
      });
      cbRow.append(cb, el('span', '', '若广告已存在该素材，仅更新其卖点标题和描述'));
      handlingField.append(
        cbRow,
        el('div', 'ads-tools-hint', `勾选表示视频 ${index + 1} 保留原素材并覆盖文案；不勾选则跳过已有相同素材。`)
      );

      card.append(linkField, titleField, descField, handlingField);
      videoList.append(card);
    });

    const addVideoBtn = el('button', 'btn', '添加视频');
    addVideoBtn.type = 'button';
    addVideoBtn.disabled = spvBatchState.videos.length >= 5;
    addVideoBtn.addEventListener('click', () => {
      if (spvBatchState.videos.length >= 5) return;
      spvBatchState.videos.push({ asset_link: '', headline: '', description: '', existing_video_handling: 'skip' });
      saveSpvBatch();
      host?.rerenderIfActive?.('ads_tools');
    });

    const videosWrap = el('div', 'ads-tools-field');
    videosWrap.append(
      el('label', 'ads-tools-label', '视频列表（最多 5 个）'),
      videoList,
      addVideoBtn,
      el('div', 'ads-tools-hint', '最多添加 5 个视频，所有匹配到的商品广告将统一追加该组 SPV 视频。')
    );

    const confirmField = el('div', 'ads-tools-field');
    confirmField.append(el('label', 'ads-tools-label', '生产操作确认'));
    const confirmIn = el('input', 'ads-tools-input ads-tools-input-confirm');
    confirmIn.placeholder = '确认';
    confirmIn.value = spvBatchState.confirmText;
    confirmIn.addEventListener('input', () => { spvBatchState.confirmText = confirmIn.value; });
    confirmField.append(confirmIn, el('div', 'ads-tools-hint', '预览无误后，输入“确认”即可执行批量添加。'));

    const actions = el('div', 'ads-tools-actions');
    const spvPayload = () => ({
      campaigns: spvBatchState.campaigns,
      asins: spvBatchState.asins,
      videos: spvBatchState.videos
        .map((v) => ({
          asset_link: String(v.asset_link || '').trim(),
          headline: String(v.headline || '').trim(),
          description: String(v.description || '').trim(),
          existing_video_handling: v.existing_video_handling === 'update_text' ? 'update_text' : 'skip',
        }))
        .filter((v) => v.asset_link || v.headline || v.description),
    });

    const previewBtn = el('button', 'btn', spvBatchState.loading ? '处理中…' : '预览匹配广告');
    previewBtn.type = 'button';
    previewBtn.disabled = spvBatchState.loading;
    previewBtn.addEventListener('click', async () => {
      spvBatchState.loading = true;
      spvBatchState.statusText = '正在预览…';
      host?.rerenderIfActive?.('ads_tools');
      try {
        const data = await apiRequest('spv/preview', { body: spvPayload() });
        spvBatchState.rows = data.rows || [];
        spvBatchState.rawText = JSON.stringify(data, null, 2);
        spvBatchState.statusText = `共匹配到 ${data.matchedProductAds || 0} 条商品广告。`;
      } catch (err) {
        spvBatchState.statusText = '预览失败。';
        spvBatchState.rawText = JSON.stringify({ error: err.message }, null, 2);
      } finally {
        spvBatchState.loading = false;
        saveSpvBatch();
        host?.rerenderIfActive?.('ads_tools');
      }
    });

    const applyBtn = el('button', 'btn btn-solid', spvBatchState.loading ? '提交中…' : '批量添加 SPV');
    applyBtn.type = 'button';
    applyBtn.disabled = spvBatchState.loading;
    applyBtn.addEventListener('click', async () => {
      spvBatchState.loading = true;
      spvBatchState.statusText = '正在批量添加…';
      host?.rerenderIfActive?.('ads_tools');
      try {
        const data = await apiRequest('spv/batch-update', {
          body: { ...spvPayload(), confirm_text: String(spvBatchState.confirmText || '').trim() },
        });
        spvBatchState.rows = data.results || data.rows || [];
        spvBatchState.rawText = JSON.stringify(data, null, 2);
        spvBatchState.statusText = `已更新 ${data.updatedProductAds || 0} 条商品广告。`;
        spvBatchState.confirmText = '';
      } catch (err) {
        spvBatchState.statusText = '批量添加失败。';
        spvBatchState.rawText = JSON.stringify({ error: err.message }, null, 2);
      } finally {
        spvBatchState.loading = false;
        saveSpvBatch();
        host?.rerenderIfActive?.('ads_tools');
      }
    });

    actions.append(previewBtn, applyBtn, el('span', 'ads-tools-hint', spvBatchState.statusText));
    rBody.append(videosWrap, confirmField, actions);
    right.append(rHead, rBody);
    grid.append(left, right);
    frag.append(grid);

    const resPanel = el('section', 'ads-tools-panel');
    const resHead = el('div', 'ads-tools-panel-head');
    resHead.append(el('div', 'ads-tools-panel-title', '预览 / 执行结果'));
    const resBody = el('div', 'ads-tools-panel-body');
    if (!spvBatchState.rows.length) {
      resBody.append(el('div', 'ads-tools-hint', '请先点击「预览匹配广告」确认受影响的商品广告。'));
    } else {
      const wrap = el('div', 'ads-tools-table-wrap');
      const table = el('table', 'ads-tools-table');
      const thead = document.createElement('thead');
      const hr = document.createElement('tr');
      for (const h of ['广告活动 ID', '广告组 ID', 'ASIN / SKU', '广告 ID', '视频数量变化', '状态']) hr.append(el('th', '', h));
      thead.append(hr);
      table.append(thead);
      const tbody = document.createElement('tbody');
      for (const r of spvBatchState.rows) {
        const tr = document.createElement('tr');
        const tdC = document.createElement('td');
        tdC.append(el('span', 'ads-tools-pill', r.campaignId || ''));
        tr.append(tdC);
        tr.append(el('td', 'tabular', r.adGroupId || ''));
        const tdAsin = document.createElement('td');
        tdAsin.append(document.createTextNode(r.asin || ''));
        if (r.sku) tdAsin.append(document.createElement('br'), document.createTextNode(r.sku));
        tr.append(tdAsin);
        tr.append(el('td', 'tabular', r.adId || ''));
        const textUpdate = r.updatedTextCount ? ` + 更新文案 ${r.updatedTextCount}` : '';
        tr.append(el('td', '', `原有 ${r.existingVideoCount || 0} + 新增 ${r.newVideoCount || 0}${textUpdate} = ${r.finalVideoCount || 0}`));
        const tdStatus = document.createElement('td');
        tdStatus.append(document.createTextNode(statusText(r.status)));
        if (r.error) tdStatus.append(document.createElement('br'), document.createTextNode(typeof r.error === 'string' ? r.error : JSON.stringify(r.error)));
        tr.append(tdStatus);
        tbody.append(tr);
      }
      table.append(tbody);
      wrap.append(table);
      resBody.append(wrap);
    }
    resPanel.append(resHead, resBody);
    frag.append(resPanel);

    frag.append(makeJsonPanel(spvBatchState.rawText, async () => {
      const ok = await copyText(spvBatchState.rawText).catch(() => false);
      spvBatchState.statusText = ok ? '已复制原始 JSON。' : '复制失败。';
      host?.rerenderIfActive?.('ads_tools');
    }));
    return frag;
  }

  // ── 5. Creative Assets ──────────────────────────────────────────────────────

  function caScopeKey() {
    return `${state.country}:${state.profileId}`;
  }

  function caJobStorageKey() {
    return `adsToolsCreativeAssetsJob:${caScopeKey()}`;
  }

  function caSetMessage(text, isError = false) {
    caState.statusText = text;
    caState.statusError = Boolean(isError);
  }

  function caFormData() {
    return {
      asset_ids: [...caState.selected],
      asins: caState.asins,
      tags: caState.tags,
      name: caState.assetName,
      brand_entity_id: caState.brandEntityId,
    };
  }

  function caSignature() {
    const f = caState.selectedFile;
    return JSON.stringify({
      scope: caScopeKey(),
      mode: caState.mode,
      ...caFormData(),
      file: caState.upload?.uploadId || (f ? [f.name, f.size, f.lastModified] : null),
    });
  }

  function caInvalidate() {
    caState.previewKey = '';
    caState.nonce = null;
  }

  function caParseAsins(text) {
    const values = [...new Set(String(text || '').toUpperCase().split(/[\s,;|，；]+/).filter((x) => x && !/^[-:]+$/.test(x)))];
    if (values.length > 100 || values.some((x) => !/^[A-Z0-9]{10}$/.test(x))) {
      throw new Error('最多输入 100 个去重后的 10 位字母或数字 ASIN。');
    }
    return values;
  }

  function caParseTags(text) {
    return [...new Set(String(text || '').split(/[\n,;，；]+/).map((x) => x.trim()).filter(Boolean))];
  }

  function onProfileContextChanged() {
    const next = caScopeKey();
    if (next === caState.scope) return;
    spvStatusState.runSeq++;
    spvStatusState.loading = false;
    spvStatusState.hasMore = false;
    spvStatusState.nextToken = null;
    spvStatusState.resolvedIds = null;
    spvStatusState.offset = 0;
    spvStatusState.metricsSeq++;
    spvStatusState.metricsLoading = false;
    spvStatusState.metricsData = null;
    spvStatusState.metricsError = '';
    caState.scope = next;
    caState.epoch++;
    clearTimeout(caState.timer);
    clearTimeout(caState.syncTimer);
    caState.busy = false;
    caState.applying = false;
    caState.searching = false;
    caState.rows = [];
    caState.selected.clear();
    caState.page = 0;
    caState.totalRecords = null;
    caState.nextToken = null;
    caState.pageNumber = 1;
    caState.hasMore = false;
    caState.loadingMore = false;
    caState.sourceMode = 'live';
    caState.syncState = null;
    caState.userTags = [];
    caState.upload = null;
    caState.job = null;
    caState.nonce = null;
    caState.previewKey = '';
    caState.brands = [];
    caState.brandsLoaded = false;
    caState.brandsError = '';
    caState.brandEntityId = '';
    caState.resultRows = [];
    caState.resultPreview = false;
    caState.resultTitle = '预览 / 任务结果';
    caSetMessage('请选择操作并先预览变更。', false);
    if (state.profileId && state.tab === 'creative_assets') {
      caLoadBrands();
      caLoadInitial();
      try {
        const previous = localStorage.getItem(caJobStorageKey());
        if (previous) caPollJob(previous);
      } catch (_) {}
    }
  }

  async function caLoadBrands() {
    if (!state.profileId) return;
    const epoch = caState.epoch;
    try {
      const rows = await apiRequest('creative-assets/brands', { method: 'GET' });
      if (epoch !== caState.epoch) return;
      caState.brands = Array.isArray(rows) ? rows : [];
      caState.brandsLoaded = true;
      caState.brandsError = '';
      if (caState.brands.length === 1) {
        caState.brandEntityId = caState.brands[0].brandEntityId;
      }
    } catch (err) {
      if (epoch === caState.epoch) {
        caState.brands = [];
        caState.brandsLoaded = false;
        caState.brandsError = err.message;
        caSetMessage(err.message, true);
      }
    } finally {
      host?.rerenderIfActive?.('ads_tools');
    }
  }

  const CA_CATEGORIES = [
    { id: 'ALL', label: '全部' },
    { id: 'SPV', label: 'SPV 视频' },
    { id: 'A_PLUS', label: 'A+ 素材' },
    { id: 'FFC', label: '全流域 / DSP' },
    { id: 'SB', label: '品牌推广 SB' },
    { id: 'LISTING', label: '主副图 / 详情页' },
    { id: 'OTHER', label: '其他' },
  ];

  function caCategoryLabel(code) {
    return (CA_CATEGORIES.find((c) => c.id === code) || { label: '其他' }).label;
  }

  function caFmtDuration(sec) {
    const s = Math.round(Number(sec || 0));
    if (!s) return '';
    const m = Math.floor(s / 60);
    const rem = s % 60;
    return `${String(m).padStart(2, '0')}:${String(rem).padStart(2, '0')}`;
  }

  function caFmtDate(ms) {
    const n = Number(ms || 0);
    if (!n) return '—';
    const d = new Date(n);
    if (Number.isNaN(d.getTime())) return '—';
    return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
  }

  function caSpvAssetLink(asset) {
    return `https://advertising.amazon.com/creative-assets/${asset.assetId}/${asset.version || 'version_v1'}`;
  }

  function caFilteredRows() {
    const base = (caState.rows || []).filter((r) => {
      if (caState.hideAutoImported && r.isAutoImported) return false;
      if (caState.onlyUntagged && (r.tags || []).length > 0) return false;
      if (caState.onlyNoAsin && (r.asins || []).length > 0) return false;
      return true;
    });
    const counts = { ALL: base.length, SPV: 0, A_PLUS: 0, FFC: 0, SB: 0, LISTING: 0, OTHER: 0 };
    for (const r of base) {
      const cat = counts[r.category] !== undefined ? r.category : 'OTHER';
      counts[cat]++;
    }
    const filtered = caState.categoryFilter === 'ALL'
      ? [...base]
      : base.filter((r) => (counts[r.category] !== undefined ? r.category : 'OTHER') === caState.categoryFilter);

    filtered.sort((a, b) => {
      if (caState.sortBy === 'name') {
        return String(a.name || '').localeCompare(String(b.name || ''));
      }
      if (caState.sortBy === 'size') {
        return Number(b.size || 0) - Number(a.size || 0);
      }
      if (caState.sortBy === 'asins') {
        return (b.asins || []).length - (a.asins || []).length;
      }
      return Number(b.creationTime || 0) - Number(a.creationTime || 0);
    });
    return { filtered, counts };
  }

  function caSendToSpv() {
    const rowMap = new Map((caState.rows || []).map((r) => [r.assetId, r]));
    const selectedVideos = [...caState.selected]
      .map((id) => rowMap.get(id))
      .filter((r) => r && r.assetType === 'VIDEO');
    if (!selectedVideos.length) {
      showToast('请先勾选至少 1 个视频素材');
      return;
    }
    if (selectedVideos.length > 5) {
      showToast('SPV 批量添加每次最多支持 5 个视频');
      return;
    }
    spvBatchState.videos = selectedVideos.map((v) => ({
      asset_link: caSpvAssetLink(v),
      headline: '',
      description: '',
      existing_video_handling: 'skip',
    }));
    saveSpvBatch();
    state.tab = 'spv_batch_add';
    saveActiveTab('spv_batch_add');
    syncSidebarSubmenu();
    host?.updateSidebarCounts?.();
    host?.rerenderIfActive?.('ads_tools');
    showToast(`已导入 ${selectedVideos.length} 个视频到「SPV 批量添加」`);
  }

  function caOpenPreview(asset) {
    const dialog = el('dialog', 'ads-tools-ack-dialog ca-preview-dialog');
    const head = el('div', 'ads-tools-panel-head');
    head.style.marginBottom = '12px';
    head.append(el('div', 'ads-tools-panel-title', asset.name || asset.assetId));
    const closeTop = el('button', 'btn', '关闭');
    closeTop.type = 'button';
    head.append(closeTop);

    const media = el('div', 'ca-preview-media');
    if (asset.assetType === 'VIDEO' && asset.previewUrl) {
      const vid = document.createElement('video');
      vid.controls = true;
      vid.playsInline = true;
      vid.preload = 'metadata';
      vid.src = asset.previewUrl;
      if (asset.thumbnailUrl) vid.poster = asset.thumbnailUrl;
      media.append(vid);
    } else if (asset.thumbnailUrl || asset.previewUrl) {
      const img = document.createElement('img');
      img.src = asset.previewUrl || asset.thumbnailUrl;
      img.alt = asset.name || '';
      media.append(img);
    } else {
      media.append(el('div', 'ca-empty', '暂无可预览画面'));
    }

    const meta = el('div', 'ca-preview-meta');
    const dims = asset.width && asset.height ? `${asset.width}×${asset.height}` : '—';
    const dur = asset.durationSeconds ? caFmtDuration(asset.durationSeconds) : '—';
    const sizeText = `${((asset.size || 0) / 1048576).toFixed(2)} MB`;
    meta.append(
      el('div', '', `来源分类：${caCategoryLabel(asset.category)} (${(asset.programs || []).join(', ') || '未标注'})`),
      el('div', '', `素材 ID：${asset.assetId} / ${asset.version || 'version_v1'}`),
      el('div', '', `规格：${dims} · 时长：${dur} · 大小：${sizeText} · 上传：${caFmtDate(asset.creationTime)}`),
      el('div', '', `标签：${(asset.tags || []).join(', ') || '无'}`),
      el('div', '', `关联 ASIN (${(asset.asins || []).length})：${(asset.asins || []).join(', ') || '无'}`)
    );

    const foot = el('div', 'ads-tools-actions');
    foot.style.justifyContent = 'flex-end';
    const copyBtn = el('button', 'btn btn-solid', '复制 SPV 素材链接');
    copyBtn.type = 'button';
    copyBtn.addEventListener('click', async () => {
      const ok = await copyText(caSpvAssetLink(asset)).catch(() => false);
      showToast(ok ? '已复制素材链接' : '复制失败');
    });
    const closeBtn = el('button', 'btn', '关闭');
    closeBtn.type = 'button';
    const close = () => {
      dialog.close();
      dialog.remove();
    };
    closeTop.addEventListener('click', close);
    closeBtn.addEventListener('click', close);
    dialog.addEventListener('cancel', (e) => { e.preventDefault(); close(); });

    foot.append(copyBtn, closeBtn);
    dialog.append(head, media, meta, foot);
    document.body.append(dialog);
    dialog.showModal();
  }

  async function caQueryLocal() {
    if (!state.profileId) return false;
    const epoch = caState.epoch;
    caState.searching = true;
    host?.rerenderIfActive?.('ads_tools');
    try {
      const data = await apiRequest('creative-assets/meta/query', {
        body: {
          text: caState.searchText.trim(),
          tag: caState.searchTag.trim(),
          asset_type: caState.searchType,
        },
      });
      if (epoch !== caState.epoch) return false;
      caState.syncState = data.syncState || null;
      caState.userTags = Array.isArray(data.userTags) ? data.userTags : [];
      if (data.syncState?.status === 'RUNNING') {
        caPollMetaSync();
      }
      if (!data.syncState?.hasLocalCache) {
        return false;
      }
      caState.sourceMode = 'local_cache';
      caState.rows = data.rows || [];
      caState.totalRecords = data.total ?? caState.rows.length;
      caState.hasMore = false;
      caState.nextToken = null;
      caState.page = 0;
      caSetMessage(`已从本地缓存秒查 ${caState.rows.length} / ${caState.totalRecords} 个素材。`, false);
      return true;
    } catch (_) {
      return false;
    } finally {
      if (epoch === caState.epoch) {
        caState.searching = false;
        host?.rerenderIfActive?.('ads_tools');
      }
    }
  }

  async function caLoadInitial() {
    const usedLocal = await caQueryLocal();
    if (!usedLocal) {
      await caSearch({ append: false });
    }
  }

  async function caPollMetaSync() {
    if (!state.profileId) return;
    const epoch = caState.epoch;
    clearTimeout(caState.syncTimer);
    try {
      const st = await apiRequest('creative-assets/meta/status', { method: 'GET' });
      if (epoch !== caState.epoch) return;
      caState.syncState = st;
      if (st.status === 'RUNNING') {
        host?.rerenderIfActive?.('ads_tools');
        caState.syncTimer = setTimeout(() => caPollMetaSync(), 2000);
      } else if (st.status === 'COMPLETED') {
        showToast(`素材库同步完成，共 ${st.cachedCount || st.fetchedCount || 0} 条`);
        await caQueryLocal();
      } else {
        if (st.error) caSetMessage(`同步失败：${st.error}`, true);
        host?.rerenderIfActive?.('ads_tools');
      }
    } catch (_) {}
  }

  async function caStartMetaSync() {
    if (!state.profileId) return;
    const epoch = caState.epoch;
    try {
      const st = await apiRequest('creative-assets/meta/sync', { body: {} });
      if (epoch !== caState.epoch) return;
      caState.syncState = st;
      showToast('已启动全库轻量元数据同步…');
      host?.rerenderIfActive?.('ads_tools');
      caPollMetaSync();
    } catch (err) {
      if (epoch === caState.epoch) {
        caSetMessage(err.message || '启动同步失败', true);
        host?.rerenderIfActive?.('ads_tools');
      }
    }
  }

  async function caSearch({ append = false } = {}) {
    if (!append && caState.sourceMode === 'local_cache' && caState.syncState?.hasLocalCache) {
      await caQueryLocal();
      return;
    }
    const epoch = caState.epoch;
    if (append) {
      if (!caState.hasMore || !caState.nextToken || caState.loadingMore) return;
      caState.loadingMore = true;
    } else {
      caState.searching = true;
      caSetMessage('正在检索素材库…', false);
    }
    host?.rerenderIfActive?.('ads_tools');
    try {
      const nextPageNum = append ? (caState.pageNumber || 1) + 1 : 1;
      const body = {
        text: caState.searchText.trim(),
        tag: caState.searchTag.trim(),
        asset_type: caState.searchType,
        paginated: true,
        page_size: 100,
        page_number: nextPageNum,
      };
      if (append && caState.nextToken) body.token = caState.nextToken;

      const data = await apiRequest('creative-assets/search', { body });
      if (epoch !== caState.epoch) return;
      const incoming = data.rows || [];
      if (append) {
        const seen = new Set(caState.rows.map((r) => `${r.assetId}:${r.version || ''}`));
        const merged = [...caState.rows];
        for (const r of incoming) {
          const key = `${r.assetId}:${r.version || ''}`;
          if (!seen.has(key)) {
            merged.push(r);
            seen.add(key);
          }
        }
        caState.rows = merged;
      } else {
        caState.rows = incoming;
        caState.page = 0;
        caState.selected.clear();
        caInvalidate();
      }
      caState.totalRecords = data.total ?? caState.rows.length;
      caState.nextToken = data.nextToken || null;
      caState.pageNumber = data.pageNumber || nextPageNum;
      caState.hasMore = Boolean(data.hasMore);
      caSetMessage(`已加载 ${caState.rows.length} / ${caState.totalRecords} 个素材，请勾选要操作的素材。`, false);
    } catch (err) {
      if (epoch === caState.epoch) caSetMessage(err.message, true);
    } finally {
      if (epoch === caState.epoch) {
        caState.searching = false;
        caState.loadingMore = false;
        host?.rerenderIfActive?.('ads_tools');
      }
    }
  }

  async function caPreview() {
    const epoch = caState.epoch;
    caState.busy = true;
    host?.rerenderIfActive?.('ads_tools');
    try {
      const data = caFormData();
      const asins = caParseAsins(data.asins);
      const tags = caParseTags(data.tags);
      const key = caSignature();
      if (caState.mode === 'create') {
        const file = caState.selectedFile;
        if (!file || !file.size || file.size > 500 * 1048576 || !/\.(jpe?g|png|mp4)$/i.test(file.name)) {
          throw new Error('请选择 1 字节至 500 MB 之间的 JPG、PNG 或 MP4 文件。');
        }
        if (!data.name.trim() || !data.brand_entity_id) {
          throw new Error('请填写素材名称并选择品牌。');
        }
        caState.resultRows = [{ name: data.name, asins, tags, addASINs: asins, addTags: tags, previousASINs: [] }];
      } else {
        const result = await apiRequest('creative-assets/preview', { body: data });
        if (epoch !== caState.epoch) return;
        caState.resultRows = result.rows || [];
      }
      caState.resultPreview = true;
      if (['FAILED', 'COMPLETED'].includes(caState.job?.status)) caState.nonce = null;
      caState.previewKey = key;
      caState.resultTitle = '变更预览';
      caSetMessage('预览已就绪，输入“确认”后即可提交应用。', false);
    } catch (err) {
      if (epoch === caState.epoch) {
        caState.previewKey = '';
        caSetMessage(err.message, true);
      }
    } finally {
      if (epoch === caState.epoch) {
        caState.busy = false;
        host?.rerenderIfActive?.('ads_tools');
      }
    }
  }

  async function caPollJob(jobId) {
    const epoch = caState.epoch;
    try {
      const job = await apiRequest(`creative-assets/jobs/${jobId}`, { method: 'GET' });
      if (epoch !== caState.epoch) return;
      caState.job = job;
      const running = ['QUEUED', 'RUNNING'].includes(job.status);
      caState.busy = running;
      caState.applying = running;
      caState.resultTitle = '任务结果';
      const phases = {
        QUEUED: '排队等待中',
        PREPARING: '正在准备素材',
        DOWNLOADING: '正在下载并校验原文件',
        UPLOADING: '正在上传文件',
        REGISTERING: '正在注册素材关联',
        VERIFYING: '正在回读核验结果',
        WORKING: '正在处理素材',
      };
      const results = job.results || [];
      if (!running) {
        const verifiedMap = new Map(results.filter((r) => ['VERIFIED', 'SKIPPED'].includes(r.status)).map((r) => [r.assetId, r]));
        caState.rows = caState.rows.map((r) => (verifiedMap.has(r.assetId) ? { ...r, ...verifiedMap.get(r.assetId) } : r));
      }
      caState.resultRows = results;
      caState.resultPreview = false;
      const msg = job.error || (running
        ? `${job.status === 'RUNNING' ? '执行中 · ' : ''}${phases[job.phase] || '处理中'}${job.name ? ` · ${job.name}` : ''}${job.total ? ` (${job.completed || 0}/${job.total})` : ''}…`
        : `${statusText(job.status)}：${results.filter((r) => r.status === 'VERIFIED').length} 个已验证，${results.filter((r) => r.status === 'SKIPPED').length} 个已存在关联（跳过）。`);
      caSetMessage(msg, ['FAILED', 'INTERRUPTED'].includes(job.status));
      if (running) {
        caState.timer = setTimeout(() => caPollJob(jobId), 2500);
      } else {
        caState.previewKey = '';
        caState.confirmText = '';
        if (job.payload?.action === 'create') {
          caState.upload = null;
          caState.selectedFile = null;
        }
      }
    } catch (err) {
      if (epoch === caState.epoch) {
        caState.busy = false;
        caSetMessage(`无法刷新已保存的任务，请点击“重新核验结果”。${err.message}`, true);
        caState.job = { jobId, status: 'INTERRUPTED' };
      }
    } finally {
      host?.rerenderIfActive?.('ads_tools');
    }
  }

  async function caApply() {
    const epoch = caState.epoch;
    caState.busy = true;
    caState.applying = true;
    caSetMessage(caState.mode === 'create' ? '正在提交上传任务，请稍候…' : '正在提交更新任务，请稍候…', false);
    host?.rerenderIfActive?.('ads_tools');
    try {
      const data = caFormData();
      if (caState.mode === 'create' && !caState.upload) {
        caSetMessage('正在传输所选文件至中台暂存区…', false);
        host?.rerenderIfActive?.('ads_tools');
        const form = new FormData();
        form.append('file', caState.selectedFile);
        caState.upload = await apiRequest('creative-assets/files', { body: form, isFormData: true });
      }
      const nonce = caState.nonce || (crypto.randomUUID ? crypto.randomUUID().replace(/-/g, '') : `${Date.now().toString(16).padEnd(32, '0')}`.slice(0, 32));
      caState.nonce = nonce;
      const body = { ...data, upload_id: caState.upload?.uploadId, request_id: nonce, confirm_text: caState.confirmText };
      try { localStorage.setItem(caJobStorageKey(), nonce); } catch (_) {}
      const job = await apiRequest(`creative-assets/${caState.mode === 'create' ? 'create' : 'update'}`, { body });
      if (epoch !== caState.epoch) return;
      caState.job = job;
      caState.confirmText = '';
      caSetMessage('任务已提交，正在查询执行状态…', false);
      await caPollJob(job.jobId);
    } catch (err) {
      if (epoch === caState.epoch) {
        caState.busy = false;
        caSetMessage(err.message, true);
        if (caState.nonce) caState.job = { jobId: caState.nonce, status: 'INTERRUPTED' };
        host?.rerenderIfActive?.('ads_tools');
      }
    }
  }

  async function caRecheck() {
    if (!caState.job?.jobId) return;
    const epoch = caState.epoch;
    caState.busy = true;
    caSetMessage('正在重新核验已保存的任务结果…', false);
    host?.rerenderIfActive?.('ads_tools');
    try {
      await apiRequest(`creative-assets/jobs/${caState.job.jobId}/verify`, { body: {} });
      await caPollJob(caState.job.jobId);
    } catch (err) {
      if (epoch === caState.epoch) {
        caState.busy = false;
        caSetMessage(err.message, true);
        host?.rerenderIfActive?.('ads_tools');
      }
    }
  }

  function caAsinDetails(asins) {
    const list = Array.isArray(asins) ? asins : [];
    const d = document.createElement('details');
    d.append(el('summary', '', `${list.length} 个 ASIN`), el('div', 'ca-asin-list', list.join('\n')));
    return d;
  }

  function buildCreativeAssetsView() {
    const frag = document.createDocumentFragment();
    const grid = el('div', 'ads-tools-grid-2' + (caState.manageCollapsed ? ' is-manage-collapsed' : ''));

    const valid = caState.mode === 'update'
      ? caState.selected.size > 0
      : Boolean(caState.selectedFile && caState.brandEntityId);
    const confirmReady = ['确认', 'Confirm'].includes(caState.confirmText);
    const canApply = !caState.busy && valid && Boolean(caState.previewKey) && caState.previewKey === caSignature() && confirmReady;

    // Left: Manage assets
    const left = el('section', 'ads-tools-panel');
    if (caState.manageCollapsed) left.hidden = true;
    const lHead = el('div', 'ads-tools-panel-head');
    lHead.append(el('div', 'ads-tools-panel-title', '管理素材'));
    const collapseBtn = el('button', 'btn', '收起');
    collapseBtn.type = 'button';
    collapseBtn.addEventListener('click', () => {
      caState.manageCollapsed = true;
      saveCaState();
      host?.rerenderIfActive?.('ads_tools');
    });
    lHead.append(collapseBtn);
    const lBody = el('div', 'ads-tools-panel-body');

    const modeSwitch = el('div', 'ca-mode-switch');
    const btnUpd = el('button', 'btn', '更新已有素材');
    btnUpd.type = 'button';
    btnUpd.disabled = caState.busy;
    btnUpd.setAttribute('aria-pressed', String(caState.mode === 'update'));
    btnUpd.addEventListener('click', () => { caState.mode = 'update'; caInvalidate(); saveCaState(); host?.rerenderIfActive?.('ads_tools'); });

    const btnCre = el('button', 'btn', '上传新素材');
    btnCre.type = 'button';
    btnCre.disabled = caState.busy;
    btnCre.setAttribute('aria-pressed', String(caState.mode === 'create'));
    btnCre.addEventListener('click', () => {
      caState.mode = 'create';
      caInvalidate();
      saveCaState();
      if (!caState.brandsLoaded && state.profileId) caLoadBrands();
      host?.rerenderIfActive?.('ads_tools');
    });
    modeSwitch.append(btnUpd, btnCre);
    lBody.append(
      modeSwitch,
      el('div', 'ads-tools-hint', caState.mode === 'create'
        ? '上传新的图片或视频，并绑定品牌、标签和商品 ASIN。'
        : '从右侧素材库选择素材后，追加绑定 ASIN 或标签（原有绑定保留）。')
    );

    if (caState.mode === 'update') {
      const updBox = el('div');
      updBox.append(el('div', 'ca-selection-summary', caState.selected.size
        ? `已选择 ${caState.selected.size} 个素材（每批最多 20 个）`
        : '暂未选择素材'));
      const clearBtn = el('button', 'btn', '清空选择');
      clearBtn.type = 'button';
      clearBtn.disabled = caState.busy;
      clearBtn.addEventListener('click', () => { caState.selected.clear(); caInvalidate(); host?.rerenderIfActive?.('ads_tools'); });
      updBox.append(clearBtn);
      lBody.append(updBox);
    } else {
      const creBox = el('div');

      const fField = el('div', 'ads-tools-field');
      fField.style.marginTop = '12px';
      fField.append(el('label', 'ads-tools-label', '选择文件'));
      const fileIn = el('input', 'ads-tools-input');
      fileIn.type = 'file';
      fileIn.accept = '.jpg,.jpeg,.png,.mp4';
      fileIn.disabled = caState.busy;
      fileIn.addEventListener('change', () => {
        caState.upload = null;
        caState.selectedFile = fileIn.files[0] || null;
        if (caState.selectedFile) caState.assetName = caState.selectedFile.name;
        caInvalidate();
        host?.rerenderIfActive?.('ads_tools');
      });
      fField.append(
        fileIn,
        el('div', 'ads-tools-hint', caState.selectedFile
          ? `已选：${caState.selectedFile.name}（${(caState.selectedFile.size / 1048576).toFixed(2)} MB）`
          : '支持 JPG、PNG 或 MP4，最大 500 MB')
      );

      const nField = el('div', 'ads-tools-field');
      nField.append(el('label', 'ads-tools-label', '素材名称'));
      const nameIn = el('input', 'ads-tools-input');
      nameIn.maxLength = 200;
      nameIn.placeholder = 'SL_Video1.mp4';
      nameIn.value = caState.assetName;
      nameIn.disabled = caState.busy;
      nameIn.addEventListener('input', () => { caState.assetName = nameIn.value; caInvalidate(); saveCaState(); });
      nField.append(nameIn);

      const bField = el('div', 'ads-tools-field');
      bField.append(el('label', 'ads-tools-label', '所属品牌'));
      const brandSel = document.createElement('select');
      brandSel.disabled = caState.busy;
      if (!state.profileId) {
        brandSel.append(el('option', '', '请先在上方选择广告账户 Profile'));
      } else if (!caState.brandsLoaded) {
        brandSel.append(el('option', '', caState.brandsError || '正在加载品牌…'));
      } else {
        const defOpt = el('option', '', '请选择品牌');
        defOpt.value = '';
        brandSel.append(defOpt);
        for (const b of caState.brands) {
          const opt = el('option', '', b.brandRegistryName || b.brandId);
          opt.value = b.brandEntityId;
          if (b.brandEntityId === caState.brandEntityId) opt.selected = true;
          brandSel.append(opt);
        }
      }
      brandSel.addEventListener('change', () => { caState.brandEntityId = brandSel.value; caInvalidate(); host?.rerenderIfActive?.('ads_tools'); });
      const reloadBrandsBtn = el('button', 'btn', '重新加载品牌');
      reloadBrandsBtn.type = 'button';
      reloadBrandsBtn.style.marginTop = '6px';
      reloadBrandsBtn.disabled = caState.busy;
      reloadBrandsBtn.addEventListener('click', caLoadBrands);
      bField.append(brandSel, reloadBrandsBtn);

      creBox.append(fField, nField, bField);
      lBody.append(creBox);
    }

    const asinField = el('div', 'ads-tools-field');
    asinField.style.marginTop = '12px';
    asinField.append(el('label', 'ads-tools-label', '商品 ASIN'));
    const asinTa = el('textarea', 'ads-tools-textarea');
    asinTa.placeholder = 'B0BMQLMKG1\nB0FWJWJBMW';
    asinTa.value = caState.asins;
    asinTa.disabled = caState.busy;
    asinTa.addEventListener('input', () => { caState.asins = asinTa.value; caInvalidate(); saveCaState(); });
    asinField.append(asinTa, el('div', 'ads-tools-hint', '每行一个或逗号分隔，自动去重；每个素材最多绑定 100 个唯一 ASIN。'));

    const tagField = el('div', 'ads-tools-field');
    tagField.append(el('label', 'ads-tools-label', '用户手动标签'));
    const tagTa = el('textarea', 'ads-tools-textarea ads-tools-textarea-sm');
    tagTa.placeholder = 'SL\nSPV';
    tagTa.value = caState.tags;
    tagTa.disabled = caState.busy;
    tagTa.addEventListener('input', () => { caState.tags = tagTa.value; caInvalidate(); saveCaState(); });
    tagField.append(tagTa, el('div', 'ads-tools-hint', '每行一个标签；更新时会保留已有标签。'));

    const confField = el('div', 'ads-tools-field');
    confField.append(el('label', 'ads-tools-label', '生产操作确认'));
    const confIn = el('input', 'ads-tools-input ads-tools-input-confirm');
    confIn.placeholder = '确认';
    confIn.value = caState.confirmText;
    confIn.addEventListener('input', () => {
      caState.confirmText = confIn.value;
      applyBtn.disabled = !(!caState.busy && valid && Boolean(caState.previewKey) && caState.previewKey === caSignature() && ['确认', 'Confirm'].includes(caState.confirmText));
    });
    confField.append(confIn, el('div', 'ads-tools-hint', '先预览变更，再输入“确认”即可点击应用。'));

    const actions = el('div', 'ads-tools-actions');
    const previewBtn = el('button', 'btn', '预览变更');
    previewBtn.type = 'button';
    previewBtn.disabled = caState.busy || !valid;
    previewBtn.addEventListener('click', caPreview);

    const applyLabel = caState.applying && caState.busy
      ? (caState.mode === 'create' ? '正在上传…' : '正在更新…')
      : (caState.mode === 'create' ? '上传素材' : '应用更新');
    const applyBtn = el('button', 'btn btn-solid', applyLabel);
    applyBtn.type = 'button';
    applyBtn.disabled = !canApply;
    applyBtn.addEventListener('click', caApply);
    actions.append(previewBtn, applyBtn);

    const statusBox = el('div');
    statusBox.style.marginTop = '10px';
    const statusHint = el('div', 'ads-tools-hint', caState.statusText);
    statusHint.dataset.error = String(caState.statusError);
    statusBox.append(statusHint);
    if (caState.busy) {
      const prog = document.createElement('progress');
      prog.className = 'ca-progress';
      statusBox.append(prog);
    }

    lBody.append(asinField, tagField, confField, actions, statusBox);
    left.append(lHead, lBody);

    // Right: Asset library
    const { filtered: filteredRows, counts: bucketCounts } = caFilteredRows();
    const maxPage = Math.max(0, Math.ceil(filteredRows.length / 20) - 1);
    if (caState.page > maxPage) caState.page = maxPage;
    const pageRows = filteredRows.slice(caState.page * 20, (caState.page + 1) * 20);
    const rowMap = new Map((caState.rows || []).map((r) => [r.assetId, r]));
    const selectedVideoCount = [...caState.selected].filter((id) => rowMap.get(id)?.assetType === 'VIDEO').length;

    const right = el('section', 'ads-tools-panel');
    const rHead = el('div', 'ads-tools-panel-head');
    const rHeadLeft = el('div', 'ads-tools-profile-bar');
    rHeadLeft.append(el('div', 'ads-tools-panel-title', '素材库'));
    if (caState.manageCollapsed) {
      const expandLabel = caState.selected.size ? `展开管理素材 (已选 ${caState.selected.size})` : '展开管理素材';
      const expandBtn = el('button', 'btn', expandLabel);
      expandBtn.type = 'button';
      expandBtn.addEventListener('click', () => {
        caState.manageCollapsed = false;
        saveCaState();
        host?.rerenderIfActive?.('ads_tools');
      });
      rHeadLeft.append(expandBtn);
    }
    rHead.append(rHeadLeft);
    const rHeadRight = el('div', 'ads-tools-profile-bar');
    const syncSt = caState.syncState;
    const syncing = syncSt?.status === 'RUNNING';
    const countLabel = caState.rows.length
      ? `${caState.sourceMode === 'local_cache' ? '本地库 ' : '已加载 '}${caState.rows.length}${caState.totalRecords ? ` / ${caState.totalRecords}` : ''} · 匹配 ${filteredRows.length}`
      : '点击搜索加载素材';
    rHeadRight.append(el('span', 'ads-tools-hint', countLabel));
    const syncLabel = syncing
      ? `同步中 ${syncSt.fetchedCount || 0}${syncSt.totalRemote ? `/${syncSt.totalRemote}` : ''}…`
      : (syncSt?.hasLocalCache ? '同步素材库' : '同步全库到本地');
    const syncBtn = el('button', 'btn', syncLabel);
    syncBtn.type = 'button';
    syncBtn.disabled = syncing || !state.profileId;
    syncBtn.title = syncSt?.finishedAt ? `上次同步：${syncSt.finishedAt.replace('T', ' ').slice(0, 19)} UTC` : '拉取全库轻量元数据到本地 SQLite，秒查全库';
    syncBtn.addEventListener('click', caStartMetaSync);
    rHeadRight.append(syncBtn);
    const viewSwitch = el('div', 'ca-view-switch');
    for (const [mode, label] of [['grid', '卡片'], ['list', '列表']]) {
      const vBtn = el('button', 'btn' + (caState.viewMode === mode ? ' btn-solid' : ''), label);
      vBtn.type = 'button';
      vBtn.addEventListener('click', () => {
        caState.viewMode = mode;
        saveCaState();
        host?.rerenderIfActive?.('ads_tools');
      });
      viewSwitch.append(vBtn);
    }
    rHeadRight.append(viewSwitch);
    rHead.append(rHeadRight);
    const rBody = el('div', 'ads-tools-panel-body');

    const form = el('form', 'ca-search-controls');
    const sText = el('input', 'ads-tools-input ca-search-input');
    sText.placeholder = '搜索文件名 / ASIN / 标签…';
    sText.setAttribute('aria-label', '搜索名称、ASIN 或标签');
    sText.value = caState.searchText;
    sText.addEventListener('input', () => { caState.searchText = sText.value; saveCaState(); });

    const sType = el('select', 'ads-tools-select ca-type-select');
    sType.setAttribute('aria-label', '素材类型');
    for (const [val, label] of [['', '全部类型'], ['VIDEO', '视频'], ['IMAGE', '图片']]) {
      const opt = el('option', '', label);
      opt.value = val;
      if (caState.searchType === val) opt.selected = true;
      sType.append(opt);
    }
    sType.addEventListener('change', () => { caState.searchType = sType.value; saveCaState(); });

    const searchBtn = el('button', 'btn btn-solid', caState.searching ? '搜索中…' : '搜索');
    searchBtn.type = 'submit';
    searchBtn.disabled = caState.searching || caState.loadingMore || caState.busy;
    form.addEventListener('submit', (e) => { e.preventDefault(); caSearch({ append: false }); });
    const topRow = el('div', 'ca-toolbar-top');
    form.append(sText, sType, searchBtn);
    topRow.append(form);

    // Bucket tabs by business program/source
    const bucketBar = el('div', 'ca-bucket-bar');
    bucketBar.append(el('span', 'ca-bucket-label', '官方自动标签：'));
    for (const cat of CA_CATEGORIES) {
      const cnt = bucketCounts[cat.id] || 0;
      const bBtn = el('button', 'ca-bucket-tab' + (caState.categoryFilter === cat.id ? ' active' : ''), `${cat.label} (${cnt})`);
      bBtn.type = 'button';
      bBtn.addEventListener('click', () => {
        caState.categoryFilter = cat.id;
        caState.page = 0;
        saveCaState();
        host?.rerenderIfActive?.('ads_tools');
      });
      bucketBar.append(bBtn);
    }

    // Quick filters, sort & SPV handoff
    const filterBar = el('div', 'ca-filter-bar');
    const mkFilterCb = (checked, label, onChange) => {
      const lbl = el('label', 'ads-tools-checkbox-row');
      const cb = document.createElement('input');
      cb.type = 'checkbox';
      cb.checked = checked;
      cb.addEventListener('change', () => {
        onChange(cb.checked);
        caState.page = 0;
        saveCaState();
        host?.rerenderIfActive?.('ads_tools');
      });
      lbl.append(cb, el('span', '', label));
      return lbl;
    };
    filterBar.append(
      mkFilterCb(caState.hideAutoImported, '隐藏系统杂图', (v) => { caState.hideAutoImported = v; }),
      mkFilterCb(caState.onlyUntagged, '仅看无标签', (v) => { caState.onlyUntagged = v; }),
      mkFilterCb(caState.onlyNoAsin, '仅看未绑 ASIN', (v) => { caState.onlyNoAsin = v; })
    );

    const sortSel = el('select', 'ads-tools-select');
    sortSel.setAttribute('aria-label', '排序方式');
    for (const [val, label] of [['newest', '最新上传'], ['name', '名称 A-Z'], ['size', '文件大小'], ['asins', '关联 ASIN 数']]) {
      const opt = el('option', '', label);
      opt.value = val;
      if (caState.sortBy === val) opt.selected = true;
      sortSel.append(opt);
    }
    sortSel.addEventListener('change', () => {
      caState.sortBy = sortSel.value;
      caState.page = 0;
      saveCaState();
      host?.rerenderIfActive?.('ads_tools');
    });
    filterBar.append(sortSel);

    if (selectedVideoCount > 0) {
      const spvBtn = el('button', 'btn btn-solid', `发送到 SPV 批量添加 (${selectedVideoCount})`);
      spvBtn.type = 'button';
      spvBtn.disabled = selectedVideoCount > 5;
      spvBtn.title = selectedVideoCount > 5 ? 'SPV 批量添加最多支持 5 个视频' : '一键带入选中视频到 SPV 批量添加';
      spvBtn.addEventListener('click', caSendToSpv);
      filterBar.append(spvBtn);
    }
    topRow.append(filterBar);
    const filterBox = el('div', 'ca-filter-box');
    filterBox.append(bucketBar);

    if (caState.userTags.length) {
      const CA_PRODUCT_TAGS = new Set([
        'SL', 'DL', 'TOY', 'TOYDH', 'DSL', 'MFL', 'SHORTL',
        'VHAN1', 'VHAN2', 'SC', 'SC2', 'DHL', 'DHL2', 'SFM',
        'RAINCOAT', 'WB', 'BUNDLE', 'LEATHER', 'FLYER',
      ]);
      const curTag = caState.searchTag.trim().toLowerCase();
      const productTags = caState.userTags.filter((item) => CA_PRODUCT_TAGS.has(item.tag.toUpperCase()));
      if (productTags.length) {
        const tagBar = el('div', 'ca-bucket-bar');
        tagBar.append(el('span', 'ca-bucket-label', '用户手动标签：'));
        const allTagBtn = el('button', 'ca-bucket-tab' + (!curTag ? ' active' : ''), '全部');
        allTagBtn.type = 'button';
        allTagBtn.addEventListener('click', () => {
          caState.searchTag = '';
          caState.page = 0;
          saveCaState();
          caSearch({ append: false });
        });
        tagBar.append(allTagBtn);
        for (const item of productTags) {
          const tBtn = el('button', 'ca-bucket-tab' + (curTag === item.tag.toLowerCase() ? ' active' : ''), `${item.tag} (${item.count})`);
          tBtn.type = 'button';
          tBtn.addEventListener('click', () => {
            caState.searchTag = item.tag;
            caState.page = 0;
            saveCaState();
            caSearch({ append: false });
          });
          tagBar.append(tBtn);
        }
        filterBox.append(tagBar);
      }
    }
    rBody.append(topRow, filterBox);

    const toggleRowSelect = (row, checked) => {
      if (checked && caState.selected.size >= 20) {
        caSetMessage('每批最多选择 20 个素材。', true);
        host?.rerenderIfActive?.('ads_tools');
        return false;
      }
      if (checked) caState.selected.add(row.assetId);
      else caState.selected.delete(row.assetId);
      caInvalidate();
      host?.rerenderIfActive?.('ads_tools');
      return true;
    };

    const libWrap = el('div', caState.viewMode === 'grid' ? 'ca-lib-body' : 'ads-tools-table-wrap');
    if (!caState.rows.length) {
      libWrap.append(el('div', 'ca-empty', state.profileId ? (caState.searching ? '正在加载素材库…' : '请输入条件并点击“搜索”加载素材库。') : '请先在上方选择国家站点和广告账户 Profile。'));
    } else if (!pageRows.length) {
      libWrap.append(el('div', 'ca-empty', '当前分类或筛选条件下暂无匹配素材，可切换上方分桶或取消勾选过滤条件，或点击下方「从亚马逊加载更多」。'));
    } else if (caState.viewMode === 'grid') {
      const cards = el('div', 'ca-card-grid');
      for (const row of pageRows) {
        const card = el('div', 'ca-card' + (caState.selected.has(row.assetId) ? ' is-selected' : ''));
        const thumb = el('div', 'ca-card-thumb');
        if (row.thumbnailUrl) {
          const img = document.createElement('img');
          img.src = row.thumbnailUrl;
          img.alt = row.name || '';
          img.loading = 'lazy';
          thumb.append(img);
        } else if (row.assetType === 'VIDEO' && (row.videoThumbUrl || row.previewUrl)) {
          const vid = document.createElement('video');
          vid.src = `${row.videoThumbUrl || row.previewUrl}#t=0.5`;
          vid.muted = true;
          vid.playsInline = true;
          vid.preload = 'metadata';
          thumb.append(vid);
        } else {
          thumb.append(el('div', 'ca-thumb-placeholder', row.assetType === 'VIDEO' ? '视频素材' : '图片素材'));
        }
        const cb = document.createElement('input');
        cb.type = 'checkbox';
        cb.className = 'ca-card-check';
        cb.checked = caState.selected.has(row.assetId);
        cb.disabled = caState.busy;
        cb.addEventListener('click', (e) => e.stopPropagation());
        cb.addEventListener('change', () => {
          if (!toggleRowSelect(row, cb.checked)) cb.checked = false;
        });
        thumb.append(cb);
        const dur = caFmtDuration(row.durationSeconds);
        const typeBadge = el('span', 'ca-duration', row.assetType === 'VIDEO' ? `▶ ${dur || '视频'}` : '图片');
        thumb.append(typeBadge);
        thumb.addEventListener('click', () => caOpenPreview(row));

        const body = el('div', 'ca-card-body');
        const badges = el('div', 'ca-card-badges');
        badges.append(el('span', `ca-badge is-${(row.category || 'other').toLowerCase()}`, caCategoryLabel(row.category)));
        if (row.width && row.height) badges.append(el('span', 'ads-tools-hint', `${row.width}×${row.height}`));
        const title = el('div', 'ca-card-title', row.name || row.assetId);
        title.title = row.name || row.assetId;
        const metaLine = el('div', 'ads-tools-hint', `${((row.size || 0) / 1048576).toFixed(1)} MB · ${(row.asins || []).length} ASIN · ${(row.tags || []).length ? row.tags.join(', ') : '无标签'}`);
        body.append(badges, title, metaLine);
        card.append(thumb, body);
        cards.append(card);
      }
      libWrap.append(cards);
    } else {
      const table = el('table', 'ads-tools-table');
      const thead = document.createElement('thead');
      const hr = document.createElement('tr');
      const thCheck = document.createElement('th');
      const allCb = document.createElement('input');
      allCb.type = 'checkbox';
      allCb.checked = pageRows.every((r) => caState.selected.has(r.assetId));
      allCb.disabled = caState.busy;
      allCb.addEventListener('change', () => {
        const ids = new Set(caState.selected);
        if (allCb.checked) pageRows.forEach((r) => ids.add(r.assetId));
        else pageRows.forEach((r) => ids.delete(r.assetId));
        if (ids.size > 20) {
          caSetMessage('每批最多选择 20 个素材。', true);
          host?.rerenderIfActive?.('ads_tools');
          return;
        }
        caState.selected = ids;
        caInvalidate();
        host?.rerenderIfActive?.('ads_tools');
      });
      thCheck.append(allCb);
      hr.append(thCheck);
      for (const h of ['预览', '素材信息', '来源 / 规格', '标签', '关联商品']) hr.append(el('th', '', h));
      thead.append(hr);
      table.append(thead);

      const tbody = document.createElement('tbody');
      for (const row of pageRows) {
        const tr = document.createElement('tr');
        const tdCb = document.createElement('td');
        const cb = document.createElement('input');
        cb.type = 'checkbox';
        cb.checked = caState.selected.has(row.assetId);
        cb.disabled = caState.busy;
        cb.addEventListener('change', () => {
          if (!toggleRowSelect(row, cb.checked)) cb.checked = false;
        });
        tdCb.append(cb);
        tr.append(tdCb);

        const tdThumb = el('td');
        const thumbBtn = el('button', 'ca-thumb-sm', '');
        thumbBtn.type = 'button';
        thumbBtn.title = '点击预览素材';
        if (row.thumbnailUrl) {
          const img = document.createElement('img');
          img.src = row.thumbnailUrl;
          img.alt = '';
          img.loading = 'lazy';
          thumbBtn.append(img);
        } else if (row.assetType === 'VIDEO' && (row.videoThumbUrl || row.previewUrl)) {
          const vid = document.createElement('video');
          vid.src = `${row.videoThumbUrl || row.previewUrl}#t=0.5`;
          vid.muted = true;
          vid.playsInline = true;
          vid.preload = 'metadata';
          thumbBtn.append(vid);
        } else {
          thumbBtn.textContent = row.assetType === 'VIDEO' ? '视频' : '图片';
        }
        thumbBtn.addEventListener('click', () => caOpenPreview(row));
        tdThumb.append(thumbBtn);
        tr.append(tdThumb);

        const tdName = el('td', 'ca-asset-name');
        tdName.append(
          el('strong', '', row.name),
          el('div', 'ads-tools-hint', `${row.version || ''} · ${((row.size || 0) / 1048576).toFixed(1)} MB · ${caFmtDate(row.creationTime)}`),
          el('span', 'ca-asset-id', row.assetId)
        );
        tr.append(tdName);

        const tdCat = el('td');
        tdCat.append(el('span', `ca-badge is-${(row.category || 'other').toLowerCase()}`, caCategoryLabel(row.category)));
        const specParts = [row.assetType === 'VIDEO' ? '视频' : '图片'];
        if (row.width && row.height) specParts.push(`${row.width}×${row.height}`);
        if (row.durationSeconds) specParts.push(caFmtDuration(row.durationSeconds));
        tdCat.append(el('div', 'ads-tools-hint', specParts.join(' · ')));
        tr.append(tdCat);

        tr.append(el('td', 'ca-tag-list', (row.tags || []).join(', ') || '—'));
        const tdProds = document.createElement('td');
        tdProds.append(caAsinDetails(row.asins));
        tr.append(tdProds);
        tbody.append(tr);
      }
      table.append(tbody);
      libWrap.append(table);
    }

    const footer = el('div', 'ca-library-footer');
    const summaryText = filteredRows.length
      ? `第 ${caState.page * 20 + 1}–${Math.min((caState.page + 1) * 20, filteredRows.length)} 条（共匹配 ${filteredRows.length} 条）`
      : '';
    footer.append(el('span', 'ads-tools-hint', summaryText));
    const pageActions = el('div', 'ads-tools-actions');
    pageActions.style.marginTop = '0';
    if (caState.hasMore) {
      const moreBtn = el('button', 'btn', caState.loadingMore ? '加载中…' : '从亚马逊加载更多 (+100)');
      moreBtn.type = 'button';
      moreBtn.disabled = caState.loadingMore || caState.searching;
      moreBtn.addEventListener('click', () => caSearch({ append: true }));
      pageActions.append(moreBtn);
    }
    const prevBtn = el('button', 'btn', '上一页');
    prevBtn.type = 'button';
    prevBtn.disabled = !caState.page;
    prevBtn.addEventListener('click', () => { caState.page--; host?.rerenderIfActive?.('ads_tools'); });
    const nextBtn = el('button', 'btn', '下一页');
    nextBtn.type = 'button';
    nextBtn.disabled = (caState.page + 1) * 20 >= filteredRows.length;
    nextBtn.addEventListener('click', () => { caState.page++; host?.rerenderIfActive?.('ads_tools'); });
    pageActions.append(prevBtn, nextBtn);
    footer.append(pageActions);

    right.append(rHead, rBody, libWrap, footer);
    grid.append(left, right);
    frag.append(grid);

    // Bottom: Result / Preview
    const resPanel = el('section', 'ads-tools-panel');
    const resHead = el('div', 'ads-tools-panel-head');
    resHead.append(el('div', 'ads-tools-panel-title', caState.resultTitle));
    if (caState.job && ['PENDING_VERIFICATION', 'INTERRUPTED'].includes(caState.job.status)) {
      const recheckBtn = el('button', 'btn', '重新核验结果');
      recheckBtn.type = 'button';
      recheckBtn.disabled = caState.busy;
      recheckBtn.addEventListener('click', caRecheck);
      resHead.append(recheckBtn);
    }

    const resWrap = el('div', 'ads-tools-table-wrap');
    if (!caState.resultRows.length) {
      resWrap.append(el('div', 'ca-empty', '新增的 ASIN 关联与去重统计结果将在此处展示。'));
    } else {
      const table = el('table', 'ads-tools-table');
      const thead = document.createElement('thead');
      const hr = document.createElement('tr');
      for (const h of ['素材', caState.resultPreview ? '变更内容' : '执行结果', '产品 ASIN', '标签 / 备注']) hr.append(el('th', '', h));
      thead.append(hr);
      table.append(thead);
      const tbody = document.createElement('tbody');
      for (const r of caState.resultRows) {
        const tr = document.createElement('tr');
        const tdName = el('td', 'ca-asset-name');
        tdName.append(el('strong', '', r.name || r.assetId || '新素材'));
        if (r.version) tdName.append(el('div', 'ads-tools-hint', r.version));
        tr.append(tdName);

        const tdOut = document.createElement('td');
        if (caState.resultPreview) {
          tdOut.textContent = `新增 ${(r.addASINs || []).length} 个 ASIN + ${(r.addTags || []).length} 个标签`;
        } else {
          const pillCls = ['VERIFIED', 'COMPLETED'].includes(r.status) ? 'is-ok' : (r.status === 'FAILED' ? 'is-err' : 'is-warn');
          tdOut.append(el('span', `ads-tools-pill ${pillCls}`, statusText(r.status)));
        }
        tr.append(tdOut);

        const tdAsins = document.createElement('td');
        tdAsins.append(caAsinDetails(r.asins || r.expectedASINs || []));
        if (caState.resultPreview) tdAsins.append(el('div', 'ads-tools-hint', `已关联 ${(r.previousASINs || []).length} 个`));
        if (r.missingASINs?.length) tdAsins.append(el('div', 'ads-tools-hint', `缺失：${r.missingASINs.join(', ')}`));
        tr.append(tdAsins);

        const tdNotes = el('td', 'ca-tag-list');
        tdNotes.append(document.createTextNode((r.tags || r.expectedTags || []).join(', ') || '—'));
        if (r.error) tdNotes.append(el('div', 'ads-tools-hint', r.error));
        if (r.missingTags?.length) tdNotes.append(el('div', 'ads-tools-hint', `缺失标签：${r.missingTags.join(', ')}`));
        tr.append(tdNotes);
        tbody.append(tr);
      }
      table.append(tbody);
      resWrap.append(table);
    }
    resPanel.append(resHead, resWrap);
    frag.append(resPanel);

    return frag;
  }

  function syncSidebarSubmenu() {
    const submenu = document.getElementById('submenu-ads-tools');
    if (!submenu) return;
    submenu.querySelectorAll('.side-nav-subitem').forEach((btn) => {
      btn.classList.toggle('active', btn.dataset.subtab === state.tab);
    });
  }

  function buildView() {
    const shell = el('div', 'ads-tools-shell');
    shell.append(buildContextBar());
    if (state.tab === 'campaign_lookup') shell.append(buildLookupView());
    else if (state.tab === 'campaign_bidding') shell.append(buildBiddingView());
    else if (state.tab === 'spv_status') shell.append(buildSpvStatusView());
    else if (state.tab === 'spv_batch_add') shell.append(buildSpvBatchView());
    else if (state.tab === 'creative_assets') shell.append(buildCreativeAssetsView());
    return shell;
  }

  window.AdsToolsView = {
    init(consoleHost) {
      host = consoleHost;
      host?.onMarketplaceChange?.((mkt) => applyGlobalMarketplace(mkt));
      fetchProfiles(false);
    },
    onActivate() {
      syncSidebarSubmenu();
      if (!state.profiles.length && !state.loadingProfiles) {
        fetchProfiles(false);
      } else {
        const globalMkt = String(host?.getMarketplace?.() || '').trim().toUpperCase();
        if (globalMkt) applyGlobalMarketplace(globalMkt);
      }
      if (state.tab === 'creative_assets' && state.profileId) {
        if (!caState.brandsLoaded) caLoadBrands();
        if (!caState.rows.length && !caState.searching && !caState.loadingMore) caLoadInitial();
      }
      if (state.tab === 'spv_status' && state.profileId && spvStatusState.rows.length && !spvStatusState.metricsData && !spvStatusState.metricsLoading) {
        loadSpvMetrics();
      }
    },
    setTab(tab) {
      if (SUBTABS.some((t) => t.id === tab)) {
        state.tab = tab;
        saveActiveTab(tab);
        syncSidebarSubmenu();
        if (tab === 'creative_assets' && state.profileId) {
          if (!caState.brandsLoaded) caLoadBrands();
          if (!caState.rows.length && !caState.searching && !caState.loadingMore) caLoadInitial();
        }
        if (tab === 'spv_status' && state.profileId && spvStatusState.rows.length && !spvStatusState.metricsData && !spvStatusState.metricsLoading) {
          loadSpvMetrics();
        }
      }
    },
    getTab() {
      return state.tab;
    },
    getCount() {
      return SUBTABS.length;
    },
    buildView,
  };
})();
