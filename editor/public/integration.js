/* OHCG 三子系统联调桥（编辑器侧）
 * 由统一 Node 服务以同源方式提供 /api/integration/*：
 *   编辑器(屈晓然) → 生成引擎(沈思琦) → 调优/仿真内核(秦雪涵) → 工程再生成
 * 不修改编辑器原有本地存储/画布逻辑；通过 main.js 暴露的 window.__OHCG_EDITOR__ 读写当前状态。
 */
(function () {
  'use strict';
  var API = '/api/integration';
  var embedded = document.documentElement.hasAttribute('data-harmony');
  var connected = !embedded;
  async function checkConnection() {
    var controller = new AbortController();
    var timer = setTimeout(function () { controller.abort(); }, 3500);
    try {
      var response = await fetch(API + '/health', { cache: 'no-store', signal: controller.signal });
      var info = response.ok && await response.json();
      connected = Boolean(info && info.ok && info.generator && info.generator.pipeline);
    } catch (error) {
      connected = false;
    } finally {
      clearTimeout(timer);
    }
    document.documentElement.dataset.connection = connected ? 'online' : 'offline';
    var button = $('#oi-topbtn');
    if (button) button.textContent = connected ? '生成 / 调优' : '离线 · 联调';
    var badge = $('.environment-badge');
    if (badge) badge.textContent = connected ? '集成模式 · API 12' : '本地模式 · API 12';
    render();
  }
  var state = { analysis: null, generated: null, lastApplied: null, open: false, busy: false, statusText: '就绪', manifestOpen: false, manifest: null, manifestError: '', manifestLoading: false };

  function esc(value) {
    return String(value == null ? '' : value)
      .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
  }
  function num(value, digits) {
    var n = Number(value);
    return Number.isFinite(n) ? n.toFixed(digits == null ? 2 : digits) : '—';
  }
  function $(sel) { return document.querySelector(sel); }
  function currentState() {
    if (!window.__OHCG_EDITOR__) throw new Error('编辑器尚未就绪，请稍后再试');
    var current = window.__OHCG_EDITOR__.getState();
    if (!current.dict.params.length) throw new Error('请先导入协议或恢复默认协议');
    if (current.spec.cards.some(card => card.components.some(c => !c.binding.paramId))) {
      throw new Error('请先在装配画布中绑定所有组件的遥测参数');
    }
    return current;
  }
  window.addEventListener('ohcg:protocol-change', function () {
    state.generated = state.analysis = state.lastApplied = state.manifest = null;
    state.manifestOpen = false;
    state.error = '';
    state.statusText = '就绪';
  });
  async function post(path, body) {
    try {
      var response = await fetch(API + path, {
        method: 'POST',
        headers: { 'content-type': 'application/json' },
        body: JSON.stringify(body)
      });
    } catch (error) {
      if (embedded) await checkConnection();
      throw error;
    }
    var payload = null;
    try { payload = await response.json(); } catch (e) { payload = null; }
    if (!response.ok || !payload || payload.ok === false) {
      var err = (payload && payload.error) || {};
      var msg = err.message || ('请求失败 HTTP ' + response.status);
      if (Array.isArray(err.details) && err.details.length) {
        msg += '：' + err.details.slice(0, 4).map(function (x) { return x.message || JSON.stringify(x); }).join('；');
      }
      throw new Error(msg);
    }
    return payload;
  }
  function setBusy(busy, text) {
    state.busy = busy;
    state.statusText = text || (busy ? '处理中…' : '就绪');
    var el = $('#ohcg-integration');
    if (!el) return;
    el.querySelectorAll('button').forEach(function (b) { b.disabled = busy; });
    var status = $('#oi-status');
    if (status) status.textContent = state.statusText;
  }
  function toast(text) {
    var old = $('#oi-toast');
    if (old) old.remove();
    var t = document.createElement('div');
    t.id = 'oi-toast';
    t.textContent = text;
    t.setAttribute('role', 'status');
    document.body.appendChild(t);
    setTimeout(function () { t.remove(); }, 3500);
  }
  function metricsTable(m) {
    if (!m) return '';
    return '<table class="oi-metrics"><thead><tr><th>指标</th><th>仿真值</th><th>判据</th></tr></thead><tbody>' +
      '<tr><td>渲染帧率</td><td>' + num(m.render_fps, 2) + ' fps</td><td>≥ 30</td></tr>' +
      '<tr><td>平均单帧</td><td>' + num(m.avg_frame_time_ms, 2) + ' ms</td><td>≤ 16</td></tr>' +
      '<tr><td>内存增长</td><td>' + num(m.memory_growth_pct, 2) + '%</td><td>≤ 10</td></tr>' +
      '<tr><td>告警切换</td><td>' + num(m.alarm_switches_per_second, 2) + ' 次/s</td><td>—</td></tr>' +
      '<tr><td>掉帧数</td><td>' + num(m.dropped_frames, 0) + ' / ' + num(m.total_frames, 0) + '</td><td>—</td></tr>' +
      '</tbody></table>';
  }
  function badges(acc) {
    if (!acc || !acc.checks) return '';
    return '<div class="oi-badges">' + acc.checks.map(function (c) {
      return '<span class="oi-badge ' + (c.passed ? 'ok' : 'bad') + '">' + (c.passed ? '✓ ' : '✗ ') + esc(c.criterion) + ' · ' + num(c.actual, c.id === 'A-03-fps' ? 2 : 2) + ' ' + esc(c.unit || '') + '</span>';
    }).join('') + '</div>';
  }
  function adviceHtml(payload) {
    var list = payload.advice || [];
    if (!list.length) return '<p class="oi-muted">基线已满足 A-03，没有需要回写的建议。仍可生成工程。</p>';
    return '<div class="oi-advice-list">' + list.map(function (a) {
      return '<label class="oi-advice"><input type="checkbox" checked data-advice="' + esc(a.id) + '">' +
        '<div><b>' + esc(a.id) + ' · ' + esc(a.title) + '</b><br><span>' + esc(a.expected_gain || '') + '</span></div></label>';
    }).join('') + '</div>' +
      '<button id="oi-apply" class="primary">应用所选建议并重新生成工程</button>';
  }
  function render() {
    var el = $('#ohcg-integration');
    if (!el) return;
    el.classList.toggle('oi-open', state.open);
    if (!state.open) return;
    var body = $('#oi-body');
    if (!connected) {
      body.innerHTML = '<div class="oi-title">离线编辑</div>' +
        '<p class="oi-muted">可在本机新建、保存和预览卡片。生成工程和仿真调优需要电脑服务。</p>' +
        '<p class="oi-muted">在电脑启动 start.cmd，再运行 start-harmony-app.cmd -ConnectOnly。连接后可继续编辑当前工程。</p>' +
        '<button id="oi-retry" class="primary">重新连接</button>';
      body.querySelector('#oi-retry').onclick = function () {
        this.disabled = true;
        this.textContent = '连接中…';
        checkConnection();
      };
      return;
    }
    var s = state;
    if (s.manifestOpen) { renderManifest(body); return; }
    var html = '<div class="oi-sec">' +
      '<div class="oi-version">当前描述 <b>v' + esc((window.__OHCG_EDITOR__ && window.__OHCG_EDITOR__.getVersion()) || '—') + '</b></div>' +
      '<p class="oi-muted">生成 OpenHarmony API 12 工程，或对当前卡片进行仿真分析。结果仅供调优参考。</p>' +
      '<div class="oi-actions oi-main-actions"><button id="oi-generate" class="oi-secondary">① 生成 OpenHarmony 工程</button><button id="oi-analyze" class="primary">② 仿真分析 / 生成建议</button></div>' +
      '<div id="oi-status" class="oi-status">' + esc(s.statusText || '就绪') + '</div></div>';
    if (s.generated) {
      var g = s.generated;
      html += '<div class="oi-sec"><div class="oi-title">生成结果</div>' +
        '<div class="oi-ok">✓ 已生成 ' + num(g.fileCount, 0) + ' 个文件 · checksum ' + esc(String(g.checksum || '').slice(0, 16)) + '…</div>' +
        '<p class="oi-muted">模板命中 ' + esc(g.templateHits) + '/' + esc(g.componentCount) + '；降级 ' + esc(g.degradedCount) + '；复用 ' + esc(g.reused ? '是' : '否') + '</p>' +
        '<div class="oi-links"><a data-download href="' + esc(g.zipUrl) + '">下载工程 zip</a><a id="oi-manifest" href="' + esc(g.manifestUrl) + '">查看 manifest</a><a data-download href="/api/integration/harmony/download/harmony-hap">下载模拟器 HAP（已实测）</a><a data-download href="/api/integration/harmony/download/hap">下载 OpenHarmony HAP</a></div></div>';
    }
    if (s.analysis) {
      var a = s.analysis;
      html += '<div class="oi-sec"><div class="oi-title">基线指标（' + esc(a.simulation.scenario) + ' · ' + num(a.simulation.duration_seconds, 1) + 's @ ' + num(a.simulation.fps, 0) + ' fps）</div>' +
        badges(a.baseline.acceptance) + metricsTable(a.baseline.metrics);
      if (!s.lastApplied) {
        html += '<div class="oi-title">调优建议（' + (a.advice || []).length + '）</div>' + adviceHtml(a);
      }
    }
    if (s.lastApplied) {
      var r = s.lastApplied;
      html += '<div class="oi-sec"><div class="oi-title">复测结果 · A-03 ' + (r.verdict.after_passed ? '通过' : '未通过') + '</div>' +
        '<div class="oi-ok">' + esc(r.verdict.headline) + '</div>' +
        badges(r.after.acceptance) + metricsTable(r.after.metrics) +
        '<p class="oi-muted">版本 v' + esc(r.versionBefore) + ' → v' + esc(r.versionAfter) + '；已回写 ' + esc((r.appliedIds || []).join(', ')) + '</p>' +
        (r.delta && r.delta.length ? '<details class="oi-delta"><summary>回写字段差异（' + r.delta.length + '）</summary>' + r.delta.map(function (d) {
          return '<div>' + esc(d.componentId) + ' · ' + esc(d.field) + '：' + esc(d.before) + ' → ' + esc(d.after) + '</div>';
        }).join('') + '</details>' : '') +
        '<div class="oi-actions"><button id="oi-analyze" class="oi-secondary">继续调优 / 重新分析</button><button id="oi-report" class="oi-secondary">下载调优报告 JSON</button></div></div>';
    }
    if (s.error) html += '<div class="oi-error">' + esc(s.error) + '</div>';
    body.innerHTML = html;
    body.querySelector('#oi-generate') && (body.querySelector('#oi-generate').onclick = doGenerate);
    body.querySelectorAll('#oi-analyze').forEach(function (b) { b.onclick = doAnalyze; });
    var apply = body.querySelector('#oi-apply');
    if (apply) apply.onclick = doApply;
    var report = body.querySelector('#oi-report');
    if (report) report.onclick = doDownloadReport;
    var manifestLink = body.querySelector('#oi-manifest');
    body.querySelectorAll('[data-download]').forEach(function (link) {
      link.onclick = function () { toast('正在请求下载，请留意下载完成或失败提示'); };
    });
    if (manifestLink) manifestLink.onclick = function (e) { e.preventDefault(); doViewManifest(); };
  }

  function renderManifest(body) {
    var html = '<div class="oi-sec"><div class="oi-title">manifest.json</div>';
    if (state.manifestLoading) html += '<p class="oi-muted">正在加载 manifest…</p>';
    else if (state.manifestError) html += '<div class="oi-error">' + esc(state.manifestError) + '</div>';
    else {
      var m = state.manifest || {};
      html += '<p class="oi-muted">工程清单（只读预览，不离开当前调优界面）</p>';
      if (m.outputDirectory) html += '<p class="oi-muted">输出目录：' + esc(m.outputDirectory) + '</p>';
      html += '<pre class="oi-code">' + esc(JSON.stringify(m.manifest || m, null, 2)) + '</pre>';
    }
    html += '<div class="oi-actions"><button id="oi-manifest-back" class="primary">← 返回调优界面</button></div></div>';
    body.innerHTML = html;
    body.querySelector('#oi-manifest-back').onclick = function () { state.manifestOpen = false; state.manifestError = ''; render(); };
  }

  async function doViewManifest() {
    if (!state.generated || !state.generated.manifestUrl) return;
    state.manifestOpen = true; state.manifestLoading = true; state.manifestError = ''; state.manifest = null; render();
    try {
      var response = await fetch(state.generated.manifestUrl);
      var payload = await response.json();
      if (!response.ok || (payload && payload.ok === false)) throw new Error((payload && payload.error && payload.error.message) || ('HTTP ' + response.status));
      state.manifest = payload;
    } catch (e) {
      state.manifestError = 'manifest 加载失败：' + (e && e.message ? e.message : e);
    }
    state.manifestLoading = false; render();
  }
  async function doGenerate() {
    if (state.busy) return;
    state.error = ''; setBusy(true, '正在生成 OpenHarmony 工程…'); render();
    try {
      var st = currentState();
      state.generated = await post('/generate', { projectId: st.projectId, projectName: st.name, spec: st.spec, dict: st.dict });
      setBusy(false, '生成完成'); toast('OpenHarmony 工程已生成');
    } catch (e) { state.error = e.message; setBusy(false, '生成失败'); }
    render();
  }
  async function doAnalyze() {
    if (state.busy) return;
    state.error = ''; state.lastApplied = null; setBusy(true, '正在运行仿真并生成调优建议…'); render();
    try {
      var st = currentState();
      state.analysis = await post('/tune', { projectId: st.projectId, projectName: st.name, spec: st.spec, dict: st.dict, cardIndex: st.cardIndex, config: { fps: 30, duration_seconds: 6, scenario: 'jitter', seed: 20261220 } });
      setBusy(false, '分析完成'); toast('调优建议已生成');
    } catch (e) { state.error = e.message; setBusy(false, '分析失败'); }
    render();
  }
  async function doApply() {
    if (state.busy) return;
    var boxes = Array.prototype.slice.call(document.querySelectorAll('[data-advice]'));
    var ids = boxes.filter(function (b) { return b.checked; }).map(function (b) { return b.getAttribute('data-advice'); });
    if (!ids.length) { toast('请至少勾选一条建议'); return; }
    state.error = ''; setBusy(true, '正在回写描述并重新生成工程…'); render();
    try {
      var st = currentState();
      var payload = await post('/apply', { projectId: st.projectId, projectName: st.name, spec: st.spec, dict: st.dict, cardIndex: st.cardIndex, config: state.analysis.simulation, adviceIds: ids });
      // 回写成功：同步到 Vue 编辑器的响应式状态（随后生成树/保存/导出都使用新版本）。
      window.__OHCG_EDITOR__.setState({ spec: payload.spec, name: st.name, cardIndex: st.cardIndex, notice: '调优已回写：' + payload.verdict.headline });
      state.lastApplied = payload;
      state.analysis = { baseline: payload.baseline, advice: payload.advice, simulation: payload.simulation };
      state.generated = payload.generated || state.generated;
      setBusy(false, '调优回写与工程再生成完成'); toast('调优完成：' + payload.verdict.headline);
    } catch (e) { state.error = e.message; setBusy(false, '回写失败'); }
    render();
  }
  async function doDownloadReport() {
    if (!state.lastApplied) return;
    var st = currentState();
    var report = {
      reportType: 'OHCG integrated tuning report',
      generatedAt: new Date().toISOString(),
      projectId: st.projectId, projectName: st.name,
      simulation: state.lastApplied.simulation,
      baseline: state.lastApplied.baseline,
      advice: state.lastApplied.advice,
      appliedIds: state.lastApplied.appliedIds,
      after: state.lastApplied.after,
      verdict: state.lastApplied.verdict,
      delta: state.lastApplied.delta,
      versionBefore: state.lastApplied.versionBefore,
      versionAfter: state.lastApplied.versionAfter,
      generated: state.lastApplied.generated || null,
      transparency: state.lastApplied.transparency || '仿真模型指标，非真机实测'
    };
    var filename = 'OHCG-tuning-report-v' + (state.lastApplied.versionAfter || 'tuned') + '.json';
    try {
      var saved = await post('/report', { fileName: filename, report: report });
      // 1) 报告已写入电脑 artifacts/tuning-reports/，浏览器可直接下载。
      var a = document.createElement('a');
      a.href = saved.downloadUrl; a.download = saved.fileName; a.style.display = 'none';
      document.body.appendChild(a); a.click(); a.remove();
      // 2) 在鸿蒙 WebView 中，下载由 ArkWeb WebDownloadDelegate 接管并提示保存路径。
      toast('报告已保存到电脑：' + saved.path);
    } catch (e) {
      toast('报告保存失败：' + e.message);
    }
  }

  function mount() {
    if ($('#ohcg-integration')) return;
    var el = document.createElement('div');
    el.id = 'ohcg-integration';
    el.innerHTML = '<div class="oi-drawer" role="dialog" aria-label="OHCG 三模块联调"><div class="oi-head"><h2>OHCG 三模块联调</h2><button class="oi-close">关闭</button></div><div id="oi-body"></div></div>';
    document.body.appendChild(el);
    el.querySelector('.oi-close').onclick = function () {
      state.open = false; state.manifestOpen = false; render();
      $('#oi-topbtn').focus();
    };
    var badge = document.querySelector('.environment-badge');
    if (badge && !embedded) badge.textContent = '集成模式 · API 12';
    var top = document.querySelector('.header-actions');
    if (top && !document.querySelector('#oi-topbtn')) {
      var topBtn = document.createElement('button');
      topBtn.id = 'oi-topbtn';
      topBtn.textContent = embedded ? '连接中…' : '生成 / 调优';
      topBtn.className = 'primary';
      topBtn.setAttribute('aria-haspopup', 'dialog');
      topBtn.onclick = function () {
        state.open = true; state.manifestOpen = false; render();
        el.querySelector('.oi-close').focus();
      };
      top.insertBefore(topBtn, top.firstChild);
    }
    if (embedded) checkConnection();
    render();
  }
  var tries = 0;
  var timer = setInterval(function () {
    if (window.__OHCG_EDITOR__) { clearInterval(timer); mount(); }
    else if (++tries > 100) clearInterval(timer);
  }, 100);
})();
