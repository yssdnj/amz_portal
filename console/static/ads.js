(() => {
  'use strict';

  const AMAZON_ADS_SOURCE = 'amazon_ads_api';
  const SUPPORTED_MARKETS = new Set(['US', 'UK']);
  let host = null;
  let syncingFromIframe = false;
  const el = (...args) => (host ? host.el(...args) : document.createElement(args[0]));
  const showToast = (msg) => host?.showToast?.(msg);
  const redirectToLogin = () => host?.redirectToLogin?.();

  const adsState = {
    tab: 'funnel', // 'funnel'
    country: '',
    summary: null,
    loadingSummary: false,
  };

  function buildFrameUrl() {
    const params = new URLSearchParams();
    params.set('source', AMAZON_ADS_SOURCE);
    if (SUPPORTED_MARKETS.has(adsState.country)) {
      params.set('country', adsState.country);
    }
    return `../ads-funnel/?${params.toString()}`;
  }

  function syncPopoutLink() {
    const link = document.getElementById('ads-open-new-tab');
    if (link) link.setAttribute('href', buildFrameUrl());
  }

  function applyCountryFromGlobal(mkt, { notifyUnsupported = false } = {}) {
    const normalized = String(mkt || '').trim().toUpperCase();
    if (SUPPORTED_MARKETS.has(normalized)) {
      adsState.country = normalized;
      syncPopoutLink();
      if (host?.isActiveView?.('ads')) {
        const frame = document.getElementById('ads-funnel-frame');
        const targetUrl = buildFrameUrl();
        if (frame) {
          const currentPathSearch = (() => {
            try {
              const u = new URL(frame.src, location.href);
              return `${u.pathname}${u.search}`;
            } catch (_) {
              return '';
            }
          })();
          const nextPathSearch = (() => {
            try {
              const u = new URL(targetUrl, location.href);
              return `${u.pathname}${u.search}`;
            } catch (_) {
              return targetUrl;
            }
          })();
          if (currentPathSearch !== nextPathSearch) {
            const loading = frame.parentElement?.querySelector('.ads-frame-loading');
            if (loading) loading.hidden = false;
            frame.src = targetUrl;
          }
        } else {
          host.rerenderIfActive('ads');
        }
      }
      return;
    }

    if (normalized === 'DE' && notifyUnsupported && host?.isActiveView?.('ads')) {
      showToast('广告漏斗分析暂仅支持 US / UK 站点');
    }
    syncPopoutLink();
  }

  async function fetchSummary(force = false) {
    if (adsState.loadingSummary && !force) return;
    adsState.loadingSummary = true;
    try {
      const res = await fetch('../api/ads/summary', { cache: 'no-store' });
      if (res.status === 401) {
        redirectToLogin();
        return;
      }
      if (!res.ok) {
        const body = await res.json().catch(() => ({}));
        if (force) showToast(body.detail || '获取广告模块状态失败');
        return;
      }
      adsState.summary = await res.json();
      host?.updateSidebarCounts?.();
      if (host?.isActiveView?.('ads')) {
        host.rerenderIfActive('ads');
      }
    } catch (err) {
      if (force) showToast('获取广告模块状态失败：' + (err.message || '网络异常'));
    } finally {
      adsState.loadingSummary = false;
    }
  }

  function syncSubmenu() {
    const submenu = document.getElementById('submenu-ads');
    if (!submenu) return;
    submenu.querySelectorAll('.side-nav-subitem').forEach((btn) => {
      btn.classList.toggle('active', btn.dataset.subtab === adsState.tab);
    });
  }

  function buildView() {
    if (adsState.tab === 'ffc' && window.FfcView?.buildView) {
      return window.FfcView.buildView(host);
    }
    const shell = el('div', 'ads-shell');
    const summary = adsState.summary;
    syncPopoutLink();

    if (summary && summary.available === false) {
      const card = el('section', 'ads-empty-card');
      card.append(
        el('div', 'ads-empty-title', '未能加载 ads_dashboard / ads_funnel'),
        el('div', 'ads-empty-desc', summary.error || '请确认同级目录 d:\\python\\ads_dashboard\\ads_funnel 存在且依赖完整。')
      );
      shell.append(card);
      return shell;
    }

    const wrap = el('section', 'ads-frame-wrap');
    const loading = el('div', 'ads-frame-loading', '正在加载 Amazon Ads 广告漏斗分析…');
    const iframe = document.createElement('iframe');
    iframe.className = 'ads-frame';
    iframe.id = 'ads-funnel-frame';
    iframe.title = '广告漏斗分析';
    iframe.src = buildFrameUrl();
    iframe.addEventListener('load', () => {
      loading.hidden = true;
      try {
        const path = iframe.contentWindow?.location?.pathname || '';
        if (path.endsWith('/login')) {
          redirectToLogin();
          return;
        }
        const searchCountry = new URLSearchParams(iframe.contentWindow?.location?.search || '').get('country');
        const domCountry = iframe.contentDocument?.querySelector('#report-sites [aria-current="page"]')?.dataset?.site;
        const site = String(searchCountry || domCountry || '').trim().toUpperCase();
        if (SUPPORTED_MARKETS.has(site)) {
          adsState.country = site;
          syncPopoutLink();
          if (host?.getMarketplace?.() !== site) {
            syncingFromIframe = true;
            try {
              host?.setMarketplace?.(site);
            } finally {
              syncingFromIframe = false;
            }
          }
        }
      } catch (_) {}
    });

    wrap.append(loading, iframe);
    shell.append(wrap);
    return shell;
  }

  window.AdsView = {
    init(consoleHost) {
      host = consoleHost;
      applyCountryFromGlobal(host?.getMarketplace?.(), { notifyUnsupported: false });
      host?.onMarketplaceChange?.((mkt) => {
        if (!syncingFromIframe) {
          applyCountryFromGlobal(mkt, { notifyUnsupported: adsState.tab === 'funnel' });
        }
      });
      fetchSummary(false);
    },
    onActivate() {
      syncSubmenu();
      if (adsState.tab === 'ffc') {
        window.FfcView?.onActivate?.(host);
        return;
      }
      const globalMkt = String(host?.getMarketplace?.() || '').trim().toUpperCase();
      if (SUPPORTED_MARKETS.has(globalMkt)) {
        adsState.country = globalMkt;
      }
      syncPopoutLink();
      if (!adsState.summary) {
        fetchSummary(false);
      }
    },
    setTab(tab) {
      adsState.tab = tab || 'funnel';
      syncSubmenu();
    },
    getTab() {
      return adsState.tab;
    },
    getCount() {
      return adsState.summary?.report_count ?? 0;
    },
    buildView,
  };
})();
