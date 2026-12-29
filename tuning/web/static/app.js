/* OHCG 任务控制台 · 原生 JS 前端（无第三方库、无外部请求）
 * 三视图：调优工作台 / 装配画布 / 终端预览
 * 所有渲染文本均经 esc() 转义；所有指标来自后端确定性仿真模型，非真机实测。
 */
(() => {
  'use strict';

  const $ = (selector, root = document) => root.querySelector(selector);
  const $$ = (selector, root = document) => Array.from(root.querySelectorAll(selector));

  const ESC_MAP = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' };
  const esc = (value) => String(value === null || value === undefined ? '' : value).replace(/[&<>"']/g, (ch) => ESC_MAP[ch]);
  const clamp = (value, min, max) => Math.max(min, Math.min(max, value));
  const round1 = (value) => Math.round(value * 10) / 10;
  const icon = (name, cls = '') => `<svg class="icon${cls ? ` ${cls}` : ''}" aria-hidden="true"><use href="#i-${esc(name)}"></use></svg>`;
  const cssUrl = (path) => path.split('/').map(encodeURIComponent).join('/');
  const fmt = (value, digits = 2) => (value === null || value === undefined || Number.isNaN(Number(value)) ? '—' : Number(value).toFixed(digits));
  const signed = (value, digits = 2) => {
    const n = Number(value);
    if (!Number.isFinite(n)) return '—';
    return `${n > 0 ? '+' : n < 0 ? '−' : ''}${Math.abs(n).toFixed(digits)}`;
  };

  const COMP_ICON = {
    telemetry_value: 'bolt',
    timeline_chart: 'sliders',
    threshold_gauge: 'warning',
    attitude_indicator: 'compass',
    power_bus: 'bolt',
    link_status: 'dish',
    storage_status: 'database',
    mode_status: 'target',
  };
  const COMP_ACCENT = {
    telemetry_value: '#4cc9f0',
    timeline_chart: '#4cc9f0',
    threshold_gauge: '#f5b942',
    attitude_indicator: '#f5b942',
    power_bus: '#54e6a5',
    link_status: '#54e6a5',
    storage_status: '#9c8cff',
    mode_status: '#8ca7ff',
  };
  const CAT_LABEL = {
    refresh: '刷新策略',
    memory: '历史缓冲',
    animation: '持续动效',
    visual: '绘制开销',
    alarm: '告警防抖',
  };
  const PRIORITY_LABEL = { high: '高影响', medium: '中影响', low: '低影响' };
  const STATE_CLASS = {
    draft: 'draft',
    validated: 'validated',
    validation_failed: 'failed',
    generated: 'generated',
    tuned: 'tuned',
    archived: 'archived',
  };
  const FALLBACK_STATES = {
    draft: '草稿',
    validated: '已校验',
    validation_failed: '校验失败',
    generated: '已生成',
    tuned: '已调优',
    archived: '已归档',
  };

  class ApiError extends Error {
    constructor(message, payload, status) {
      super(message);
      this.name = 'ApiError';
      this.payload = payload || null;
      this.status = status || 0;
    }
  }

  const S = {
    meta: null,
    snapshot: null,
    view: 'workbench',
    busy: false,
    booted: false,
    sim: { scenario: 'jitter', fps: 30, duration: 6, paramCount: 9 },
    lastReportId: undefined,
    selectedAdvice: new Set(),
    selectedComponentId: null,
    collapsedDirs: new Set(),
    treeKey: null,
    treeData: null,
    treeLoading: false,
    openFilePath: null,
    drawer: null,
    previewScenario: 'normal',
    previewTick: 0,
    paletteDragging: false,
    drag: null,
  };

  // ------------------------------------------------------------------ API 与反馈
  async function api(path, options = {}) {
    const method = options.method || 'GET';
    const init = { method, headers: {} };
    if (options.body !== undefined) {
      init.headers['Content-Type'] = 'application/json';
      init.body = JSON.stringify(options.body);
    }
    let response;
    try {
      response = await fetch(path, init);
    } catch (err) {
      throw new ApiError('无法连接本地服务，请确认 Flask 正在运行。', null, 0);
    }
    let data = null;
    try {
      data = await response.json();
    } catch (err) {
      data = null;
    }
    if (!response.ok) {
      const error = (data && data.error) || {};
      throw new ApiError(error.message || `请求失败（HTTP ${response.status}）`, data, response.status);
    }
    return data;
  }

  function toast(message, type = 'info', detail = '') {
    const root = $('#toastRoot');
    if (!root) return;
    const iconName = type === 'error' ? 'fail' : type === 'success' ? 'pass' : type === 'warning' ? 'warning' : 'info';
    const el = document.createElement('div');
    el.className = `toast toast--${type}`;
    el.setAttribute('role', type === 'error' ? 'alert' : 'status');
    el.innerHTML = `
      <span class="toast-ico">${icon(iconName)}</span>
      <div class="toast-copy"><b>${esc(message)}</b>${detail ? `<small>${esc(detail)}</small>` : ''}</div>
      <button type="button" class="toast-close" aria-label="关闭提示">${icon('x', 'icon--sm')}</button>`;
    el.querySelector('.toast-close').addEventListener('click', () => removeToast(el));
    root.appendChild(el);
    while (root.children.length > 4) root.firstElementChild.remove();
    setTimeout(() => removeToast(el), type === 'error' ? 6800 : 4200);
  }

  function removeToast(el) {
    if (!el || !el.parentNode) return;
    el.classList.add('is-leaving');
    setTimeout(() => el.remove(), 220);
  }

  function setProgress(show, label = '') {
    const bar = $('#globalProgress');
    if (!bar) return;
    bar.hidden = !show;
    bar.setAttribute('aria-label', label || '操作进行中');
    document.body.classList.toggle('is-busy', show);
  }

  function stateLabel(state) {
    if (S.meta && S.meta.states && S.meta.states[state]) return S.meta.states[state];
    return FALLBACK_STATES[state] || state || '—';
  }

  function stateBadge(state, small = false) {
    const cls = STATE_CLASS[state] || 'draft';
    return `<span class="state-badge state-badge--${cls}${small ? ' state-badge--sm' : ''}"><i></i>${esc(stateLabel(state))}</span>`;
  }

  function errorDetail(err) {
    const error = err && err.payload && err.payload.error;
    const issues = error && error.details && error.details.issues;
    if (Array.isArray(issues) && issues.length) {
      return issues.slice(0, 2).map((item) => item.message || '').filter(Boolean).join('；');
    }
    if (error && error.details && error.details.rolled_back) return '已回滚到上一版本，原描述与状态未改变。';
    return '';
  }

  async function refreshStateQuiet() {
    try {
      const snap = await api('/api/state');
      applySnapshot(snap);
      renderAll();
    } catch (err) {
      /* 服务不可达时保持当前画面，由错误 toast 提示。 */
    }
  }

  async function handleActionError(err) {
    const message = (err && err.message) || '操作失败';
    toast(message, 'error', errorDetail(err));
    await refreshStateQuiet();
  }

  async function runAction(label, work) {
    if (S.busy) {
      toast('上一步操作仍在执行，请稍候…', 'info');
      return null;
    }
    S.busy = true;
    setProgress(true, label);
    try {
      return await work();
    } catch (err) {
      await handleActionError(err);
      return null;
    } finally {
      S.busy = false;
      setProgress(false);
      updateAnalyzeState();
      updateAdviceSelectionUI();
    }
  }

  // ------------------------------------------------------------------ 状态同步与派生数据
  function currentCard() {
    if (!S.snapshot) return null;
    return S.snapshot.project.cards.find((card) => card.id === S.snapshot.active_card_id) || null;
  }

  function currentReport() {
    return (S.snapshot && S.snapshot.active_report) || null;
  }

  function currentValidation() {
    if (!S.snapshot) return { ok: true, issues: [] };
    return S.snapshot.validation_by_card[S.snapshot.active_card_id] || { ok: true, issues: [], error_count: 0, warning_count: 0 };
  }

  function metaCardSize(size) {
    const found = S.meta && S.meta.cards.find((item) => item.id === size);
    return found || { id: size, label: size, width: 480, height: 270, max_components: 8, form_dimension: '', description: '' };
  }

  function metaComponent(type) {
    const found = S.meta && S.meta.components.find((item) => item.type === type);
    return found || { type, label: type, short: '?', category: '', description: '', default_width: 30, default_height: 30, default_props: {} };
  }

  function protocolParam(paramId) {
    if (!S.snapshot || !paramId) return null;
    return S.snapshot.project.protocol.find((param) => param.param_id === paramId) || null;
  }

  function materializeDefaults() {
    if (!S.meta) return;
    const d = S.meta.defaults || {};
    S.sim = { scenario: d.scenario || 'jitter', fps: d.fps || 30, duration: Number(d.duration_seconds || 6), paramCount: S.sim.paramCount || 9 };
    if (S.snapshot) {
      const len = S.snapshot.project.protocol.length || 9;
      S.sim.paramCount = len;
    }
  }

  function setSimFromReport(report) {
    if (!report || !report.simulation) return;
    const sim = report.simulation;
    const fallbackCount = S.snapshot ? S.snapshot.project.protocol.length || 9 : 9;
    S.sim = {
      scenario: sim.scenario || 'jitter',
      fps: Number(sim.fps || 30),
      duration: Number(sim.duration_seconds || 6),
      paramCount: sim.param_count === null || sim.param_count === undefined ? fallbackCount : Number(sim.param_count),
    };
  }

  function applySnapshot(snap) {
    const previousCardId = S.snapshot ? S.snapshot.active_card_id : null;
    S.snapshot = snap;
    const rid = snap.active_report_id || null;
    const report = snap.active_report || null;
    if (rid !== S.lastReportId) {
      S.lastReportId = rid;
      if (report) setSimFromReport(report);
      else materializeDefaults();
      S.selectedAdvice = new Set(report ? (report.advice || []).filter((a) => a.selected_by_default !== false).map((a) => a.id) : []);
    }
    if (previousCardId !== snap.active_card_id) {
      S.selectedComponentId = null;
      S.openFilePath = null;
      if (S.view === 'preview') S.previewTick = 0;
    }
    const card = currentCard();
    if (card && S.selectedComponentId && !card.components.some((c) => c.id === S.selectedComponentId)) {
      S.selectedComponentId = null;
    }
    if (card && S.view === 'assembly' && !S.selectedComponentId && card.components.length) {
      S.selectedComponentId = card.components[0].id;
    }
  }

  function paramOptions() {
    const base = (S.snapshot && S.snapshot.project.protocol.length) || 9;
    const options = [base];
    [128, 200].forEach((n) => { if (!options.includes(n)) options.push(n); });
    if (!options.includes(Number(S.sim.paramCount))) options.push(Number(S.sim.paramCount));
    return options.sort((a, b) => a - b).map((n) => ({ value: n, hint: n === base ? '当前协议' : n === 200 ? '上限' : '压力' }));
  }

  function isConfigDirty() {
    const report = currentReport();
    if (!report) return false;
    const sim = report.simulation || {};
    const reportCount = sim.param_count === null || sim.param_count === undefined ? (S.snapshot.project.protocol.length || 9) : Number(sim.param_count);
    return String(sim.scenario) !== String(S.sim.scenario)
      || Number(sim.fps) !== Number(S.sim.fps)
      || Number(sim.duration_seconds) !== Number(S.sim.duration)
      || reportCount !== Number(S.sim.paramCount);
  }

  // ------------------------------------------------------------------ 顶部栏 / 导航 / 工况
  function renderTopbar() {
    const root = $('#topbarMission');
    if (!root || !S.snapshot || !S.meta) return;
    const card = currentCard();
    if (!card) { root.innerHTML = ''; return; }
    const report = currentReport();
    const pendingClean = report && report.baseline_acceptance && report.baseline_acceptance.passed && (!report.advice || report.advice.length === 0);
    const stateText = report
      ? (report.status === 'completed'
        ? (report.verdict.a03_passed ? '报告已完成 · A-03 通过' : '报告已完成 · 仍有未达标项')
        : (pendingClean ? '基准分析 · 已满足 A-03' : '基准分析 · 等待回写'))
      : '尚无基准报告';
    root.innerHTML = `
      <span class="mission-chip"><span class="mission-k">工程</span><b>${esc(S.snapshot.project.name)}</b></span>
      <span class="mission-sep" aria-hidden="true"></span>
      <span class="mission-chip mission-chip--card"><span class="mission-k">卡片</span><b>${esc(card.name)}</b></span>
      ${stateBadge(card.state)}
      <span class="version-pill">v${esc(card.version)}</span>
      <span class="mission-report${report && report.status === 'completed' && report.verdict.a03_passed ? ' is-pass' : ''}">${esc(stateText)}</span>`;
    const py = $('#pyVersion');
    if (py && S.snapshot.server) py.textContent = S.snapshot.server.python;
  }

  function renderCardSwitcher() {
    const root = $('#cardSwitcher');
    if (!root || !S.snapshot) return;
    root.innerHTML = S.snapshot.project.cards.map((card) => {
      const active = card.id === S.snapshot.active_card_id;
      return `<button type="button" class="card-pill${active ? ' is-active' : ''}" data-card-id="${esc(card.id)}" aria-pressed="${active}" title="${esc(card.name)} · ${esc(stateLabel(card.state))} · v${esc(card.version)}">
        <span class="card-pill-dot card-pill-dot--${STATE_CLASS[card.state] || 'draft'}"></span>
        <span class="card-pill-name">${esc(card.name)}</span>
        <small>v${esc(card.version)}</small>
      </button>`;
    }).join('');
  }

  function renderSimControls() {
    if (!S.meta) return;
    const scenarioRoot = $('#simScenario');
    if (scenarioRoot) {
      scenarioRoot.innerHTML = Object.entries(S.meta.scenarios).map(([key, label]) => `
        <button type="button" class="seg-item${S.sim.scenario === key ? ' is-active' : ''}" role="radio" aria-checked="${S.sim.scenario === key}" data-scenario="${esc(key)}" title="${esc(label)}场景">
          <span class="seg-dot seg-dot--${esc(key)}"></span>${esc(label)}
        </button>`).join('');
    }
    const scaleRoot = $('#simParamScale');
    if (scaleRoot) {
      scaleRoot.innerHTML = paramOptions().map((item) => `
        <button type="button" class="seg-item seg-item--param${Number(S.sim.paramCount) === item.value ? ' is-active' : ''}" role="radio" aria-checked="${Number(S.sim.paramCount) === item.value}" data-param-scale="${item.value}">
          <span class="seg-param">${item.value}</span><small>${esc(item.hint)}</small>
        </button>`).join('');
    }
    const fps = $('#simFps');
    const out = $('#simFpsValue');
    const fpsNow = clamp(Number(S.sim.fps) || 30, 1, 30);
    if (fps) {
      fps.value = String(fpsNow);
      fps.style.setProperty('--fill', `${((fpsNow - 1) / 29) * 100}%`);
    }
    if (out) out.textContent = String(fpsNow);
    const dur = $('#simDuration');
    if (dur) {
      const value = Number(S.sim.duration);
      if (!Array.from(dur.options).some((opt) => Number(opt.value) === value)) {
        const opt = document.createElement('option');
        opt.value = String(value);
        opt.textContent = `${value} 秒`;
        dur.appendChild(opt);
      }
      dur.value = String(value);
    }
    updateAnalyzeState();
  }

  function updateAnalyzeState() {
    const btn = $('#btnAnalyze');
    const label = $('#btnAnalyzeLabel');
    const state = $('#simState');
    if (!btn || !label || !state) return;
    const report = currentReport();
    const dirty = isConfigDirty();
    btn.disabled = Boolean(S.busy);
    if (!report) label.textContent = '运行基准仿真';
    else if (report.status === 'awaiting_writeback') label.textContent = dirty ? '按当前配置运行基准' : '重新运行基准仿真';
    else label.textContent = dirty ? '按当前配置重新分析' : '重新运行基准仿真';
    if (!report) state.textContent = '尚无基准报告 · 点击运行';
    else if (report.status === 'awaiting_writeback') {
      if (dirty) state.textContent = '配置已修改 · 尚未重新分析';
      else if (report.baseline_acceptance && report.baseline_acceptance.passed && report.advice.length === 0) state.textContent = '基准已满足 A-03 · 无需回写';
      else state.textContent = `基准就绪 · ${report.advice.length} 条建议待选择`;
    }
    else state.textContent = dirty ? '配置已修改 · 可开始下一轮分析' : (report.verdict.a03_passed ? '复测通过 · 可导出报告' : '复测完成 · 仍有未达标项');
    state.className = `config-state${report && report.status === 'completed' && report.verdict.a03_passed && !dirty ? ' is-pass' : ''}${dirty ? ' is-dirty' : ''}`;
  }

  function syncViewUI() {
    $$('.view-tab').forEach((tab) => {
      const active = tab.dataset.view === S.view;
      tab.classList.toggle('is-active', active);
      tab.setAttribute('aria-selected', String(active));
      tab.tabIndex = active ? 0 : -1;
    });
    $$('.view').forEach((section) => {
      section.hidden = section.id !== `view-${S.view}`;
    });
    const bar = $('#viewbar');
    if (bar) bar.dataset.view = S.view;
  }

  function setView(view) {
    if (!['workbench', 'assembly', 'preview'].includes(view)) return;
    if (S.view !== view) closeDrawer(false);
    S.view = view;
    syncViewUI();
    try {
      history.replaceState(null, '', `#${view}`);
    } catch (err) { /* file:// 等环境忽略 */ }
    renderActiveView();
    window.scrollTo({ top: 0, behavior: 'smooth' });
  }

  function renderAll() {
    if (!S.meta || !S.snapshot) return;
    renderTopbar();
    renderCardSwitcher();
    renderSimControls();
    syncViewUI();
    renderActiveView();
  }

  function renderActiveView() {
    if (!S.meta || !S.snapshot) return;
    if (S.view === 'workbench') renderWorkbench();
    else if (S.view === 'assembly') renderAssembly();
    else renderPreview();
  }

  // ------------------------------------------------------------------ 生成工程树与抽屉
  function buildTree(files) {
    const root = { name: '', path: '', dirs: new Map(), files: [] };
    files.forEach((file) => {
      const parts = file.path.split('/');
      let node = root;
      let path = '';
      parts.slice(0, -1).forEach((part) => {
        path = path ? `${path}/${part}` : part;
        if (!node.dirs.has(part)) node.dirs.set(part, { name: part, path, dirs: new Map(), files: [] });
        node = node.dirs.get(part);
      });
      node.files.push({ ...file, name: parts[parts.length - 1] });
    });
    return root;
  }

  function fileIcon(file) {
    if (file.kind === 'arkts' || file.kind === 'typescript') return 'code';
    if (file.kind === 'config') return 'sliders';
    if (file.kind === 'doc') return 'file';
    if (file.kind === 'binary') return 'package';
    return 'file';
  }

  function renderTree(node, depth = 0) {
    let html = '';
    const dirs = Array.from(node.dirs.values()).sort((a, b) => a.name.localeCompare(b.name));
    const files = node.files.slice().sort((a, b) => a.name.localeCompare(b.name));
    dirs.forEach((dir) => {
      const expanded = !S.collapsedDirs.has(dir.path);
      html += `<button type="button" class="tree-row tree-row--dir" data-action="toggle-dir" data-dir="${esc(dir.path)}" aria-expanded="${expanded}" style="--depth:${depth}">
        ${icon('chevron-down', 'tree-caret')}${icon('folder', 'tree-folder')}<span class="tree-name">${esc(dir.name)}</span>
      </button>`;
      if (expanded) html += renderTree(dir, depth + 1);
    });
    files.forEach((file) => {
      const active = S.openFilePath === file.path;
      html += `<button type="button" class="tree-row tree-row--file${active ? ' is-open-file' : ''}" data-action="open-file" data-path="${esc(file.path)}" title="${esc(file.path)}" style="--depth:${depth}">
        ${icon(fileIcon(file), 'tree-ico')}<span class="tree-name">${esc(file.name)}</span><span class="tree-size">${esc(file.bytes)} B</span>
      </button>`;
    });
    return html;
  }

  function renderGenPanel() {
    const root = $('#genPanel');
    if (!root || !S.snapshot) return;
    const card = currentCard();
    if (!card) { root.innerHTML = ''; return; }
    let body = '';
    if (S.treeLoading) {
      body = `<div class="skeleton-tree" aria-label="正在读取生成工程">
        <span></span><span></span><span></span><span></span><span></span><span></span><span></span>
      </div>`;
    } else if (S.treeData) {
      const tree = S.treeData;
      const manifest = tree.manifest || {};
      const hits = manifest.template_hits ?? '—';
      const total = manifest.component_count ?? '—';
      const shortDigest = (tree.content_digest || '').slice(0, 10);
      body = `
        <div class="artifact-meta">
          <div class="artifact-meta-row"><span>模板命中</span><b>${esc(hits)} / ${esc(total)}</b></div>
          <div class="artifact-meta-row"><span>文件</span><b>${tree.files.length} 个</b></div>
          <div class="artifact-meta-row"><span>校验值</span><code title="${esc(tree.content_digest)}">${esc(shortDigest)}…</code></div>
        </div>
        <div class="artifact-actions">
          <a class="btn btn--outline btn--xs" href="/api/cards/${encodeURIComponent(card.id)}/export" download>${icon('download', 'icon--sm')}导出 zip</a>
          <button type="button" class="btn btn--ghost btn--xs" data-action="refresh-tree">${icon('rotate', 'icon--sm')}刷新</button>
        </div>
        <div class="tree" role="tree" aria-label="生成工程文件树">${renderTree(buildTree(tree.files))}</div>
        <div class="tree-hint">${icon('info', 'icon--sm')}<span>点击文件可查看生成源码；只读预览</span></div>`;
    } else {
      body = `
        <div class="empty empty--compact">
          <span class="empty-ico">${icon('package')}</span>
          <h3>尚无生成工程</h3>
          <p>当前卡片版本 v${esc(card.version)} 还没有生成产物。可以在装配画布校验并生成，或直接运行基准仿真。</p>
          <div class="empty-actions">
            <button type="button" class="btn btn--primary btn--xs" data-action="generate-card">${icon('package', 'icon--sm')}校验并生成</button>
            <button type="button" class="btn btn--outline btn--xs" data-action="goto-assembly">${icon('layers', 'icon--sm')}去装配画布</button>
          </div>
        </div>`;
    }
    root.innerHTML = `
      <div class="panel-head panel-head--compact">
        <div><span class="panel-eyebrow">GENERATED ARTIFACT</span><h2>生成工程</h2></div>
        <span class="version-pill version-pill--small">v${esc(card.version)}</span>
      </div>
      <div class="artifact-directory"><span class="live-dot live-dot--cyan"></span><code>${esc((S.treeData && S.treeData.directory) || `ohcg-demo/${card.id}/${card.version}`)}</code></div>
      ${body}`;
  }

  async function refreshGeneratedTree(force = false) {
    const card = currentCard();
    if (!card) return;
    const key = `${card.id}@${card.version}`;
    if (!force && S.treeKey === key && S.treeData) {
      renderGenPanel();
      return;
    }
    S.treeKey = key;
    const known = S.snapshot && S.snapshot.generation_by_card && S.snapshot.generation_by_card[card.id];
    if (!known) {
      S.treeLoading = false;
      S.treeData = null;
      renderGenPanel();
      return;
    }
    S.treeLoading = true;
    S.treeData = null;
    renderGenPanel();
    try {
      const data = await api(`/api/cards/${encodeURIComponent(card.id)}/generated`);
      if (S.treeKey !== key) return;
      S.treeData = data;
      S.treeLoading = false;
      renderGenPanel();
    } catch (err) {
      if (S.treeKey !== key) return;
      S.treeLoading = false;
      S.treeData = null;
      renderGenPanel();
    }
  }

  function closeDrawer(restoreFocus = true) {
    const root = $('#drawerRoot');
    if (!root) return;
    const wasOpen = !root.hidden;
    root.hidden = true;
    root.innerHTML = '';
    document.body.classList.remove('has-drawer');
    S.drawer = null;
    if (restoreFocus && wasOpen) {
      const active = $('.tree-row--file.is-open-file');
      if (active) active.focus();
    }
  }

  function renderDrawer() {
    const root = $('#drawerRoot');
    if (!root) return;
    if (!S.drawer) { root.hidden = true; root.innerHTML = ''; return; }
    const { path, data } = S.drawer;
    const baseName = path.split('/').pop();
    const isBinary = data.binary;
    const content = isBinary ? '这是一个二进制资源文件，无法在文本抽屉中显示。请导出工程 zip 后使用图像工具查看。' : (data.content || '（空文件）');
    root.hidden = false;
    root.innerHTML = `
      <div class="drawer-backdrop" data-action="close-drawer"></div>
      <aside class="file-drawer" role="dialog" aria-modal="true" aria-label="生成工程文件预览">
        <header class="drawer-head">
          <div class="drawer-title-wrap">
            <span class="panel-eyebrow">ARTIFACT PREVIEW · READ ONLY</span>
            <h2>${esc(baseName)}</h2>
            <div class="drawer-path">${icon('folder', 'icon--sm')}<span>${esc(path)}</span></div>
          </div>
          <div class="drawer-actions">
            <button type="button" class="btn btn--outline btn--xs" data-action="copy-file" ${isBinary ? 'disabled' : ''}>${icon('copy', 'icon--sm')}复制</button>
            <button type="button" class="icon-btn" data-action="close-drawer" aria-label="关闭文件预览">${icon('x')}</button>
          </div>
        </header>
        <div class="drawer-sub">
          <span class="lang-badge">${esc((data.language || 'text').toUpperCase())}</span>
          <span>${esc(data.bytes ?? 0)} bytes</span>
          <span>来自当前卡片生成目录</span>
        </div>
        <pre class="code-view" tabindex="0"><code>${esc(content)}</code></pre>
      </aside>`;
    document.body.classList.add('has-drawer');
    const closeBtn = $('.file-drawer [data-action="close-drawer"]');
    if (closeBtn) closeBtn.focus();
  }

  async function openGeneratedFile(path) {
    const card = currentCard();
    if (!card || !S.treeData) return;
    S.openFilePath = path;
    renderGenPanel();
    try {
      const data = await api(`/api/cards/${encodeURIComponent(card.id)}/generated/file?path=${encodeURIComponent(path)}`);
      S.drawer = { path, data };
      renderDrawer();
    } catch (err) {
      toast(err.message || '读取生成文件失败', 'error');
    }
  }

  // ------------------------------------------------------------------ 终端/画布组件示意渲染
  function hashPhase(text) {
    let hash = 0;
    for (let i = 0; i < String(text).length; i += 1) hash = (hash * 31 + String(text).charCodeAt(i)) % 360;
    return (hash * Math.PI) / 180;
  }

  function previewValue(param, scenario, tick = 0) {
    if (!param) return null;
    const span = (param.range_max - param.range_min) || 1;
    let value;
    if (scenario === 'overlimit') {
      if (param.upper_limit !== null && param.upper_limit !== undefined) value = param.upper_limit + span * 0.08;
      else if (param.lower_limit !== null && param.lower_limit !== undefined) value = param.lower_limit - span * 0.08;
      else value = param.range_min + span * 0.95;
    } else if (scenario === 'jitter') {
      const boundary = param.upper_limit !== null && param.upper_limit !== undefined
        ? param.upper_limit
        : param.lower_limit !== null && param.lower_limit !== undefined
          ? param.lower_limit
          : param.range_min + span * 0.5;
      const delta = span * 0.025;
      value = boundary + (tick % 2 === 0 ? delta : -delta);
    } else {
      value = param.range_min + span * (0.45 + 0.12 * Math.sin(hashPhase(param.param_id) + tick * 0.65));
      value = clamp(value, param.range_min, param.range_max);
    }
    const places = clamp(Number(param.decimals ?? 1), 0, 4);
    return Number(value.toFixed(places));
  }

  function alarmActive(alarm, value) {
    if (!alarm || value === null || value === undefined) return false;
    if (alarm.condition === 'above') return alarm.upper !== null && alarm.upper !== undefined && value > alarm.upper;
    if (alarm.condition === 'below') return alarm.lower !== null && alarm.lower !== undefined && value < alarm.lower;
    if (alarm.condition === 'outside') {
      return (alarm.lower !== null && alarm.lower !== undefined && value < alarm.lower)
        || (alarm.upper !== null && alarm.upper !== undefined && value > alarm.upper);
    }
    return false;
  }

  function buildSparkSeries(comp, param, scenario, tick) {
    const n = 28;
    const rangeMin = comp.binding ? Number(comp.binding.range_min) : (param ? Number(param.range_min) : 0);
    const rangeMax = comp.binding ? Number(comp.binding.range_max) : (param ? Number(param.range_max) : 100);
    const span = (rangeMax - rangeMin) || 1;
    const values = [];
    for (let i = 0; i < n; i += 1) {
      let value;
      if (param && scenario === 'overlimit') {
        const base = param.upper_limit !== null && param.upper_limit !== undefined
          ? param.upper_limit + span * 0.08
          : param.lower_limit !== null && param.lower_limit !== undefined
            ? param.lower_limit - span * 0.08
            : rangeMin + span * 0.92;
        value = base + Math.sin(i * 0.5 + tick) * span * 0.015;
      } else if (param && scenario === 'jitter') {
        const boundary = param.upper_limit !== null && param.upper_limit !== undefined
          ? param.upper_limit
          : param.lower_limit !== null && param.lower_limit !== undefined
            ? param.lower_limit
            : rangeMin + span * 0.5;
        value = boundary + (i % 2 === 0 ? 1 : -1) * span * 0.06;
      } else {
        const phase = hashPhase(param ? param.param_id : comp.id);
        value = rangeMin + span * (0.46 + 0.24 * Math.sin(phase + i * 0.36 + tick * 0.4) + 0.05 * Math.sin(i * 1.3));
      }
      values.push(clamp((value - rangeMin) / span, 0.02, 0.98));
    }
    return values;
  }

  function sparkSvg(comp, param, scenario, tick) {
    const values = buildSparkSeries(comp, param, scenario, tick);
    const W = 100;
    const H = 40;
    const coords = values.map((v, i) => [(i / (values.length - 1)) * W, H - 4 - v * (H - 8)]);
    const line = coords.map((p, i) => `${i === 0 ? 'M' : 'L'}${p[0].toFixed(1)} ${p[1].toFixed(1)}`).join(' ');
    const area = `${line} L${W} ${H} L0 ${H} Z`;
    const last = coords[coords.length - 1];
    return `<svg class="spark" viewBox="0 0 ${W} ${H}" preserveAspectRatio="none" aria-hidden="true">
      <path class="spark-area" d="${area}"></path>
      <path class="spark-line" d="${line}"></path>
      <circle class="spark-dot" cx="${last[0].toFixed(1)}" cy="${last[1].toFixed(1)}" r="1.7"></circle>
    </svg>`;
  }

  function alarmColor(comp) {
    if (comp.alarm && S.meta && S.meta.alarm_levels && S.meta.alarm_levels[comp.alarm.level]) {
      return S.meta.alarm_levels[comp.alarm.level].color;
    }
    return '#f5b942';
  }

  function componentContent(comp, scenario = 'normal', tick = 0) {
    const meta = metaComponent(comp.type);
    const param = comp.binding ? protocolParam(comp.binding.param_id) : null;
    const title = (comp.props && comp.props.title) || comp.name || meta.label;
    const type = comp.type;
    const hasValue = Boolean(comp.binding && param);
    const value = hasValue ? previewValue(param, scenario, tick) : null;
    const alarmOn = hasValue && alarmActive(comp.alarm, value);
    const accent = alarmOn ? alarmColor(comp) : (COMP_ACCENT[type] || '#4cc9f0');
    const unit = comp.binding ? String(comp.binding.unit || '') : (param ? String(param.unit || '') : '');
    const decimals = comp.binding ? clamp(Number(comp.binding.decimals ?? 1), 0, 4) : (param ? Number(param.decimals ?? 1) : 1);
    const valueText = value === null ? '—' : value.toFixed(decimals);
    const rangeMin = comp.binding ? Number(comp.binding.range_min) : 0;
    const rangeMax = comp.binding ? Number(comp.binding.range_max) : 100;
    const pct = hasValue ? clamp(((value - rangeMin) / ((rangeMax - rangeMin) || 1)) * 100, 0, 100) : 0;
    const paramName = param ? param.name : '未绑定遥测参数';
    const paramId = comp.binding ? comp.binding.param_id : '未绑定';
    const alarmLevel = comp.alarm && S.meta && S.meta.alarm_levels && S.meta.alarm_levels[comp.alarm.level]
      ? S.meta.alarm_levels[comp.alarm.level].label
      : '';
    const alarmOnText = alarmOn ? `告警 · ${alarmLevel}` : (comp.alarm ? '守护中' : '未配置');

    const head = (right) => `<div class="cv-head"><span class="cv-title">${esc(title)}</span><span class="cv-mini">${esc(right)}</span></div>`;

    if (type === 'telemetry_value') {
      return `<div class="cv cv--value" style="--accent:${accent}">
        ${head(alarmOn ? `告警 · ${alarmLevel}` : paramId)}
        <div class="cv-big"><span>${esc(valueText)}</span><small>${esc(unit)}</small></div>
        <div class="cv-sub"><span>${esc(paramName)}</span>${alarmOn ? '<i class="cv-alarm-dot"></i>' : ''}</div>
      </div>`;
    }

    if (type === 'timeline_chart') {
      const history = Number((comp.props && comp.props.history_points) || 360);
      const downsample = Boolean(comp.props && comp.props.downsample);
      let thresholdLine = '';
      if (comp.alarm && hasValue) {
        const bound = comp.alarm.condition === 'below' ? comp.alarm.lower : comp.alarm.upper;
        if (bound !== null && bound !== undefined && rangeMax > rangeMin) {
          const ty = clamp(100 - ((bound - rangeMin) / (rangeMax - rangeMin)) * 100, 4, 96);
          thresholdLine = `<i class="cv-threshold" style="top:${ty.toFixed(1)}%"></i>`;
        }
      }
      return `<div class="cv cv--chart" style="--accent:${accent}">
        ${head(`${hasValue ? esc(valueText) : '—'} ${esc(unit)}`)}
        <div class="cv-chart">
          ${sparkSvg(comp, param, scenario, tick)}
          ${thresholdLine}
          <span class="cv-chart-tag">${history} 点${downsample ? ' · 降采样' : ''}</span>
        </div>
        <div class="cv-sub"><span>${esc(paramName)}</span><span>${esc(paramId)}</span></div>
      </div>`;
    }

    if (type === 'threshold_gauge') {
      const lower = comp.alarm && comp.alarm.lower !== null && comp.alarm.lower !== undefined ? comp.alarm.lower : rangeMin;
      const upper = comp.alarm && comp.alarm.upper !== null && comp.alarm.upper !== undefined ? comp.alarm.upper : rangeMax;
      const upperPct = rangeMax > rangeMin ? clamp(((upper - rangeMin) / (rangeMax - rangeMin)) * 100, 0, 100) : 100;
      return `<div class="cv cv--gauge" style="--accent:${accent}">
        ${head(alarmOn ? `告警 · ${alarmLevel}` : alarmOnText)}
        <div class="cv-gauge-row">
          <div class="cv-big cv-big--gauge"><span>${esc(valueText)}</span><small>${esc(unit)}</small></div>
          <span class="cv-gauge-bounds">${esc(fmt(lower, 0))} — ${esc(fmt(upper, 0))}</span>
        </div>
        <div class="cv-meter"><span style="width:${pct.toFixed(1)}%"></span><i style="left:${upperPct.toFixed(1)}%"></i></div>
        <div class="cv-sub"><span>${esc(paramName)}</span><span>${comp.alarm ? `${esc(comp.alarm.debounce_samples)} 样本防抖` : '无告警规则'}</span></div>
      </div>`;
    }

    if (type === 'attitude_indicator') {
      const pitch = value === null ? 0 : Number(value);
      const shift = clamp(pitch / 90 * 20, -20, 20);
      const roll = clamp(pitch / 90 * 15, -15, 15);
      return `<div class="cv cv--attitude" style="--accent:${accent}">
        ${head('ATT')}
        <div class="cv-att-body">
          <div class="att-dial"><div class="att-horizon" style="transform: translateY(${shift.toFixed(1)}px) rotate(${roll.toFixed(1)}deg)"></div><span class="att-wing"></span><span class="att-pip"></span></div>
          <div class="att-read"><b>${esc(valueText)}<small>${esc(unit || '°')}</small></b><span>${esc(paramName)}</span></div>
        </div>
      </div>`;
    }

    if (type === 'power_bus') {
      return `<div class="cv cv--power" style="--accent:${accent}">
        ${head('PWR')}
        <div class="cv-big"><span>${esc(valueText)}</span><small>${esc(unit)}</small></div>
        <div class="cv-meter cv-meter--soft"><span style="width:${pct.toFixed(1)}%"></span></div>
        <div class="cv-sub"><span>${esc(paramName)}</span><span>供电健康</span></div>
      </div>`;
    }

    // 链接 / 存储 / 工作模式等状态卡
    const statusIcon = COMP_ICON[type] || 'target';
    const showBar = type === 'link_status' || type === 'storage_status';
    return `<div class="cv cv--status" style="--accent:${accent}">
      ${head(type === 'link_status' ? 'LINK' : type === 'storage_status' ? 'SSD' : 'MODE')}
      <div class="cv-status-ico"><span class="cv-status-ring">${icon(statusIcon, 'icon--sm')}</span></div>
      <div class="cv-status-val"><b>${esc(valueText)}</b><small>${esc(unit)}</small></div>
      ${showBar ? `<div class="cv-meter cv-meter--soft"><span style="width:${pct.toFixed(1)}%"></span></div>` : ''}
      <div class="cv-sub"><span>${esc(paramName)}</span></div>
    </div>`;
  }

  // ------------------------------------------------------------------ 视图一：调优工作台
  function metricCard(spec, report) {
    const after = report.after;
    const completed = report.status === 'completed' && Boolean(after);
    const beforeValue = Number(report.baseline[spec.key]);
    const afterValue = completed ? Number(after[spec.key]) : null;
    const display = completed ? afterValue : beforeValue;
    const checks = (completed ? report.after_acceptance : report.baseline_acceptance) || { checks: [] };
    const check = (checks.checks || []).find((item) => item.id === spec.checkId);
    const passed = check ? Boolean(check.passed) : false;
    const scale = Math.max(beforeValue || 0, afterValue || 0, spec.threshold) * (spec.key === 'render_fps' ? 1.08 : 1.1) || 1;
    const pctBefore = clamp((beforeValue / scale) * 100, 2, 100);
    const pctAfter = completed ? clamp((afterValue / scale) * 100, 2, 100) : 0;
    const thresholdPct = clamp((spec.threshold / scale) * 100, 0, 100);
    let deltaText = '—';
    let deltaGood = true;
    if (completed) {
      if (spec.key === 'render_fps') {
        deltaText = `${signed(afterValue - beforeValue)} fps`;
        deltaGood = afterValue >= beforeValue;
      } else if (spec.key === 'avg_frame_time_ms') {
        deltaText = `减少 ${fmt(beforeValue - afterValue, 2)} ms`;
        deltaGood = afterValue <= beforeValue;
      } else {
        deltaText = `下降 ${fmt(beforeValue - afterValue, 2)} pp`;
        deltaGood = afterValue <= beforeValue;
      }
    }
    return `<article class="metric-card metric-card--${spec.key} ${passed ? 'is-pass' : 'is-fail'}">
      <div class="metric-top">
        <span class="metric-label">${icon(spec.icon, 'icon--sm')}${esc(spec.label)}</span>
        <span class="metric-status ${passed ? 'is-pass' : 'is-fail'}">${passed ? icon('check', 'icon--xs') : icon('x', 'icon--xs')}${check ? (passed ? '达标' : '未达标') : '待判定'}</span>
      </div>
      <div class="metric-value"><b>${fmt(display, spec.digits)}</b><span class="metric-unit">${esc(spec.unit)}</span><small>${completed ? '复测' : '基准'}</small></div>
      <div class="metric-bars" aria-hidden="true">
        <div class="bar-row"><span class="bar-k">基准</span><div class="bar-track"><span class="bar-threshold" style="left:${thresholdPct.toFixed(1)}%"></span><span class="bar-fill bar-fill--base" style="width:${pctBefore.toFixed(1)}%"></span></div><span class="bar-v">${fmt(beforeValue, spec.digits)}</span></div>
        <div class="bar-row bar-row--after"><span class="bar-k">复测</span><div class="bar-track"><span class="bar-threshold" style="left:${thresholdPct.toFixed(1)}%"></span><span class="bar-fill bar-fill--after" style="width:${pctAfter.toFixed(1)}%"></span></div><span class="bar-v">${completed ? fmt(afterValue, spec.digits) : '待复测'}</span></div>
      </div>
      <div class="metric-foot"><span>验收线 ${esc(spec.criterion)}</span><span class="metric-delta ${completed ? (deltaGood ? 'is-good' : 'is-bad') : 'is-pending'}">${completed ? esc(deltaText) : '等待回写复测'}</span></div>
    </article>`;
  }

  function renderMetricsPanel() {
    const root = $('#metricsPanel');
    if (!root || !S.snapshot) return;
    const card = currentCard();
    const report = currentReport();
    if (!card) { root.innerHTML = ''; return; }
    if (!report) {
      root.innerHTML = `
        <div class="empty empty--hero">
          <span class="empty-orbit" aria-hidden="true"><i></i><b>${icon('target')}</b></span>
          <span class="panel-eyebrow">A-03 / SIMULATION VERDICT</span>
          <h2>当前卡片尚无基准报告</h2>
          <p>点击「运行基准仿真」将按所选场景、注入帧率与参数规模生成一轮确定性仿真，并输出 A-03 指标与可回写的调优建议。</p>
          <div class="empty-actions">
            <button type="button" class="btn btn--primary" data-action="run-analyze">${icon('play', 'icon--sm')}运行基准仿真</button>
            <button type="button" class="btn btn--outline" data-action="goto-assembly">${icon('layers', 'icon--sm')}先到装配画布</button>
          </div>
          <small>${icon('shield', 'icon--sm')}仿真模型口径 · 不是 DevEco 真机实测</small>
        </div>`;
      return;
    }
    const sim = report.simulation || {};
    const scenarioLabel = (S.meta.scenarios && S.meta.scenarios[sim.scenario]) || sim.scenario;
    const after = report.after;
    const completed = report.status === 'completed' && Boolean(after);
    const checks = (completed ? report.after_acceptance : report.baseline_acceptance) || { passed: false, checks: [] };
    const passedCount = (checks.checks || []).filter((c) => c.passed).length;
    const totalCount = (checks.checks || []).length || 3;
    const headline = report.verdict.headline || '';
    let verdictClass = 'pending';
    let verdictIcon = 'pending';
    let verdictTitle = '基准分析 · 等待回写';
    if (completed) {
      verdictClass = report.verdict.a03_passed ? 'pass' : 'fail';
      verdictIcon = report.verdict.a03_passed ? 'pass' : 'fail';
      verdictTitle = report.verdict.a03_passed ? 'A-03 调优通过' : '复测仍未完全达标';
    } else if (report.baseline_acceptance.passed) {
      verdictClass = 'pass';
      verdictIcon = 'pass';
      verdictTitle = '基准已满足 A-03';
    } else {
      verdictClass = 'fail';
      verdictIcon = 'fail';
      verdictTitle = '基准未通过 A-03';
    }
    const specs = [
      { key: 'render_fps', label: '渲染帧率', icon: 'monitor', unit: 'fps', digits: 2, threshold: 30, criterion: '≥ 30 fps', checkId: 'A-03-fps' },
      { key: 'avg_frame_time_ms', label: '平均单帧耗时', icon: 'cpu', unit: 'ms', digits: 2, threshold: 16, criterion: '≤ 16 ms', checkId: 'A-03-frame-time' },
      { key: 'memory_growth_pct', label: '内存增长', icon: 'database', unit: '%', digits: 2, threshold: 10, criterion: '≤ 10%', checkId: 'A-03-memory' },
    ];
    const dropAfter = completed ? after.dropped_frames : null;
    const dropTotal = completed ? after.total_frames : report.baseline.total_frames;
    const alarmAfter = completed ? after.alarm_switches_per_second : null;
    const p95After = completed ? after.p95_frame_time_ms : null;
    const workAfter = completed ? after.render_work_ms_per_second : null;
    const stat = (label, a, b, unit, sub) => `
      <div class="stat-tile">
        <span class="stat-label">${esc(label)}</span>
        <div class="stat-values"><b>${esc(a)}</b><i>${icon('arrow-right', 'icon--xs')}</i><strong>${esc(b)}</strong><small>${esc(unit)}</small></div>
        <span class="stat-sub">${sub}</span>
      </div>`;
    root.innerHTML = `
      <div class="metrics-head">
        <div><span class="panel-eyebrow">A-03 / SIMULATION VERDICT</span><h2 class="metrics-title">仿真指标与验收</h2></div>
        <div class="metrics-chips">
          <span class="chip chip--scenario"><i class="seg-dot seg-dot--${esc(sim.scenario)}"></i>${esc(scenarioLabel)}</span>
          <span class="chip">${esc(sim.fps)} fps 注入</span>
          <span class="chip">${esc(sim.duration_seconds)} s</span>
          <span class="chip">${esc(report.baseline.parameters)} 参数</span>
        </div>
      </div>
      <div class="verdict-card verdict-card--${verdictClass}">
        <span class="verdict-ico">${icon(verdictIcon)}</span>
        <div class="verdict-copy">
          <span class="eyebrow">A-03 调优有效性 · ${completed ? '回写复测' : '基准分析'}</span>
          <h3>${esc(verdictTitle)}</h3>
          <p>${esc(headline)}</p>
        </div>
        <div class="verdict-score"><b>${passedCount}</b><span>/ ${totalCount} 达标</span></div>
      </div>
      <div class="metric-cards">
        ${specs.map((spec) => metricCard(spec, report)).join('')}
      </div>
      <div class="metric-strip">
        ${stat('掉帧数', report.baseline.dropped_frames, completed ? dropAfter : '—', `/ ${dropTotal} 帧`, `总帧数 ${report.baseline.total_frames}${completed ? ` → ${dropTotal}` : ''}`)}
        ${stat('告警切换', fmt(report.baseline.alarm_switches_per_second, 1), completed ? fmt(alarmAfter, 1) : '—', '次/秒', `抖动场景 · 绑定告警 ${report.baseline.alarm_bound_components} 个`)}
        ${stat('P95 单帧', fmt(report.baseline.p95_frame_time_ms, 2), completed ? fmt(p95After, 2) : '—', 'ms', '95 分位抖动样本')}
        ${stat('渲染负载', fmt(report.baseline.render_work_ms_per_second, 1), completed ? fmt(workAfter, 1) : '—', 'ms/s', '组件重绘工作量')}
      </div>
      <div class="trace-note">
        ${icon('shield', 'icon--sm')}
        <span>口径：确定性加速仿真模型（${completed ? `${esc(report.card.version_before)} → ${esc(report.card.version_after)}` : `v${esc(report.card.version_before)}`}）。内存为相对起始驻留比例，渲染耗时为模型权重，非 DevEco/真机实测；原始遥测值不进入报告。</span>
      </div>`;
  }

  function formatPatch(patch) {
    const fieldLabels = {
      'refresh.fps': 'refresh.fps',
      'props.history_points': 'props.history_points',
      'props.downsample': 'props.downsample',
      'props.animated': 'props.animated',
      'props.gradient': 'props.gradient',
      'alarm.debounce_samples': 'alarm.debounce_samples',
    };
    const field = fieldLabels[patch.field] || patch.field;
    const safeValue = typeof patch.value === 'boolean' ? String(patch.value) : patch.value;
    return `<span class="patch-chip"><code>${esc(field)}</code><i>→</i><b>${esc(safeValue)}</b></span>`;
  }

  function adviceCard(advice, report) {
    const completed = report.status === 'completed';
    const applied = completed && (report.applied_advice_ids || []).includes(advice.id);
    const skipped = completed && !applied;
    const selected = S.selectedAdvice.has(advice.id);
    const stateClass = completed ? (applied ? 'is-applied' : 'is-skipped') : (selected ? 'is-selected' : 'is-unselected');
    const checkDisabled = completed || S.busy;
    const cat = CAT_LABEL[advice.category] || advice.category;
    const priority = PRIORITY_LABEL[advice.priority] || advice.priority;
    let appliedTag = '';
    if (completed) appliedTag = applied ? `<span class="applied-tag applied-tag--yes">${icon('check', 'icon--xs')}已采纳</span>` : `<span class="applied-tag applied-tag--no">未采纳</span>`;
    return `<article class="advice-card advice-card--${esc(advice.category)} ${stateClass}" data-advice-id="${esc(advice.id)}">
      <label class="advice-select" title="${completed ? (applied ? '该建议已采纳' : '该建议未采纳') : (selected ? '取消选择此建议' : '选择此建议')}">
        <input type="checkbox" data-advice-check value="${esc(advice.id)}" ${completed ? (applied ? 'checked' : '') : (selected ? 'checked' : '')} ${checkDisabled ? 'disabled' : ''} aria-label="选择建议 ${esc(advice.id)}：${esc(advice.title)}">
        <span class="custom-check">${icon('check', 'icon--xs')}</span>
      </label>
      <div class="advice-main">
        <div class="advice-top">
          <span class="advice-id">${esc(advice.id)}</span>
          <span class="cat-badge cat-badge--${esc(advice.category)}">${esc(cat)}</span>
          <span class="priority-tag priority-tag--${esc(advice.priority)}">${esc(priority)}</span>
          ${appliedTag}
        </div>
        <h3 class="advice-title">${esc(advice.title)}</h3>
        <div class="advice-target">${icon('target', 'icon--xs')}<span>${esc(advice.target_name)}</span></div>
        <p class="advice-rationale">${esc(advice.rationale)}</p>
        <div class="advice-gain">${icon('bolt', 'icon--xs')}<span>${esc(advice.expected_gain)}</span></div>
        <div class="advice-patches">${(advice.patches || []).map(formatPatch).join('')}</div>
      </div>
    </article>`;
  }

  function updateAdviceSelectionUI() {
    const report = currentReport();
    if (!report) return;
    const completed = report.status === 'completed';
    const advices = report.advice || [];
    if (!completed) {
      $$('[data-advice-check]', $('#advicePanel')).forEach((input) => {
        input.checked = S.selectedAdvice.has(input.value);
        const card = input.closest('.advice-card');
        if (card) {
          card.classList.toggle('is-selected', input.checked);
          card.classList.toggle('is-unselected', !input.checked);
        }
      });
    }
    const countEl = $('#adviceSelectionCount');
    if (countEl) countEl.textContent = completed ? `已采纳 ${(report.applied_advice_ids || []).length} / ${advices.length}` : `已选 ${S.selectedAdvice.size} / ${advices.length}`;
    const all = $('#chkAllAdvice');
    if (all) {
      const selectable = completed ? advices.filter((a) => (report.applied_advice_ids || []).includes(a.id)).length : S.selectedAdvice.size;
      all.checked = advices.length > 0 && selectable === advices.length;
      all.indeterminate = selectable > 0 && selectable < advices.length;
      all.disabled = completed || advices.length === 0;
    }
    const applyBtn = $('#btnApplyAdvice');
    if (applyBtn) {
      const disabled = completed || S.selectedAdvice.size === 0 || advices.length === 0;
      applyBtn.disabled = disabled;
      const label = applyBtn.querySelector('span');
      if (label) label.textContent = S.selectedAdvice.size ? `应用所选建议并重新生成（${S.selectedAdvice.size}）` : '请选择至少一条建议';
    }
    const note = $('#adviceFooterNote');
    if (note) {
      if (completed) note.textContent = `已采纳 ${(report.applied_advice_ids || []).length} 条建议；复测完成，报告可下载或导出工程。`;
      else if (!advices.length) note.textContent = '基准已满足 A-03，无需回写建议。';
      else note.textContent = '应用后将生成次版本、重新渲染工程并按同一配置/种子复测。';
    }
  }

  function renderAdvicePanel() {
    const root = $('#advicePanel');
    if (!root || !S.snapshot) return;
    const card = currentCard();
    const report = currentReport();
    if (!card) { root.innerHTML = ''; return; }
    if (!report) {
      root.innerHTML = `
        <div class="panel-head panel-head--compact"><div><span class="panel-eyebrow">TUNING ADVICE</span><h2>调优建议</h2></div><span class="count-badge">0</span></div>
        <div class="empty empty--compact empty--advice">
          <span class="empty-ico">${icon('bolt')}</span>
          <h3>等待基准分析</h3>
          <p>先运行一次基准仿真。建议会由指标与配置自动生成，例如过高的曲线刷新率、过长的历史缓冲、持续动画与告警抖动。</p>
        </div>`;
      return;
    }
    const completed = report.status === 'completed';
    const advices = report.advice || [];
    const appliedCount = (report.applied_advice_ids || []).length;
    const pass = completed && report.verdict.a03_passed;
    const rid = report.report_id;
    const mdHref = `/api/reports/${encodeURIComponent(rid)}/export?format=md`;
    const jsonHref = `/api/reports/${encodeURIComponent(rid)}/export?format=json`;
    const zipHref = `/api/cards/${encodeURIComponent(card.id)}/export`;
    let footer = '';
    if (completed) {
      footer = `
        <div class="result-note result-note--${pass ? 'pass' : 'fail'}">
          <span class="result-ico">${icon(pass ? 'pass' : 'warning')}</span>
          <div><b>${pass ? 'A-03 调优通过' : '复测仍未完全达标'}</b><small>${pass ? '建议已回写为 v' + esc(report.card.version_after) + '，可继续下一轮调优或导出交付物。' : '可调整建议/参数后重新运行基准分析。'}</small></div>
        </div>
        <div class="export-row">
          <a class="btn btn--primary btn--sm" href="${mdHref}" download>${icon('download', 'icon--sm')}Markdown 报告</a>
          <a class="btn btn--outline btn--sm" href="${jsonHref}" download>${icon('download', 'icon--sm')}JSON 报告</a>
          <a class="btn btn--outline btn--sm" href="${zipHref}" download>${icon('package', 'icon--sm')}导出工程 zip</a>
        </div>
        <button type="button" class="btn btn--ghost btn--xs btn--reanalyze" data-action="run-analyze">${icon('rotate', 'icon--sm')}按当前配置重新运行基准</button>`;
    } else if (!advices.length) {
      footer = `
        <div class="result-note result-note--pass">
          <span class="result-ico">${icon('pass')}</span>
          <div><b>基准已满足 A-03</b><small>当前配置无需回写建议；可直接导出基准报告。</small></div>
        </div>
        <div class="export-row">
          <a class="btn btn--primary btn--sm" href="${mdHref}" download>${icon('download', 'icon--sm')}Markdown 报告</a>
          <a class="btn btn--outline btn--sm" href="${jsonHref}" download>${icon('download', 'icon--sm')}JSON 报告</a>
        </div>
        <button type="button" class="btn btn--ghost btn--xs btn--reanalyze" data-action="run-analyze">${icon('rotate', 'icon--sm')}按当前配置重新运行基准</button>`;
    } else {
      footer = `
        <button type="button" class="btn btn--primary btn--apply" id="btnApplyAdvice" data-action="apply-advice" ${advices.length === 0 || S.selectedAdvice.size === 0 ? 'disabled' : ''}>
          ${icon('play', 'icon--sm')}<span>${S.selectedAdvice.size ? `应用所选建议并重新生成（${S.selectedAdvice.size}）` : '请选择至少一条建议'}</span>${icon('arrow-right', 'icon--sm')}
        </button>
        <div class="export-row export-row--baseline">
          <span class="export-note">${icon('info', 'icon--sm')}基准报告也可导出</span>
          <a class="btn btn--ghost btn--xs" href="${mdHref}" download>${icon('download', 'icon--xs')}MD</a>
          <a class="btn btn--ghost btn--xs" href="${jsonHref}" download>${icon('download', 'icon--xs')}JSON</a>
        </div>`;
    }
    root.innerHTML = `
      <div class="panel-head panel-head--compact advice-head">
        <div><span class="panel-eyebrow">TUNING ADVICE</span><h2>调优建议 <span class="count-badge">${advices.length}</span></h2></div>
        <span class="advice-progress" id="adviceSelectionCount">${completed ? `已采纳 ${appliedCount} / ${advices.length}` : `已选 ${S.selectedAdvice.size} / ${advices.length}`}</span>
      </div>
      ${advices.length ? `
      <div class="advice-tools">
        <label class="check-all"><input type="checkbox" id="chkAllAdvice" ${!completed && S.selectedAdvice.size === advices.length && advices.length ? 'checked' : ''} ${completed ? 'disabled' : ''}><span class="custom-check">${icon('check', 'icon--xs')}</span><span>全选建议</span></label>
        <span class="advice-sort">${icon('bolt', 'icon--xs')}按预计影响排序</span>
      </div>
      <div class="advice-list">${advices.map((advice) => adviceCard(advice, report)).join('')}</div>` : `
      <div class="empty empty--compact empty--advice">
        <span class="empty-ico">${icon('pass')}</span>
        <h3>${completed ? '本轮建议已全部回写' : '当前配置已满足 A-03'}</h3>
        <p>${completed ? '本轮没有剩余候选建议；可修改仿真配置后重新运行基准，继续下一轮。' : '基准已满足指标要求，暂无高收益调优项。可直接导出基准报告。'}</p>
      </div>`}
      <div class="advice-footer">
        <div class="advice-footer-note" id="adviceFooterNote">${completed ? `已采纳 ${appliedCount} 条建议；复测完成，报告可下载或导出工程。` : advices.length ? '应用后将生成次版本、重新渲染工程并按同一配置/种子复测。' : '基准已满足 A-03，无需回写建议。'}</div>
        ${footer}
      </div>`;
    updateAdviceSelectionUI();
  }

  function renderWorkbench() {
    renderGenPanel();
    renderMetricsPanel();
    renderAdvicePanel();
    const card = currentCard();
    if (!card) return;
    const key = `${card.id}@${card.version}`;
    if (S.treeKey !== key) refreshGeneratedTree();
    updateAnalyzeState();
  }

  // ------------------------------------------------------------------ 视图二：装配画布
  function renderPalette() {
    const root = $('#palettePanel');
    if (!root || !S.meta || !S.snapshot) return;
    const card = currentCard();
    const archived = card && card.state === 'archived';
    root.innerHTML = `
      <div class="panel-head panel-head--compact">
        <div><span class="panel-eyebrow">COMPONENT LIBRARY</span><h2>航天组件库</h2></div>
        <span class="mini-badge">${S.meta.components.length} 类</span>
      </div>
      <p class="palette-hint">${icon('info', 'icon--sm')}点击添加到空白处，或拖拽到画布指定位置。</p>
      <div class="palette-list">
        ${S.meta.components.map((comp) => `
          <button type="button" class="palette-item" draggable="${archived ? 'false' : 'true'}" data-component-type="${esc(comp.type)}" ${archived ? 'disabled' : ''} title="${esc(comp.description)}">
            <span class="palette-ico palette-ico--${esc(comp.category)}">${icon(COMP_ICON[comp.type] || 'layers')}</span>
            <span class="palette-copy"><b>${esc(comp.label)}</b><small>${esc(comp.description)}</small></span>
            <span class="palette-add" aria-hidden="true">${icon('plus', 'icon--sm')}</span>
          </button>`).join('')}
      </div>
      <div class="palette-foot" title="编辑已生成/已调优卡片时自动另存新草稿版本，旧版本产物与报告保留">${icon('shield', 'icon--sm')}<span>编辑已生成/已调优卡片将自动另存新草稿，旧版本产物保留。</span></div>`;
  }

  function renderCanvas() {
    const root = $('#canvasPanel');
    if (!root || !S.snapshot) return;
    const card = currentCard();
    if (!card) { root.innerHTML = ''; return; }
    const size = metaCardSize(card.size);
    const validation = currentValidation();
    const issues = validation.issues || [];
    const errorIds = new Set();
    const warningIds = new Set();
    issues.forEach((issue) => {
      if (issue.severity === 'error') {
        if (issue.component_id) errorIds.add(issue.component_id);
        if (issue.related_component_id) errorIds.add(issue.related_component_id);
      } else if (issue.severity === 'warning') {
        if (issue.component_id) warningIds.add(issue.component_id);
      }
    });
    const archived = card.state === 'archived';
    const selectedId = S.selectedComponentId;
    const maxWidth = { small: 430, medium: 650, large: 760 }[card.size] || 600;
    const comps = card.components.slice().sort((a, b) => (a.z_index - b.z_index) || a.id.localeCompare(b.id));
    const compHtml = comps.map((comp) => {
      const cls = ['canvas-component', `comp--${comp.type}`];
      if (comp.id === selectedId) cls.push('is-selected');
      if (errorIds.has(comp.id)) cls.push('has-error');
      if (warningIds.has(comp.id)) cls.push('has-warning');
      return `<div class="${cls.join(' ')}" data-component-id="${esc(comp.id)}" data-x="${comp.x}" data-y="${comp.y}" data-w="${comp.w}" data-h="${comp.h}" style="left:${comp.x}%;top:${comp.y}%;width:${comp.w}%;height:${comp.h}%;z-index:${comp.z_index + 1};" role="button" tabindex="0" aria-pressed="${comp.id === selectedId}" aria-label="组件：${esc(comp.name)}，点击或拖拽调整位置">
        ${componentContent(comp, 'normal', 0)}
        <span class="comp-size-tag">${esc(fmt(comp.w, 1))}% × ${esc(fmt(comp.h, 1))}%</span>
      </div>`;
    }).join('');
    const issueHtml = issues.length ? `
      <div class="issue-list">
        ${issues.slice(0, 7).map((issue) => `
          <button type="button" class="issue-item issue-item--${esc(issue.severity)}" ${issue.component_id ? `data-select-component="${esc(issue.component_id)}"` : ''} title="${esc(issue.path || '')}">
            <span class="issue-dot"></span>
            <span class="issue-copy"><b>${esc(issue.code)}</b><small>${esc(issue.message)}</small></span>
          </button>`).join('')}
        ${issues.length > 7 ? `<div class="issue-more">另有 ${issues.length - 7} 项，请直接查看右侧检查器或调整组件。</div>` : ''}
      </div>` : '';
    const ok = validation.ok !== false && issues.filter((i) => i.severity === 'error').length === 0;
    const hasWarnings = issues.some((i) => i.severity === 'warning');
    let statusTitle = '校验通过';
    if (!ok) statusTitle = `发现 ${issues.filter((i) => i.severity === 'error').length} 项阻断问题`;
    else if (hasWarnings) statusTitle = `校验通过 · ${issues.filter((i) => i.severity === 'warning').length} 项提示`;
    let generateLabel = '校验并生成工程';
    if (card.state === 'validation_failed') generateLabel = '修正后校验并生成';
    else if (card.state === 'generated' || card.state === 'tuned') generateLabel = '重新生成工程';
    root.innerHTML = `
      <div class="canvas-head">
        <div><span class="panel-eyebrow">ASSEMBLY CANVAS</span><h2>${esc(card.name)}</h2></div>
        <div class="canvas-head-right">${stateBadge(card.state)}<span class="version-pill version-pill--small">v${esc(card.version)}</span></div>
      </div>
      <div class="canvas-toolbar" role="toolbar" aria-label="画布工具">
        <div class="toolbar-group"><span class="toolbar-label">对齐</span>
          <button type="button" class="tool-btn" data-action="align" data-mode="left" ${!selectedId || archived ? 'disabled' : ''}>${icon('arrow-right', 'icon--xs icon-flip-h')}左</button>
          <button type="button" class="tool-btn" data-action="align" data-mode="center" ${!selectedId || archived ? 'disabled' : ''}>${icon('target', 'icon--xs')}横向中</button>
          <button type="button" class="tool-btn" data-action="align" data-mode="right" ${!selectedId || archived ? 'disabled' : ''}>${icon('arrow-right', 'icon--xs')}右</button>
          <button type="button" class="tool-btn" data-action="align" data-mode="top" ${!selectedId || archived ? 'disabled' : ''}>${icon('arrow-up', 'icon--xs')}顶</button>
          <button type="button" class="tool-btn" data-action="align" data-mode="middle" ${!selectedId || archived ? 'disabled' : ''}>${icon('target', 'icon--xs')}纵向中</button>
          <button type="button" class="tool-btn" data-action="align" data-mode="bottom" ${!selectedId || archived ? 'disabled' : ''}>${icon('arrow-down', 'icon--xs')}底</button>
        </div>
        <span class="toolbar-vr" aria-hidden="true"></span>
        <div class="toolbar-group"><span class="toolbar-label">层级</span>
          <button type="button" class="tool-btn" data-action="layer" data-direction="backward" ${!selectedId || archived ? 'disabled' : ''} title="下移一层">${icon('arrow-down', 'icon--xs')}下移</button>
          <button type="button" class="tool-btn" data-action="layer" data-direction="forward" ${!selectedId || archived ? 'disabled' : ''} title="上移一层">${icon('arrow-up', 'icon--xs')}上移</button>
        </div>
        <span class="toolbar-vr" aria-hidden="true"></span>
        <div class="toolbar-group"><span class="toolbar-label">操作</span>
          <button type="button" class="tool-btn" data-action="duplicate-component" ${!selectedId || archived ? 'disabled' : ''} title="复制选中组件">${icon('copy', 'icon--xs')}复制</button>
          <button type="button" class="tool-btn tool-btn--danger" data-action="delete-component" ${!selectedId || archived ? 'disabled' : ''} title="删除选中组件">${icon('trash', 'icon--xs')}删除</button>
        </div>
      </div>
      <div class="canvas-stage">
        <div class="canvas-backdrop" aria-hidden="true"></div>
        <div class="card-canvas card-canvas--${esc(card.size)}" data-card-id="${esc(card.id)}" style="width:min(100%, ${maxWidth}px); aspect-ratio:${size.width} / ${size.height};" role="application" aria-label="${esc(card.name)} 装配画布，${size.label}">
          ${compHtml || `<div class="canvas-empty"><span class="canvas-empty-ico">${icon('layers')}</span><b>画布还是空的</b><span>从左侧拖入航天组件，或点击组件库条目自动添加</span></div>`}
          <div class="canvas-grid-overlay" aria-hidden="true"></div>
        </div>
      </div>
      <div class="canvas-meta-row">
        <span>${icon('target', 'icon--xs')}${esc(size.label)} · ${size.width}×${size.height}</span>
        <span>相对坐标 0–100%</span>
        <span>${card.components.length} / ${size.max_components} 组件</span>
      </div>
      <div class="validation-panel ${ok ? 'is-ok' : 'is-error'} validation-panel--${ok ? (hasWarnings ? 'warning' : 'ok') : 'error'}">
        <div class="validation-head">
          <span class="validation-ico">${icon(ok ? (hasWarnings ? 'warning' : 'pass') : 'fail')}</span>
          <div><b>${esc(statusTitle)}</b><small>${archived ? '已归档：只读，不可编辑或重新生成' : (ok ? '可生成 OpenHarmony API 12 工程骨架；模板命中率将写入生成清单。' : '阻断问题修正前无法生成；红色组件为冲突/错误位置。')}</small></div>
          <div class="validation-actions">
            <button type="button" class="btn btn--ghost btn--sm" data-action="goto-workbench">${icon('sliders', 'icon--sm')}前往调优</button>
            <button type="button" class="btn btn--primary btn--sm" id="btnGenerateCard" data-action="generate-card" ${archived ? 'disabled' : ''}>${icon('package', 'icon--sm')}${esc(generateLabel)}</button>
          </div>
        </div>
        ${issueHtml}
      </div>`;
  }

  function inspectorField(label, field, value, opts = {}) {
    const { type = 'text', min, max, step, unit = '', disabled = false, hint = '' } = opts;
    return `<label class="form-field${opts.wide ? ' form-field--wide' : ''}">
      <span>${esc(label)}${unit ? `<i>${esc(unit)}</i>` : ''}</span>
      <input type="${type}" data-inspector-field="${esc(field)}" value="${esc(value === null || value === undefined ? '' : value)}" ${type === 'number' ? `min="${min ?? ''}" max="${max ?? ''}" step="${step ?? 'any'}"` : ''} ${disabled ? 'disabled' : ''} autocomplete="off" spellcheck="false">
      ${hint ? `<small class="form-hint">${esc(hint)}</small>` : ''}
    </label>`;
  }

  function selectField(label, field, value, options, disabled = false) {
    return `<label class="form-field"><span>${esc(label)}</span>
      <span class="select-wrap select-wrap--form"><select class="select" data-inspector-field="${esc(field)}" ${disabled ? 'disabled' : ''}>
        ${options.map((opt) => `<option value="${esc(opt.value)}" ${String(opt.value) === String(value) ? 'selected' : ''}>${esc(opt.label)}</option>`).join('')}
      </select>${icon('chevron-down', 'icon--sm select-caret')}</span></label>`;
  }

  function renderInspector() {
    const root = $('#inspectorPanel');
    if (!root || !S.meta || !S.snapshot) return;
    const card = currentCard();
    if (!card) { root.innerHTML = ''; return; }
    const archived = card.state === 'archived';
    const comp = card.components.find((item) => item.id === S.selectedComponentId);
    if (!comp) {
      root.innerHTML = `
        <div class="panel-head panel-head--compact"><div><span class="panel-eyebrow">INSPECTOR</span><h2>属性与绑定</h2></div></div>
        <div class="empty empty--compact">
          <span class="empty-ico">${icon('target')}</span>
          <h3>选择一个组件</h3>
          <p>在画布中点击任意组件，或从左侧组件库添加新组件，即可在此编辑位置、刷新策略、遥测参数绑定、告警规则与动效属性。</p>
        </div>`;
      return;
    }
    const meta = metaComponent(comp.type);
    const props = comp.props || {};
    const binding = comp.binding;
    const alarm = comp.alarm;
    const param = binding ? protocolParam(binding.param_id) : null;
    const rec = (S.meta.recommended_fps[comp.type] || {})[comp.refresh.tier] ?? 5;
    const paramOpts = [{ value: '', label: '未绑定（静态展示）' }].concat(
      S.snapshot.project.protocol.map((p) => ({ value: p.param_id, label: `${p.name}（${p.param_id}）` })),
    );
    const alarmEnabled = Boolean(alarm);
    const conditionOpts = Object.entries(S.meta.alarm_conditions).map(([value, label]) => ({ value, label }));
    const levelOpts = Object.entries(S.meta.alarm_levels).map(([value, item]) => ({ value, label: item.label }));
    const tierOpts = Object.entries(S.meta.tiers).map(([value, label]) => ({ value, label }));
    const typeLabel = meta.label;
    const size = metaCardSize(card.size);
    root.innerHTML = `
      <div class="panel-head panel-head--compact">
        <div><span class="panel-eyebrow">INSPECTOR</span><h2>属性与绑定</h2></div>
        <span class="mini-badge">${esc(typeLabel)}</span>
      </div>
      <div class="inspector-identity">
        <span class="inspector-ico palette-ico--${esc(meta.category)}">${icon(COMP_ICON[comp.type] || 'layers')}</span>
        <div><b>${esc(comp.name)}</b><small>${esc(comp.id)} · ${esc(typeLabel)}</small></div>
        <span class="inspector-z" title="层级 z-index">z${esc(comp.z_index)}</span>
      </div>
      ${archived ? `<div class="notice notice--warning">${icon('warning', 'icon--sm')}<span>卡片已归档，以下属性为只读。</span></div>` : ''}
      ${comp.id === S.selectedComponentId && comp.x !== undefined ? '' : ''}
      <form class="inspector-form" autocomplete="off" onsubmit="return false">
        <section class="insp-section">
          <h3>${icon('layers', 'icon--sm')}基础属性</h3>
          ${inspectorField('显示名称', 'name', comp.name, { disabled: archived })}
          ${inspectorField('组件标题', 'props.title', props.title || '', { disabled: archived, hint: '显示在卡片上的标题，最多 30 字符' })}
        </section>
        <section class="insp-section">
          <h3>${icon('target', 'icon--sm')}位置与尺寸 <small>相对画布 %</small></h3>
          <div class="form-grid form-grid--4">
            ${inspectorField('X', 'x', comp.x, { type: 'number', min: 0, max: 100, step: 0.5, disabled: archived })}
            ${inspectorField('Y', 'y', comp.y, { type: 'number', min: 0, max: 100, step: 0.5, disabled: archived })}
            ${inspectorField('宽', 'w', comp.w, { type: 'number', min: 8, max: 100, step: 0.5, disabled: archived })}
            ${inspectorField('高', 'h', comp.h, { type: 'number', min: 8, max: 100, step: 0.5, disabled: archived })}
          </div>
          <div class="form-hint-row"><span>${icon('info', 'icon--xs')}画布 ${size.label} · 组件不可重叠、不可越界</span></div>
        </section>
        <section class="insp-section">
          <h3>${icon('sliders', 'icon--sm')}刷新策略</h3>
          <div class="form-grid form-grid--2">
            ${selectField('优先级', 'refresh.tier', comp.refresh.tier, tierOpts, archived)}
            <label class="form-field"><span>刷新率 <i>fps</i></span><div class="range-row">
              <input type="range" class="range range--sm" data-inspector-field="refresh.fps" min="1" max="10" step="1" value="${esc(comp.refresh.fps)}" ${archived ? 'disabled' : ''} aria-label="组件刷新率 1 到 10 次每秒">
              <output class="range-output" id="inspFpsOut">${esc(comp.refresh.fps)}</output>
            </div><small class="form-hint" id="inspFpsHint">建议上限 ${rec} fps（${esc(S.meta.tiers[comp.refresh.tier] || comp.refresh.tier)}）</small></label>
          </div>
        </section>
        <section class="insp-section">
          <h3>${icon('bolt', 'icon--sm')}参数绑定</h3>
          ${selectField('遥测参数', 'binding.param', binding ? binding.param_id : '', paramOpts, archived)}
          ${binding ? `
            <div class="param-card">
              <span class="param-card-dot"></span>
              <div><b>${esc(param ? param.name : '未知参数')}</b><small>${esc(binding.param_id)} · ${esc(param ? param.group : '—')}${param ? ` · 范围 ${esc(fmt(param.range_min, 0))}–${esc(fmt(param.range_max, 0))}` : ''}</small></div>
            </div>
            <div class="form-grid form-grid--3">
              ${inspectorField('单位', 'binding.unit', binding.unit, { disabled: archived })}
              ${inspectorField('小数位', 'binding.decimals', binding.decimals, { type: 'number', min: 0, max: 4, step: 1, disabled: archived })}
              <span></span>
              ${inspectorField('量程下限', 'binding.range_min', binding.range_min, { type: 'number', step: 'any', disabled: archived })}
              ${inspectorField('量程上限', 'binding.range_max', binding.range_max, { type: 'number', step: 'any', disabled: archived })}
            </div>
            ${param && (Number(binding.range_min) !== Number(param.range_min) || Number(binding.range_max) !== Number(param.range_max)) ? `<div class="notice notice--warning">${icon('warning', 'icon--sm')}<span>当前量程覆盖了参数字典的默认值，校验会记录差异 warning 并阻断？不，允许生成，但会在生成说明中保留提示。</span></div>` : ''}
          ` : `<div class="form-hint-row">${icon('info', 'icon--xs')}未绑定参数：组件将作为静态占位展示；绑定后可配置分级告警。</div>`}
        </section>
        <section class="insp-section">
          <h3>${icon('warning', 'icon--sm')}告警规则</h3>
          ${binding ? `
            <label class="toggle-row">
              <input type="checkbox" data-inspector-field="alarm.enabled" ${alarmEnabled ? 'checked' : ''} ${archived ? 'disabled' : ''}>
              <span class="toggle-ui"></span><span class="toggle-label"><b>启用分级告警</b><small>${alarmEnabled ? '越限后经防抖确认切换样式' : '启用后默认按参数上限/下限生成规则'}</small></span>
            </label>
            ${alarmEnabled ? `
            <div class="form-grid form-grid--2">
              ${selectField('触发条件', 'alarm.condition', alarm.condition, conditionOpts, archived)}
              ${selectField('告警等级', 'alarm.level', alarm.level, levelOpts, archived)}
              ${inspectorField('告警下限', 'alarm.lower', alarm.lower, { type: 'number', step: 'any', disabled: archived })}
              ${inspectorField('告警上限', 'alarm.upper', alarm.upper, { type: 'number', step: 'any', disabled: archived })}
              ${inspectorField('防抖样本数', 'alarm.debounce_samples', alarm.debounce_samples, { type: 'number', min: 0, max: 100, step: 1, disabled: archived, hint: '连续 N 个样本确认后才切换告警状态；0 表示立即' })}
            </div>
            <div class="alarm-level-preview">${Object.entries(S.meta.alarm_levels).map(([key, item]) => `<span class="alarm-level-chip${alarm.level === key ? ' is-active' : ''}" style="--level:${item.color}"><i></i>${esc(item.label)}</span>`).join('')}</div>
            ` : ''}
          ` : `<div class="form-hint-row">${icon('info', 'icon--xs')}请先绑定遥测参数，再配置告警上下限、等级与防抖。</div>`}
        </section>
        <section class="insp-section">
          <h3>${icon('cpu', 'icon--sm')}动效与曲线缓冲</h3>
          <label class="toggle-row"><input type="checkbox" data-inspector-field="props.animated" ${props.animated ? 'checked' : ''} ${archived ? 'disabled' : ''}><span class="toggle-ui"></span><span class="toggle-label"><b>持续动画</b><small>增加每次重绘耗时；稳态监视通常不需要</small></span></label>
          <label class="toggle-row"><input type="checkbox" data-inspector-field="props.gradient" ${props.gradient ? 'checked' : ''} ${archived ? 'disabled' : ''}><span class="toggle-ui"></span><span class="toggle-label"><b>渐变绘制</b><small>增加绘制开销，可用纯色替代</small></span></label>
          ${comp.type === 'timeline_chart' ? `
            <div class="form-grid form-grid--2">
              ${inspectorField('历史点数', 'props.history_points', props.history_points ?? 360, { type: 'number', min: 30, max: 1440, step: 10, disabled: archived, hint: '30–1440；点数越大，重绘与内存越高' })}
              <div class="form-field"><span>曲线降采样</span><label class="toggle-row toggle-row--boxed"><input type="checkbox" data-inspector-field="props.downsample" ${props.downsample ? 'checked' : ''} ${archived ? 'disabled' : ''}><span class="toggle-ui"></span><span class="toggle-label"><b>启用 1/4 降采样</b></span></label></div>
            </div>` : ''}
        </section>
      </form>
      <div class="inspector-actions">
        <button type="button" class="btn btn--outline btn--sm" data-action="duplicate-component" ${archived ? 'disabled' : ''}>${icon('copy', 'icon--sm')}复制组件</button>
        <button type="button" class="btn btn--danger-ghost btn--sm" data-action="delete-component" ${archived ? 'disabled' : ''}>${icon('trash', 'icon--sm')}删除组件</button>
      </div>`;
  }

  function renderAssembly() {
    const card = currentCard();
    if (card && !S.selectedComponentId && card.components.length) {
      S.selectedComponentId = card.components[0].id;
    }
    renderPalette();
    renderCanvas();
    renderInspector();
  }

  // ------------------------------------------------------------------ 视图三：终端预览
  function renderPreviewTop() {
    const root = $('#previewTop');
    if (!root || !S.meta) return;
    root.innerHTML = `
      <div class="preview-top-copy">
        <span class="panel-eyebrow">TERMINAL SIDE PREVIEW</span>
        <h2>终端侧卡片运行效果</h2>
        <p>三张卡片对应同一份描述中的不同组件组合，用于说明多尺寸与多卡片配置的可行性。以下均为<strong>示意数据</strong>，不是真机运行结果。</p>
      </div>
      <div class="preview-top-controls">
        <span class="field-label" id="lblPreviewScenario">示意场景</span>
        <div class="segmented segmented--preview" id="previewScenario" role="radiogroup" aria-labelledby="lblPreviewScenario">
          ${Object.entries(S.meta.scenarios).map(([key, label]) => `<button type="button" class="seg-item${S.previewScenario === key ? ' is-active' : ''}" role="radio" aria-checked="${S.previewScenario === key}" data-preview-scenario="${esc(key)}"><span class="seg-dot seg-dot--${esc(key)}"></span>${esc(label)}</button>`).join('')}
        </div>
        <span class="preview-sim-pill"><span class="live-dot"></span>前端示意回放</span>
      </div>`;
  }

  function simClock(tick) {
    const baseSeconds = 14 * 3600 + 32 * 60 + 8;
    const total = baseSeconds + tick * 2;
    const hh = String(Math.floor(total / 3600) % 24).padStart(2, '0');
    const mm = String(Math.floor(total / 60) % 60).padStart(2, '0');
    const ss = String(total % 60).padStart(2, '0');
    return `${hh}:${mm}:${ss}`;
  }

  function renderPreviewCards() {
    const root = $('#previewCards');
    if (!root || !S.snapshot) return;
    const cards = S.snapshot.project.cards;
    if (!cards.length) { root.innerHTML = '<div class="empty empty--hero"><h2>项目暂无卡片</h2></div>'; return; }
    const scenario = S.previewScenario;
    const tick = S.previewTick;
    const scenarioLabel = (S.meta.scenarios && S.meta.scenarios[scenario]) || scenario;
    root.innerHTML = cards.map((card, index) => {
      const size = metaCardSize(card.size);
      const comps = card.components.slice().sort((a, b) => (a.z_index - b.z_index) || a.id.localeCompare(b.id));
      const surface = comps.length ? comps.map((comp) => `<div class="term-comp" style="left:${comp.x}%;top:${comp.y}%;width:${comp.w}%;height:${comp.h}%;z-index:${comp.z_index};">${componentContent(comp, scenario, tick)}</div>`).join('') : `<div class="term-empty">${icon('layers')}尚无组件</div>`;
      return `<article class="preview-device">
        <div class="preview-device-head">
          <div><span class="preview-device-kicker">CARD 0${index + 1} · ${esc(size.label)} · ${size.width}×${size.height}</span><h3>${esc(card.name)}</h3></div>
          ${stateBadge(card.state, true)}
        </div>
        <div class="terminal-card" style="aspect-ratio:${size.width} / ${size.height};">
          <div class="term-chrome">
            <span class="term-dot"></span><span class="term-brand">OHCG / SIM FEED</span><span class="term-scenario">${esc(scenarioLabel)}</span><span class="term-clock">${simClock(tick)}</span>
          </div>
          <span class="term-watermark">示意数据</span>
          <div class="term-surface">${surface}</div>
        </div>
        <div class="preview-device-foot"><span>${icon('info', 'icon--xs')}低保真示意 · 非真机</span><span>${card.components.length} 个组件 · v${esc(card.version)}</span></div>
      </article>`;
    }).join('');
  }

  function renderPreviewInfo() {
    const root = $('#previewInfo');
    if (!root) return;
    root.innerHTML = `
      <div class="preview-info-card"><span class="preview-info-ico">${icon('shield')}</span><div><b>示意数据，不接真实遥测</b><p>读数与曲线由前端按场景计算，仅用于说明 SRS §5 的交互与视觉布局；真实运行由仿真服务或遥测链路提供。</p></div></div>
      <div class="preview-info-card"><span class="preview-info-ico">${icon('layers')}</span><div><b>三张卡片来自同一工程</b><p>母线电源监测、电源电流趋势、链路与工作状态共享同一份遥测参数字典，对应 4×2 / 4×2 / 2×2 三种卡片尺寸。</p></div></div>
      <div class="preview-info-card"><span class="preview-info-ico">${icon('warning')}</span><div><b>告警色仅作样式示意</b><p>分级告警条会随场景切换展示提示/警告/严重色；真正告警状态需由端侧运行时按防抖策略确认。</p></div></div>`;
  }

  function renderPreview() {
    if (!S.meta || !S.snapshot) return;
    renderPreviewTop();
    renderPreviewCards();
    renderPreviewInfo();
  }

  // ------------------------------------------------------------------ 动作：工况、调优、回写
  async function runAnalyze() {
    const card = currentCard();
    if (!card) return;
    const config = {
      fps: Number(S.sim.fps),
      duration_seconds: Number(S.sim.duration),
      scenario: S.sim.scenario,
      seed: S.meta.defaults.seed,
      param_count: Number(S.sim.paramCount),
      realtime: false,
    };
    await runAction('注入仿真遥测并采集指标…', async () => {
      const res = await api(`/api/cards/${encodeURIComponent(card.id)}/tuning/analyze`, { method: 'POST', body: config });
      S.lastReportId = undefined; // 强制按新报告同步工况与建议勾选
      applySnapshot(res.state);
      S.treeKey = null;
      if (S.view !== 'workbench') {
        S.view = 'workbench';
        syncViewUI();
        try { history.replaceState(null, '', '#workbench'); } catch (err) { /* ignore */ }
      }
      renderAll();
      const rep = res.report;
      if (rep.advice.length) toast(`基准分析完成：发现 ${rep.advice.length} 条调优建议。`, 'success');
      else toast('基准分析完成：当前配置已满足 A-03，没有待回写建议。', 'success');
    });
  }

  async function applySelectedAdvice() {
    const report = currentReport();
    const card = currentCard();
    if (!report || !card || report.status !== 'awaiting_writeback') return;
    const ids = (report.advice || []).map((a) => a.id).filter((id) => S.selectedAdvice.has(id));
    if (!ids.length) { toast('请先选择至少一条调优建议。', 'info'); return; }
    await runAction('回写描述、重新生成工程并复测…', async () => {
      const res = await api(`/api/cards/${encodeURIComponent(card.id)}/tuning/apply`, {
        method: 'POST', body: { report_id: report.report_id, advice_ids: ids },
      });
      applySnapshot(res.state);
      S.treeKey = null;
      S.treeData = null;
      renderAll();
      const verdict = res.report.verdict;
      if (verdict.a03_passed) toast('回写复测完成：A-03 三项全部通过。', 'success');
      else toast('回写完成，但复测仍有未达标项，请查看仿真指标。', 'warning');
    });
  }

  async function activateCard(cardId) {
    if (!S.snapshot || cardId === S.snapshot.active_card_id) return;
    await runAction('切换当前卡片…', async () => {
      const snap = await api(`/api/cards/${encodeURIComponent(cardId)}/activate`, { method: 'POST' });
      applySnapshot(snap);
      S.treeKey = null;
      S.treeData = null;
      renderAll();
    });
  }

  async function resetDemo(mode) {
    closeResetMenu();
    await runAction('正在重置演示数据…', async () => {
      const snap = await api('/api/reset', { method: 'POST', body: { mode } });
      S.lastReportId = undefined;
      S.selectedAdvice = new Set();
      S.selectedComponentId = null;
      S.openFilePath = null;
      S.treeKey = null;
      S.treeData = null;
      S.treeLoading = false;
      S.collapsedDirs.clear();
      S.previewTick = 0;
      S.previewScenario = 'normal';
      closeDrawer(false);
      applySnapshot(snap);
      renderAll();
      toast(mode === 'ready' ? '已重置为基准就绪态，可开始调优。' : '已重置为空白草稿态。', 'success');
    });
  }

  // ------------------------------------------------------------------ 动作：装配
  function invalidateTree() {
    S.treeKey = null;
    S.treeData = null;
    S.treeLoading = false;
  }

  async function addComponent(type, pos = null) {
    const card = currentCard();
    if (!card) return;
    if (card.state === 'archived') { toast('已归档卡片不可编辑。', 'warning'); return; }
    const meta = metaComponent(type);
    await runAction('添加组件并另存新草稿…', async () => {
      const payload = { type };
      if (pos) { payload.x = pos.x; payload.y = pos.y; payload.w = meta.default_width; payload.h = meta.default_height; }
      const res = await api(`/api/cards/${encodeURIComponent(card.id)}/components`, { method: 'POST', body: payload });
      applySnapshot(res.state);
      S.selectedComponentId = res.component_id;
      invalidateTree();
      renderAll();
      toast(`已添加「${meta.label}」，请继续配置绑定与告警。`, 'success');
    });
  }

  async function updateSelectedComponent(patch, successMessage = '') {
    const card = currentCard();
    const compId = S.selectedComponentId;
    if (!card || !compId) return;
    await runAction('保存组件属性…', async () => {
      const res = await api(`/api/cards/${encodeURIComponent(card.id)}/components/${encodeURIComponent(compId)}`, { method: 'PUT', body: patch });
      applySnapshot(res.state);
      invalidateTree();
      renderAll();
      if (successMessage) toast(successMessage, 'success');
    });
  }

  async function bindSelectedParam(paramId) {
    const card = currentCard();
    const compId = S.selectedComponentId;
    if (!card || !compId) return;
    await runAction(paramId ? '绑定遥测参数…' : '解除参数绑定…', async () => {
      const res = await api(`/api/cards/${encodeURIComponent(card.id)}/components/${encodeURIComponent(compId)}/bind`, { method: 'POST', body: { param_id: paramId || null } });
      applySnapshot(res.state);
      invalidateTree();
      renderAll();
      if (paramId) toast('已按参数字典带入默认单位、量程与小数位。', 'success');
      else toast('已解除绑定并清除该组件的告警规则。', 'info');
    });
  }

  async function componentAction(action, card, compId, body = {}) {
    if (!card || !compId) return null;
    await runAction(action === 'duplicate' ? '复制组件…' : action === 'delete' ? '删除组件…' : action === 'align' ? '对齐组件…' : '调整层级…', async () => {
      let res;
      if (action === 'duplicate') {
        res = await api(`/api/cards/${encodeURIComponent(card.id)}/components/${encodeURIComponent(compId)}/duplicate`, { method: 'POST' });
        applySnapshot(res.state);
        S.selectedComponentId = res.component_id;
        invalidateTree();
        renderAll();
        toast('已复制组件到最近可用空位。', 'success');
      } else if (action === 'delete') {
        const snap = await api(`/api/cards/${encodeURIComponent(card.id)}/components/${encodeURIComponent(compId)}`, { method: 'DELETE' });
        applySnapshot(snap);
        const nextCard = currentCard();
        S.selectedComponentId = nextCard && nextCard.components.length ? nextCard.components[0].id : null;
        invalidateTree();
        renderAll();
        toast('已删除组件。', 'success');
      } else if (action === 'align') {
        res = await api(`/api/cards/${encodeURIComponent(card.id)}/components/${encodeURIComponent(compId)}/align`, { method: 'POST', body });
        applySnapshot(res.state);
        invalidateTree();
        renderAll();
      } else if (action === 'layer') {
        res = await api(`/api/cards/${encodeURIComponent(card.id)}/components/${encodeURIComponent(compId)}/layer`, { method: 'POST', body });
        applySnapshot(res.state);
        invalidateTree();
        renderAll();
      }
      return res;
    });
  }

  async function generateCard() {
    const card = currentCard();
    if (!card) return;
    await runAction('校验描述并生成 OpenHarmony 工程骨架…', async () => {
      const res = await api(`/api/cards/${encodeURIComponent(card.id)}/generate`, { method: 'POST' });
      applySnapshot(res.state);
      invalidateTree();
      renderAll();
      const gen = res.generation;
      toast(`工程已生成：模板命中 ${gen.template_hits}/${gen.component_count}，校验值 ${String(gen.content_digest).slice(0, 12)}…`, 'success');
    });
  }

  // ------------------------------------------------------------------ 装配事件与拖拽
  function onInspectorInput(event) {
    const target = event.target.closest('[data-inspector-field]');
    if (!target) return;
    if (target.dataset.inspectorField === 'refresh.fps') {
      const out = $('#inspFpsOut');
      if (out) out.textContent = target.value;
      target.style.setProperty('--fill', `${((Number(target.value) - 1) / 9) * 100}%`);
    }
  }

  async function onInspectorChange(event) {
    const target = event.target.closest('[data-inspector-field]');
    if (!target) return;
    const field = target.dataset.inspectorField;
    const comp = currentCard() && currentCard().components.find((item) => item.id === S.selectedComponentId);
    if (!comp) return;
    if (field === 'binding.param') {
      await bindSelectedParam(target.value);
      return;
    }
    if (field === 'name') {
      await updateSelectedComponent({ name: target.value });
      return;
    }
    if (field === 'props.title') {
      await updateSelectedComponent({ props: { title: target.value } });
      return;
    }
    if (['x', 'y', 'w', 'h'].includes(field)) {
      await updateSelectedComponent({ [field]: Number(target.value) });
      return;
    }
    if (field === 'refresh.tier') {
      await updateSelectedComponent({ refresh: { tier: target.value } });
      return;
    }
    if (field === 'refresh.fps') {
      await updateSelectedComponent({ refresh: { fps: Number(target.value) } });
      return;
    }
    if (field === 'binding.unit' || field === 'binding.range_min' || field === 'binding.range_max' || field === 'binding.decimals') {
      const key = field.split('.')[1];
      const next = { ...comp.binding };
      if (key === 'unit') next.unit = target.value;
      else if (key === 'decimals') next.decimals = Number(target.value);
      else next[key] = Number(target.value);
      await updateSelectedComponent({ binding: next });
      return;
    }
    if (field === 'alarm.enabled') {
      if (!target.checked) {
        await updateSelectedComponent({ alarm: null });
      } else {
        const param = protocolParam(comp.binding && comp.binding.param_id);
        const rangeMin = comp.binding ? Number(comp.binding.range_min) : 0;
        const rangeMax = comp.binding ? Number(comp.binding.range_max) : 100;
        let condition = 'above';
        let lower = param && param.lower_limit !== null && param.lower_limit !== undefined ? param.lower_limit : rangeMin;
        let upper = param && param.upper_limit !== null && param.upper_limit !== undefined ? param.upper_limit : round1(rangeMin + (rangeMax - rangeMin) * 0.9);
        if (param && (param.upper_limit === null || param.upper_limit === undefined) && param.lower_limit !== null && param.lower_limit !== undefined) {
          condition = 'below';
          lower = param.lower_limit;
          upper = param.upper_limit !== null && param.upper_limit !== undefined ? param.upper_limit : rangeMax;
        }
        await updateSelectedComponent({ alarm: { condition, lower, upper, level: 'warning', debounce_samples: 2 } });
      }
      return;
    }
    if (field.startsWith('alarm.') && comp.alarm) {
      const key = field.split('.')[1];
      const next = { ...comp.alarm };
      if (['lower', 'upper'].includes(key)) next[key] = target.value === '' ? null : Number(target.value);
      else if (key === 'debounce_samples') next[key] = Number(target.value);
      else next[key] = target.value;
      await updateSelectedComponent({ alarm: next });
      return;
    }
    if (field === 'props.animated' || field === 'props.gradient' || field === 'props.downsample') {
      const key = field.split('.')[1];
      await updateSelectedComponent({ props: { [key]: Boolean(target.checked) } });
      return;
    }
    if (field === 'props.history_points') {
      await updateSelectedComponent({ props: { history_points: Number(target.value) } });
    }
  }

  function selectComponent(componentId) {
    if (!componentId) return;
    S.selectedComponentId = componentId;
    renderAssembly();
  }

  function onCanvasPointerDown(event) {
    if (event.button !== undefined && event.button !== 0) return;
    if (S.busy) return; // 保存/生成/分析进行中不启动拖拽，避免视觉位置与后端状态短暂不一致
    const target = event.target.closest('.canvas-component');
    if (!target) return;
    const card = currentCard();
    if (!card) return;
    const comp = card.components.find((item) => item.id === target.dataset.componentId);
    if (!comp) return;
    if (card.state === 'archived') {
      S.selectedComponentId = comp.id;
      renderAssembly();
      toast('已归档卡片为只读，仅可查看属性。', 'info');
      return;
    }
    const canvas = target.closest('.card-canvas');
    if (!canvas) return;
    event.preventDefault();
    const rect = canvas.getBoundingClientRect();
    S.drag = {
      compId: comp.id,
      el: target,
      canvas,
      rect,
      startX: event.clientX,
      startY: event.clientY,
      origX: Number(comp.x),
      origY: Number(comp.y),
      w: Number(comp.w),
      h: Number(comp.h),
      x: Number(comp.x),
      y: Number(comp.y),
      moved: false,
    };
    target.classList.add('is-dragging');
    target.setPointerCapture && target.setPointerCapture(event.pointerId);
  }

  function dragCollisionIds(compId, x, y, w, h, card) {
    const ids = new Set();
    card.components.forEach((other) => {
      if (other.id === compId) return;
      if (x < other.x + other.w - 1e-6 && other.x < x + w - 1e-6 && y < other.y + other.h - 1e-6 && other.y < y + h - 1e-6) {
        ids.add(other.id);
      }
    });
    return ids;
  }

  function onWindowPointerMove(event) {
    const drag = S.drag;
    if (!drag) return;
    const dx = ((event.clientX - drag.startX) / drag.rect.width) * 100;
    const dy = ((event.clientY - drag.startY) / drag.rect.height) * 100;
    if (!drag.moved && Math.abs(dx) < 0.35 && Math.abs(dy) < 0.35) return;
    drag.moved = true;
    drag.x = round1(clamp(drag.origX + dx, 0, 100 - drag.w));
    drag.y = round1(clamp(drag.origY + dy, 0, 100 - drag.h));
    drag.el.style.left = `${drag.x}%`;
    drag.el.style.top = `${drag.y}%`;
    drag.el.dataset.x = String(drag.x);
    drag.el.dataset.y = String(drag.y);
    const card = currentCard();
    if (!card) return;
    const hit = dragCollisionIds(drag.compId, drag.x, drag.y, drag.w, drag.h, card);
    $$('.canvas-component', drag.canvas).forEach((node) => {
      const id = node.dataset.componentId;
      const conflict = id === drag.compId ? false : hit.has(id);
      node.classList.toggle('is-conflict-preview', conflict);
    });
  }

  function onWindowPointerUp() {
    const drag = S.drag;
    if (!drag) return;
    S.drag = null;
    drag.el.classList.remove('is-dragging');
    $$('.canvas-component', drag.canvas).forEach((node) => node.classList.remove('is-conflict-preview'));
    const card = currentCard();
    if (!drag.moved) {
      selectComponent(drag.compId);
      return;
    }
    if (!card) return;
    const compId = drag.compId;
    const x = drag.x;
    const y = drag.y;
    const oldX = drag.origX;
    const oldY = drag.origY;
    if (x === oldX && y === oldY) {
      selectComponent(compId);
      return;
    }
    S.selectedComponentId = compId;
    runAction('保存组件位置并另存新草稿…', async () => {
      const res = await api(`/api/cards/${encodeURIComponent(card.id)}/components/${encodeURIComponent(compId)}`, { method: 'PUT', body: { x, y } });
      applySnapshot(res.state);
      invalidateTree();
      renderAll();
    });
  }

  function onCanvasClick(event) {
    const actionEl = event.target.closest('[data-action]');
    if (actionEl) {
      const action = actionEl.dataset.action;
      const card = currentCard();
      if (action === 'goto-workbench') { setView('workbench'); return; }
      if (action === 'generate-card') { generateCard(); return; }
      if (action === 'run-analyze') { runAnalyze(); return; }
      if (action === 'toggle-dir') return;
      if (['align', 'layer', 'duplicate-component', 'delete-component'].includes(action)) {
        const compId = S.selectedComponentId;
        if (!compId) { toast('请先在画布中选择一个组件。', 'info'); return; }
        if (action === 'align') componentAction('align', card, compId, { mode: actionEl.dataset.mode });
        else if (action === 'layer') componentAction('layer', card, compId, { direction: actionEl.dataset.direction });
        else if (action === 'duplicate-component') componentAction('duplicate', card, compId);
        else componentAction('delete', card, compId);
        return;
      }
    }
    const issueEl = event.target.closest('[data-select-component]');
    if (issueEl) {
      const id = issueEl.dataset.selectComponent;
      if (id) selectComponent(id);
      return;
    }
    const compEl = event.target.closest('.canvas-component');
    if (compEl && !S.drag) {
      // 如果 pointerdown 没有触发（例如键盘/合成 click），仍可选中
      if (S.selectedComponentId !== compEl.dataset.componentId) selectComponent(compEl.dataset.componentId);
    }
  }

  function onPaletteDragStart(event) {
    const item = event.target.closest('.palette-item');
    if (!item || item.disabled) { event.preventDefault(); return; }
    S.paletteDragging = true;
    const type = item.dataset.componentType;
    event.dataTransfer.effectAllowed = 'copy';
    try {
      event.dataTransfer.setData('application/x-ohcg-component', type);
      event.dataTransfer.setData('text/plain', type);
    } catch (err) { /* 某些环境只允许 text/plain */ }
  }

  function onCanvasDragOver(event) {
    if (!event.dataTransfer) return;
    const types = Array.from(event.dataTransfer.types || []);
    if (!types.includes('application/x-ohcg-component') && !types.includes('text/plain')) return;
    const canvas = event.target.closest('.card-canvas');
    if (!canvas) return;
    event.preventDefault();
    event.dataTransfer.dropEffect = 'copy';
    canvas.classList.add('is-dragover');
  }

  function onCanvasDragLeave(event) {
    const canvas = event.target.closest('.card-canvas');
    if (!canvas) return;
    if (event.relatedTarget && canvas.contains(event.relatedTarget)) return;
    canvas.classList.remove('is-dragover');
  }

  async function onCanvasDrop(event) {
    const canvas = event.target.closest('.card-canvas');
    if (!canvas || !event.dataTransfer) return;
    event.preventDefault();
    canvas.classList.remove('is-dragover');
    let type = '';
    try { type = event.dataTransfer.getData('application/x-ohcg-component') || event.dataTransfer.getData('text/plain'); } catch (err) { type = ''; }
    if (!type) return;
    const compMeta = S.meta.components.find((item) => item.type === type);
    if (!compMeta) return;
    const rect = canvas.getBoundingClientRect();
    const x = round1(clamp(((event.clientX - rect.left) / rect.width) * 100 - compMeta.default_width / 2, 0, 100 - compMeta.default_width));
    const y = round1(clamp(((event.clientY - rect.top) / rect.height) * 100 - compMeta.default_height / 2, 0, 100 - compMeta.default_height));
    await addComponent(type, { x, y });
  }

  // ------------------------------------------------------------------ 全局面板事件
  async function onGenPanelClick(event) {
    const actionEl = event.target.closest('[data-action]');
    if (!actionEl) return;
    const action = actionEl.dataset.action;
    if (action === 'toggle-dir') {
      const dir = actionEl.dataset.dir;
      if (S.collapsedDirs.has(dir)) S.collapsedDirs.delete(dir);
      else S.collapsedDirs.add(dir);
      renderGenPanel();
    } else if (action === 'open-file') {
      await openGeneratedFile(actionEl.dataset.path);
    } else if (action === 'refresh-tree') {
      S.treeKey = null;
      await refreshGeneratedTree(true);
      toast('已刷新生成工程树。', 'success');
    } else if (action === 'generate-card') {
      await generateCard();
    } else if (action === 'goto-assembly') {
      setView('assembly');
    }
  }

  function onAdvicePanelClick(event) {
    const actionEl = event.target.closest('[data-action]');
    if (!actionEl) return;
    if (actionEl.dataset.action === 'apply-advice') applySelectedAdvice();
    else if (actionEl.dataset.action === 'run-analyze') runAnalyze();
  }

  function onAdvicePanelChange(event) {
    const target = event.target;
    const report = currentReport();
    if (!report || report.status === 'completed') return;
    if (target.id === 'chkAllAdvice') {
      if (target.checked) (report.advice || []).forEach((a) => S.selectedAdvice.add(a.id));
      else S.selectedAdvice.clear();
      updateAdviceSelectionUI();
      $$('[data-advice-check]', $('#advicePanel')).forEach((input) => {
        input.checked = S.selectedAdvice.has(input.value);
        const card = input.closest('.advice-card');
        if (card) {
          card.classList.toggle('is-selected', input.checked);
          card.classList.toggle('is-unselected', !input.checked);
        }
      });
    } else if (target.matches('[data-advice-check]')) {
      if (target.checked) S.selectedAdvice.add(target.value);
      else S.selectedAdvice.delete(target.value);
      updateAdviceSelectionUI();
    }
  }

  function onMetricsPanelClick(event) {
    const actionEl = event.target.closest('[data-action]');
    if (!actionEl) return;
    if (actionEl.dataset.action === 'run-analyze') runAnalyze();
    else if (actionEl.dataset.action === 'goto-assembly') setView('assembly');
  }

  function onPreviewTopClick(event) {
    const target = event.target.closest('[data-preview-scenario]');
    if (!target) return;
    S.previewScenario = target.dataset.previewScenario;
    S.previewTick = 0;
    renderPreview();
  }

  function onDrawerClick(event) {
    const actionEl = event.target.closest('[data-action]');
    if (!actionEl) return;
    if (actionEl.dataset.action === 'close-drawer') {
      S.openFilePath = null;
      closeDrawer();
      if (S.view === 'workbench') renderGenPanel();
    } else if (actionEl.dataset.action === 'copy-file') {
      const text = S.drawer && S.drawer.data ? S.drawer.data.content || '' : '';
      copyText(text);
    }
  }

  async function copyText(text) {
    try {
      if (navigator.clipboard && window.isSecureContext) {
        await navigator.clipboard.writeText(text);
        toast('已复制文件内容到剪贴板。', 'success');
        return;
      }
    } catch (err) { /* fall through */ }
    try {
      const area = document.createElement('textarea');
      area.value = text;
      area.style.position = 'fixed';
      area.style.left = '-9999px';
      document.body.appendChild(area);
      area.select();
      const ok = document.execCommand('copy');
      area.remove();
      toast(ok ? '已复制文件内容到剪贴板。' : '复制失败，请手动选择文本。', ok ? 'success' : 'warning');
    } catch (err) {
      toast('复制失败，请手动选择文本。', 'warning');
    }
  }

  // ------------------------------------------------------------------ 菜单与全局事件
  function toggleResetMenu(force) {
    const menu = $('#resetMenu');
    const button = $('#btnResetMenu');
    if (!menu || !button) return;
    const show = typeof force === 'boolean' ? force : menu.hidden;
    menu.hidden = !show;
    button.setAttribute('aria-expanded', String(show));
  }

  function closeResetMenu() {
    toggleResetMenu(false);
  }

  function bindEvents() {
    $('#btnResetReady').addEventListener('click', () => resetDemo('ready'));
    $('#btnResetMenu').addEventListener('click', (event) => {
      event.stopPropagation();
      toggleResetMenu();
    });
    $('#resetMenu').addEventListener('click', (event) => {
      const item = event.target.closest('[data-reset-mode]');
      if (!item) return;
      event.stopPropagation();
      resetDemo(item.dataset.resetMode);
    });
    document.addEventListener('click', (event) => {
      if (!event.target.closest('.reset-wrap')) closeResetMenu();
    });

    $('#viewbar').addEventListener('click', (event) => {
      const tab = event.target.closest('[data-view]');
      if (tab) setView(tab.dataset.view);
    });
    $('#viewbar').addEventListener('keydown', (event) => {
      if (!['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) return;
      const tabs = $$('.view-tab');
      const idx = tabs.findIndex((t) => t.classList.contains('is-active'));
      let next = idx;
      if (event.key === 'ArrowLeft') next = (idx - 1 + tabs.length) % tabs.length;
      if (event.key === 'ArrowRight') next = (idx + 1) % tabs.length;
      if (event.key === 'Home') next = 0;
      if (event.key === 'End') next = tabs.length - 1;
      event.preventDefault();
      tabs[next].focus();
      setView(tabs[next].dataset.view);
    });
    $('#cardSwitcher').addEventListener('click', (event) => {
      const btn = event.target.closest('[data-card-id]');
      if (btn) activateCard(btn.dataset.cardId);
    });

    $('#simScenario').addEventListener('click', (event) => {
      const btn = event.target.closest('[data-scenario]');
      if (!btn || S.busy) return;
      S.sim.scenario = btn.dataset.scenario;
      renderSimControls();
    });
    $('#simParamScale').addEventListener('click', (event) => {
      const btn = event.target.closest('[data-param-scale]');
      if (!btn || S.busy) return;
      S.sim.paramCount = Number(btn.dataset.paramScale);
      renderSimControls();
    });
    $('#simFps').addEventListener('input', (event) => {
      S.sim.fps = clamp(Number(event.target.value) || 30, 1, 30);
      const out = $('#simFpsValue');
      if (out) out.textContent = String(S.sim.fps);
      event.target.style.setProperty('--fill', `${((S.sim.fps - 1) / 29) * 100}%`);
      updateAnalyzeState();
    });
    $('#simDuration').addEventListener('change', (event) => {
      S.sim.duration = Number(event.target.value);
      updateAnalyzeState();
    });
    $('#btnAnalyze').addEventListener('click', runAnalyze);

    $('#genPanel').addEventListener('click', onGenPanelClick);
    $('#metricsPanel').addEventListener('click', onMetricsPanelClick);
    $('#advicePanel').addEventListener('click', onAdvicePanelClick);
    $('#advicePanel').addEventListener('change', onAdvicePanelChange);

    $('#palettePanel').addEventListener('click', (event) => {
      const item = event.target.closest('.palette-item');
      if (!item || item.disabled || S.paletteDragging) return;
      addComponent(item.dataset.componentType);
    });
    $('#palettePanel').addEventListener('dragstart', onPaletteDragStart);
    $('#palettePanel').addEventListener('dragend', () => { setTimeout(() => { S.paletteDragging = false; }, 60); });

    $('#canvasPanel').addEventListener('click', onCanvasClick);
    $('#canvasPanel').addEventListener('pointerdown', onCanvasPointerDown);
    $('#canvasPanel').addEventListener('dragenter', onCanvasDragOver);
    $('#canvasPanel').addEventListener('dragover', onCanvasDragOver);
    $('#canvasPanel').addEventListener('dragleave', onCanvasDragLeave);
    $('#canvasPanel').addEventListener('drop', onCanvasDrop);
    $('#canvasPanel').addEventListener('keydown', (event) => {
      if (event.key === 'Enter' || event.key === ' ') {
        const compEl = event.target.closest('.canvas-component');
        if (compEl) {
          event.preventDefault();
          selectComponent(compEl.dataset.componentId);
        }
      }
    });
    $('#canvasPanel').addEventListener('pointerdown', (event) => {
      // 点击画布空白处不取消选中，避免误操作
    });

    $('#inspectorPanel').addEventListener('input', onInspectorInput);
    $('#inspectorPanel').addEventListener('change', onInspectorChange);
    $('#inspectorPanel').addEventListener('keydown', (event) => {
      if (event.key === 'Enter' && event.target.matches('input[type="text"], input[type="number"]')) {
        event.preventDefault();
        event.target.blur();
      }
    });
    $('#inspectorPanel').addEventListener('click', (event) => {
      const actionEl = event.target.closest('[data-action]');
      if (!actionEl) return;
      const card = currentCard();
      const compId = S.selectedComponentId;
      if (!card || !compId) return;
      if (actionEl.dataset.action === 'duplicate-component') componentAction('duplicate', card, compId);
      else if (actionEl.dataset.action === 'delete-component') componentAction('delete', card, compId);
    });

    $('#previewTop').addEventListener('click', onPreviewTopClick);

    $('#drawerRoot').addEventListener('click', onDrawerClick);
    window.addEventListener('pointermove', onWindowPointerMove);
    window.addEventListener('pointerup', onWindowPointerUp);
    window.addEventListener('pointercancel', onWindowPointerUp);
    window.addEventListener('keydown', (event) => {
      if (event.key !== 'Escape') return;
      if (S.drawer) {
        S.openFilePath = null;
        closeDrawer();
        if (S.view === 'workbench') renderGenPanel();
      } else {
        closeResetMenu();
      }
    });
    window.addEventListener('hashchange', () => {
      const hash = location.hash.replace('#', '');
      if (['workbench', 'assembly', 'preview'].includes(hash) && hash !== S.view) setView(hash);
    });
    document.addEventListener('visibilitychange', () => {
      if (!document.hidden) S.previewTick += 0;
    });
    $('#bootRetry').addEventListener('click', init);
  }

  // ------------------------------------------------------------------ 启动
  function showBootError(message) {
    const sub = $('#bootSub');
    const retry = $('#bootRetry');
    if (sub) sub.textContent = message || '无法连接本地服务';
    if (retry) retry.hidden = false;
    const boot = $('#bootScreen');
    if (boot) boot.hidden = false;
    setProgress(false);
  }

  async function init() {
    const boot = $('#bootScreen');
    const retry = $('#bootRetry');
    if (boot) boot.hidden = false;
    if (retry) retry.hidden = true;
    const sub = $('#bootSub');
    if (sub) sub.textContent = '读取工程快照与仿真状态';
    S.busy = true;
    try {
      const [meta, snapshot] = await Promise.all([api('/api/meta'), api('/api/state')]);
      S.meta = meta;
      S.lastReportId = undefined;
      applySnapshot(snapshot);
      const preferred = location.hash.replace('#', '');
      S.view = ['workbench', 'assembly', 'preview'].includes(preferred) ? preferred : 'workbench';
      S.busy = false;
      setProgress(false);
      renderAll();
      syncViewUI();
      S.booted = true;
      if (boot) boot.hidden = true;
    } catch (err) {
      showBootError((err && err.message) || '无法连接本地服务，请确认服务已启动');
    } finally {
      S.busy = false;
      setProgress(false);
    }
  }

  bindEvents();
  setInterval(() => {
    if (S.booted && S.view === 'preview' && S.snapshot && !S.busy && !S.drawer && !document.hidden) {
      S.previewTick += 1;
      renderPreview();
    }
  }, 1800);
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init, { once: true });
  else init();
})();
