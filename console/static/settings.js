(() => {
  'use strict';

  let host = null;

  const FEISHU_URL_PREFIX = 'https://open.feishu.cn/open-apis/bot/v2/hook/';
  const WECOM_URL_PREFIX = 'https://qyapi.weixin.qq.com/cgi-bin/webhook/send';

  const state = {
    loading: false,
    loaded: false,
    error: '',
    settings: null,
    openCards: new Set(),
    feishuDrafts: [],
    feishuErrors: {},
    wecomDraft: { url: '', clearUrl: false, error: '' },
    customDraft: { url: '', secret: '', clearUrl: false, clearSecret: false, error: '' },
    emailDraft: {
      host: '',
      port: 465,
      security: 'ssl',
      username: '',
      password: '',
      clearPassword: false,
      from_address: '',
      to_text: '',
      error: '',
    },
    botDraft: { bot_id: '', secret: '', error: '' },
    saving: new Set(),
    tests: {},
    testTimers: {},
  };

  function el(tag, className, text) {
    if (host?.el) return host.el(tag, className, text);
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  function showToast(msg) {
    if (host?.showToast) host.showToast(msg);
  }

  function redirectToLogin() {
    if (host?.redirectToLogin) host.redirectToLogin();
  }

  function rerender() {
    host?.rerenderIfActive?.('settings');
  }

  function chevronSvg() {
    const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    svg.setAttribute('class', 'channel-chevron');
    svg.setAttribute('width', '14');
    svg.setAttribute('height', '14');
    svg.setAttribute('viewBox', '0 0 24 24');
    svg.setAttribute('fill', 'none');
    svg.setAttribute('stroke', 'currentColor');
    svg.setAttribute('stroke-width', '2');
    svg.setAttribute('stroke-linecap', 'round');
    svg.setAttribute('stroke-linejoin', 'round');
    svg.setAttribute('aria-hidden', 'true');
    const path = document.createElementNS('http://www.w3.org/2000/svg', 'path');
    path.setAttribute('d', 'm6 9 6 6 6-6');
    svg.append(path);
    return svg;
  }

  function webhookSvg() {
    const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    svg.setAttribute('class', 'settings-card-icon');
    svg.setAttribute('width', '16');
    svg.setAttribute('height', '16');
    svg.setAttribute('viewBox', '0 0 24 24');
    svg.setAttribute('fill', 'none');
    svg.setAttribute('stroke', 'currentColor');
    svg.setAttribute('stroke-width', '1.7');
    svg.setAttribute('stroke-linecap', 'round');
    svg.setAttribute('stroke-linejoin', 'round');
    svg.setAttribute('aria-hidden', 'true');
    for (const d of [
      'M18 16.98h-5.99c-1.1 0-1.95.94-2.48 1.9A4 4 0 0 1 2 17c.01-.7.2-1.4.57-2',
      'm6 17 3.13-5.78c.53-.97.1-2.18-.5-3.1a4 4 0 1 1 6.89-4.06',
      'm12 6 3.13 5.73C15.66 12.7 16.9 13 18 13a4 4 0 0 1 0 8',
    ]) {
      const path = document.createElementNS('http://www.w3.org/2000/svg', 'path');
      path.setAttribute('d', d);
      svg.append(path);
    }
    return svg;
  }

  function routeSvg() {
    const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    svg.setAttribute('class', 'settings-card-icon');
    svg.setAttribute('width', '16');
    svg.setAttribute('height', '16');
    svg.setAttribute('viewBox', '0 0 24 24');
    svg.setAttribute('fill', 'none');
    svg.setAttribute('stroke', 'currentColor');
    svg.setAttribute('stroke-width', '1.7');
    svg.setAttribute('stroke-linecap', 'round');
    svg.setAttribute('stroke-linejoin', 'round');
    svg.setAttribute('aria-hidden', 'true');
    for (const [cx, cy] of [['6', '19'], ['18', '5']]) {
      const c = document.createElementNS('http://www.w3.org/2000/svg', 'circle');
      c.setAttribute('cx', cx);
      c.setAttribute('cy', cy);
      c.setAttribute('r', '3');
      svg.append(c);
    }
    const p = document.createElementNS('http://www.w3.org/2000/svg', 'path');
    p.setAttribute('d', 'M9 19h8.5a3.5 3.5 0 0 0 0-7h-11a3.5 3.5 0 0 1 0-7H15');
    svg.append(p);
    return svg;
  }

  async function apiJson(url, options = {}) {
    const headers = { ...(options.headers || {}) };
    if (options.method && options.method !== 'GET') {
      headers['X-Portal-Control'] = '1';
      if (options.body && !headers['Content-Type']) {
        headers['Content-Type'] = 'application/json';
      }
    }
    const res = await fetch(url, { cache: 'no-store', ...options, headers });
    if (res.status === 401) {
      redirectToLogin();
      throw new Error('登录状态已失效');
    }
    const body = await res.json().catch(() => ({}));
    if (!res.ok) {
      throw new Error(body.detail || `请求失败 (${res.status})`);
    }
    return body;
  }

  function syncDraftsFromSettings(data) {
    state.settings = data;
    const savedFeishu = Array.isArray(data.feishu_webhooks) ? data.feishu_webhooks : [];
    const pendingNew = state.feishuDrafts.filter((item) => item.isNew);
    state.feishuDrafts = [
      ...savedFeishu.map((item) => ({
        _key: item.id,
        id: item.id,
        name: item.name || '飞书',
        url: '',
        secret: '',
        clearSecret: false,
        configured: Boolean(item.configured),
        url_set: Boolean(item.url_set),
        url_masked: item.url_masked || '',
        secret_set: Boolean(item.secret_set),
        secret_masked: item.secret_masked || '',
        isNew: false,
      })),
      ...pendingNew,
    ];

    state.wecomDraft = { url: '', clearUrl: false, error: '' };
    state.customDraft = { url: '', secret: '', clearUrl: false, clearSecret: false, error: '' };
    const email = data.email || {};
    state.emailDraft = {
      host: email.host || '',
      port: email.port || 465,
      security: email.security || 'ssl',
      username: email.username || '',
      password: '',
      clearPassword: false,
      from_address: email.from_address || '',
      to_text: Array.isArray(email.to_addresses) ? email.to_addresses.join(', ') : '',
      error: '',
    };
    state.botDraft = { bot_id: '', secret: '', error: '' };
  }

  async function loadSettings() {
    if (state.loading) return;
    state.loading = true;
    state.error = '';
    rerender();
    try {
      const data = await apiJson('../api/notify/settings');
      syncDraftsFromSettings(data);
      state.loaded = true;
    } catch (err) {
      state.error = err.message || '加载设置失败';
    } finally {
      state.loading = false;
      rerender();
    }
  }

  function toggleCard(key) {
    if (state.openCards.has(key)) state.openCards.delete(key);
    else state.openCards.add(key);
    rerender();
  }

  function setTestState(channelId, payload) {
    clearTimeout(state.testTimers[channelId]);
    state.tests[channelId] = payload;
    rerender();
    if (payload && payload.ok && !payload.pending) {
      state.testTimers[channelId] = setTimeout(() => {
        if (state.tests[channelId] === payload) {
          delete state.tests[channelId];
          rerender();
        }
      }, 3000);
    }
  }

  async function runTestChannel(channelId) {
    setTestState(channelId, { pending: true });
    try {
      const res = await apiJson('../api/notify/test', {
        method: 'POST',
        body: JSON.stringify({ channel: channelId }),
      });
      setTestState(channelId, { pending: false, ok: Boolean(res.ok), detail: res.detail || '' });
    } catch (err) {
      setTestState(channelId, { pending: false, ok: false, detail: err.message || '发送失败' });
    }
  }

  async function toggleDefaultChannel(channelId, checked) {
    const current = Array.isArray(state.settings?.default_channels) ? state.settings.default_channels : [];
    const next = checked
      ? (current.includes(channelId) ? current : [...current, channelId])
      : current.filter((c) => c !== channelId);
    try {
      const res = await apiJson('../api/notify/default-channels', {
        method: 'PUT',
        body: JSON.stringify({ channels: next }),
      });
      state.settings.default_channels = res.default_channels;
      rerender();
    } catch (err) {
      showToast(err.message || '更新默认通道失败');
    }
  }

  function addFeishuDraft() {
    const maxCount = state.settings?.limits?.max_feishu_webhooks || 10;
    if (state.feishuDrafts.length >= maxCount) {
      showToast(`飞书通道最多配置 ${maxCount} 个`);
      return;
    }
    const localKey = `draft_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 6)}`;
    const nextIndex = state.feishuDrafts.length + 1;
    state.feishuDrafts.push({
      _key: localKey,
      id: '',
      name: `飞书 ${nextIndex}`,
      url: '',
      secret: '',
      clearSecret: false,
      configured: false,
      url_set: false,
      url_masked: '',
      secret_set: false,
      secret_masked: '',
      isNew: true,
    });
    state.openCards.add(localKey);
    rerender();
  }

  function buildFeishuPayloadItems(overrideItem) {
    const saved = Array.isArray(state.settings?.feishu_webhooks) ? state.settings.feishu_webhooks : [];
    const items = saved.map((item) => {
      if (overrideItem && !overrideItem.isNew && item.id === overrideItem.id) {
        return {
          id: item.id,
          name: overrideItem.name.trim(),
          url: overrideItem.clearUrl ? '' : (overrideItem.url.trim() ? overrideItem.url.trim() : null),
          secret: overrideItem.clearSecret ? '' : (overrideItem.secret.trim() ? overrideItem.secret.trim() : null),
        };
      }
      return { id: item.id, name: item.name, url: null, secret: null };
    });
    if (overrideItem && overrideItem.isNew) {
      items.push({
        id: '',
        name: overrideItem.name.trim(),
        url: overrideItem.url.trim(),
        secret: overrideItem.secret.trim() || null,
      });
    }
    return items;
  }

  async function saveFeishuItem(draft, { clearAll = false } = {}) {
    const url = draft.url.trim();
    const name = draft.name.trim();
    if (!clearAll && url && !url.startsWith(FEISHU_URL_PREFIX)) {
      state.feishuErrors[draft._key] = `地址需以 ${FEISHU_URL_PREFIX} 开头`;
      rerender();
      return;
    }
    if (draft.isNew && !url) {
      state.feishuErrors[draft._key] = '请先填写 Webhook 地址再保存';
      rerender();
      return;
    }

    const saveKey = `feishu:${draft._key}`;
    state.saving.add(saveKey);
    delete state.feishuErrors[draft._key];
    rerender();
    try {
      const payloadDraft = clearAll
        ? { ...draft, clearUrl: true, clearSecret: true, url: '', secret: '' }
        : draft;
      const res = await apiJson('../api/notify/feishu-webhooks', {
        method: 'PUT',
        body: JSON.stringify({ items: buildFeishuPayloadItems(payloadDraft) }),
      });
      if (draft.isNew) {
        state.feishuDrafts = state.feishuDrafts.filter((item) => item._key !== draft._key);
        state.openCards.delete(draft._key);
        const created = res.feishu_webhooks[res.feishu_webhooks.length - 1];
        if (created) state.openCards.add(created.id);
      }
      state.settings.feishu_webhooks = res.feishu_webhooks;
      state.settings.default_channels = res.default_channels;
      state.settings.scenes = res.scenes;
      syncDraftsFromSettings(state.settings);
      showToast(clearAll ? `已清空「${name || '飞书'}」配置` : `「${name || '飞书'}」已保存`);
    } catch (err) {
      state.feishuErrors[draft._key] = err.message || '保存失败';
    } finally {
      state.saving.delete(saveKey);
      rerender();
    }
  }

  async function removeFeishuItem(draft) {
    if (draft.isNew) {
      state.feishuDrafts = state.feishuDrafts.filter((item) => item._key !== draft._key);
      state.openCards.delete(draft._key);
      delete state.feishuErrors[draft._key];
      rerender();
      return;
    }
    if (draft.id === 'feishu') return;
    const saved = Array.isArray(state.settings?.feishu_webhooks) ? state.settings.feishu_webhooks : [];
    const remaining = saved
      .filter((item) => item.id !== draft.id)
      .map((item) => ({ id: item.id, name: item.name, url: null, secret: null }));
    const saveKey = `feishu:${draft._key}`;
    state.saving.add(saveKey);
    rerender();
    try {
      const res = await apiJson('../api/notify/feishu-webhooks', {
        method: 'PUT',
        body: JSON.stringify({ items: remaining }),
      });
      state.openCards.delete(draft._key);
      state.settings.feishu_webhooks = res.feishu_webhooks;
      state.settings.default_channels = res.default_channels;
      state.settings.scenes = res.scenes;
      syncDraftsFromSettings(state.settings);
      showToast(`已删除「${draft.name || '飞书'}」`);
    } catch (err) {
      state.feishuErrors[draft._key] = err.message || '删除失败';
    } finally {
      state.saving.delete(saveKey);
      rerender();
    }
  }

  async function saveWecom({ clearAll = false } = {}) {
    const raw = state.wecomDraft.url.trim();
    if (!clearAll && !raw && state.settings?.wecom?.url_set) {
      state.wecomDraft.error = '请输入新的 Webhook 地址或 Key，或点击「清空配置」';
      rerender();
      return;
    }
    if (!clearAll && raw && !raw.startsWith(WECOM_URL_PREFIX) && raw.length < 20) {
      state.wecomDraft.error = '请输入完整 Webhook 地址或纯 key（至少 20 位）';
      rerender();
      return;
    }
    state.saving.add('wecom');
    state.wecomDraft.error = '';
    rerender();
    try {
      const res = await apiJson('../api/notify/wecom-webhook', {
        method: 'PUT',
        body: JSON.stringify({ url: clearAll ? '' : raw }),
      });
      state.settings.wecom = res.wecom;
      state.wecomDraft = { url: '', clearUrl: false, error: '' };
      showToast(clearAll ? '已清空企业微信配置' : '企业微信 Webhook 已保存');
    } catch (err) {
      state.wecomDraft.error = err.message || '保存失败';
    } finally {
      state.saving.delete('wecom');
      rerender();
    }
  }

  async function saveCustom({ clearAll = false } = {}) {
    const rawUrl = state.customDraft.url.trim();
    const rawSecret = state.customDraft.secret.trim();
    if (!clearAll && rawUrl && !/^https?:\/\//i.test(rawUrl)) {
      state.customDraft.error = '请输入完整的 HTTP(S) URL';
      rerender();
      return;
    }
    if (!clearAll && !rawUrl && !state.settings?.custom?.url_set) {
      state.customDraft.error = '请填写接收端 URL';
      rerender();
      return;
    }
    state.saving.add('custom');
    state.customDraft.error = '';
    rerender();
    try {
      const payload = clearAll
        ? { url: '', secret: '' }
        : {
            url: rawUrl ? rawUrl : null,
            secret: state.customDraft.clearSecret ? '' : (rawSecret ? rawSecret : null),
          };
      const res = await apiJson('../api/notify/custom-webhook', {
        method: 'PUT',
        body: JSON.stringify(payload),
      });
      state.settings.custom = res.custom;
      state.customDraft = { url: '', secret: '', clearUrl: false, clearSecret: false, error: '' };
      showToast(clearAll ? '已清空第三方 Webhook 配置' : '第三方 Webhook 已保存');
    } catch (err) {
      state.customDraft.error = err.message || '保存失败';
    } finally {
      state.saving.delete('custom');
      rerender();
    }
  }

  async function saveEmail({ clearAll = false } = {}) {
    state.saving.add('email');
    state.emailDraft.error = '';
    rerender();
    try {
      const payload = clearAll
        ? { host: '', port: 465, security: 'ssl', username: '', password: '', from_address: '', to_addresses: [] }
        : {
            host: state.emailDraft.host.trim(),
            port: Number(state.emailDraft.port) || 465,
            security: state.emailDraft.security || 'ssl',
            username: state.emailDraft.username.trim(),
            password: state.emailDraft.clearPassword ? '' : (state.emailDraft.password ? state.emailDraft.password : null),
            from_address: state.emailDraft.from_address.trim(),
            to_addresses: state.emailDraft.to_text.split(/[,;，；\n]+/).map((s) => s.trim()).filter(Boolean),
          };
      const res = await apiJson('../api/notify/email-smtp', {
        method: 'PUT',
        body: JSON.stringify(payload),
      });
      state.settings.email = res.email;
      syncDraftsFromSettings(state.settings);
      showToast(clearAll ? '已清空邮件 SMTP 配置' : '邮件推送配置已保存');
    } catch (err) {
      state.emailDraft.error = err.message || '保存失败';
    } finally {
      state.saving.delete('email');
      rerender();
    }
  }

  async function saveWecomBot({ clearAll = false } = {}) {
    const rawId = state.botDraft.bot_id.trim();
    const rawSec = state.botDraft.secret.trim();
    if (!clearAll && !rawId && !state.settings?.wecom_bot?.bot_id_set) {
      state.botDraft.error = '请填写 BotID';
      rerender();
      return;
    }
    if (!clearAll && !rawSec && !state.settings?.wecom_bot?.secret_set) {
      state.botDraft.error = '请填写 Secret';
      rerender();
      return;
    }
    state.saving.add('wecom_bot');
    state.botDraft.error = '';
    rerender();
    try {
      const payload = clearAll
        ? { bot_id: '', secret: '', enabled: false }
        : {
            bot_id: rawId ? rawId : null,
            secret: rawSec ? rawSec : null,
            enabled: true,
          };
      const res = await apiJson('../api/notify/wecom-bot', {
        method: 'PUT',
        body: JSON.stringify(payload),
      });
      state.settings.wecom_bot = res.wecom_bot;
      state.botDraft = { bot_id: '', secret: '', error: '' };
      showToast(clearAll ? '已清空智能机器人配置' : '智能机器人凭证已保存并应用');
    } catch (err) {
      state.botDraft.error = err.message || '保存失败';
    } finally {
      state.saving.delete('wecom_bot');
      rerender();
    }
  }

  async function toggleWecomBot(enabled) {
    state.saving.add('wecom_bot_toggle');
    rerender();
    try {
      const res = await apiJson('../api/notify/wecom-bot/toggle', {
        method: 'PUT',
        body: JSON.stringify({ enabled }),
      });
      state.settings.wecom_bot = res.wecom_bot;
    } catch (err) {
      showToast(err.message || '切换智能机器人连接失败');
    } finally {
      state.saving.delete('wecom_bot_toggle');
      rerender();
    }
  }

  async function updateSceneRule(sceneId, patch) {
    try {
      const res = await apiJson(`../api/notify/scenes/${encodeURIComponent(sceneId)}`, {
        method: 'PUT',
        body: JSON.stringify(patch),
      });
      state.settings.scenes = res.scenes;
      rerender();
    } catch (err) {
      showToast(err.message || '更新场景规则失败');
    }
  }

  function renderTestResult(channelId) {
    const t = state.tests[channelId];
    if (!t || t.pending) return null;
    const prefix = t.ok ? '✓ ' : '✗ ';
    return el('span', `test-result ${t.ok ? 'is-ok' : 'is-fail'}`, prefix + (t.detail || (t.ok ? '发送成功' : '发送失败')));
  }

  function makeField({ label, hint, maskedText, input }) {
    const wrap = el('div', 'settings-field');
    const head = el('div', 'settings-field-head');
    const left = el('span', 'settings-field-label', label);
    if (hint) {
      left.append(document.createTextNode(' '), el('span', 'settings-field-hint', hint));
    }
    head.append(left);
    if (maskedText) {
      const badge = el('span', 'masked-echo', maskedText);
      badge.title = maskedText;
      head.append(badge);
    }
    wrap.append(head, input);
    return wrap;
  }

  function buildFeishuCards() {
    const defaultChannels = state.settings?.default_channels || [];
    return state.feishuDrafts.map((draft, idx) => {
      const isDefaultSlot = draft.id === 'feishu';
      const isOpen = state.openCards.has(draft._key);
      const isDefaultChecked = !draft.isNew && defaultChannels.includes(draft.id);
      const card = el('div', 'channel-item' + (isOpen ? ' is-open' : ''));

      const head = el('div', 'channel-head');
      head.addEventListener('click', () => toggleCard(draft._key));

      const cb = document.createElement('input');
      cb.type = 'checkbox';
      cb.className = 'channel-check';
      cb.checked = isDefaultChecked;
      cb.disabled = draft.isNew;
      cb.title = draft.isNew ? '保存后可设为默认推送通道' : '勾选作为默认推送通道';
      cb.addEventListener('click', (e) => e.stopPropagation());
      cb.addEventListener('change', (e) => {
        e.stopPropagation();
        if (!draft.isNew) toggleDefaultChannel(draft.id, e.target.checked);
      });

      const displayName = draft.name.trim() || (isDefaultSlot ? '飞书' : `飞书 ${idx + 1}`);
      head.append(
        cb,
        el('span', 'channel-name', displayName),
        el('span', 'channel-sub', isDefaultSlot ? '飞书群推送 Webhook' : '飞书 Webhook'),
      );
      if (isDefaultChecked) {
        head.append(el('span', 'channel-badge-default', '默认'));
      }
      const statusCls = draft.isNew ? 'is-draft' : (draft.configured ? 'is-ok' : 'is-warn');
      const statusText = draft.isNew ? '未保存' : (draft.configured ? '已配置' : '未配置');
      head.append(el('span', `channel-status ${statusCls}`, statusText), chevronSvg());
      card.append(head);

      if (isOpen) {
        const body = el('div', 'channel-body');

        const nameInput = el('input', 'settings-input');
        nameInput.type = 'text';
        nameInput.maxLength = 40;
        nameInput.value = draft.name;
        nameInput.placeholder = '如：仓库发货群、运营异常告警群';
        nameInput.addEventListener('input', (e) => { draft.name = e.target.value; });
        body.append(makeField({
          label: '通道名称',
          hint: '(随时可改，不影响已绑定场景规则)',
          input: nameInput,
        }));

        const urlInput = el('input', 'settings-input is-mono');
        urlInput.type = 'text';
        urlInput.value = draft.url;
        urlInput.placeholder = draft.url_set
          ? '已脱敏保存，留空保持不变；输入新地址将覆盖'
          : `${FEISHU_URL_PREFIX}xxxxxxxx`;
        urlInput.addEventListener('input', (e) => { draft.url = e.target.value; });
        body.append(makeField({
          label: 'Webhook 地址',
          maskedText: draft.url_set ? `已保存：${draft.url_masked}` : '',
          input: urlInput,
        }));

        const secInput = el('input', 'settings-input is-mono');
        secInput.type = 'password';
        secInput.autocomplete = 'new-password';
        secInput.value = draft.secret;
        secInput.placeholder = draft.secret_set
          ? '已保存签名密钥，留空保持不变'
          : '机器人未启用签名校验则留空';
        secInput.addEventListener('input', (e) => {
          draft.secret = e.target.value;
          if (e.target.value) draft.clearSecret = false;
        });
        body.append(makeField({
          label: '签名密钥（可选 · 启用签名校验时填）',
          maskedText: draft.secret_set ? `已保存：${draft.secret_masked}` : '',
          input: secInput,
        }));

        if (draft.secret_set && !draft.isNew) {
          const clearLabel = el('label', 'settings-clear-check');
          const clearCb = document.createElement('input');
          clearCb.type = 'checkbox';
          clearCb.checked = Boolean(draft.clearSecret);
          clearCb.addEventListener('change', (e) => {
            draft.clearSecret = e.target.checked;
            if (draft.clearSecret) {
              draft.secret = '';
              secInput.value = '';
            }
          });
          clearLabel.append(clearCb, el('span', '', '清除已保存的签名密钥'));
          body.append(clearLabel);
        }

        if (state.feishuErrors[draft._key]) {
          body.append(el('div', 'settings-error', state.feishuErrors[draft._key]));
        }

        const actions = el('div', 'settings-actions');
        const isSaving = state.saving.has(`feishu:${draft._key}`);
        const saveBtn = el('button', 'btn btn-solid', isSaving ? '保存中…' : '保存');
        saveBtn.type = 'button';
        saveBtn.disabled = isSaving;
        saveBtn.addEventListener('click', () => saveFeishuItem(draft));
        actions.append(saveBtn);

        if (!draft.isNew) {
          const tState = state.tests[draft.id];
          const testBtn = el('button', 'btn', tState?.pending ? '测试中…' : '测试发送');
          testBtn.type = 'button';
          testBtn.disabled = Boolean(tState?.pending) || !draft.configured;
          testBtn.title = draft.configured ? '向该飞书群发送一条测试消息' : '请先保存合法的 Webhook 地址';
          testBtn.addEventListener('click', () => runTestChannel(draft.id));
          actions.append(testBtn);

          if (draft.configured) {
            const clearBtn = el('button', 'btn', '清空配置');
            clearBtn.type = 'button';
            clearBtn.disabled = isSaving;
            clearBtn.addEventListener('click', () => saveFeishuItem(draft, { clearAll: true }));
            actions.append(clearBtn);
          }
        }

        if (!isDefaultSlot || draft.isNew) {
          const delBtn = el('button', 'btn btn-stop', draft.isNew ? '取消' : '删除');
          delBtn.type = 'button';
          delBtn.disabled = isSaving;
          delBtn.addEventListener('click', () => removeFeishuItem(draft));
          actions.append(delBtn);
        }

        const testRes = !draft.isNew ? renderTestResult(draft.id) : null;
        if (testRes) actions.append(testRes);
        body.append(actions);

        if (isDefaultSlot) {
          const guide = document.createElement('details');
          guide.className = 'settings-guide';
          guide.append(el('summary', '', '如何获取飞书 Webhook 地址？'));
          const ol = document.createElement('ol');
          for (const step of [
            '打开飞书，进入目标群聊 → 群设置 → 群机器人 / 群推送 Webhook',
            '点击「添加机器人」→ 选择「自定义机器人」',
            '复制生成的 Webhook 地址粘贴到上方输入框并保存',
            '如启用了「签名校验」，将密钥一并填入签名密钥框；需要推送多个群时点右上角「+ 添加飞书」',
          ]) {
            ol.append(el('li', '', step));
          }
          guide.append(ol);
          body.append(guide);
        }

        card.append(body);
      }
      return card;
    });
  }

  function buildWecomCard() {
    const wecom = state.settings?.wecom || {};
    const defaultChannels = state.settings?.default_channels || [];
    const isOpen = state.openCards.has('wecom');
    const isDefaultChecked = defaultChannels.includes('wecom');
    const card = el('div', 'channel-item' + (isOpen ? ' is-open' : ''));

    const head = el('div', 'channel-head');
    head.addEventListener('click', () => toggleCard('wecom'));
    const cb = document.createElement('input');
    cb.type = 'checkbox';
    cb.className = 'channel-check';
    cb.checked = isDefaultChecked;
    cb.title = '勾选作为默认推送通道';
    cb.addEventListener('click', (e) => e.stopPropagation());
    cb.addEventListener('change', (e) => {
      e.stopPropagation();
      toggleDefaultChannel('wecom', e.target.checked);
    });
    head.append(
      cb,
      el('span', 'channel-name', '企业微信'),
      el('span', 'channel-sub', '群推送 Webhook'),
    );
    if (isDefaultChecked) head.append(el('span', 'channel-badge-default', '默认'));
    head.append(
      el('span', `channel-status ${wecom.configured ? 'is-ok' : 'is-warn'}`, wecom.configured ? '已配置' : '未配置'),
      chevronSvg(),
    );
    card.append(head);

    if (isOpen) {
      const body = el('div', 'channel-body');
      const urlInput = el('input', 'settings-input is-mono');
      urlInput.type = 'text';
      urlInput.value = state.wecomDraft.url;
      urlInput.placeholder = wecom.url_set
        ? '已脱敏保存，输入新地址或 Key 将覆盖'
        : `${WECOM_URL_PREFIX}?key=xxxxxxxx 或直接填 key`;
      urlInput.addEventListener('input', (e) => { state.wecomDraft.url = e.target.value; });
      body.append(makeField({
        label: 'Webhook 地址或 Key',
        maskedText: wecom.url_set ? `已保存：${wecom.url_masked}` : '',
        input: urlInput,
      }));

      if (state.wecomDraft.error) body.append(el('div', 'settings-error', state.wecomDraft.error));

      const actions = el('div', 'settings-actions');
      const isSaving = state.saving.has('wecom');
      const saveBtn = el('button', 'btn btn-solid', isSaving ? '保存中…' : '保存');
      saveBtn.type = 'button';
      saveBtn.disabled = isSaving;
      saveBtn.addEventListener('click', () => saveWecom());

      const tState = state.tests.wecom;
      const testBtn = el('button', 'btn', tState?.pending ? '测试中…' : '测试发送');
      testBtn.type = 'button';
      testBtn.disabled = Boolean(tState?.pending) || !wecom.configured;
      testBtn.addEventListener('click', () => runTestChannel('wecom'));
      actions.append(saveBtn, testBtn);

      if (wecom.configured) {
        const clearBtn = el('button', 'btn', '清空配置');
        clearBtn.type = 'button';
        clearBtn.disabled = isSaving;
        clearBtn.addEventListener('click', () => saveWecom({ clearAll: true }));
        actions.append(clearBtn);
      }

      const testRes = renderTestResult('wecom');
      if (testRes) actions.append(testRes);
      body.append(actions);

      const guide = document.createElement('details');
      guide.className = 'settings-guide';
      guide.append(el('summary', '', '如何获取企业微信群推送 Webhook？'));
      const ol = document.createElement('ol');
      for (const step of [
        '打开企业微信目标群聊 → 右上角「…」→ 群机器人 / 消息推送',
        '添加机器人并复制 Webhook 地址（或直接复制 URL 中的 key 参数）',
        '粘贴到上方输入框并保存，系统会自动补全完整地址',
      ]) {
        ol.append(el('li', '', step));
      }
      guide.append(ol);
      body.append(guide);

      card.append(body);
    }
    return card;
  }

  function buildCustomCard() {
    const custom = state.settings?.custom || {};
    const defaultChannels = state.settings?.default_channels || [];
    const isOpen = state.openCards.has('custom');
    const isDefaultChecked = defaultChannels.includes('custom');
    const card = el('div', 'channel-item' + (isOpen ? ' is-open' : ''));

    const head = el('div', 'channel-head');
    head.addEventListener('click', () => toggleCard('custom'));
    const cb = document.createElement('input');
    cb.type = 'checkbox';
    cb.className = 'channel-check';
    cb.checked = isDefaultChecked;
    cb.title = '勾选作为默认推送通道';
    cb.addEventListener('click', (e) => e.stopPropagation());
    cb.addEventListener('change', (e) => {
      e.stopPropagation();
      toggleDefaultChannel('custom', e.target.checked);
    });
    head.append(
      cb,
      el('span', 'channel-name', '第三方系统'),
      el('span', 'channel-sub', 'JSON Webhook'),
    );
    if (isDefaultChecked) head.append(el('span', 'channel-badge-default', '默认'));
    head.append(
      el('span', `channel-status ${custom.configured ? 'is-ok' : 'is-warn'}`, custom.configured ? '已配置' : '未配置'),
      chevronSvg(),
    );
    card.append(head);

    if (isOpen) {
      const body = el('div', 'channel-body');

      const urlInput = el('input', 'settings-input is-mono');
      urlInput.type = 'text';
      urlInput.value = state.customDraft.url;
      urlInput.placeholder = custom.url_set
        ? '已脱敏保存，留空保持不变；输入新 URL 将覆盖'
        : 'https://example.com/webhooks/nexus-ops';
      urlInput.addEventListener('input', (e) => { state.customDraft.url = e.target.value; });
      body.append(makeField({
        label: '接收端 URL',
        maskedText: custom.url_set ? `已保存：${custom.url_masked}` : '',
        input: urlInput,
      }));

      const secInput = el('input', 'settings-input is-mono');
      secInput.type = 'password';
      secInput.autocomplete = 'new-password';
      secInput.value = state.customDraft.secret;
      secInput.placeholder = custom.secret_set ? '已保存签名密钥，留空保持不变' : '留空则不签名';
      secInput.addEventListener('input', (e) => {
        state.customDraft.secret = e.target.value;
        if (e.target.value) state.customDraft.clearSecret = false;
      });
      body.append(makeField({
        label: '签名密钥（可选 · HMAC-SHA256）',
        maskedText: custom.secret_set ? `已保存：${custom.secret_masked}` : '',
        input: secInput,
      }));

      if (custom.secret_set) {
        const clearLabel = el('label', 'settings-clear-check');
        const clearCb = document.createElement('input');
        clearCb.type = 'checkbox';
        clearCb.checked = Boolean(state.customDraft.clearSecret);
        clearCb.addEventListener('change', (e) => {
          state.customDraft.clearSecret = e.target.checked;
          if (state.customDraft.clearSecret) {
            state.customDraft.secret = '';
            secInput.value = '';
          }
        });
        clearLabel.append(clearCb, el('span', '', '清除已保存的签名密钥'));
        body.append(clearLabel);
      }

      if (state.customDraft.error) body.append(el('div', 'settings-error', state.customDraft.error));

      const actions = el('div', 'settings-actions');
      const isSaving = state.saving.has('custom');
      const saveBtn = el('button', 'btn btn-solid', isSaving ? '保存中…' : '保存');
      saveBtn.type = 'button';
      saveBtn.disabled = isSaving;
      saveBtn.addEventListener('click', () => saveCustom());

      const tState = state.tests.custom;
      const testBtn = el('button', 'btn', tState?.pending ? '测试中…' : '测试发送');
      testBtn.type = 'button';
      testBtn.disabled = Boolean(tState?.pending) || !custom.configured;
      testBtn.addEventListener('click', () => runTestChannel('custom'));
      actions.append(saveBtn, testBtn);

      if (custom.configured) {
        const clearBtn = el('button', 'btn', '清空配置');
        clearBtn.type = 'button';
        clearBtn.disabled = isSaving;
        clearBtn.addEventListener('click', () => saveCustom({ clearAll: true }));
        actions.append(clearBtn);
      }

      const testRes = renderTestResult('custom');
      if (testRes) actions.append(testRes);
      body.append(actions);

      const guide = document.createElement('details');
      guide.className = 'settings-guide';
      guide.append(el('summary', '', '请求格式与验签说明'));
      guide.append(el('p', '', 'POST JSON 包含 event、timestamp、title、body、data 字段；配置密钥后会附带 X-NexusOps-Timestamp 与 X-NexusOps-Signature (sha256=...) 请求头。'));
      body.append(guide);

      card.append(body);
    }
    return card;
  }

  function buildEmailCard() {
    const email = state.settings?.email || {};
    const defaultChannels = state.settings?.default_channels || [];
    const isOpen = state.openCards.has('email');
    const isDefaultChecked = defaultChannels.includes('email');
    const card = el('div', 'channel-item' + (isOpen ? ' is-open' : ''));

    const head = el('div', 'channel-head');
    head.addEventListener('click', () => toggleCard('email'));
    const cb = document.createElement('input');
    cb.type = 'checkbox';
    cb.className = 'channel-check';
    cb.checked = isDefaultChecked;
    cb.title = '勾选作为默认推送通道';
    cb.addEventListener('click', (e) => e.stopPropagation());
    cb.addEventListener('change', (e) => {
      e.stopPropagation();
      toggleDefaultChannel('email', e.target.checked);
    });
    head.append(
      cb,
      el('span', 'channel-name', '邮件'),
      el('span', 'channel-sub', 'SMTP'),
    );
    if (isDefaultChecked) head.append(el('span', 'channel-badge-default', '默认'));
    head.append(
      el('span', `channel-status ${email.configured ? 'is-ok' : 'is-warn'}`, email.configured ? '已配置' : '未配置'),
      chevronSvg(),
    );
    card.append(head);

    if (isOpen) {
      const body = el('div', 'channel-body');
      const row1 = el('div', 'settings-grid-3');

      const hostInput = el('input', 'settings-input is-mono');
      hostInput.type = 'text';
      hostInput.value = state.emailDraft.host;
      hostInput.placeholder = 'smtp.exmail.qq.com';
      hostInput.addEventListener('input', (e) => { state.emailDraft.host = e.target.value; });

      const portInput = el('input', 'settings-input');
      portInput.type = 'number';
      portInput.min = '1';
      portInput.max = '65535';
      portInput.value = String(state.emailDraft.port || 465);
      portInput.addEventListener('input', (e) => { state.emailDraft.port = Number(e.target.value) || 465; });

      const secSelect = el('select', 'settings-select');
      for (const [val, label] of [['ssl', 'SSL'], ['starttls', 'STARTTLS'], ['none', '无']]) {
        const opt = document.createElement('option');
        opt.value = val;
        opt.textContent = label;
        opt.selected = state.emailDraft.security === val;
        secSelect.append(opt);
      }
      secSelect.addEventListener('change', (e) => { state.emailDraft.security = e.target.value; });

      row1.append(
        makeField({ label: 'SMTP 主机', input: hostInput }),
        makeField({ label: '端口', input: portInput }),
        makeField({ label: '加密', input: secSelect }),
      );
      body.append(row1);

      const row2 = el('div', 'settings-grid-2');

      const userInput = el('input', 'settings-input is-mono');
      userInput.type = 'text';
      userInput.value = state.emailDraft.username;
      userInput.placeholder = 'ops@example.com';
      userInput.addEventListener('input', (e) => { state.emailDraft.username = e.target.value; });

      const pwdInput = el('input', 'settings-input is-mono');
      pwdInput.type = 'password';
      pwdInput.autocomplete = 'new-password';
      pwdInput.value = state.emailDraft.password;
      pwdInput.placeholder = email.password_set ? '已保存密码/授权码，留空保持不变' : '无认证服务器可留空';
      pwdInput.addEventListener('input', (e) => {
        state.emailDraft.password = e.target.value;
        if (e.target.value) state.emailDraft.clearPassword = false;
      });

      const fromInput = el('input', 'settings-input is-mono');
      fromInput.type = 'text';
      fromInput.value = state.emailDraft.from_address;
      fromInput.placeholder = 'ops@example.com';
      fromInput.addEventListener('input', (e) => { state.emailDraft.from_address = e.target.value; });

      const toInput = el('input', 'settings-input is-mono');
      toInput.type = 'text';
      toInput.value = state.emailDraft.to_text;
      toInput.placeholder = 'warehouse@example.com, ops@example.com';
      toInput.addEventListener('input', (e) => { state.emailDraft.to_text = e.target.value; });

      row2.append(
        makeField({ label: '登录用户名（可选）', input: userInput }),
        makeField({
          label: '密码 / 授权码（可选）',
          maskedText: email.password_set ? `已保存：${email.password_masked}` : '',
          input: pwdInput,
        }),
        makeField({ label: '发件人', input: fromInput }),
        makeField({ label: '收件人（多个用逗号分隔）', input: toInput }),
      );
      body.append(row2);

      if (email.password_set) {
        const clearLabel = el('label', 'settings-clear-check');
        const clearCb = document.createElement('input');
        clearCb.type = 'checkbox';
        clearCb.checked = Boolean(state.emailDraft.clearPassword);
        clearCb.addEventListener('change', (e) => {
          state.emailDraft.clearPassword = e.target.checked;
          if (state.emailDraft.clearPassword) {
            state.emailDraft.password = '';
            pwdInput.value = '';
          }
        });
        clearLabel.append(clearCb, el('span', '', '清除已保存的 SMTP 密码'));
        body.append(clearLabel);
      }

      if (state.emailDraft.error) body.append(el('div', 'settings-error', state.emailDraft.error));

      const actions = el('div', 'settings-actions');
      const isSaving = state.saving.has('email');
      const saveBtn = el('button', 'btn btn-solid', isSaving ? '保存中…' : '保存');
      saveBtn.type = 'button';
      saveBtn.disabled = isSaving;
      saveBtn.addEventListener('click', () => saveEmail());

      const tState = state.tests.email;
      const testBtn = el('button', 'btn', tState?.pending ? '测试中…' : '测试发送');
      testBtn.type = 'button';
      testBtn.disabled = Boolean(tState?.pending) || !email.configured;
      testBtn.addEventListener('click', () => runTestChannel('email'));
      actions.append(saveBtn, testBtn);

      if (email.configured || email.host) {
        const clearBtn = el('button', 'btn', '清空配置');
        clearBtn.type = 'button';
        clearBtn.disabled = isSaving;
        clearBtn.addEventListener('click', () => saveEmail({ clearAll: true }));
        actions.append(clearBtn);
      }

      const testRes = renderTestResult('email');
      if (testRes) actions.append(testRes);
      body.append(actions);

      card.append(body);
    }
    return card;
  }

  function buildWecomBotCard() {
    const bot = state.settings?.wecom_bot || {};
    const status = bot.status || {};
    const isOpen = state.openCards.has('wecom_bot');
    const card = el('div', 'channel-item' + (isOpen ? ' is-open' : ''));

    const head = el('div', 'channel-head');
    head.addEventListener('click', () => toggleCard('wecom_bot'));
    const cb = document.createElement('input');
    cb.type = 'checkbox';
    cb.className = 'channel-check';
    cb.checked = Boolean(bot.enabled);
    cb.disabled = !bot.configured || state.saving.has('wecom_bot_toggle');
    cb.title = '开启后维持企业微信智能机器人 WebSocket 长连接保活';
    cb.addEventListener('click', (e) => e.stopPropagation());
    cb.addEventListener('change', (e) => {
      e.stopPropagation();
      toggleWecomBot(e.target.checked);
    });

    let statusText = '未配置';
    let statusCls = 'is-warn';
    if (bot.configured) {
      if (status.connected) {
        statusText = '已配置 · 已连接';
        statusCls = 'is-ok';
      } else if (bot.enabled) {
        statusText = '已配置 · 连接中';
        statusCls = 'is-draft';
      } else {
        statusText = '已配置';
        statusCls = 'is-ok';
      }
    }

    head.append(
      cb,
      el('span', 'channel-name', '企业微信'),
      el('span', 'channel-sub', '智能机器人'),
      el('span', `channel-status ${statusCls}`, statusText),
      chevronSvg(),
    );
    card.append(head);

    if (isOpen) {
      const body = el('div', 'channel-body');
      body.append(el('div', 'settings-card-desc', '勾选左侧开关启用长连接保活（wss://openws.work.weixin.qq.com）；点击「测试发送」可验证 BotID 与 Secret 鉴权连通性。'));

      const idInput = el('input', 'settings-input is-mono');
      idInput.type = 'text';
      idInput.value = state.botDraft.bot_id;
      idInput.placeholder = bot.bot_id_set ? '已脱敏保存，留空保持不变' : '智能机器人的 BotID';
      idInput.addEventListener('input', (e) => { state.botDraft.bot_id = e.target.value; });
      body.append(makeField({
        label: 'BotID',
        maskedText: bot.bot_id_set ? `已保存：${bot.bot_id_masked}` : '',
        input: idInput,
      }));

      const secInput = el('input', 'settings-input is-mono');
      secInput.type = 'password';
      secInput.autocomplete = 'new-password';
      secInput.value = state.botDraft.secret;
      secInput.placeholder = bot.secret_set ? '已脱敏保存，留空保持不变' : '开启长连接 API 模式后获取的 Secret';
      secInput.addEventListener('input', (e) => { state.botDraft.secret = e.target.value; });
      body.append(makeField({
        label: 'Secret（长连接专用密钥）',
        maskedText: bot.secret_set ? `已保存：${bot.secret_masked}` : '',
        input: secInput,
      }));

      if (state.botDraft.error) body.append(el('div', 'settings-error', state.botDraft.error));
      if (status.last_error && !state.botDraft.error) {
        body.append(el('div', 'settings-warn', `长连接状态提示：${status.last_error}`));
      }

      const actions = el('div', 'settings-actions');
      const isSaving = state.saving.has('wecom_bot');
      const saveBtn = el('button', 'btn btn-solid', isSaving ? '保存中…' : '保存并连接');
      saveBtn.type = 'button';
      saveBtn.disabled = isSaving;
      saveBtn.addEventListener('click', () => saveWecomBot());

      const tState = state.tests.wecom_bot;
      const testBtn = el('button', 'btn', tState?.pending ? '测试中…' : '测试发送');
      testBtn.type = 'button';
      testBtn.disabled = Boolean(tState?.pending) || !bot.configured;
      testBtn.addEventListener('click', () => runTestChannel('wecom_bot'));
      actions.append(saveBtn, testBtn);

      if (bot.configured) {
        const clearBtn = el('button', 'btn', '清空配置');
        clearBtn.type = 'button';
        clearBtn.disabled = isSaving;
        clearBtn.addEventListener('click', () => saveWecomBot({ clearAll: true }));
        actions.append(clearBtn);
      }

      const testRes = renderTestResult('wecom_bot');
      if (testRes) actions.append(testRes);
      body.append(actions);

      const guide = document.createElement('details');
      guide.className = 'settings-guide';
      guide.append(el('summary', '', '如何获取 BotID 和 Secret？'));
      const ol = document.createElement('ol');
      for (const step of [
        '登录企业微信管理后台 → 应用管理 → 智能机器人 → 创建机器人',
        '开启「API 模式」→ 选择「长连接」方式',
        '复制页面展示的 BotID 与 Secret 填入上方表单并保存',
      ]) {
        ol.append(el('li', '', step));
      }
      guide.append(ol);
      body.append(guide);

      card.append(body);
    }
    return card;
  }

  function buildChannelOptionsList() {
    const opts = [];
    for (const item of state.settings?.feishu_webhooks || []) {
      opts.push({ id: item.id, label: item.name || '飞书', configured: Boolean(item.configured) });
    }
    opts.push(
      { id: 'wecom', label: '企业微信', configured: Boolean(state.settings?.wecom?.configured) },
      { id: 'custom', label: '第三方系统', configured: Boolean(state.settings?.custom?.configured) },
      { id: 'email', label: '邮件', configured: Boolean(state.settings?.email?.configured) },
    );
    return opts;
  }

  function buildScenesCard() {
    const card = el('section', 'settings-card');
    const head = el('div', 'settings-card-head');
    const titleWrap = el('div', 'settings-card-title-wrap');
    titleWrap.append(routeSvg(), el('h2', 'settings-card-title', '业务场景推送规则'));
    head.append(titleWrap);
    card.append(head);

    card.append(el('p', 'settings-card-desc', '为各业务场景配置接收通道：可选择「跟随默认通道」（自动同步左侧勾选的默认渠道），或切换为「独立多选」为单场景指定专用飞书群/企微/邮件（如 FBA 补货定稿后单独通知仓库群）。'));

    const list = el('div', 'scene-list');
    const options = buildChannelOptionsList();
    const optionMap = Object.fromEntries(options.map((o) => [o.id, o]));
    const defaultChannels = state.settings?.default_channels || [];

    for (const scene of state.settings?.scenes || []) {
      const sc = el('div', 'scene-card');

      const sHead = el('div', 'scene-head');
      const info = el('div', '');
      info.append(el('div', 'scene-title', scene.name), el('div', 'scene-desc', scene.desc));

      const enableLabel = el('label', 'scene-switch');
      const enableCb = document.createElement('input');
      enableCb.type = 'checkbox';
      enableCb.className = 'channel-check';
      enableCb.checked = Boolean(scene.enabled);
      enableCb.addEventListener('change', (e) => {
        updateSceneRule(scene.id, { enabled: e.target.checked });
      });
      enableLabel.append(enableCb, el('span', '', scene.enabled ? '已启用' : '未启用'));
      sHead.append(info, enableLabel);
      sc.append(sHead);

      const modeRow = el('div', 'scene-mode-row');
      modeRow.append(el('span', 'scene-mode-label', '通道选择方式'));
      const seg = el('div', 'segmented');
      const btnDefault = el('button', 'seg-btn' + (scene.use_default ? ' active' : ''), '跟随默认通道');
      btnDefault.type = 'button';
      btnDefault.addEventListener('click', () => {
        if (!scene.use_default) updateSceneRule(scene.id, { use_default: true });
      });
      const btnCustom = el('button', 'seg-btn' + (!scene.use_default ? ' active' : ''), '独立多选');
      btnCustom.type = 'button';
      btnCustom.addEventListener('click', () => {
        if (scene.use_default) {
          const initial = (scene.channels && scene.channels.length) ? scene.channels : defaultChannels;
          updateSceneRule(scene.id, { use_default: false, channels: initial });
        }
      });
      seg.append(btnDefault, btnCustom);
      modeRow.append(seg);
      sc.append(modeRow);

      if (scene.use_default) {
        const sum = el('div', 'scene-default-summary');
        if (!defaultChannels.length) {
          sum.append(el('span', 'scene-chip is-empty', '尚未勾选默认推送通道'));
        } else {
          for (const cid of defaultChannels) {
            const meta = optionMap[cid];
            const label = meta ? meta.label : cid;
            sum.append(el('span', 'scene-chip', meta && !meta.configured ? `${label} (未配置)` : label));
          }
        }
        sc.append(sum);
      } else {
        const grid = el('div', 'scene-channels-grid');
        const selected = Array.isArray(scene.channels) ? scene.channels : [];
        for (const opt of options) {
          const lbl = el('label', 'scene-ch-option' + (opt.configured ? '' : ' is-unconfigured'));
          const cbox = document.createElement('input');
          cbox.type = 'checkbox';
          cbox.className = 'channel-check';
          cbox.checked = selected.includes(opt.id);
          cbox.addEventListener('change', (e) => {
            const next = e.target.checked
              ? (selected.includes(opt.id) ? selected : [...selected, opt.id])
              : selected.filter((id) => id !== opt.id);
            updateSceneRule(scene.id, { channels: next });
          });
          lbl.append(cbox, el('span', '', opt.label));
          if (!opt.configured) lbl.append(el('span', 'scene-ch-tag', '未配置'));
          grid.append(lbl);
        }
        sc.append(grid);
      }

      list.append(sc);
    }

    card.append(list);
    return card;
  }

  function buildView() {
    const root = el('div', 'settings-root');

    if (!state.loaded && !state.loading && !state.error) {
      loadSettings();
    }

    if (state.error && !state.settings) {
      const errCard = el('div', 'settings-card');
      errCard.append(el('div', 'settings-error', state.error));
      const retry = el('button', 'btn btn-solid', '重新加载');
      retry.type = 'button';
      retry.addEventListener('click', loadSettings);
      errCard.append(retry);
      root.append(errCard);
      return root;
    }

    if (!state.settings) {
      root.append(el('div', 'empty-state', '正在加载设置中心…'));
      return root;
    }

    const grid = el('div', 'settings-grid');

    // Left column: 5 Push Notification Channels
    const pushCard = el('section', 'settings-card');
    const head = el('div', 'settings-card-head');
    const titleWrap = el('div', 'settings-card-title-wrap');
    titleWrap.append(webhookSvg(), el('h2', 'settings-card-title', '推送通知'));

    const maxFeishu = state.settings?.limits?.max_feishu_webhooks || 10;
    const addBtn = el('button', 'btn', '+ 添加飞书');
    addBtn.type = 'button';
    addBtn.disabled = state.feishuDrafts.length >= maxFeishu;
    addBtn.title = addBtn.disabled ? `飞书通道最多配置 ${maxFeishu} 个` : '添加一个新的飞书群推送 Webhook';
    addBtn.addEventListener('click', addFeishuDraft);

    head.append(titleWrap, addBtn);
    pushCard.append(head);

    const desc = el('p', 'settings-card-desc');
    desc.append(
      document.createTextNode('配置业务通知与异常告警的外部推送通道。支持添加多个飞书群并自定义名称（改名不影响已绑定规则）；勾选左侧复选框作为'),
      el('strong', '', '默认推送通道'),
      document.createTextNode('，右侧支持独立单场景多选。密钥与 Token 均脱敏回显。'),
    );
    pushCard.append(desc);

    const list = el('div', 'channel-list');
    for (const fc of buildFeishuCards()) list.append(fc);
    list.append(buildWecomCard(), buildCustomCard(), buildEmailCard(), buildWecomBotCard());
    pushCard.append(list);

    grid.append(pushCard, buildScenesCard());
    root.append(grid);
    return root;
  }

  window.SettingsView = {
    init(consoleHost) {
      host = consoleHost;
    },
    onActivate() {
      loadSettings();
    },
    buildView,
  };
})();
