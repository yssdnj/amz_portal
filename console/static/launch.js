(() => {
  'use strict';

  let host = null;
  const el = (...args) => host.el(...args);
  const showToast = (msg) => host.showToast(msg);
  const redirectToLogin = () => host.redirectToLogin();
  const formatTime = (iso) => host.formatTime(iso);
  const formatBytes = (sz) => host.formatBytes(sz);

  const launchState = {
    launch: null,
    launchSelectedCode: '',
    launchSelectedStepId: '',
    launchEditingCode: '',
    launchSavingStep: false,
    launchChatSending: false,
    launchChatDrafts: new Map(),
    launchImportTab: 'folders',
    launchImportSort: 'num',
    launchShowOverviewMap: false,
    launchStepContentCache: new Map(),
    launchStepContentLoading: new Set(),
    launchContentTabIdx: 0,
    launchContentFilter: '',
    launchContentViewMode: 'reader',
    launchContentCompactCols: true,
    launchCopySelectedMsku: '',
    launchCompTierFilter: '',
    launchStep1Tab: 'intake',
    launchIntakeFilter: 'all',
    launchIntakeGroup: '',
    launchIntakeDrafts: new Map(),
    launchIntakeSaving: false,
    launchAplusView: 'modules',
    launchRefreshing: false,
    launchSkuDrafts: new Map(),
    launchSkuSaving: false,
  };

  async function fetchLaunchStepContent(code, stepId, force = false) {
    if (!code || !stepId) return;
    const key = `${code}::${stepId}`;
    if (!force && launchState.launchStepContentCache.has(key)) return;
    if (launchState.launchStepContentLoading.has(key)) return;
    launchState.launchStepContentLoading.add(key);
    try {
      const url = `../api/catalog/launch/projects/${encodeURIComponent(code)}/steps/${encodeURIComponent(stepId)}/content`;
      const res = await fetch(url, { cache: 'no-store' });
      if (res.status === 401) { redirectToLogin(); return; }
      if (!res.ok) return;
      const body = await res.json();
      launchState.launchStepContentCache.set(key, body);
    } catch (_) {
    } finally {
      launchState.launchStepContentLoading.delete(key);
      if (host.isActiveView('launch') && launchState.launchSelectedCode === code && launchState.launchSelectedStepId === stepId) {
        host.rerenderIfActive('launch');
      }
    }
  }

  async function fetchLaunchProjects(forceRefresh = false) {
    if (forceRefresh) {
      launchState.launchRefreshing = true;
      launchState.launchStepContentCache.clear();
      if (host.isActiveView('launch')) host.rerenderIfActive('launch');
    }
    try {
      const url = '../api/catalog/launch' + (forceRefresh ? '?refresh=true' : '');
      const res = await fetch(url, { cache: 'no-store' });
      if (res.status === 401) { redirectToLogin(); return; }
      if (!res.ok) {
        const errBody = await res.json().catch(() => ({}));
        showToast(errBody.detail || '加载新品上新工作台失败');
        return;
      }
      const data = await res.json();
      launchState.launch = data;
      const projects = data.projects || [];
      if (projects.length && launchState.launchSelectedCode) {
        const sel = projects.find((p) => p.code === launchState.launchSelectedCode);
        if (sel) {
          const validSteps = new Set((sel.steps || []).map((s) => s.id));
          if (!launchState.launchSelectedStepId || !validSteps.has(launchState.launchSelectedStepId)) {
            launchState.launchSelectedStepId = sel.current_step_id || sel.steps?.[0]?.id || 'step1';
          }
        } else {
          launchState.launchSelectedCode = '';
          launchState.launchSelectedStepId = '';
        }
      } else if (!projects.length) {
        launchState.launchSelectedCode = '';
        launchState.launchSelectedStepId = '';
      }
      host.updateSidebarCounts();
      if (forceRefresh) showToast('已重新检测工作流与本地产物');
    } catch (err) {
      if (forceRefresh) showToast('扫描失败：' + (err.message || '网络异常'));
    } finally {
      launchState.launchRefreshing = false;
      if (host.isActiveView('launch')) host.rerenderIfActive('launch');
    }
  }

  function selectLaunchProject(code) {
    if (launchState.launchSelectedCode === code) {
      launchState.launchSelectedCode = '';
      launchState.launchSelectedStepId = '';
      launchState.launchShowOverviewMap = false;
      host.rerenderIfActive('launch');
      return;
    }
    const projects = launchState.launch?.projects || [];
    const proj = projects.find((p) => p.code === code);
    if (!proj) return;
    launchState.launchSelectedCode = proj.code;
    launchState.launchSelectedStepId = proj.current_step_id || proj.steps?.[0]?.id || 'step1';
    launchState.launchContentTabIdx = 0;
    launchState.launchContentFilter = '';
    launchState.launchCopySelectedMsku = '';
    launchState.launchCompTierFilter = '';
    fetchLaunchStepContent(launchState.launchSelectedCode, launchState.launchSelectedStepId);
    host.rerenderIfActive('launch');
  }

  function openLaunchImageLightbox(title, srcUrl, downloadUrl) {
    const dlg = document.getElementById('launch-image-lightbox');
    const titleEl = document.getElementById('launch-lightbox-title');
    const imgEl = document.getElementById('launch-lightbox-img');
    const dlEl = document.getElementById('launch-lightbox-download');
    if (!dlg || !imgEl) return;
    if (titleEl) titleEl.textContent = title || '图片预览';
    imgEl.src = srcUrl;
    if (dlEl) {
      dlEl.href = downloadUrl || (srcUrl + (srcUrl.includes('?') ? '&' : '?') + 'download=true');
    }
    dlg.showModal();
  }

  function openLaunchProjectDialog(preset) {
    const dlg = document.getElementById('launch-project-dialog');
    const form = document.getElementById('launch-project-form');
    if (!dlg || !form) return;
    const isEdit = Boolean(preset && preset._edit);
    launchState.launchEditingCode = isEdit ? preset.code : '';
    document.getElementById('launch-dialog-title').textContent = isEdit
      ? `编辑立项信息 · ${preset.code}`
      : (preset?.mode === 'optimize_existing' ? '发起现有商品优化工作流' : '新建新品上新项目');
    document.getElementById('launch-dialog-sub').textContent = isEdit
      ? '修改立项字段后将保留已有 Step 1–8 验收与对话记录'
      : '按《Amazon 新品上新工作流 Step 1–8》登记立项并可选初始化目录骨架';

    const vals = preset || {};
    form.elements.mode.value = vals.mode || 'new_launch';
    form.elements.code.value = vals.code || '';
    form.elements.code.readOnly = isEdit;
    form.elements.name.value = vals.name || '';
    form.elements.brand.value = vals.brand || 'HowGo';
    form.elements.store_name.value = vals.store_name || 'HowGo US';
    form.elements.marketplace.value = vals.marketplace || host?.getMarketplace?.() || 'US';
    form.elements.language.value = vals.language || 'en-US';
    form.elements.fulfillment.value = vals.fulfillment || 'FBA';
    form.elements.category.value = vals.category || '';
    form.elements.variation_theme.value = vals.variation_theme || '';
    form.elements.owner.value = vals.owner || host.getUsername() || '';
    form.elements.linked_line.value = vals.linked_line || '';
    form.elements.folder.value = vals.folder || '';

    const initWrap = document.getElementById('launch-init-workspace-wrap');
    if (initWrap) initWrap.hidden = isEdit;
    form.elements.init_workspace.checked = !isEdit && vals.init_workspace !== false;
    dlg.showModal();
  }

  function renderLaunchImportDialogBody() {
    const body = document.getElementById('launch-import-body');
    if (!body) return;
    body.replaceChildren();

    const cands = launchState.launch?.candidates || { folders: [], catalog_lines: [] };
    const folders = cands.folders || [];
    const lines = cands.catalog_lines || [];
    const archived = launchState.launch?.archived_projects || [];

    const topBar = el('div', 'launch-project-bar');
    const tabs = el('div', 'segmented');
    for (const [tid, label] of [
      ['folders', `导入本地已有目录 (${folders.length})`],
      ['catalog', `从在库商品发起优化 (${lines.length})`],
      ['archived', `已归档项目 (${archived.length})`],
    ]) {
      const btn = el('button', 'seg-btn' + (launchState.launchImportTab === tid ? ' active' : ''), label);
      btn.type = 'button';
      btn.addEventListener('click', () => {
        launchState.launchImportTab = tid;
        renderLaunchImportDialogBody();
      });
      tabs.append(btn);
    }
    topBar.append(tabs);

    if (launchState.launchImportTab === 'folders' && folders.length) {
      const sortSeg = el('div', 'segmented');
      sortSeg.setAttribute('aria-label', '排序方式');
      for (const [sid, slabel] of [['num', '按编号排序'], ['mtime', '按最新更新']]) {
        const sBtn = el('button', 'seg-btn' + (launchState.launchImportSort === sid ? ' active' : ''), slabel);
        sBtn.type = 'button';
        sBtn.addEventListener('click', () => {
          launchState.launchImportSort = sid;
          renderLaunchImportDialogBody();
        });
        sortSeg.append(sBtn);
      }
      topBar.append(sortSeg);
    }
    body.append(topBar);

    if (launchState.launchImportTab === 'folders') {
      if (!folders.length) {
        body.append(el('div', 'empty-state', '未发现尚未纳管的本地产品目录（均已导入或目录不存在）'));
        return;
      }
      const sortedFolders = [...folders].sort((a, b) => {
        if (launchState.launchImportSort === 'mtime') {
          const diff = (b.mtime_ts || 0) - (a.mtime_ts || 0);
          if (diff !== 0) return diff;
        }
        return (a.num ?? 1e9) - (b.num ?? 1e9);
      });
      const grid = el('div', 'launch-candidate-grid');
      for (const f of sortedFolders) {
        const card = el('div', 'launch-candidate-card');
        const head = el('div', 'launch-head-title');
        head.append(
          el('span', '', `${f.code} · ${f.name}`),
          el('span', 'tag ' + (f.suggested_mode === 'optimize_existing' ? 'tag-api' : 'tag-warn'), f.suggested_mode === 'optimize_existing' ? '已有上架' : '上新中')
        );
        const subText = `目录：${f.folder}` + (f.updated_at ? ` · 更新 ${formatTime(f.updated_at)}` : '');
        card.append(head, el('div', 'proj-sub', subText));
        const btn = el('button', 'btn btn-solid', '一键纳入工作流');
        btn.type = 'button';
        btn.addEventListener('click', async () => {
          btn.disabled = true;
          try {
            const res = await fetch('../api/catalog/launch/projects', {
              method: 'POST',
              headers: { 'Content-Type': 'application/json', 'X-Portal-Control': '1' },
              body: JSON.stringify({
                code: f.code,
                name: f.name,
                mode: f.suggested_mode || 'new_launch',
                folder: f.folder,
                workbook_hint: f.workbook_hint || '',
                linked_line: f.code,
                init_workspace: false,
              }),
            });
            if (res.status === 401) { redirectToLogin(); return; }
            const resp = await res.json().catch(() => ({}));
            if (!res.ok) {
              showToast(resp.detail || '导入失败');
              btn.disabled = false;
              return;
            }
            document.getElementById('launch-import-dialog')?.close();
            launchState.launchSelectedCode = resp.project?.code || f.code;
            launchState.launchSelectedStepId = 'step1';
            showToast(`已将 ${f.code} 纳入 Step 1–8 工作流`);
            await fetchLaunchProjects(true);
          } catch (err) {
            showToast('导入失败：' + (err.message || '网络异常'));
            btn.disabled = false;
          }
        });
        card.append(btn);
        grid.append(card);
      }
      body.append(grid);
    } else if (launchState.launchImportTab === 'archived') {
      if (!archived.length) {
        body.append(el('div', 'empty-state', '暂无已归档的项目'));
        return;
      }
      const grid = el('div', 'launch-candidate-grid');
      for (const ap of archived) {
        const card = el('div', 'launch-candidate-card');
        const head = el('div', 'launch-head-title');
        head.append(
          el('span', '', `${ap.code} · ${ap.name}`),
          el('span', 'tag ' + (ap.mode === 'optimize_existing' ? 'tag-api' : 'tag-mcp'), ap.mode === 'optimize_existing' ? '优化' : '上新')
        );
        const sub = `目录：${ap.folder || '—'}` + (ap.updated_at ? ` · 归档于 ${formatTime(ap.updated_at)}` : '');
        card.append(head, el('div', 'proj-sub', sub));
        const btn = el('button', 'btn btn-solid', '恢复到进行中');
        btn.type = 'button';
        btn.addEventListener('click', async () => {
          btn.disabled = true;
          try {
            const res = await fetch(`../api/catalog/launch/projects/${encodeURIComponent(ap.code)}`, {
              method: 'PATCH',
              headers: { 'Content-Type': 'application/json', 'X-Portal-Control': '1' },
              body: JSON.stringify({ archived: false }),
            });
            if (res.status === 401) { redirectToLogin(); return; }
            const resp = await res.json().catch(() => ({}));
            if (!res.ok) {
              showToast(resp.detail || '恢复失败');
              btn.disabled = false;
              return;
            }
            document.getElementById('launch-import-dialog')?.close();
            launchState.launchSelectedCode = ap.code;
            launchState.launchSelectedStepId = resp.project?.current_step_id || 'step1';
            showToast(`已恢复项目 ${ap.code} 到进行中`);
            await fetchLaunchProjects(true);
          } catch (err) {
            showToast('恢复失败：' + (err.message || '网络异常'));
            btn.disabled = false;
          }
        });
        card.append(btn);
        grid.append(card);
      }
      body.append(grid);
    } else {
      if (!lines.length) {
        body.append(el('div', 'empty-state', '商品底表中暂无带产品线标签的在库 SKU（请先在「商品运营」同步数据）'));
        return;
      }
      const grid = el('div', 'launch-candidate-grid');
      for (const ln of lines) {
        const card = el('div', 'launch-candidate-card');
        const head = el('div', 'launch-head-title');
        head.append(
          el('span', '', ln.code),
          el('span', 'tag ' + (ln.active_skus > 0 ? 'tag-api' : ''), `${ln.total_skus} SKU · Active ${ln.active_skus}`)
        );
        card.append(
          head,
          el('div', 'proj-sub', `站点：${(ln.marketplaces || []).join('/') || 'US'}` + (ln.sample_title ? ` · ${ln.sample_title}` : ''))
        );
        const btn = el('button', 'btn ' + (ln.already_registered ? '' : 'btn-solid'), ln.already_registered ? '已纳入工作流' : '发起优化工作流');
        btn.type = 'button';
        btn.disabled = Boolean(ln.already_registered);
        btn.addEventListener('click', () => {
          document.getElementById('launch-import-dialog')?.close();
          openLaunchProjectDialog({
            mode: 'optimize_existing',
            code: ln.code,
            name: ln.code,
            marketplace: (ln.marketplaces || [])[0] || 'US',
            linked_line: ln.code,
            init_workspace: true,
          });
        });
        card.append(btn);
        grid.append(card);
      }
      body.append(grid);
    }
  }

  function openLaunchImportDialog(defaultTab = 'folders') {
    launchState.launchImportTab = defaultTab;
    renderLaunchImportDialogBody();
    document.getElementById('launch-import-dialog')?.showModal();
  }

  async function initLaunchWorkspace(proj) {
    try {
      const res = await fetch(`../api/catalog/launch/projects/${encodeURIComponent(proj.code)}/init-workspace`, {
        method: 'POST',
        headers: { 'X-Portal-Control': '1' },
      });
      if (res.status === 401) { redirectToLogin(); return; }
      const body = await res.json().catch(() => ({}));
      if (!res.ok) {
        showToast(body.detail || '初始化目录失败');
        return;
      }
      const wbMsg = body.scaffold?.created_workbook ? `并生成 ${body.scaffold.workbook}` : '（已保留已有工作簿）';
      showToast(`已完成目录骨架检查与补建 ${wbMsg}`);
      await fetchLaunchProjects(true);
    } catch (err) {
      showToast('请求失败：' + (err.message || '网络异常'));
    }
  }

  async function archiveLaunchProject(proj) {
    const ok = window.confirm(
      `确认归档项目「${proj.code} · ${proj.name}」吗？\n\n归档仅会将该项目从当前工作台列表中隐藏（用于已完成或暂缓的项目），历史验收与多轮记录会保留在数据库，不会删除 Dropbox 本地目录或任何文件。`
    );
    if (!ok) return;
    try {
      const res = await fetch(`../api/catalog/launch/projects/${encodeURIComponent(proj.code)}`, {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json', 'X-Portal-Control': '1' },
        body: JSON.stringify({ archived: true }),
      });
      if (res.status === 401) { redirectToLogin(); return; }
      const body = await res.json().catch(() => ({}));
      if (!res.ok) {
        showToast(body.detail || '归档失败');
        return;
      }
      showToast(`已归档项目 ${proj.code}（本地目录与历史记录均已保留）`);
      launchState.launchSelectedCode = '';
      launchState.launchSelectedStepId = '';
      await fetchLaunchProjects(true);
    } catch (err) {
      showToast('归档失败：' + (err.message || '网络异常'));
    }
  }

  async function saveLaunchStep(proj, step, opts = {}) {
    if (launchState.launchSavingStep) return;
    launchState.launchSavingStep = true;
    const formEl = document.getElementById('launch-step-gate-form');
    const checked = formEl
      ? Array.from(formEl.querySelectorAll('input[name="chk_item"]:checked')).map((cb) => cb.value)
      : (step.checked_items || []);
    const inputVersion = formEl?.elements?.input_version?.value?.trim() ?? (step.input_version || '');
    const outputSummary = formEl?.elements?.output_summary?.value?.trim() ?? (step.output_summary || '');
    const decisionNote = formEl?.elements?.decision_note?.value?.trim() ?? (step.decision_note || '');
    const pendingItems = formEl?.elements?.pending_items?.value?.trim() ?? (step.pending_items || '');
    const advance = Boolean(opts.advance);
    const status = opts.status || (advance ? 'approved' : (step.status === 'pending' ? 'in_progress' : step.status));

    try {
      const res = await fetch(
        `../api/catalog/launch/projects/${encodeURIComponent(proj.code)}/steps/${encodeURIComponent(step.id)}`,
        {
          method: 'PUT',
          headers: { 'Content-Type': 'application/json', 'X-Portal-Control': '1' },
          body: JSON.stringify({
            status,
            checked_items: checked,
            input_version: inputVersion,
            output_summary: outputSummary,
            decision_note: decisionNote,
            pending_items: pendingItems,
            advance,
          }),
        }
      );
      if (res.status === 401) { redirectToLogin(); return; }
      const body = await res.json().catch(() => ({}));
      if (!res.ok) {
        showToast(body.detail || '保存步骤失败');
        return;
      }
      if (advance && body.current_step_id) {
        launchState.launchSelectedStepId = body.current_step_id;
        showToast(`${step.code} 已验收通过，已推进至下一步`);
      } else {
        showToast(`已保存 ${step.code} 进度`);
      }
      await fetchLaunchProjects(false);
    } catch (err) {
      showToast('保存失败：' + (err.message || '网络异常'));
    } finally {
      launchState.launchSavingStep = false;
    }
  }

  async function sendLaunchStepChat(proj, step, mode) {
    const draftKey = `${proj.code}::${step.id}`;
    const ta = document.getElementById('launch-chat-input');
    const content = (ta?.value || '').trim();
    if (!content) {
      showToast('请输入对话内容、修改意见或候选版本文案');
      return;
    }
    if (launchState.launchChatSending) return;
    launchState.launchChatSending = true;
    launchState.launchChatDrafts.set(draftKey, content);
    host.rerenderIfActive('launch');

    try {
      const res = await fetch(
        `../api/catalog/launch/projects/${encodeURIComponent(proj.code)}/steps/${encodeURIComponent(step.id)}/chat`,
        {
          method: 'POST',
          headers: { 'Content-Type': 'application/json', 'X-Portal-Control': '1' },
          body: JSON.stringify({ content, mode }),
        }
      );
      if (res.status === 401) { redirectToLogin(); return; }
      const body = await res.json().catch(() => ({}));
      if (!res.ok) {
        showToast(body.detail || '发送失败');
        return;
      }
      launchState.launchChatDrafts.delete(draftKey);
      if (body.llm_error) {
        showToast('AI 接口返回异常（已保留您的输入）：' + body.llm_error);
      } else if (mode === 'ai' && !body.llm_configured) {
        showToast('已记录意见；未配置网页 LLM，可复制下方带上下文提示词到外部 AI 后录入候选版');
      } else if (mode === 'assistant_draft') {
        showToast(`已录入候选版本 ${body.assistant_message?.version_label || ''}`);
      } else {
        showToast('已更新多轮打磨记录');
      }
      await fetchLaunchProjects(false);
    } catch (err) {
      showToast('请求失败：' + (err.message || '网络异常'));
    } finally {
      launchState.launchChatSending = false;
      if (host.isActiveView('launch')) host.rerenderIfActive('launch');
    }
  }

  async function finalizeLaunchVersion(proj, step, msgId) {
    try {
      const res = await fetch(
        `../api/catalog/launch/projects/${encodeURIComponent(proj.code)}/steps/${encodeURIComponent(step.id)}/messages/${encodeURIComponent(msgId)}/finalize`,
        {
          method: 'POST',
          headers: { 'X-Portal-Control': '1' },
        }
      );
      if (res.status === 401) { redirectToLogin(); return; }
      const body = await res.json().catch(() => ({}));
      if (!res.ok) {
        showToast(body.detail || '设为最终定稿失败');
        return;
      }
      showToast(`已将 ${body.message?.version_label || '该版本'} 设为最终定稿并同步到本步产出`);
      await fetchLaunchProjects(false);
    } catch (err) {
      showToast('请求失败：' + (err.message || '网络异常'));
    }
  }

  function copyStepPrompt(proj, step) {
    const msgs = (step.messages || []).slice(-6).map((m) => {
      const tag = m.role === 'assistant' ? `[候选版 ${m.version_label || ''}${m.is_final ? ' · 最终定稿' : ''}]` : '[用户意见]';
      return `${tag} ${m.content}`;
    });
    const lines = [
      `【工作流项目】${proj.code} · ${proj.name}（模式：${proj.mode === 'optimize_existing' ? '现有商品优化' : '新品上新'}）`,
      `【立项信息】品牌 ${proj.brand} | 站点 ${proj.marketplace} | 语言 ${proj.language} | 履约 ${proj.fulfillment} | 类目 ${proj.category || '待定'} | 变体 ${proj.variation_theme || '待定'}`,
      `【本地目录与运营表】${launchState.launch?.root || ''}\\${proj.folder} | 运营表：${proj.workbook || '未建'}`,
      `【当前步骤】${step.code} · ${step.title}`,
      `【核心任务】${step.prompt_focus || step.handoff}`,
      `【当前自动核验】${step.evidence || '暂无'}`,
      (step.gaps || []).length ? `【待补缺口】${step.gaps.join('；')}` : '',
      (step.recommended_skills || []).length ? `【建议 Skill】${step.recommended_skills.join(', ')}` : '',
      msgs.length ? `【历史多轮沟通记录】\n${msgs.join('\n')}` : '',
      '请基于以上事实与《新品上新工作流》，输出本步下一版可执行方案/文案/结构建议。',
    ].filter(Boolean);
    const text = lines.join('\n');
    if (navigator.clipboard?.writeText) {
      navigator.clipboard.writeText(text).then(
        () => showToast(`已复制 ${step.code} 上下文提示词，可粘贴到外部 AI 继续多轮打磨`),
        () => showToast('复制失败，请检查浏览器剪贴板权限')
      );
    } else {
      showToast('当前环境不支持自动复制');
    }
  }

  function buildLaunchRoadmapSection(stepsOrDefs, selectedProject) {
    const sec = el('section', 'launch-roadmap-card');
    const head = el('div', 'launch-head-top');
    head.style.marginBottom = '0';
    const titleWrap = el('div');
    titleWrap.append(
      el('div', 'section-title', selectedProject ? `${selectedProject.code} · Step 1–8 全流程全景图` : 'Amazon 新品上新 / 商品优化全流程（4 个阶段 · 共 9 步）'),
      el('div', 'proj-sub', selectedProject
        ? '点击任意步骤卡片可直接跳转办理；绿色=已验收，橙色=进行中，红色=待修订'
        : '从资料准备、市场调研、多轮打磨文案，到亚马逊/领星建品与副图高级 A+ 上线，按步推进即可')
    );
    head.append(titleWrap);
    if (selectedProject) {
      const closeBtn = el('button', 'btn', '收起总览');
      closeBtn.type = 'button';
      closeBtn.addEventListener('click', () => {
        launchState.launchShowOverviewMap = false;
        host.rerenderIfActive('launch');
      });
      head.append(closeBtn);
    }
    sec.append(head);

    const phases = [
      { id: 'phase1', num: '1', name: '一、准备与市场调研' },
      { id: 'phase2', num: '2', name: '二、定价与文案打磨' },
      { id: 'phase3', num: '3', name: '三、平台与 ERP 建品' },
      { id: 'phase4', num: '4', name: '四、视觉包装与上线' },
    ];
    const grid = el('div', 'launch-phase-grid');
    for (const ph of phases) {
      const col = el('div', 'launch-phase-col');
      const pHead = el('div', 'launch-phase-head');
      pHead.append(el('span', 'launch-phase-num', ph.num), el('span', '', ph.name.replace(/^[一二三四]、/, '')));
      col.append(pHead);

      const items = (stepsOrDefs || []).filter((s) => (s.phase_id || 'phase1') === ph.id);
      for (const st of items) {
        const isProj = Boolean(selectedProject);
        const stStatus = isProj ? (st.status || 'pending') : 'pending';
        const isCur = isProj && st.id === launchState.launchSelectedStepId;
        const card = el(
          isProj ? 'button' : 'div',
          `launch-roadmap-step is-${stStatus}${isProj ? ' is-clickable' : ''}${isCur ? ' is-active' : ''}`
        );
        if (isProj) {
          card.type = 'button';
          card.addEventListener('click', () => {
            launchState.launchSelectedStepId = st.id;
            launchState.launchShowOverviewMap = false;
            host.rerenderIfActive('launch');
          });
        }
        const top = el('div', 'launch-step-head');
        top.append(el('span', 'launch-step-code', st.code), el('span', 'launch-step-title', st.short_title || st.title));
        if (st.iterative) {
          top.append(el('span', 'tag tag-mcp', '多轮打磨'));
        }
        if (isProj) {
          const stCls = stStatus === 'approved' ? 'tag-api' : stStatus === 'needs_revision' ? 'tag-danger' : stStatus === 'in_progress' ? 'tag-warn' : '';
          const stTxt = stStatus === 'approved' ? '已验收' : stStatus === 'needs_revision' ? '待修订' : stStatus === 'in_progress' ? '进行中' : '待启动';
          top.append(el('span', 'tag ' + stCls, stTxt));
        }
        card.append(top);
        if (st.plain_goal) card.append(el('div', 'launch-roadmap-goal', st.plain_goal));
        const ioLine = [
          st.inputs_needed ? `准备：${st.inputs_needed}` : '',
          st.handoff ? `产出：${st.handoff}` : '',
        ].filter(Boolean).join(' ｜ ');
        if (ioLine) card.append(el('div', 'launch-roadmap-io', ioLine));
        col.append(card);
      }
      grid.append(col);
    }
    sec.append(grid);
    return sec;
  }

  function formatStepCellValue(rawVal) {
    const s = String(rawVal ?? '').trim();
    if (!s || ['#VALUE!', '#REF!', '#N/A', '#DIV/0!', 'None', 'nan'].includes(s)) return '';
    if (/^-?\d+\.\d{4,}$/.test(s)) {
      const n = Number(s);
      if (Number.isFinite(n)) return String(Number(n.toFixed(3)));
    }
    return s;
  }

  function copyPlainText(text, okMsg) {
    if (!text) return;
    if (navigator.clipboard?.writeText) {
      navigator.clipboard.writeText(text).then(
        () => showToast(okMsg || '已复制到剪贴板'),
        () => showToast('复制失败，请检查剪贴板权限')
      );
    }
  }

  function stripHtmlToReadable(htmlStr) {
    return String(htmlStr || '')
      .replace(/<br\s*\/?>/gi, '\n')
      .replace(/<\/(p|div|li|h[1-6])>/gi, '\n')
      .replace(/<li[^>]*>/gi, '• ')
      .replace(/<[^>]+>/g, '')
      .replace(/&nbsp;/g, ' ')
      .replace(/&amp;/g, '&')
      .replace(/\n{3,}/g, '\n\n')
      .trim();
  }

  async function saveLaunchIntake(project, intake) {
    if (launchState.launchIntakeSaving) return;
    const draft = launchState.launchIntakeDrafts.get(project.code) || {};
    const values = {};
    for (const item of (intake.items || [])) {
      values[item.id] = Object.prototype.hasOwnProperty.call(draft, item.id) ? draft[item.id] : (item.value || '');
    }
    launchState.launchIntakeSaving = true;
    host.rerenderIfActive('launch');
    try {
      const res = await fetch(`../api/catalog/launch/projects/${encodeURIComponent(project.code)}/intake`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json', 'X-Portal-Control': '1' },
        body: JSON.stringify({ values }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || `保存失败 (${res.status})`);
      launchState.launchIntakeDrafts.delete(project.code);
      const ck = `${project.code}::step1`;
      const prev = launchState.launchStepContentCache.get(ck);
      if (prev && data.intake) {
        launchState.launchStepContentCache.set(ck, { ...prev, intake: data.intake });
      }
      showToast(`上新资料表已保存（必填 ${data.intake?.required_filled ?? 0}/${data.intake?.required_total ?? 0}）${data.synced_file ? ` · 已同步 ${data.synced_file}` : ''}`);
    } catch (err) {
      showToast(err.message || '保存失败');
    } finally {
      launchState.launchIntakeSaving = false;
      host.rerenderIfActive('launch');
    }
  }

  async function importLaunchIntakeExcel(project, file) {
    if (!file || launchState.launchIntakeSaving) return;
    launchState.launchIntakeSaving = true;
    host.rerenderIfActive('launch');
    try {
      const res = await fetch(`../api/catalog/launch/projects/${encodeURIComponent(project.code)}/intake/import`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/octet-stream', 'X-Portal-Control': '1' },
        body: file,
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || `导入失败 (${res.status})`);
      launchState.launchIntakeDrafts.delete(project.code);
      const ck = `${project.code}::step1`;
      const prev = launchState.launchStepContentCache.get(ck);
      if (prev && data.intake) {
        launchState.launchStepContentCache.set(ck, { ...prev, intake: data.intake });
      }
      showToast(`已导入 ${data.imported_count ?? 0} 项资料${data.synced_file ? ` · 已同步 ${data.synced_file}` : ''}`);
    } catch (err) {
      showToast(err.message || '导入失败');
    } finally {
      launchState.launchIntakeSaving = false;
      host.rerenderIfActive('launch');
    }
  }

  async function saveLaunchSkuRows(project) {
    if (launchState.launchSkuSaving) return;
    const rows = launchState.launchSkuDrafts.get(project.code) || [];
    launchState.launchSkuSaving = true;
    host.rerenderIfActive('launch');
    try {
      const res = await fetch(`../api/catalog/launch/projects/${encodeURIComponent(project.code)}/skus`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json', 'X-Portal-Control': '1' },
        body: JSON.stringify({ rows }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || `保存 SKU 失败 (${res.status})`);
      launchState.launchSkuDrafts.delete(project.code);
      launchState.launchSkuEditMode = false;
      launchState.launchSkuBatchOpen = false;
      if (data.step1) {
        launchState.launchStepContentCache.set(`${project.code}::step1`, data.step1);
      }
      showToast(`SKU 主表已保存（共 ${data.saved_rows ?? 0} 行 · ${data.workbook || ''}）`);
      fetchLaunchProjects(true);
    } catch (err) {
      showToast(err.message || '保存 SKU 失败');
    } finally {
      launchState.launchSkuSaving = false;
      host.rerenderIfActive('launch');
    }
  }

  async function uploadLaunchWorkbook(project, file) {
    if (!file || launchState.launchWorkbookUploading) return;
    launchState.launchWorkbookUploading = true;
    host.rerenderIfActive('launch');
    try {
      const res = await fetch(`../api/catalog/launch/projects/${encodeURIComponent(project.code)}/upload/workbook`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/octet-stream', 'X-Portal-Control': '1' },
        body: file,
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || `上传运营表失败 (${res.status})`);
      launchState.launchSkuDrafts.delete(project.code);
      launchState.launchIntakeDrafts.delete(project.code);
      for (const k of [...launchState.launchStepContentCache.keys()]) {
        if (k.startsWith(`${project.code}::`)) launchState.launchStepContentCache.delete(k);
      }
      if (data.step1) {
        launchState.launchStepContentCache.set(`${project.code}::step1`, data.step1);
      }
      showToast(`运营表 ${data.workbook || ''} 已更新${data.backup_file ? `（旧版已备份至 ${data.backup_file}）` : ''}`);
      fetchLaunchProjects(true);
    } catch (err) {
      showToast(err.message || '上传运营表失败');
    } finally {
      launchState.launchWorkbookUploading = false;
      host.rerenderIfActive('launch');
    }
  }

  function _skuTableToRowObjects(skuTb) {
    if (!skuTb) return [];
    const headers = skuTb.headers || [];
    return (skuTb.rows || []).map((r) => {
      const obj = {};
      headers.forEach((h, i) => {
        obj[h] = formatStepCellValue(r[i]);
      });
      if (obj['产品展示尺寸in'] && !obj['包装尺寸in']) obj['包装尺寸in'] = obj['产品展示尺寸in'];
      return obj;
    });
  }

  function buildStep1SkuPanel(skuTb, project, canEdit) {
    const wrap = el('div', 'launch-copy-reader');
    const existingCount = skuTb?.total_rows ?? 0;
    const isEditing = canEdit && (launchState.launchSkuEditMode || existingCount === 0);

    if (isEditing && !launchState.launchSkuDrafts.has(project.code)) {
      launchState.launchSkuDrafts.set(project.code, _skuTableToRowObjects(skuTb));
      if (existingCount === 0) launchState.launchSkuBatchOpen = true;
    }

    const bar = el('div', 'launch-content-tabs');
    const leftBar = el('div', 'row-actions');
    if (!isEditing) {
      const fInput = el('input', 'ctrl-input');
      fInput.type = 'search';
      fInput.placeholder = '筛选 SKU 行…';
      fInput.value = launchState.launchContentFilter;
      fInput.addEventListener('input', () => {
        launchState.launchContentFilter = fInput.value;
        host.rerenderIfActive('launch');
      });
      leftBar.append(fInput);
      if (skuTb && (skuTb.headers || []).length > 10) {
        const colBtn = el('button', 'btn', launchState.launchContentCompactCols ? '显示全部列' : '仅看核心列');
        colBtn.type = 'button';
        colBtn.addEventListener('click', () => {
          launchState.launchContentCompactCols = !launchState.launchContentCompactCols;
          host.rerenderIfActive('launch');
        });
        leftBar.append(colBtn);
      }
    } else {
      leftBar.append(el('span', 'tag tag-mcp', `在线编辑模式 · 当前 ${(launchState.launchSkuDrafts.get(project.code) || []).length} 行`));
    }
    bar.append(leftBar);

    const rightBar = el('div', 'row-actions');
    if (canEdit) {
      const upInp = document.createElement('input');
      upInp.type = 'file';
      upInp.accept = '.xlsx';
      upInp.style.display = 'none';
      upInp.addEventListener('change', () => {
        const f = upInp.files?.[0];
        upInp.value = '';
        if (f) uploadLaunchWorkbook(project, f);
      });
      const upBtn = el('button', 'btn', launchState.launchWorkbookUploading ? '上传中…' : '上传运营表 (.xlsx)');
      upBtn.type = 'button';
      upBtn.disabled = Boolean(launchState.launchWorkbookUploading);
      upBtn.addEventListener('click', () => upInp.click());
      rightBar.append(upInp, upBtn);

      if (isEditing) {
        const batchBtn = el('button', 'btn' + (launchState.launchSkuBatchOpen ? ' btn-solid' : ''), '批量生成变体 (颜色×尺寸)');
        batchBtn.type = 'button';
        batchBtn.addEventListener('click', () => {
          launchState.launchSkuBatchOpen = !launchState.launchSkuBatchOpen;
          host.rerenderIfActive('launch');
        });
        const addBtn = el('button', 'btn', '+ 新增一行');
        addBtn.type = 'button';
        addBtn.addEventListener('click', () => {
          const rows = launchState.launchSkuDrafts.get(project.code) || [];
          rows.push({ MSKU: `${project.code}-`, 品名: `${project.code} `, 颜色: '', 尺寸: '', 成本RMB: '', 备注: '' });
          launchState.launchSkuDrafts.set(project.code, rows);
          host.rerenderIfActive('launch');
        });
        rightBar.append(batchBtn, addBtn);
        if ((launchState.launchSkuDrafts.get(project.code) || []).length > 1) {
          const fillAllBtn = el('button', 'btn', '首行参数填全部');
          fillAllBtn.type = 'button';
          fillAllBtn.title = '将第 1 行的重量、包装尺寸、成本、头程、售价与备注批量填充到下方全部行';
          fillAllBtn.addEventListener('click', () => {
            const rows = launchState.launchSkuDrafts.get(project.code) || [];
            if (rows.length < 2) return;
            const copyKeys = ['重量lb', '包装尺寸in', '成本RMB', '头程RMB', '售价', '备注'];
            for (let i = 1; i < rows.length; i++) {
              for (const k of copyKeys) rows[i][k] = rows[0][k] ?? '';
            }
            showToast(`已将第 1 行的规格/成本/售价填充至其余 ${rows.length - 1} 行`);
            host.rerenderIfActive('launch');
          });
          rightBar.append(fillAllBtn);
        }
        const saveBtn = el('button', 'btn btn-solid', launchState.launchSkuSaving ? '保存中…' : '保存 SKU 表');
        saveBtn.type = 'button';
        saveBtn.disabled = Boolean(launchState.launchSkuSaving);
        saveBtn.addEventListener('click', () => saveLaunchSkuRows(project));
        rightBar.append(saveBtn);
        if (existingCount > 0) {
          const cancelBtn = el('button', 'btn', '退出编辑');
          cancelBtn.type = 'button';
          cancelBtn.addEventListener('click', () => {
            launchState.launchSkuDrafts.delete(project.code);
            launchState.launchSkuEditMode = false;
            launchState.launchSkuBatchOpen = false;
            host.rerenderIfActive('launch');
          });
          rightBar.append(cancelBtn);
        }
      } else {
        const editBtn = el('button', 'btn btn-solid', '在线编辑 / 批量生成 SKU');
        editBtn.type = 'button';
        editBtn.addEventListener('click', () => {
          launchState.launchSkuEditMode = true;
          launchState.launchSkuDrafts.set(project.code, _skuTableToRowObjects(skuTb));
          host.rerenderIfActive('launch');
        });
        rightBar.append(editBtn);
      }
    }
    bar.append(rightBar);
    wrap.append(bar);

    if (isEditing && launchState.launchSkuBatchOpen) {
      const box = el('div', 'launch-sku-batch-box');
      box.append(el('div', 'launch-subhead', '批量生成变体组合（颜色 × 尺寸，自动按产品代号生成 MSKU 与品名，已存在 MSKU 自动跳过）'));
      const grid = el('div', 'launch-sku-batch-grid');

      const mkField = (lbl, ph, defVal = '') => {
        const f = el('label', 'form-field');
        f.append(el('span', '', lbl));
        const inp = document.createElement('input');
        inp.type = 'text';
        inp.placeholder = ph;
        inp.value = defVal;
        f.append(inp);
        grid.append(f);
        return inp;
      };
      const cInp = mkField('颜色列表（逗号/空格分隔）', '如 Black, Orange, Green, Purple');
      const sInp = mkField('尺寸列表（可留空）', '如 2.5FT, 5.0FT 或 S, M, L');
      const costInp = mkField('默认采购成本 RMB（选填）', '如 22.5');
      const noteInp = mkField('默认备注（选填）', '如 首批上架', '首批上架');
      box.append(grid);

      const genActs = el('div', 'row-actions');
      genActs.style.justifyContent = 'flex-start';
      const genBtn = el('button', 'btn btn-solid', '生成变体行并加入下方列表');
      genBtn.type = 'button';
      genBtn.addEventListener('click', () => {
        const splitVals = (txt) => String(txt || '').split(/[,，、;\n]+/).map((x) => x.trim()).filter(Boolean);
        const colors = splitVals(cInp.value);
        const sizes = splitVals(sInp.value);
        if (!colors.length && !sizes.length) {
          showToast('请至少填写颜色或尺寸列表');
          return;
        }
        const cList = colors.length ? colors : [''];
        const sList = sizes.length ? sizes : [''];
        const rows = launchState.launchSkuDrafts.get(project.code) || [];
        const existingMsku = new Set(rows.map((r) => String(r.MSKU || '').trim().toUpperCase()).filter(Boolean));
        let added = 0;
        for (const col of cList) {
          for (const sz of sList) {
            const parts = [project.code, col, sz].filter(Boolean);
            const msku = parts.join('-').replace(/\s+/g, '');
            if (existingMsku.has(msku.toUpperCase())) continue;
            existingMsku.add(msku.toUpperCase());
            rows.push({
              MSKU: msku,
              品名: parts.join(' '),
              颜色: col,
              尺寸: sz,
              成本RMB: costInp.value.trim(),
              备注: noteInp.value.trim(),
            });
            added += 1;
          }
        }
        launchState.launchSkuDrafts.set(project.code, rows);
        showToast(added ? `已生成 ${added} 行 SKU，确认后请点击「保存 SKU 表」` : '所选组合的 MSKU 均已存在');
        host.rerenderIfActive('launch');
      });
      genActs.append(genBtn);
      box.append(genActs);
      wrap.append(box);
    }

    if (isEditing) {
      const rows = launchState.launchSkuDrafts.get(project.code) || [];
      if (!rows.length) {
        wrap.append(el('div', 'empty-state', '当前 SKU 主表为空，可在上方输入颜色与尺寸一键批量生成，或点击「+ 新增一行」手动填写。'));
        return wrap;
      }
      const editCols = [
        ['MSKU', 'MSKU *', 140],
        ['品名', '品名', 150],
        ['颜色', '颜色', 95],
        ['尺寸', '尺寸', 85],
        ['重量lb', '重量lb', 72],
        ['包装尺寸in', '包装尺寸in', 100],
        ['成本RMB', '成本RMB', 78],
        ['头程RMB', '头程RMB', 78],
        ['售价', '售价($)', 75],
        ['备注', '备注', 120],
      ];
      const tWrap = el('div', 'launch-content-table-wrap');
      const tbl = el('table', 'launch-content-table');
      const thead = document.createElement('thead');
      const hr = document.createElement('tr');
      for (const [, lbl] of editCols) hr.append(el('th', '', lbl));
      hr.append(el('th', '', '操作'));
      thead.append(hr);
      tbl.append(thead);

      const tbody = document.createElement('tbody');
      rows.forEach((r, idx) => {
        const tr = document.createElement('tr');
        for (const [key, , minW] of editCols) {
          const td = document.createElement('td');
          const inp = document.createElement('input');
          inp.type = 'text';
          inp.className = 'launch-sku-cell-input';
          inp.style.minWidth = `${minW}px`;
          inp.value = r[key] ?? '';
          inp.addEventListener('input', () => {
            r[key] = inp.value;
          });
          td.append(inp);
          tr.append(td);
        }
        const tdAct = document.createElement('td');
        tdAct.className = 'cell-nowrap';
        const actWrap = el('div', 'launch-sku-row-actions');
        const dupBtn = el('button', 'btn', '复制');
        dupBtn.type = 'button';
        dupBtn.title = '复制本行并在下方新增一行相同内容';
        dupBtn.addEventListener('click', () => {
          rows.splice(idx + 1, 0, { ...r });
          launchState.launchSkuDrafts.set(project.code, rows);
          host.rerenderIfActive('launch');
        });
        actWrap.append(dupBtn);
        const delBtn = el('button', 'btn', '删除');
        delBtn.type = 'button';
        delBtn.addEventListener('click', () => {
          rows.splice(idx, 1);
          launchState.launchSkuDrafts.set(project.code, rows);
          host.rerenderIfActive('launch');
        });
        actWrap.append(delBtn);
        tdAct.append(actWrap);
        tr.append(tdAct);
        tbody.append(tr);
      });
      tbl.append(tbody);
      tWrap.append(tbl);
      wrap.append(tWrap);
      return wrap;
    }

    if (skuTb) {
      wrap.append(buildReadableStepTable(skuTb, project, launchState.launchContentCompactCols));
      if (skuTb.skipped_rows > 0) {
        wrap.append(el('div', 'proj-sub', `已自动过滤 SKU 表尾 ${skuTb.skipped_rows} 行非 SKU 备注内容；完整原表可点上方「下载运营表」。`));
      }
    } else {
      wrap.append(el('div', 'empty-state', '当前运营表暂未检测到 SKU 工作表'));
    }
    return wrap;
  }

  function buildStep1IntakePanel(intake, project, canEdit) {
    const wrap = el('div', 'launch-copy-reader');
    if (!intake || !(intake.items || []).length) {
      return el('div', 'empty-state', '暂无 Step 1 上新资料填写表定义');
    }
    if (!launchState.launchIntakeDrafts.has(project.code)) {
      launchState.launchIntakeDrafts.set(project.code, {});
    }
    const draft = launchState.launchIntakeDrafts.get(project.code);

    const topBar = el('div', 'launch-content-tabs');
    const metaTags = el('div', 'tags-cell');
    metaTags.append(
      el('span', `tag ${intake.required_filled >= intake.required_total ? 'tag-api' : 'tag-warn'}`, `必填 ${intake.required_filled}/${intake.required_total}`),
      el('span', 'tag', `总计 ${intake.filled_total}/${intake.total}`)
    );
    if (intake.source_file) {
      metaTags.append(el('span', 'tag tag-mcp', `底稿: ${intake.source_file}`));
    }
    topBar.append(metaTags);

    const acts = el('div', 'row-actions');
    const dlBtn = el('a', 'btn', '导出资料表 (.xlsx)');
    dlBtn.href = `../api/catalog/launch/projects/${encodeURIComponent(project.code)}/download/intake`;
    dlBtn.download = `step1_intake_${project.code}.xlsx`;
    acts.append(dlBtn);
    if (canEdit) {
      const fileInp = document.createElement('input');
      fileInp.type = 'file';
      fileInp.accept = '.xlsx';
      fileInp.style.display = 'none';
      fileInp.addEventListener('change', () => {
        const f = fileInp.files?.[0];
        fileInp.value = '';
        if (f) importLaunchIntakeExcel(project, f);
      });
      const impBtn = el('button', 'btn', '导入 Excel');
      impBtn.type = 'button';
      impBtn.disabled = Boolean(launchState.launchIntakeSaving);
      impBtn.addEventListener('click', () => fileInp.click());

      const saveBtn = el('button', 'btn btn-solid', launchState.launchIntakeSaving ? '保存中…' : '保存资料表');
      saveBtn.type = 'button';
      saveBtn.disabled = Boolean(launchState.launchIntakeSaving);
      saveBtn.addEventListener('click', () => saveLaunchIntake(project, intake));
      acts.append(fileInp, impBtn, saveBtn);
    }
    topBar.append(acts);
    wrap.append(topBar);

    const filterBar = el('div', 'launch-content-tabs');
    const fSeg = el('div', 'segmented');
    for (const [fId, fLbl] of [['all', `全部 (${intake.total})`], ['required', `仅必填 (${intake.required_total})`], ['empty', '仅看待填']]) {
      const b = el('button', 'seg-btn' + (launchState.launchIntakeFilter === fId ? ' active' : ''), fLbl);
      b.type = 'button';
      b.addEventListener('click', () => {
        launchState.launchIntakeFilter = fId;
        host.rerenderIfActive('launch');
      });
      fSeg.append(b);
    }
    filterBar.append(fSeg);

    const gWrap = el('div', 'tags-cell');
    const allG = el('button', 'preset-pill' + (!launchState.launchIntakeGroup ? ' active' : ''), '全部分类');
    allG.type = 'button';
    allG.addEventListener('click', () => {
      launchState.launchIntakeGroup = '';
      host.rerenderIfActive('launch');
    });
    gWrap.append(allG);
    for (const g of (intake.groups || [])) {
      const gb = el('button', 'preset-pill' + (launchState.launchIntakeGroup === g ? ' active' : ''), g);
      gb.type = 'button';
      gb.addEventListener('click', () => {
        launchState.launchIntakeGroup = launchState.launchIntakeGroup === g ? '' : g;
        host.rerenderIfActive('launch');
      });
      gWrap.append(gb);
    }
    filterBar.append(gWrap);
    wrap.append(filterBar);

    const items = (intake.items || []).filter((it) => {
      const curVal = Object.prototype.hasOwnProperty.call(draft, it.id) ? draft[it.id] : (it.value || '');
      if (launchState.launchIntakeFilter === 'required' && it.level !== '必填') return false;
      if (launchState.launchIntakeFilter === 'empty' && String(curVal).trim() !== '') return false;
      if (launchState.launchIntakeGroup && it.group !== launchState.launchIntakeGroup) return false;
      return true;
    });

    if (!items.length) {
      wrap.append(el('div', 'empty-state', '当前筛选条件下没有待展示的资料项'));
      return wrap;
    }

    const tWrap = el('div', 'launch-content-table-wrap');
    const tbl = el('table', 'launch-content-table launch-intake-table');
    const thead = document.createElement('thead');
    const hr = document.createElement('tr');
    for (const h of ['#', '类别', '资料项与口径', '用于', '填写内容']) hr.append(el('th', '', h));
    thead.append(hr);
    tbl.append(thead);

    const tbody = document.createElement('tbody');
    for (const it of items) {
      const tr = document.createElement('tr');
      const curVal = Object.prototype.hasOwnProperty.call(draft, it.id) ? draft[it.id] : (it.value || '');
      const lvlCls = it.level === '必填' ? 'tag-warn' : it.level === '条件必填' ? 'tag-mcp' : '';

      tr.append(
        el('td', 'cell-nowrap', String(it.seq)),
        el('td', 'cell-nowrap', it.group)
      );

      const tdLabel = el('td', 'cell-wide');
      const lTop = el('div', 'tags-cell');
      lTop.append(el('strong', '', it.label), el('span', `tag ${lvlCls}`, it.level));
      tdLabel.append(lTop);
      if (it.hint) tdLabel.append(el('div', 'proj-sub', it.hint));
      if (it.note) tdLabel.append(el('div', 'proj-sub', `核对提示：${it.note}`));
      tr.append(tdLabel);

      tr.append(el('td', 'cell-nowrap', it.used_in ? `Step ${it.used_in}` : '—'));

      const tdInput = el('td', 'cell-wide');
      const inp = document.createElement('textarea');
      inp.className = 'launch-intake-input';
      inp.rows = String(curVal).length > 55 ? 2 : 1;
      inp.value = curVal;
      inp.placeholder = it.level === '必填' ? '请填写（不知道写“不知道”，无写“无”）' : '选填 / 按条件填写';
      inp.readOnly = !canEdit;
      inp.addEventListener('input', () => {
        draft[it.id] = inp.value;
      });
      tdInput.append(inp);
      tr.append(tdInput);
      tbody.append(tr);
    }
    tbl.append(tbody);
    tWrap.append(tbl);
    wrap.append(tWrap);
    return wrap;
  }

  function buildStep8AplusViewer(aplus, project, files) {
    const wrap = el('div', 'launch-copy-reader');
    const stats = aplus.stats || {};
    const sfHost = STOREFRONT_HOSTS[project.marketplace || 'US'] || STOREFRONT_HOSTS.US;

    const summaryBar = el('div', 'launch-content-tabs');
    const sTags = el('div', 'tags-cell');
    sTags.append(
      el('span', 'tag tag-mcp', `模块 ${stats.modules ?? 0} 项`),
      el('span', 'tag', `PC 图 ${stats.pc_images ?? 0} 张 (1464×600/2×)`),
      el('span', 'tag', `Mobile 图 ${stats.mobile_images ?? 0} 张 (1200×900/2×)`),
      el('span', `tag ${(stats.alt_filled ?? 0) >= (stats.alt_total ?? 0) && (stats.alt_total ?? 0) > 0 ? 'tag-api' : 'tag-warn'}`,
        `Alt Text ${stats.alt_filled ?? 0}/${stats.alt_total ?? 0}`)
    );
    for (const asin of (aplus.asins || []).slice(0, 8)) {
      const a = el('a', 'asin-link', asin);
      a.href = sfHost + encodeURIComponent(asin);
      a.target = '_blank';
      a.rel = 'noopener';
      sTags.append(a);
    }
    if ((aplus.asins || []).length > 8) {
      sTags.append(el('span', 'proj-sub', `+${aplus.asins.length - 8} ASIN`));
    }
    summaryBar.append(sTags);

    const sActs = el('div', 'row-actions');
    const mZip = el('a', 'btn', '打包下载 A+ 图片 (ZIP)');
    mZip.href = `../api/catalog/launch/projects/${encodeURIComponent(project.code)}/export?scope=media&group=aplus`;
    mZip.download = `${project.code}_media_aplus.zip`;
    sActs.append(mZip);
    for (const f of (files || [])) {
      const a = el('a', 'btn', `↓ ${f.name}`);
      a.href = `../api/catalog/launch/projects/${encodeURIComponent(project.code)}/download/artifact?kind=${encodeURIComponent(f.kind)}&name=${encodeURIComponent(f.name)}`;
      a.download = f.name;
      sActs.append(a);
    }
    summaryBar.append(sActs);
    wrap.append(summaryBar);

    const viewBar = el('div', 'launch-content-tabs');
    const vSeg = el('div', 'segmented');
    for (const [vId, vLbl] of [
      ['modules', '按模块双端对照'],
      ['desktop', '桌面端瀑布流'],
      ['mobile', '移动端竖屏预览'],
      ['manifest', '上传清单 & 问答'],
    ]) {
      const b = el('button', 'seg-btn' + (launchState.launchAplusView === vId ? ' active' : ''), vLbl);
      b.type = 'button';
      b.addEventListener('click', () => {
        launchState.launchAplusView = vId;
        host.rerenderIfActive('launch');
      });
      vSeg.append(b);
    }
    viewBar.append(vSeg);

    const htmlBtn = el('a', 'btn btn-solid', 'HTML 预览 ↗');
    htmlBtn.href = `../api/catalog/launch/projects/${encodeURIComponent(project.code)}/aplus-preview/`;
    htmlBtn.target = '_blank';
    htmlBtn.rel = 'noopener';
    htmlBtn.title = aplus.has_html_preview ? '在新标签页打开 双端预览.html' : '在新标签页打开 A+ 双端 HTML 预览';
    viewBar.append(htmlBtn);

    wrap.append(viewBar);

    const modules = aplus.modules || [];
    const mediaUrl = (rel) => `../api/catalog/launch/projects/${encodeURIComponent(project.code)}/media?path=${encodeURIComponent(rel)}`;

    if (launchState.launchAplusView === 'modules') {
      if (!modules.length) {
        wrap.append(el('div', 'empty-state', '暂未识别到成对的 M1–M7 模块图'));
      } else {
        const list = el('div', 'launch-aplus-module-list');
        for (const mod of modules) {
          const card = el('div', 'launch-aplus-module-card');
          const mHead = el('div', 'launch-comp-head');
          const mLeft = el('div', 'tags-cell');
          mLeft.append(
            el('span', 'launch-step-code', mod.code || `M${mod.order}`),
            el('strong', '', mod.title || mod.code || 'A+ 模块'),
            el('span', 'tag', mod.type || 'Module')
          );
          if (mod.carousel_tab) mLeft.append(el('span', 'tag tag-mcp', mod.carousel_tab));
          if (mod.demo_color) mLeft.append(el('span', 'tag', `演示: ${mod.demo_color}`));
          mHead.append(mLeft);
          card.append(mHead);

          if (mod.pc_rel_path || mod.phone_rel_path) {
            const pair = el('div', 'launch-aplus-pair');

            const pcBox = el('div', 'launch-aplus-side');
            pcBox.append(el('div', 'proj-sub', `桌面端 PC · ${mod.pc_name || '未匹配'}`));
            if (mod.pc_rel_path) {
              const pcBtn = el('button', 'launch-aplus-frame launch-aplus-frame-pc');
              pcBtn.type = 'button';
              const pcImg = el('img');
              pcImg.src = mediaUrl(mod.pc_rel_path);
              pcImg.alt = mod.alt_text || mod.pc_name || mod.code;
              pcImg.loading = 'lazy';
              pcBtn.append(pcImg);
              pcBtn.addEventListener('click', () => openLaunchImageLightbox(`${project.code} · ${mod.pc_rel_path}`, mediaUrl(mod.pc_rel_path), `${mediaUrl(mod.pc_rel_path)}&download=true`));
              pcBox.append(pcBtn);
            } else {
              pcBox.append(el('div', 'empty-state', '缺 PC 图'));
            }

            const phBox = el('div', 'launch-aplus-side');
            phBox.append(el('div', 'proj-sub', `移动端 Mobile · ${mod.phone_name || '未匹配'}`));
            if (mod.phone_rel_path) {
              const phBtn = el('button', 'launch-aplus-frame launch-aplus-frame-phone');
              phBtn.type = 'button';
              const phImg = el('img');
              phImg.src = mediaUrl(mod.phone_rel_path);
              phImg.alt = mod.alt_text || mod.phone_name || mod.code;
              phImg.loading = 'lazy';
              phBtn.append(phImg);
              phBtn.addEventListener('click', () => openLaunchImageLightbox(`${project.code} · ${mod.phone_rel_path}`, mediaUrl(mod.phone_rel_path), `${mediaUrl(mod.phone_rel_path)}&download=true`));
              phBox.append(phBtn);
            } else {
              phBox.append(el('div', 'empty-state', '缺 Mobile 图'));
            }

            pair.append(pcBox, phBox);
            card.append(pair);

            const altBar = el('div', 'launch-aplus-alt');
            const altLen = (mod.alt_text || '').length;
            const altLeft = el('div', 'tags-cell');
            altLeft.append(
              el('span', 'tag', 'Alt Text'),
              el('span', `tag ${altLen > 0 && altLen <= 100 ? 'tag-api' : 'tag-warn'}`, `${altLen} / 100`),
              el('span', '', mod.alt_text || '（待补充 Alt Text）')
            );
            altBar.append(altLeft);
            if (mod.alt_text) {
              const cp = el('button', 'btn', '复制 Alt');
              cp.type = 'button';
              cp.addEventListener('click', () => copyPlainText(mod.alt_text, `已复制 ${mod.code} Alt Text`));
              altBar.append(cp);
            }
            card.append(altBar);
          } else {
            const qaHint = el('div', 'launch-aplus-alt');
            qaHint.append(el('span', 'proj-sub', mod.alt_text || '非图片模块（如原生 Q&A），可在「上传清单 & 问答」查看完整内容'));
            const swBtn = el('button', 'btn', '查看问答内容');
            swBtn.type = 'button';
            swBtn.addEventListener('click', () => {
              launchState.launchAplusView = 'manifest';
              host.rerenderIfActive('launch');
            });
            qaHint.append(swBtn);
            card.append(qaHint);
          }
          list.append(card);
        }
        wrap.append(list);
      }
    } else if (launchState.launchAplusView === 'desktop') {
      const pcMods = modules.filter((m) => m.pc_rel_path);
      if (aplus.desktop_waterfall) {
        const wfBar = el('div', 'row-actions');
        wfBar.style.justifyContent = 'flex-start';
        const wfBtn = el('button', 'btn', '查看整页合成预览图 (_preview_desktop_waterfall)');
        wfBtn.type = 'button';
        wfBtn.addEventListener('click', () => openLaunchImageLightbox(`${project.code} · 桌面端瀑布流`, mediaUrl(aplus.desktop_waterfall), `${mediaUrl(aplus.desktop_waterfall)}&download=true`));
        wfBar.append(wfBtn);
        wrap.append(wfBar);
      }
      if (!pcMods.length) {
        wrap.append(el('div', 'empty-state', '暂无桌面端 PC 模块图'));
      } else {
        const wf = el('div', 'launch-aplus-waterfall');
        for (const m of pcMods) {
          const im = document.createElement('img');
          im.src = mediaUrl(m.pc_rel_path);
          im.alt = m.alt_text || m.pc_name;
          im.title = `${m.code} · ${m.pc_name}`;
          im.loading = 'lazy';
          im.addEventListener('click', () => openLaunchImageLightbox(`${project.code} · ${m.pc_rel_path}`, mediaUrl(m.pc_rel_path), `${mediaUrl(m.pc_rel_path)}&download=true`));
          wf.append(im);
        }
        wrap.append(wf);
      }
    } else if (launchState.launchAplusView === 'mobile') {
      const phMods = modules.filter((m) => m.phone_rel_path);
      if (aplus.mobile_grid) {
        const mgBar = el('div', 'row-actions');
        mgBar.style.justifyContent = 'flex-start';
        const mgBtn = el('button', 'btn', '查看移动端总览网格 (_preview_mobile_grid)');
        mgBtn.type = 'button';
        mgBtn.addEventListener('click', () => openLaunchImageLightbox(`${project.code} · 移动端总览`, mediaUrl(aplus.mobile_grid), `${mediaUrl(aplus.mobile_grid)}&download=true`));
        mgBar.append(mgBtn);
        wrap.append(mgBar);
      }
      if (!phMods.length) {
        wrap.append(el('div', 'empty-state', '暂无移动端 Mobile 模块图'));
      } else {
        const phone = el('div', 'launch-aplus-mobile-phone');
        for (const m of phMods) {
          const im = document.createElement('img');
          im.src = mediaUrl(m.phone_rel_path);
          im.alt = m.alt_text || m.phone_name;
          im.title = `${m.code} · ${m.phone_name}`;
          im.loading = 'lazy';
          im.addEventListener('click', () => openLaunchImageLightbox(`${project.code} · ${m.phone_rel_path}`, mediaUrl(m.phone_rel_path), `${mediaUrl(m.phone_rel_path)}&download=true`));
          phone.append(im);
        }
        wrap.append(phone);
      }
    } else {
      if (aplus.manifest_table) {
        wrap.append(el('div', 'launch-subhead', `上传清单 (${aplus.manifest_table.total_rows} 行)`));
        wrap.append(buildReadableStepTable(aplus.manifest_table, project, false));
      }
      if (aplus.qa_markdown) {
        const qaHead = el('div', 'launch-subhead');
        qaHead.append(el('span', '', '模块与问答 (模块与问答.md)'));
        const cpQa = el('button', 'btn', '复制全文');
        cpQa.type = 'button';
        cpQa.addEventListener('click', () => copyPlainText(aplus.qa_markdown, '已复制模块与问答'));
        qaHead.append(cpQa);
        wrap.append(qaHead, el('pre', 'launch-copy-st launch-aplus-qa-pre', aplus.qa_markdown));
      }
      if (!aplus.manifest_table && !aplus.qa_markdown) {
        wrap.append(el('div', 'empty-state', '当前 A+ 目录未检测到「上传清单.csv」或「模块与问答.md」'));
      }
    }

    if ((aplus.unmatched_media || []).length) {
      wrap.append(el('div', 'launch-subhead', `其他 A+ 图片 (${aplus.unmatched_media.length} 张)`));
      const strip = el('div', 'launch-media-strip');
      for (const imgItem of aplus.unmatched_media.slice(0, 24)) {
        const u = mediaUrl(imgItem.rel_path);
        const tBtn = el('button', 'launch-thumb-card');
        tBtn.type = 'button';
        const imgEl = el('img', 'launch-thumb-img');
        imgEl.src = u;
        imgEl.alt = imgItem.name;
        imgEl.loading = 'lazy';
        tBtn.append(imgEl, el('div', 'launch-thumb-cap', imgItem.name));
        tBtn.addEventListener('click', () => openLaunchImageLightbox(`${project.code} · ${imgItem.rel_path}`, u, `${u}&download=true`));
        strip.append(tBtn);
      }
      wrap.append(strip);
    }

    return wrap;
  }

  function buildStep5CopyReader(tables, project) {
    const wrap = el('div', 'launch-copy-reader');
    const byKey = new Map();
    const order = [];

    const ensureEntry = (rowObj, idx) => {
      const msku = rowObj['MSKU'] || `ROW-${idx + 1}`;
      if (!byKey.has(msku)) {
        const ent = {
          msku,
          asin: rowObj['ASIN'] || '',
          name: rowObj['品名'] || '',
          color: rowObj['颜色'] || '',
          size: rowObj['尺寸'] || rowObj['尺码'] || '',
          title: '',
          highlights: '',
          bullets: [],
          desc: '',
          st: '',
        };
        byKey.set(msku, ent);
        order.push(ent);
      }
      const ent = byKey.get(msku);
      if (!ent.asin && rowObj['ASIN']) ent.asin = rowObj['ASIN'];
      if (!ent.color && rowObj['颜色']) ent.color = rowObj['颜色'];
      if (!ent.size && (rowObj['尺寸'] || rowObj['尺码'])) ent.size = rowObj['尺寸'] || rowObj['尺码'];
      return ent;
    };

    for (const tb of (tables || [])) {
      const headers = tb.headers || [];
      (tb.rows || []).forEach((row, rIdx) => {
        const obj = {};
        headers.forEach((h, i) => { obj[h] = formatStepCellValue(row[i]); });
        const ent = ensureEntry(obj, rIdx);
        for (const [k, v] of Object.entries(obj)) {
          if (!v) continue;
          const kl = k.toLowerCase();
          if ((k === '标题' || k === '标题(EN)' || (k.includes('标题') && !k.includes('字符') && !k.includes('CN'))) && !ent.title) {
            ent.title = v;
          } else if ((k === '亮点' || k.includes('Highlights(EN)') || (kl.includes('highlight') && !k.includes('字符') && !k.includes('CN'))) && !ent.highlights) {
            ent.highlights = v;
          } else if (/^(BP|五点)\s*[1-5]$/i.test(k)) {
            const bIdx = Number(k.replace(/\D+/g, '')) - 1;
            if (bIdx >= 0 && bIdx < 5) ent.bullets[bIdx] = v;
          } else if (k.includes('长描述') && !k.includes('字符') && !k.includes('CN') && !ent.desc) {
            ent.desc = v;
          } else if ((k === 'ST' || k.startsWith('Search Terms')) && !k.includes('字节') && !ent.st) {
            ent.st = v;
          }
        }
      });
    }

    if (!order.length) return el('div', 'empty-state', '暂未在运营表中检测到文案行');

    const selectedMsku = launchState.launchCopySelectedMsku && byKey.has(launchState.launchCopySelectedMsku)
      ? launchState.launchCopySelectedMsku
      : order[0].msku;
    const cur = byKey.get(selectedMsku) || order[0];

    const mskuBar = el('div', 'launch-msku-bar');
    mskuBar.append(el('span', 'proj-sub', `选择变体 (${order.length})：`));
    for (const ent of order) {
      const lbl = [ent.msku, ent.color, ent.size].filter(Boolean).join(' · ');
      const btn = el('button', 'preset-pill' + (ent.msku === cur.msku ? ' active' : ''), lbl);
      btn.type = 'button';
      btn.addEventListener('click', () => {
        launchState.launchCopySelectedMsku = ent.msku;
        host.rerenderIfActive('launch');
      });
      mskuBar.append(btn);
    }
    wrap.append(mskuBar);

    const sfHost = STOREFRONT_HOSTS[project.marketplace || 'US'] || STOREFRONT_HOSTS.US;
    const addCopyBlock = (label, textVal, opts = {}) => {
      const blk = el('div', 'launch-copy-block');
      const head = el('div', 'launch-copy-block-head');
      const left = el('div', 'tags-cell');
      left.append(el('span', '', label));
      if (opts.badge) left.append(el('span', 'tag', opts.badge));
      if (cur.asin && opts.showAsin) {
        const a = el('a', 'asin-link', cur.asin);
        a.href = sfHost + encodeURIComponent(cur.asin);
        a.target = '_blank';
        a.rel = 'noopener';
        left.append(a);
      }
      head.append(left);
      if (textVal) {
        const cp = el('button', 'btn', '复制');
        cp.type = 'button';
        cp.addEventListener('click', () => copyPlainText(textVal, `已复制 ${label}`));
        head.append(cp);
      }
      blk.append(head);
      if (opts.contentNode) blk.append(opts.contentNode);
      else blk.append(el('div', opts.cls || 'launch-copy-st', textVal || '—（暂未填写）'));
      wrap.append(blk);
    };

    addCopyBlock('商品标题 (Title)', cur.title, {
      cls: 'launch-copy-title-text',
      badge: cur.title ? `${cur.title.length} 字符` : '',
      showAsin: true,
    });
    if (cur.highlights) {
      addCopyBlock('Item Highlights', cur.highlights, { badge: `${cur.highlights.length} 字符` });
    }

    const bList = el('div', 'launch-bullet-list');
    let hasBullets = false;
    for (let i = 0; i < 5; i++) {
      const bTxt = cur.bullets[i] || '';
      if (bTxt) hasBullets = true;
      const bCard = el('div', 'launch-bullet-card');
      bCard.append(el('span', 'tag tag-mcp', `0${i + 1}`));
      const bBody = el('div');
      const sepMatch = bTxt.match(/^([^:—\-]{3,45}[:：—-])\s*(.*)$/s);
      if (sepMatch) {
        const strong = document.createElement('strong');
        strong.textContent = sepMatch[1] + ' ';
        bBody.append(strong, document.createTextNode(sepMatch[2]));
      } else {
        bBody.textContent = bTxt || '—';
      }
      bCard.append(bBody);
      bList.append(bCard);
    }
    addCopyBlock('五点卖点 (Bullet Points)', hasBullets ? cur.bullets.filter(Boolean).join('\n') : '', {
      contentNode: bList,
      badge: `${cur.bullets.filter(Boolean).length} / 5 条`,
    });

    const readableDesc = stripHtmlToReadable(cur.desc);
    addCopyBlock('产品长描述 (Product Description)', readableDesc, {
      badge: cur.desc ? `${cur.desc.length} HTML字符` : '',
    });

    const stBytes = cur.st ? new Blob([cur.st]).size : 0;
    addCopyBlock('后台搜索词 (Search Terms)', cur.st, {
      badge: cur.st ? `${stBytes} bytes` : '',
    });

    return wrap;
  }

  function buildStep2CompetitorCards(table, project) {
    const wrap = el('div', 'launch-copy-reader');
    const headers = table.headers || [];
    const items = (table.rows || []).map((row) => {
      const obj = {};
      headers.forEach((h, i) => { obj[h] = formatStepCellValue(row[i]); });
      return obj;
    });
    if (!items.length) return el('div', 'empty-state', '暂无竞品数据');

    const tiers = [...new Set(items.map((x) => x['竞品分层']).filter(Boolean))];
    const ctrlBar = el('div', 'launch-content-tabs');
    const seg = el('div', 'segmented');
    for (const t of ['', ...tiers]) {
      const btn = el('button', 'seg-btn' + (launchState.launchCompTierFilter === t ? ' active' : ''), t || `全部 (${items.length})`);
      btn.type = 'button';
      btn.addEventListener('click', () => {
        launchState.launchCompTierFilter = t;
        host.rerenderIfActive('launch');
      });
      seg.append(btn);
    }
    ctrlBar.append(seg);

    const fInput = el('input', 'ctrl-input');
    fInput.type = 'search';
    fInput.placeholder = '搜 ASIN / 品牌 / 卖点…';
    fInput.value = launchState.launchContentFilter;
    fInput.addEventListener('input', () => {
      launchState.launchContentFilter = fInput.value;
      host.rerenderIfActive('launch');
    });
    ctrlBar.append(fInput);
    wrap.append(ctrlBar);

    const qStr = (launchState.launchContentFilter || '').trim().toLowerCase();
    const filtered = items.filter((it) => {
      if (launchState.launchCompTierFilter && it['竞品分层'] !== launchState.launchCompTierFilter) return false;
      if (!qStr) return true;
      return Object.values(it).some((v) => String(v).toLowerCase().includes(qStr));
    });

    if (!filtered.length) {
      wrap.append(el('div', 'empty-state', '无匹配竞品'));
      return wrap;
    }

    const sfHost = STOREFRONT_HOSTS[project.marketplace || 'US'] || STOREFRONT_HOSTS.US;
    const grid = el('div', 'launch-comp-grid');
    for (const it of filtered) {
      const card = el('div', 'launch-comp-card');
      const head = el('div', 'launch-comp-head');
      const left = el('div', 'tags-cell');
      const asin = it['ASIN'] || '';
      if (asin) {
        const a = el('a', 'asin-link', asin);
        a.href = sfHost + encodeURIComponent(asin);
        a.target = '_blank';
        a.rel = 'noopener';
        left.append(a);
      }
      if (it['品牌']) left.append(el('span', 'tag', it['品牌']));
      if (it['竞品分层']) left.append(el('span', 'tag tag-mcp', it['竞品分层']));
      head.append(left);

      const right = el('div', 'tags-cell');
      if (it['PAT投放策略']) right.append(el('span', 'tag tag-api', `PAT: ${it['PAT投放策略']}`));
      if (it['来源']) right.append(el('span', 'tag', it['来源']));
      head.append(right);
      card.append(head);

      const metrics = el('div', 'launch-comp-metrics');
      if (it['价格($)']) metrics.append(el('span', 'tag tag-warn', `$${it['价格($)']}`));
      if (it['评分']) metrics.append(el('span', 'proj-sub', `★ ${it['评分']}`));
      if (it['评数']) metrics.append(el('span', 'proj-sub', `(${it['评数']} 评)`));
      if (it['上架日期']) metrics.append(el('span', 'proj-sub', `上架 ${it['上架日期'].slice(0, 10)}`));
      if (it['父 ASIN']) metrics.append(el('span', 'proj-sub', `父: ${it['父 ASIN']}`));
      card.append(metrics);

      if (it['标题']) card.append(el('div', 'launch-comp-title', it['标题']));
      if (it['Highlights']) card.append(el('div', 'launch-comp-note', `Highlights: ${it['Highlights']}`));
      if (it['相似点与定位']) card.append(el('div', 'launch-comp-note', `对比定位：${it['相似点与定位']}`));
      grid.append(card);
    }
    wrap.append(grid);
    return wrap;
  }

  function buildReadableStepTable(activeTb, project, compactCols) {
    const rawHeaders = activeTb.headers || [];
    const rawRows = activeTb.rows || [];
    let colIndices = rawHeaders.map((_, i) => i);

    if (compactCols && rawHeaders.length > 10) {
      const prefSku = ['MSKU', 'ASIN', '颜色', '尺寸', '尺码', '成本RMB', '头程RMB', '售价', 'FBA尾程', '佣金', '毛利', '毛利率', '状态', '备注'];
      const prefKw = ['关键词', '分层', '意图分组', '词级', 'ABA排名', 'ABA周排名', '[西柚]周搜索量', '[SIF]周搜索量', '搜索量', '[西柚]建议CPC($)', '[SIF]固定精准CPC($)', '投放分层', '建议匹配', '备注'];
      const prefs = activeTb.name.includes('SKU') ? prefSku : prefKw;
      const picked = [];
      for (const p of prefs) {
        const idx = rawHeaders.findIndex((h) => h === p || h.includes(p));
        if (idx >= 0 && !picked.includes(idx)) picked.push(idx);
      }
      if (picked.length >= 3) colIndices = picked;
      else colIndices = colIndices.slice(0, 10);
    } else {
      colIndices = colIndices.filter((i) => rawHeaders[i] !== '图片');
    }

    const qStr = (launchState.launchContentFilter || '').trim().toLowerCase();
    const filteredRows = qStr
      ? rawRows.filter((r) => colIndices.some((ci) => String(r[ci] || '').toLowerCase().includes(qStr)))
      : rawRows;

    const tWrap = el('div', 'launch-content-table-wrap');
    const tbl = el('table', 'launch-content-table');
    const thead = document.createElement('thead');
    const hr = document.createElement('tr');
    for (const ci of colIndices) hr.append(el('th', '', rawHeaders[ci]));
    thead.append(hr);
    tbl.append(thead);

    const tbody = document.createElement('tbody');
    const sfHost = STOREFRONT_HOSTS[project.marketplace || 'US'] || STOREFRONT_HOSTS.US;
    if (!filteredRows.length) {
      const tr = document.createElement('tr');
      const td = el('td', 'empty-state', '暂无匹配行');
      td.colSpan = Math.max(1, colIndices.length);
      tr.append(td);
      tbody.append(tr);
    } else {
      for (const row of filteredRows) {
        const tr = document.createElement('tr');
        for (const ci of colIndices) {
          const hName = rawHeaders[ci] || '';
          const td = document.createElement('td');
          const val = formatStepCellValue(row[ci]);
          if (/^B0[A-Z0-9]{8}$/i.test(val)) {
            td.className = 'cell-nowrap';
            const a = el('a', 'asin-link', val.toUpperCase());
            a.href = sfHost + encodeURIComponent(val.toUpperCase());
            a.target = '_blank';
            a.rel = 'noopener';
            td.append(a);
          } else {
            const isLong = val.length > 40 || /标题|亮点|BP|描述|ST|定位|备注|原因|Highlights/i.test(hName);
            td.className = isLong ? 'cell-wide' : 'cell-nowrap';
            td.textContent = val || '—';
          }
          tr.append(td);
        }
        tbody.append(tr);
      }
    }
    tbl.append(tbody);
    tWrap.append(tbl);
    return tWrap;
  }

  function buildLaunchView() {
    const frag = document.createDocumentFragment();
    const launch = launchState.launch;
    if (!launch) {
      frag.append(el('div', 'empty-state', '正在加载新品上新与优化工作流（Step 1–8）…'));
      return frag;
    }

    const projects = launch.projects || [];
    const summary = launch.summary || {};
    const canEdit = host.canEdit();
    const llmCfg = launch.llm || { configured: false, model: '' };

    if (projects.length) {
      const bar = el('section', 'kpi-bar');
      bar.setAttribute('aria-label', '上新工作流核心指标');
      for (const c of [
        { label: '在管工作流项目', val: String(summary.total ?? projects.length), warn: false },
        { label: '新品上新 (0→1)', val: String(summary.new_launch ?? 0), warn: false },
        { label: '现有商品优化', val: String(summary.optimize_existing ?? 0), warn: false },
        { label: 'Step 1–8 全部验收', val: String(summary.completed ?? 0), warn: false },
      ]) {
        const cell = el('div', 'kpi-cell');
        cell.append(el('div', 'kpi-label', c.label), el('div', 'kpi-val' + (c.warn ? ' is-warn' : ''), c.val));
        bar.append(cell);
      }
      frag.append(bar);
    }

    const projBar = el('div', 'launch-project-bar');
    const pills = el('div', 'launch-project-pills');
    const selected = launchState.launchSelectedCode
      ? (projects.find((p) => p.code === launchState.launchSelectedCode) || null)
      : null;
    if (selected) {
      const backBtn = el('button', 'btn', '← 返回项目列表');
      backBtn.type = 'button';
      backBtn.title = '关闭当前项目工作区，返回项目列表与全流程总览';
      backBtn.addEventListener('click', () => {
        launchState.launchSelectedCode = '';
        launchState.launchSelectedStepId = '';
        launchState.launchShowOverviewMap = false;
        host.rerenderIfActive('launch');
      });
      pills.append(backBtn);

      for (const p of projects) {
        const isAct = selected.code === p.code;
        const btn = el('button', 'launch-proj-pill' + (isAct ? ' active' : ''));
        btn.type = 'button';
        btn.title = isAct ? `${p.folder} · 点击收起` : `${p.folder} · 点击切换项目（当前 ${p.current_step}）`;
        const mTag = el('span', 'tag ' + (p.mode === 'optimize_existing' ? 'tag-api' : 'tag-mcp'), p.mode === 'optimize_existing' ? '优化' : '上新');
        btn.append(
          mTag,
          el('span', '', `${p.code} · ${p.name}`),
          el('span', 'launch-proj-progress', `${p.approved_steps ?? p.done_steps}/${p.total_steps}`)
        );
        btn.addEventListener('click', () => selectLaunchProject(p.code));
        pills.append(btn);
      }
    }
    projBar.append(pills);

    const barActions = el('div', 'row-actions');
    if (canEdit) {
      const newBtn = el('button', 'btn btn-solid', '+ 新建新品上新');
      newBtn.type = 'button';
      newBtn.addEventListener('click', () => openLaunchProjectDialog({ mode: 'new_launch', init_workspace: true }));
      barActions.append(newBtn);

      const impBtn = el('button', 'btn', '优化现有商品 / 导入');
      impBtn.type = 'button';
      impBtn.addEventListener('click', () => openLaunchImportDialog('folders'));
      barActions.append(impBtn);
    }
    const refreshBtn = el('button', 'btn', launchState.launchRefreshing ? '检测中…' : '重新检测产物');
    refreshBtn.type = 'button';
    refreshBtn.disabled = Boolean(launchState.launchRefreshing);
    refreshBtn.addEventListener('click', () => fetchLaunchProjects(true));
    barActions.append(refreshBtn);
    projBar.append(barActions);
    frag.append(projBar);

    if (!projects.length) {
      const startGrid = el('div', 'launch-start-grid');

      const c1 = el('section', 'launch-start-card is-primary');
      c1.append(
        el('div', 'launch-head-title', '1. 从 0 上新一个全新产品'),
        el('div', 'proj-sub', '登记产品代号、品牌、站点与类目后，系统自动在 Dropbox 创建标准目录（原图 / 主图 / 副图 / A+ / 批量上传）和运营表骨架，并带您从 Step 1 一步步走完到 Step 8。')
      );
      if (canEdit) {
        const acts1 = el('div', 'row-actions');
        acts1.style.justifyContent = 'flex-start';
        const b1 = el('button', 'btn btn-solid', '+ 新建新品上新');
        b1.type = 'button';
        b1.addEventListener('click', () => openLaunchProjectDialog({ mode: 'new_launch', init_workspace: true }));
        acts1.append(b1);
        c1.append(acts1);
      }

      const c2 = el('section', 'launch-start-card');
      c2.append(
        el('div', 'launch-head-title', '2. 接续已有项目 / 优化现有商品'),
        el('div', 'proj-sub', '把本地已有编号产品目录或商品底表中的在库产品线纳入本工作流，自动核对已完成到哪一步、还缺什么，再按需多轮打磨文案与图片。')
      );
      const candFolders = launch.candidates?.folders || [];
      const archivedProjects = launch.archived_projects || [];
      if (canEdit) {
        const acts2 = el('div', 'row-actions');
        acts2.style.justifyContent = 'flex-start';
        const b2 = el('button', 'btn btn-solid', `浏览本地目录 (${candFolders.length})`);
        b2.type = 'button';
        b2.addEventListener('click', () => openLaunchImportDialog('folders'));
        const b3 = el('button', 'btn', `从在库商品发起优化 (${(launch.candidates?.catalog_lines || []).length})`);
        b3.type = 'button';
        b3.addEventListener('click', () => openLaunchImportDialog('catalog'));
        acts2.append(b2, b3);
        if (archivedProjects.length) {
          const b4 = el('button', 'btn', `恢复已归档项目 (${archivedProjects.length})`);
          b4.type = 'button';
          b4.addEventListener('click', () => openLaunchImportDialog('archived'));
          acts2.append(b4);
        }
        c2.append(acts2);
      }

      startGrid.append(c1, c2);
      frag.append(startGrid);
      frag.append(buildLaunchRoadmapSection(launch.step_defs || [], null));
      return frag;
    }

    if (!selected) {
      const listSec = el('section', 'launch-roadmap-card');
      const lHead = el('div', 'launch-head-top');
      lHead.style.marginBottom = '0';
      const lTitle = el('div');
      lTitle.append(
        el('div', 'section-title', `进行中的项目 (${projects.length})`),
        el('div', 'proj-sub', '点击下方卡片的「打开工作区」进入对应步骤，或在工作区内点击「← 返回项目列表」回到此页')
      );
      lHead.append(lTitle);
      listSec.append(lHead);

      const cardGrid = el('div', 'launch-candidate-grid');
      for (const p of projects) {
        const card = el('div', 'launch-candidate-card');
        const cHead = el('div', 'launch-head-title');
        cHead.append(
          el('span', '', `${p.code} · ${p.name}`),
          el('span', 'tag ' + (p.mode === 'optimize_existing' ? 'tag-api' : 'tag-mcp'), p.mode === 'optimize_existing' ? '优化' : '上新')
        );
        const cMeta = el('div', 'proj-sub', `当前：${p.current_step} · ${p.current_step_title}`);
        const cProg = el('div', 'proj-sub', `验收 ${p.approved_steps ?? 0}/${p.total_steps} · 产物齐 ${p.auto_done_steps ?? 0}/${p.total_steps}`);
        const cActs = el('div', 'row-actions');
        cActs.style.justifyContent = 'flex-start';
        const openBtn = el('button', 'btn btn-solid', '打开工作区');
        openBtn.type = 'button';
        openBtn.addEventListener('click', () => selectLaunchProject(p.code));
        cActs.append(openBtn);
        if (canEdit) {
          const archBtn = el('button', 'btn', '结束并归档');
          archBtn.type = 'button';
          archBtn.title = '从当前列表隐藏该项目（保留历史记录，不删除任何本地文件）';
          archBtn.addEventListener('click', () => archiveLaunchProject(p));
          cActs.append(archBtn);
        }
        card.append(cHead, cMeta, cProg, cActs);
        cardGrid.append(card);
      }
      listSec.append(cardGrid);
      frag.append(listSec);
      frag.append(buildLaunchRoadmapSection(launch.step_defs || [], null));
      return frag;
    }

    const live = selected.live || { total: 0, active: 0, paired: 0 };
    const headCard = el('section', 'table-section launch-head-card');
    const headTop = el('div', 'launch-head-top');

    const headInfo = el('div');
    const headTitle = el('div', 'launch-head-title');
    const allApproved = (selected.approved_steps ?? 0) === selected.total_steps;
    headTitle.append(
      el('span', '', `${selected.code} · ${selected.name}`),
      el('span', 'tag ' + (selected.mode === 'optimize_existing' ? 'tag-api' : 'tag-mcp'), selected.mode === 'optimize_existing' ? '现有商品优化' : '新品上新'),
      el('span', 'tag ' + (allApproved ? 'tag-api' : 'tag-warn'), allApproved ? 'Step 1–8 全部验收' : `当前推进：${selected.current_step} · ${selected.current_step_title}`),
      el('span', 'tag', `验收 ${selected.approved_steps ?? 0}/${selected.total_steps} · 产物就绪 ${selected.auto_done_steps ?? 0}/${selected.total_steps}`)
    );
    const metaParts = [
      `品牌 ${selected.brand || 'HowGo'}`,
      `${selected.marketplace || 'US'} · ${selected.language || 'en-US'} · ${selected.fulfillment || 'FBA'}`,
      selected.category ? `类目 ${selected.category}` : '',
      selected.variation_theme ? `变体 ${selected.variation_theme}` : '',
      selected.owner ? `负责人 ${selected.owner}` : '',
    ].filter(Boolean);
    const dirLine = `目录：${selected.folder}${selected.folder_exists ? '' : '（未建）'} · 运营表：${selected.workbook || '未建'} · 在库 SKU ${live.total}（Active ${live.active} · 配对 ${live.paired}）`;
    headInfo.append(headTitle, el('div', 'proj-sub', metaParts.join(' · ')), el('div', 'proj-sub', dirLine));

    const headActs = el('div', 'row-actions');
    const closeBtn = el('button', 'btn', '收起 / 返回总览');
    closeBtn.type = 'button';
    closeBtn.title = '关闭当前项目工作区，返回项目列表与全流程总览';
    closeBtn.addEventListener('click', () => {
      launchState.launchSelectedCode = '';
      launchState.launchSelectedStepId = '';
      launchState.launchShowOverviewMap = false;
      host.rerenderIfActive('launch');
    });
    headActs.append(closeBtn);
    const mapBtn = el('button', 'btn' + (launchState.launchShowOverviewMap ? ' btn-solid' : ''), launchState.launchShowOverviewMap ? '收起全流程' : '全流程总览');
    mapBtn.type = 'button';
    mapBtn.addEventListener('click', () => {
      launchState.launchShowOverviewMap = !launchState.launchShowOverviewMap;
      host.rerenderIfActive('launch');
    });
    headActs.append(mapBtn);
    if (selected.workbook) {
      const wbDl = el('a', 'btn', '下载运营表');
      wbDl.href = `../api/catalog/launch/projects/${encodeURIComponent(selected.code)}/download/workbook`;
      wbDl.download = selected.workbook;
      headActs.append(wbDl);
    }
    if (canEdit) {
      const wbUpInp = document.createElement('input');
      wbUpInp.type = 'file';
      wbUpInp.accept = '.xlsx';
      wbUpInp.style.display = 'none';
      wbUpInp.addEventListener('change', () => {
        const f = wbUpInp.files?.[0];
        wbUpInp.value = '';
        if (f) uploadLaunchWorkbook(selected, f);
      });
      const wbUpBtn = el('button', 'btn', launchState.launchWorkbookUploading ? '上传中…' : '上传运营表');
      wbUpBtn.type = 'button';
      wbUpBtn.disabled = Boolean(launchState.launchWorkbookUploading);
      wbUpBtn.addEventListener('click', () => wbUpInp.click());
      headActs.append(wbUpInp, wbUpBtn);
    }
    const rptDl = el('a', 'btn', '导出报告 (.md)');
    rptDl.href = `../api/catalog/launch/projects/${encodeURIComponent(selected.code)}/export?scope=report`;
    rptDl.download = `${selected.code}_launch_report.md`;
    const zipDl = el('a', 'btn', '导出资料包 (ZIP)');
    zipDl.href = `../api/catalog/launch/projects/${encodeURIComponent(selected.code)}/export?scope=all`;
    zipDl.download = `${selected.code}_launch_bundle.zip`;
    headActs.append(rptDl, zipDl);
    if (live.total > 0) {
      const catBtn = el('button', 'btn', `在库 SKU (${live.total})`);
      catBtn.type = 'button';
      catBtn.addEventListener('click', () => {
        window.CatalogView?.setFilterQuery?.(selected.linked_line || selected.code);
        host.switchView('catalog');
        window.CatalogView?.fetchCatalog?.();
      });
      headActs.append(catBtn);
    }
    if (canEdit) {
      if (!selected.folder_exists || !selected.workbook) {
        const initBtn = el('button', 'btn btn-solid', '初始化目录/运营表');
        initBtn.type = 'button';
        initBtn.addEventListener('click', () => initLaunchWorkspace(selected));
        headActs.append(initBtn);
      }
      const editBtn = el('button', 'btn', '编辑立项');
      editBtn.type = 'button';
      editBtn.addEventListener('click', () => openLaunchProjectDialog({ ...selected, _edit: true }));
      const archBtn = el('button', 'btn', '结束并归档');
      archBtn.type = 'button';
      archBtn.title = '从当前列表隐藏该项目（保留历史记录，不删除任何本地文件）';
      archBtn.addEventListener('click', () => archiveLaunchProject(selected));
      headActs.append(editBtn, archBtn);
    }
    headTop.append(headInfo, headActs);
    headCard.append(headTop);

    const steps = selected.steps || [];
    const activeStep = steps.find((s) => s.id === launchState.launchSelectedStepId)
      || steps.find((s) => s.id === selected.current_step_id)
      || steps[0];
    const activeIdx = Math.max(0, steps.findIndex((s) => s.id === activeStep.id));

    const stepper = el('div', 'launch-stepper');
    for (const st of steps) {
      const isFocused = st.id === activeStep.id;
      const stBtn = el('button', `launch-stepper-btn is-${st.status || 'pending'}${isFocused ? ' is-active' : ''}`);
      stBtn.type = 'button';
      const top = el('div', 'launch-stepper-top');
      const stLabel = st.status === 'approved' ? '已验收' : st.status === 'in_progress' ? '进行中' : st.status === 'needs_revision' ? '待修订' : '待启动';
      top.append(el('span', '', st.code), el('span', '', stLabel));
      const sub = el('div', 'launch-stepper-sub');
      const dot = el('span', 'dot ' + (st.auto_status === 'done' ? 'dot-online' : st.auto_status === 'in_progress' ? 'dot-busy' : 'dot-offline'));
      const msgCnt = (st.messages || []).length;
      sub.append(dot, el('span', '', st.auto_status === 'done' ? '产物齐' : st.auto_status === 'in_progress' ? '部分齐' : '缺产物'));
      if (msgCnt > 0) sub.append(el('span', '', `· ${msgCnt}轮`));
      stBtn.append(top, el('div', 'launch-stepper-title', st.short_title || st.title), sub);
      stBtn.addEventListener('click', () => {
        launchState.launchSelectedStepId = st.id;
        launchState.launchContentTabIdx = 0;
        launchState.launchContentFilter = '';
        launchState.launchCopySelectedMsku = '';
        launchState.launchCompTierFilter = '';
        fetchLaunchStepContent(selected.code, st.id);
        host.rerenderIfActive('launch');
      });
      stepper.append(stBtn);
    }
    headCard.append(stepper);
    frag.append(headCard);

    if (launchState.launchShowOverviewMap) {
      frag.append(buildLaunchRoadmapSection(steps, selected));
    }

    const stepBanner = el('section', 'launch-step-banner');
    const bTop = el('div', 'launch-step-banner-top');
    bTop.append(
      el('div', 'launch-head-title', `第 ${activeIdx + 1} / ${steps.length} 步 · ${activeStep.code} ${activeStep.title}`),
      el('span', 'tag ' + (activeStep.iterative ? 'tag-mcp' : ''), activeStep.iterative ? '支持多轮打磨后定稿' : '按 SOP 核对并验收')
    );
    stepBanner.append(
      bTop,
      el('div', 'launch-step-banner-goal', `这一步要做什么：${activeStep.plain_goal || activeStep.handoff}`),
      el('div', 'launch-step-banner-io', `准备材料：${activeStep.inputs_needed || '按前序步骤产出'}  →  完成后交付：${activeStep.handoff}`)
    );
    const catTips = selected.category_hints?.steps?.[activeStep.id] || [];
    if (catTips.length) {
      const hintBox = el('div', 'launch-cat-hint-box');
      hintBox.append(el('span', 'tag tag-mcp', `类目提示 · ${selected.category_hints.name}`));
      const ul = el('ul', 'launch-cat-hint-list');
      for (const tip of catTips) ul.append(el('li', '', tip));
      hintBox.append(ul);
      stepBanner.append(hintBox);
    }
    frag.append(stepBanner);

    const contentKey = `${selected.code}::${activeStep.id}`;
    const stepContent = launchState.launchStepContentCache.get(contentKey) || null;
    const isContentLoading = launchState.launchStepContentLoading.has(contentKey);
    if (!stepContent && !isContentLoading) {
      fetchLaunchStepContent(selected.code, activeStep.id);
    }

    const fallbackMedia = selected.media?.previews || [];
    const stepMediaItems = stepContent?.media_items || [];
    const contentTables = stepContent?.tables || [];
    const contentFiles = stepContent?.files || [];
    const hasMediaStage = ['step1', 'step7', 'step8'].includes(activeStep.id);

    if (hasMediaStage || isContentLoading || contentTables.length || contentFiles.length) {
      const stage = el('section', 'launch-content-stage');
      const sHead = el('div', 'launch-content-tabs');
      const sTitleWrap = el('div', 'tags-cell');
      sTitleWrap.append(el('span', 'section-title', `${activeStep.code} 本步内容`));
      if (stepContent?.workbook) sTitleWrap.append(el('span', 'tag', stepContent.workbook));
      if (isContentLoading) sTitleWrap.append(el('span', 'proj-sub', '正在读取…'));
      sHead.append(sTitleWrap);

      const sRight = el('div', 'row-actions');
      if (['step2', 'step5'].includes(activeStep.id) && contentTables.length) {
        const modeSeg = el('div', 'segmented');
        for (const [mId, mLabel] of [['reader', '卡片阅读'], ['table', '原始表格']]) {
          const mBtn = el('button', 'seg-btn' + (launchState.launchContentViewMode === mId ? ' active' : ''), mLabel);
          mBtn.type = 'button';
          mBtn.addEventListener('click', () => {
            launchState.launchContentViewMode = mId;
            host.rerenderIfActive('launch');
          });
          modeSeg.append(mBtn);
        }
        sRight.append(modeSeg);
      }
      if (contentTables.length && !( ['step2', 'step5'].includes(activeStep.id) && launchState.launchContentViewMode === 'reader')) {
        const safeIdx0 = Math.min(launchState.launchContentTabIdx, contentTables.length - 1);
        if ((contentTables[safeIdx0]?.headers || []).length > 10) {
          const colBtn = el('button', 'btn', launchState.launchContentCompactCols ? '显示全部列' : '仅看核心列');
          colBtn.type = 'button';
          colBtn.addEventListener('click', () => {
            launchState.launchContentCompactCols = !launchState.launchContentCompactCols;
            host.rerenderIfActive('launch');
          });
          sRight.append(colBtn);
        }
      }
      sHead.append(sRight);
      stage.append(sHead);

      if (activeStep.id === 'step1') {
        const intakeData = stepContent?.intake || null;
        const skuTb = contentTables[0] || null;
        const mainFallback = fallbackMedia.filter((m) => m.group === 'main');
        const showMedia = stepMediaItems.length ? stepMediaItems : (mainFallback.length ? mainFallback : fallbackMedia.slice(0, 12));

        const s1Seg = el('div', 'segmented');
        const intakeLbl = intakeData
          ? `上新资料填写表 (${intakeData.filled_total}/${intakeData.total} · 必填 ${intakeData.required_filled}/${intakeData.required_total})`
          : '上新资料填写表';
        const skuLbl = skuTb ? `SKU 主表 (${skuTb.total_rows} 行)` : 'SKU 主表 (0 行)';
        const mediaLbl = `主图与实拍 (${showMedia.length} 张)`;
        for (const [tId, tLbl] of [['intake', intakeLbl], ['sku', skuLbl], ['media', mediaLbl]]) {
          const tbBtn = el('button', 'seg-btn' + (launchState.launchStep1Tab === tId ? ' active' : ''), tLbl);
          tbBtn.type = 'button';
          tbBtn.addEventListener('click', () => {
            launchState.launchStep1Tab = tId;
            host.rerenderIfActive('launch');
          });
          s1Seg.append(tbBtn);
        }
        stage.append(s1Seg);

        if (launchState.launchStep1Tab === 'intake') {
          stage.append(buildStep1IntakePanel(intakeData, selected, canEdit));
        } else if (launchState.launchStep1Tab === 'sku') {
          stage.append(buildStep1SkuPanel(skuTb, selected, canEdit));
        } else {
          const mHead = el('div', 'launch-subhead');
          mHead.append(el('span', '', `图片预览（${showMedia.length} 张）`));
          if (showMedia.length) {
            const grpParam = (stepMediaItems.some((m) => m.group === 'main') || mainFallback.length) ? 'main' : 'all';
            const mZip = el('a', 'btn', '打包下载本步图片 (ZIP)');
            mZip.href = `../api/catalog/launch/projects/${encodeURIComponent(selected.code)}/export?scope=media&group=${encodeURIComponent(grpParam)}`;
            mZip.download = `${selected.code}_media_${grpParam}.zip`;
            mHead.append(mZip);
          }
          stage.append(mHead);
          if (showMedia.length) {
            const strip = el('div', 'launch-media-strip');
            for (const imgItem of showMedia.slice(0, 24)) {
              const imgUrl = `../api/catalog/launch/projects/${encodeURIComponent(selected.code)}/media?path=${encodeURIComponent(imgItem.rel_path)}`;
              const dlUrl = `${imgUrl}&download=true`;
              const tBtn = el('button', 'launch-thumb-card');
              tBtn.type = 'button';
              tBtn.title = imgItem.rel_path;
              const imgEl = el('img', 'launch-thumb-img');
              imgEl.src = imgUrl;
              imgEl.alt = imgItem.name;
              imgEl.loading = 'lazy';
              tBtn.append(imgEl, el('div', 'launch-thumb-cap', imgItem.name));
              tBtn.addEventListener('click', () => openLaunchImageLightbox(`${selected.code} · ${imgItem.rel_path}`, imgUrl, dlUrl));
              strip.append(tBtn);
            }
            stage.append(strip);
          } else {
            stage.append(el('div', 'proj-sub', '当前目录暂未检测到对应图片，放入 Dropbox「图片/」子目录后点击「重新检测产物」即可预览。'));
          }
        }
      } else if (activeStep.id === 'step8' && stepContent?.aplus?.exists) {
        stage.append(buildStep8AplusViewer(stepContent.aplus, selected, contentFiles));
      } else {
        if (hasMediaStage) {
          const wantedGroup = activeStep.id === 'step1' ? 'main' : activeStep.id === 'step7' ? 'sub' : 'aplus';
          const filteredFallback = fallbackMedia.filter((m) => m.group === wantedGroup);
          const showMedia = stepMediaItems.length ? stepMediaItems : (filteredFallback.length ? filteredFallback : fallbackMedia.slice(0, 12));
          const mHead = el('div', 'launch-subhead');
          mHead.append(el('span', '', `图片预览（${showMedia.length} 张）`));
          if (showMedia.length) {
            const grpParam = (stepMediaItems.some((m) => m.group === wantedGroup) || filteredFallback.length) ? wantedGroup : 'all';
            const mZip = el('a', 'btn', '打包下载本步图片 (ZIP)');
            mZip.href = `../api/catalog/launch/projects/${encodeURIComponent(selected.code)}/export?scope=media&group=${encodeURIComponent(grpParam)}`;
            mZip.download = `${selected.code}_media_${grpParam}.zip`;
            mHead.append(mZip);
          }
          stage.append(mHead);
          if (showMedia.length) {
            const strip = el('div', 'launch-media-strip');
            for (const imgItem of showMedia.slice(0, 24)) {
              const imgUrl = `../api/catalog/launch/projects/${encodeURIComponent(selected.code)}/media?path=${encodeURIComponent(imgItem.rel_path)}`;
              const dlUrl = `${imgUrl}&download=true`;
              const tBtn = el('button', 'launch-thumb-card');
              tBtn.type = 'button';
              tBtn.title = imgItem.rel_path;
              const imgEl = el('img', 'launch-thumb-img');
              imgEl.src = imgUrl;
              imgEl.alt = imgItem.name;
              imgEl.loading = 'lazy';
              tBtn.append(imgEl, el('div', 'launch-thumb-cap', imgItem.name));
              tBtn.addEventListener('click', () => openLaunchImageLightbox(`${selected.code} · ${imgItem.rel_path}`, imgUrl, dlUrl));
              strip.append(tBtn);
            }
            stage.append(strip);
          } else {
            stage.append(el('div', 'proj-sub', '当前目录暂未检测到对应图片，放入 Dropbox「图片/」子目录后点击「重新检测产物」即可预览。'));
          }
        }

        if (contentFiles.length) {
          const fWrap = el('div', 'tags-cell');
          for (const f of contentFiles) {
            const a = el('a', 'tag tag-mcp', `↓ ${f.name}`);
            a.href = `../api/catalog/launch/projects/${encodeURIComponent(selected.code)}/download/artifact?kind=${encodeURIComponent(f.kind)}&name=${encodeURIComponent(f.name)}`;
            a.download = f.name;
            fWrap.append(a);
          }
          stage.append(fWrap);
        }

        if (contentTables.length) {
          if (activeStep.id === 'step5' && launchState.launchContentViewMode === 'reader') {
            stage.append(buildStep5CopyReader(contentTables, selected));
          } else if (activeStep.id === 'step2' && launchState.launchContentViewMode === 'reader') {
            stage.append(buildStep2CompetitorCards(contentTables[0], selected));
          } else {
            const tabBar = el('div', 'launch-content-tabs');
            const seg = el('div', 'segmented');
            const safeIdx = Math.min(launchState.launchContentTabIdx, contentTables.length - 1);
            contentTables.forEach((tb, idx) => {
              const tBtn = el('button', 'seg-btn' + (idx === safeIdx ? ' active' : ''), `${tb.name} (${tb.total_rows})`);
              tBtn.type = 'button';
              tBtn.addEventListener('click', () => {
                launchState.launchContentTabIdx = idx;
                host.rerenderIfActive('launch');
              });
              seg.append(tBtn);
            });
            tabBar.append(seg);

            const fInput = el('input', 'ctrl-input');
            fInput.type = 'search';
            fInput.placeholder = '筛选本表行…';
            fInput.value = launchState.launchContentFilter;
            fInput.addEventListener('input', () => {
              launchState.launchContentFilter = fInput.value;
              host.rerenderIfActive('launch');
            });
            tabBar.append(fInput);
            stage.append(tabBar);

            const activeTb = contentTables[safeIdx];
            stage.append(buildReadableStepTable(activeTb, selected, launchState.launchContentCompactCols));
            if (activeTb.total_rows > (activeTb.rows || []).length) {
              stage.append(el('div', 'proj-sub', `当前预览前 ${activeTb.rows.length} 行，共 ${activeTb.total_rows} 行；完整数据可点上方「下载运营表」。`));
            }
          }
        }
      }
      frag.append(stage);
    }

    const workspace = el('div', 'launch-workspace');

    // Left Pane: SOP Guide (collapsible) & Multi-turn Chat
    const leftPane = el('section', 'launch-pane');
    const lHead = el('div', 'launch-pane-head');
    const lTitleWrap = el('div');
    const lTitle = el('div', 'launch-head-title');
    lTitle.append(
      el('span', 'launch-step-code', activeStep.code),
      el('span', '', `${activeStep.title} · 多轮打磨与 SOP`),
      el('span', 'tag ' + (activeStep.auto_status === 'done' ? 'tag-api' : activeStep.auto_status === 'in_progress' ? 'tag-warn' : ''),
        activeStep.auto_status === 'done' ? '自动核验：齐备' : activeStep.auto_status === 'in_progress' ? '自动核验：部分就绪' : '自动核验：待补')
    );
    lTitleWrap.append(
      lTitle,
      el('div', 'proj-sub', activeStep.evidence || '暂无自动核验数据')
    );
    const copyPromptBtn = el('button', 'btn', '复制本步 AI 提示词');
    copyPromptBtn.type = 'button';
    copyPromptBtn.addEventListener('click', () => copyStepPrompt(selected, activeStep));
    lHead.append(lTitleWrap, copyPromptBtn);
    leftPane.append(lHead);

    if ((activeStep.gaps || []).length) {
      const gw = el('div', 'launch-step-gaps');
      for (const g of activeStep.gaps) gw.append(el('span', 'launch-gap-tag', g));
      leftPane.append(gw);
    }

    const sopDetails = el('details', 'launch-sop-details');
    if (!contentTables.length && !stepMediaItems.length) sopDetails.open = true;
    sopDetails.append(el('summary', '', '查看本步操作指引（SOP 做法、涉及工作表与推荐 Skill）'));
    const sopInner = el('div', 'launch-subblock');
    sopInner.append(
      el('div', 'proj-sub', `谁做：${activeStep.owner_role}`),
      el('div', 'proj-sub', `验收交接：${activeStep.handoff}`)
    );
    if ((activeStep.recommended_skills || []).length) {
      const skWrap = el('div', 'tags-cell');
      for (const sk of activeStep.recommended_skills) skWrap.append(el('span', 'tag tag-mcp', sk));
      sopInner.append(skWrap);
    }
    const ol = el('ol', 'launch-guide-list');
    for (const pt of (activeStep.guide_points || [])) ol.append(el('li', '', pt));
    sopInner.append(ol);
    if ((activeStep.sheets || []).length) {
      const shList = el('div', 'launch-sheet-list');
      for (const sr of activeStep.sheets) {
        const row = el('div', 'launch-sheet-row');
        row.append(
          el('span', 'tag tag-api', sr.sheet),
          el('span', 'tag', sr.op),
          el('span', 'proj-sub', sr.desc)
        );
        shList.append(row);
      }
      sopInner.append(shList);
    }
    sopDetails.append(sopInner);
    leftPane.append(sopDetails);

    // Multi-Turn Interactive Chat & Version Finalization
    const chatBlock = el('div', 'launch-subblock');
    const chatHead = el('div', 'launch-subhead');
    const modeBadge = el('span', 'tag ' + (llmCfg.configured ? 'tag-api' : ''), llmCfg.configured ? `AI 直连 (${llmCfg.model})` : '多轮协作模式');
    if (!llmCfg.configured) {
      modeBadge.title = '在服务端 .env 配置 PORTAL_LAUNCH_LLM_BASE_URL 与 PORTAL_LAUNCH_LLM_API_KEY 后可启用网页内 AI 自动回复';
    }
    chatHead.append(
      el('span', '', activeStep.iterative ? '多轮打磨与版本定稿（支持反复修改后选定最终版）' : '步骤沟通与版本留痕'),
      modeBadge
    );
    chatBlock.append(chatHead);

    const chatBox = el('div', 'launch-chat-box');
    const thread = el('div', 'launch-chat-thread');
    const stepMsgs = activeStep.messages || [];
    if (!stepMsgs.length) {
      thread.append(el('div', 'proj-sub', '暂无多轮交互记录。您可以在下方提出修改意见、向 AI 发起多轮打磨，或录入外部 AI 给出的候选版（v1/v2/v3…），确认满意后再点「设为最终定稿」。'));
    } else {
      for (const m of stepMsgs) {
        const isAst = m.role === 'assistant';
        const mCard = el('div', `launch-msg is-${isAst ? 'assistant' : 'user'}${m.is_final ? ' is-final' : ''}`);
        const mh = el('div', 'launch-msg-head');
        const meta = el('div', 'launch-msg-meta');
        meta.append(
          el('span', 'tag ' + (isAst ? 'tag-warn' : 'tag-mcp'), isAst ? `候选版 ${m.version_label || ''}`.trim() : (m.created_by || '用户意见')),
          el('span', '', formatTime(m.created_at))
        );
        if (m.is_final) meta.append(el('span', 'tag tag-api', '最终定稿'));
        mh.append(meta);

        if (canEdit && !m.is_final) {
          const finBtn = el('button', 'btn', '设为最终定稿');
          finBtn.type = 'button';
          finBtn.addEventListener('click', () => finalizeLaunchVersion(selected, activeStep, m.id));
          mh.append(finBtn);
        }
        mCard.append(mh, el('div', 'launch-msg-body', m.content));
        thread.append(mCard);
      }
    }
    chatBox.append(thread);

    if (canEdit) {
      const composer = el('div', 'launch-chat-composer');
      const draftKey = `${selected.code}::${activeStep.id}`;
      const ta = el('textarea', 'launch-textarea');
      ta.id = 'launch-chat-input';
      ta.placeholder = llmCfg.configured
        ? '输入您的修改意见或追问（可多轮对话迭代），或粘贴候选文案/方案…'
        : '输入修改意见，或粘贴外部 AI（Codex/Antigravity）输出的候选文案/图片方案并点击「录入候选版」…';
      ta.value = launchState.launchChatDrafts.get(draftKey) || '';
      ta.addEventListener('input', () => launchState.launchChatDrafts.set(draftKey, ta.value));
      composer.append(ta);

      const actRow = el('div', 'launch-chat-mode-row');
      const leftInfo = el('span', 'proj-sub', llmCfg.configured ? '发送给 AI 将自动生成新候选版本 (vN)' : '支持多轮记录修改意见、沉淀候选版 v1/v2/v3…，满意后点击「设为最终定稿」');
      const btns = el('div', 'row-actions');
      if (llmCfg.configured) {
        const aiBtn = el('button', 'btn btn-solid', launchState.launchChatSending ? '生成中…' : '发送给 AI 打磨');
        aiBtn.type = 'button';
        aiBtn.disabled = launchState.launchChatSending;
        aiBtn.addEventListener('click', () => sendLaunchStepChat(selected, activeStep, 'ai'));
        btns.append(aiBtn);
      }
      const noteBtn = el('button', 'btn', '记录修改意见');
      noteBtn.type = 'button';
      noteBtn.disabled = launchState.launchChatSending;
      noteBtn.addEventListener('click', () => sendLaunchStepChat(selected, activeStep, 'user_note'));

      const draftBtn = el('button', 'btn ' + (llmCfg.configured ? '' : 'btn-solid'), '录入候选版 (vN)');
      draftBtn.type = 'button';
      draftBtn.disabled = launchState.launchChatSending;
      draftBtn.addEventListener('click', () => sendLaunchStepChat(selected, activeStep, 'assistant_draft'));

      btns.append(noteBtn, draftBtn);
      actRow.append(leftInfo, btns);
      composer.append(actRow);
      chatBox.append(composer);
    }
    chatBlock.append(chatBox);
    leftPane.append(chatBlock);
    workspace.append(leftPane);

    // Right Pane: Acceptance Checklist & Step Progression Gate
    const rightPane = el('section', 'launch-pane');
    const rHead = el('div', 'launch-pane-head');
    const rTitleWrap = el('div');
    const stTagCls = activeStep.status === 'approved' ? 'tag-api' : activeStep.status === 'needs_revision' ? 'tag-danger' : activeStep.status === 'in_progress' ? 'tag-warn' : '';
    const stTagTxt = activeStep.status === 'approved' ? '已验收通过' : activeStep.status === 'needs_revision' ? '需修订' : activeStep.status === 'in_progress' ? '进行中' : '待启动';
    rTitleWrap.append(
      el('div', 'launch-head-title', `${activeStep.code} 验收与推进`),
      el('div', 'proj-sub', activeStep.updated_at ? `最近更新：${formatTime(activeStep.updated_at)} · ${activeStep.updated_by}` : '尚未保存人工验收记录')
    );
    rHead.append(rTitleWrap, el('span', 'tag ' + stTagCls, stTagTxt));
    rightPane.append(rHead);

    const gateForm = document.createElement('form');
    gateForm.id = 'launch-step-gate-form';
    gateForm.className = 'launch-gate-form';
    gateForm.addEventListener('submit', (e) => {
      e.preventDefault();
      saveLaunchStep(selected, activeStep, { advance: false });
    });

    const chkSub = el('div', 'launch-subblock');
    chkSub.append(el('div', 'launch-subhead', '本步验收清单'));
    const chkList = el('div', 'launch-checklist');
    const checkedSet = new Set(activeStep.checked_items || []);
    for (const cItem of (activeStep.checklist || [])) {
      const lbl = el('label', 'launch-check-item');
      const cb = document.createElement('input');
      cb.type = 'checkbox';
      cb.name = 'chk_item';
      cb.value = cItem.key;
      cb.checked = checkedSet.has(cItem.key);
      cb.disabled = !canEdit;
      lbl.append(cb, el('span', '', cItem.label));
      chkList.append(lbl);
    }
    chkSub.append(chkList);
    gateForm.append(chkSub);

    const addField = (labelText, name, value, isTextarea = false, placeholder = '') => {
      const fld = el('label', 'form-field');
      fld.append(el('span', '', labelText));
      const inp = isTextarea ? el('textarea', 'launch-textarea') : document.createElement('input');
      if (!isTextarea) inp.type = 'text';
      inp.name = name;
      inp.value = value || '';
      inp.placeholder = placeholder;
      inp.disabled = !canEdit;
      fld.append(inp);
      gateForm.append(fld);
    };

    addField('输入版本 / 资料基线', 'input_version', activeStep.input_version, false, '如 v2 或 2026-12-15 实测表');
    addField('本步定稿产出摘要（定稿版本会自动回填至此）', 'output_summary', activeStep.output_summary, true, '记录已确认的核心产出、版本号或路径…');
    addField('确认结论 / 决策备注', 'decision_note', activeStep.decision_note, false, '用户确认口径与特殊说明');
    addField('待补项 / 影响步骤', 'pending_items', activeStep.pending_items, false, '如 缺德国站合规标签，不影响 Step 2');

    const gateActs = el('div', 'launch-gate-actions');
    const navBtns = el('div', 'row-actions');
    const prevBtn = el('button', 'btn', '← 上一步');
    prevBtn.type = 'button';
    prevBtn.disabled = activeIdx <= 0;
    prevBtn.addEventListener('click', () => {
      if (activeIdx > 0) {
        launchState.launchSelectedStepId = steps[activeIdx - 1].id;
        host.rerenderIfActive('launch');
      }
    });
    const nextBtn = el('button', 'btn', '下一步 →');
    nextBtn.type = 'button';
    nextBtn.disabled = activeIdx >= steps.length - 1;
    nextBtn.addEventListener('click', () => {
      if (activeIdx < steps.length - 1) {
        launchState.launchSelectedStepId = steps[activeIdx + 1].id;
        host.rerenderIfActive('launch');
      }
    });
    navBtns.append(prevBtn, nextBtn);

    const saveBtns = el('div', 'row-actions');
    if (canEdit) {
      const revBtn = el('button', 'btn btn-stop', '标记需修订');
      revBtn.type = 'button';
      revBtn.disabled = launchState.launchSavingStep;
      revBtn.addEventListener('click', () => saveLaunchStep(selected, activeStep, { status: 'needs_revision', advance: false }));

      const saveBtn = el('button', 'btn', '保存进度');
      saveBtn.type = 'submit';
      saveBtn.disabled = launchState.launchSavingStep;

      const advLabel = activeIdx < steps.length - 1 ? '确认验收并进入下一步 →' : '确认验收完成全流程';
      const advBtn = el('button', 'btn btn-solid', advLabel);
      advBtn.type = 'button';
      advBtn.disabled = launchState.launchSavingStep;
      advBtn.addEventListener('click', () => saveLaunchStep(selected, activeStep, { status: 'approved', advance: true }));

      saveBtns.append(revBtn, saveBtn, advBtn);
    }
    gateActs.append(navBtns, saveBtns);
    gateForm.append(gateActs);
    rightPane.append(gateForm);
    workspace.append(rightPane);
    frag.append(workspace);

    // Bottom Compact Artifact Summary for Selected Project
    const artSec = el('section', 'table-section');
    const artBar = el('div', 'section-bar');
    const artTw = el('div', 'section-title-wrap');
    artTw.append(
      el('h2', 'section-title', `${selected.code} 本地目录产物盘点`),
      el('span', 'section-desc', `${launch.root}\\${selected.folder}`)
    );
    artBar.append(artTw);
    artSec.append(artBar);

    const artWrap = el('div', 'data-table-wrap');
    const artTable = el('table', 'data-table');
    const artBody = document.createElement('tbody');
    const media = selected.media || {};
    const addArtRow = (label, items, emptyText, linkBuilder) => {
      const tr = document.createElement('tr');
      const tdLbl = el('td', '', label);
      tdLbl.style.width = '180px';
      tdLbl.style.whiteSpace = 'nowrap';
      const tdVal = document.createElement('td');
      if (items.length) {
        const wrap = el('div', 'tags-cell');
        for (const t of items) {
          if (linkBuilder) {
            const link = linkBuilder(t);
            if (link) {
              wrap.append(link);
              continue;
            }
          }
          wrap.append(el('span', 'tag', t));
        }
        tdVal.append(wrap);
      } else {
        tdVal.append(el('span', 'proj-sub', emptyText));
      }
      tr.append(tdLbl, tdVal);
      artBody.append(tr);
    };

    const sheetsList = (selected.sheets || []).map((s) => `${s.name} (${s.rows})`);
    addArtRow(`运营表 (${selected.workbook || '无'})`, sheetsList, '未检测到运营表或无有效工作表');
    if (selected.workbook) {
      const wbRow = artBody.lastElementChild?.lastElementChild?.querySelector('.tags-cell');
      if (wbRow) {
        const wbLink = el('a', 'btn', `下载 ${selected.workbook}`);
        wbLink.href = `../api/catalog/launch/projects/${encodeURIComponent(selected.code)}/download/workbook`;
        wbLink.download = selected.workbook;
        wbRow.prepend(wbLink);
      }
    }
    const stdMediaFolders = new Set(['原图', '主图', '副图', 'A+', '高级A+']);
    const extraFolders = (media.subfolders || []).filter((f) => !stdMediaFolders.has(f));
    const mediaStats = [
      { txt: `共 ${media.total_images ?? 0} 张`, cnt: media.total_images ?? 0 },
      { txt: `原图 ${media.original_images ?? 0} 张`, cnt: media.original_images ?? 0 },
      { txt: `主图 ${media.main_images ?? 0} 张`, cnt: media.main_images ?? 0 },
      { txt: `副图 ${media.sub_images ?? 0} 张`, cnt: media.sub_images ?? 0 },
      { txt: `A+ ${media.aplus_images ?? 0} 张`, cnt: media.aplus_images ?? 0 },
      ...extraFolders.map((f) => ({ txt: `其他目录: ${f}`, cnt: 0 })),
    ];
    addArtRow('图片素材目录', mediaStats, '暂无图片素材', (it) => el('span', it.cnt > 0 ? 'tag tag-api' : 'tag', it.txt));
    addArtRow('Amazon 批量上传模板', selected.upload_files || [], '暂无批量上传模板', (fname) => {
      const a = el('a', 'tag tag-mcp', `↓ ${fname}`);
      a.href = `../api/catalog/launch/projects/${encodeURIComponent(selected.code)}/download/artifact?kind=upload&name=${encodeURIComponent(fname)}`;
      a.download = fname;
      a.title = '点击下载批量上传模板';
      return a;
    });
    addArtRow('领星建品文档', selected.lingxing_docs || [], '暂无匹配领星文档', (fname) => {
      const a = el('a', 'tag tag-mcp', `↓ ${fname}`);
      a.href = `../api/catalog/launch/projects/${encodeURIComponent(selected.code)}/download/artifact?kind=lingxing&name=${encodeURIComponent(fname)}`;
      a.download = fname;
      a.title = '点击下载领星建品文档';
      return a;
    });
    artTable.append(artBody);
    artWrap.append(artTable);
    artSec.append(artWrap);
    frag.append(artSec);

    return frag;
  }


  function bindLaunchEvents() {
    const launchProjDialog = document.getElementById('launch-project-dialog');
    document.getElementById('launch-dialog-cancel')?.addEventListener('click', () => launchProjDialog?.close());
    document.getElementById('launch-import-cancel')?.addEventListener('click', () => document.getElementById('launch-import-dialog')?.close());
    document.getElementById('launch-lightbox-close')?.addEventListener('click', () => document.getElementById('launch-image-lightbox')?.close());
    document.getElementById('launch-project-form')?.addEventListener('submit', async (e) => {
      e.preventDefault();
      const form = e.target;
      const isEdit = Boolean(launchState.launchEditingCode);
      const payload = {
        mode: form.elements.mode.value,
        name: form.elements.name.value.trim(),
        brand: form.elements.brand.value.trim(),
        store_name: form.elements.store_name.value.trim(),
        marketplace: form.elements.marketplace.value,
        language: form.elements.language.value.trim(),
        fulfillment: form.elements.fulfillment.value,
        category: form.elements.category.value.trim(),
        variation_theme: form.elements.variation_theme.value.trim(),
        owner: form.elements.owner.value.trim(),
        linked_line: form.elements.linked_line.value.trim(),
        folder: form.elements.folder.value.trim(),
      };
      if (!isEdit) {
        payload.code = form.elements.code.value.trim();
        payload.init_workspace = Boolean(form.elements.init_workspace.checked);
      }
      try {
        const url = isEdit
          ? `../api/catalog/launch/projects/${encodeURIComponent(launchState.launchEditingCode)}`
          : '../api/catalog/launch/projects';
        const res = await fetch(url, {
          method: isEdit ? 'PATCH' : 'POST',
          headers: { 'Content-Type': 'application/json', 'X-Portal-Control': '1' },
          body: JSON.stringify(payload),
        });
        if (res.status === 401) { redirectToLogin(); return; }
        const body = await res.json().catch(() => ({}));
        if (!res.ok) {
          showToast(body.detail || '保存项目失败');
          return;
        }
        launchProjDialog?.close();
        if (!isEdit && body.project?.code) {
          launchState.launchSelectedCode = body.project.code;
          launchState.launchSelectedStepId = body.project.current_step_id || 'step1';
        }
        showToast(isEdit ? '已更新立项信息' : `已创建工作流项目 ${body.project?.code || ''}`);
        await fetchLaunchProjects(true);
      } catch (err) {
        showToast('请求失败：' + (err.message || '网络异常'));
      }
    });
  }

  window.LaunchView = {
    init(h) {
      host = h;
      bindLaunchEvents();
      fetchLaunchProjects();
    },
    buildView: buildLaunchView,
    onActivate: () => fetchLaunchProjects(),
    fetchLaunchProjects,
    getCount: () => launchState.launch?.summary?.total ?? 0,
  };
})();
