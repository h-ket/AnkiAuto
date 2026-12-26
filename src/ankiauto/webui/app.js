/* AnkiAuto local workbench — zero-dependency vanilla JS. */
(() => {
  'use strict';

  const TOKEN = document.querySelector('meta[name="ankiauto-token"]').content;
  const APP_VERSION = document.querySelector('meta[name="ankiauto-version"]').content;
  const API_VERSION = document.querySelector('meta[name="ankiauto-api-version"]').content;
  const $ = (id) => document.getElementById(id);

  const PROFILE_META = {
    stem: { glyph: '理', short: '理工科', desc: '定义 · 条件 · 推导 · 反例 · 算例 · 变式' },
    politics: { glyph: '政', short: '思政', desc: '原文填空 · 要点简答 · 辨析 · 时间线 · 变式' },
    lang: { glyph: '语', short: '语言', desc: '认词 · 产出 · 语境填空 · 一词三卡' },
  };
  const KIND_LABELS = {
    def: '定义', cond: '条件', step: '推导', trap: '反例 / 易错', calc: '算例',
    quote: '原文填空', point: '要点简答', distinguish: '易混辨析', time: '时间线', vocab: '词汇', apply: '变式出题',
  };
  const ZOTERO_TYPE_LABELS = {
    journalArticle: '期刊论文', book: '图书', bookSection: '图书章节', conferencePaper: '会议论文',
    thesis: '学位论文', report: '报告', preprint: '预印本', webpage: '网页', newspaperArticle: '报纸文章',
    magazineArticle: '杂志文章', document: '文档', manuscript: '手稿', patent: '专利', dataset: '数据集',
    computerProgram: '软件', encyclopediaArticle: '百科条目', dictionaryEntry: '词典条目',
    presentation: '演示文稿', attachment: '附件', blogPost: '博客文章', forumPost: '论坛帖子',
    letter: '信件', interview: '访谈', audioRecording: '录音', videoRecording: '录像', film: '影片',
    artwork: '艺术作品', map: '地图', bill: '法案', statute: '法规', case: '判例', hearing: '听证会',
    email: '邮件', instantMessage: '即时消息', podcast: '播客', tvBroadcast: '电视广播', radioBroadcast: '广播',
  };
  const CLOZE_RE = /\{\{c\d+::(.+?)\}\}/g;

  const state = {
    config: null,
    uploads: [],
    profile: 'stem',
    preview: null,
    previewLoading: false,
    job: null,
    result: null,
    chunkListSignature: '',
    busy: false,
    pollTimer: null,
    pollFailures: 0,
    resultTab: 'cards',
    cardSearch: '',
    kindFilter: 'all',
    toastTimer: null,
    zotero: null,
    auditPollTimer: null,
    auditStarting: false,
    auditApplying: null,
    auditIgnored: new Set(),
    lastBuildPayload: null,
    pausePending: false,
    configSaving: false,
    planDoc: null,
    planFiles: null,
    planJobId: null,
    planSelected: null,
    planSubmitting: false,
    workflowStep: 1,
  };
  let uploadSeq = 0;
  let zoteroSearchTimer = null;

  // ── Small DOM helpers ────────────────────────────────────────────────
  function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  function appendHighlighted(parent, text) {
    const value = String(text || '');
    CLOZE_RE.lastIndex = 0;
    let last = 0;
    let match;
    while ((match = CLOZE_RE.exec(value)) !== null) {
      if (match.index > last) parent.appendChild(document.createTextNode(value.slice(last, match.index)));
      parent.appendChild(el('span', 'cloze', match[1]));
      last = match.index + match[0].length;
    }
    if (last < value.length) parent.appendChild(document.createTextNode(value.slice(last)));
    if (!value) parent.textContent = '';
  }

  function formatBytes(bytes) {
    const n = Number(bytes) || 0;
    if (n < 1024) return `${n} B`;
    if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
    return `${(n / (1024 * 1024)).toFixed(2)} MB`;
  }

  function formatDuration(seconds) {
    const s = Math.max(0, Number(seconds) || 0);
    if (s < 60) return `${s.toFixed(1)}s`;
    const m = Math.floor(s / 60);
    return `${m}m ${Math.round(s - m * 60)}s`;
  }

  // ── Guided workflow (setup → chunks → plan → cards/results) ──────────
  function canVisitWorkflowStep(step) {
    if (step === 1) return !state.busy && !state.planSubmitting;
    if (step === 2) return Boolean(state.preview) && !state.busy;
    if (step === 3) return Boolean(state.planDoc) || Boolean(state.job && state.job.stage === 'plan' && state.job.status !== 'failed' && state.job.status !== 'succeeded' && state.job.status !== 'partial');
    if (step === 4) return Boolean(state.result) || Boolean(state.job && state.job.stage === 'cards' && !state.planDoc);
    return false;
  }

  function applyWorkflowStep() {
    const step = state.workflowStep;
    const job = state.job;
    const planPhase = Boolean(job && job.stage === 'plan');
    const showProgress = Boolean(job) && (
      (step === 3 && planPhase && (job.status !== 'awaiting_review' || !state.planDoc))
      || (step === 4 && !planPhase && !state.result)
    );
    $('setupView').classList.toggle('is-step-hidden', step !== 1);
    $('previewPanel').classList.toggle('is-step-hidden', step !== 2);
    $('progressPanel').classList.toggle('is-step-hidden', !showProgress);
    $('planReviewPanel').classList.toggle('is-step-hidden', !(step === 3 && state.planDoc));
    $('resultsPanel').classList.toggle('is-step-hidden', !(step === 4 && state.result));
    const completed = new Set();
    if (step > 1 || state.preview) completed.add(1);
    if (state.planDoc || (job && job.stage === 'cards') || state.result) completed.add(2);
    if (state.result || (job && job.stage === 'cards' && step === 4)) completed.add(3);
    for (const n of [1, 2, 3, 4]) {
      const button = $(`workflowStep${n}`);
      const active = n === step;
      button.classList.toggle('active', active);
      button.classList.toggle('done', completed.has(n) && !active);
      button.disabled = !(active || canVisitWorkflowStep(n));
      if (active) button.setAttribute('aria-current', 'step');
      else button.removeAttribute('aria-current');
    }
  }

  function setWorkflowStep(step, scroll = true) {
    state.workflowStep = step;
    applyWorkflowStep();
    if (scroll) {
      const nav = $('workflowNav');
      if (nav && nav.scrollIntoView) nav.scrollIntoView({ behavior: 'smooth', block: 'start' });
    }
  }

  function showToast(message, isError) {
    const toast = $('toast');
    toast.textContent = message;
    toast.className = `toast${isError ? ' error' : ''}`;
    clearTimeout(state.toastTimer);
    state.toastTimer = setTimeout(() => toast.classList.add('hidden'), 3600);
  }

  function showBanner(message, kind) {
    const banner = $('banner');
    if (!message) {
      banner.classList.add('hidden');
      return;
    }
    banner.textContent = message;
    banner.className = `banner${kind === 'ok' ? ' ok' : ''}`;
  }

  async function api(path, options = {}) {
    const headers = Object.assign({ 'X-AnkiAuto-Token': TOKEN }, options.headers || {});
    const init = { method: options.method || 'GET', headers };
    if (options.jsonBody !== undefined) {
      headers['Content-Type'] = 'application/json';
      init.body = JSON.stringify(options.jsonBody);
    } else if (options.body !== undefined) {
      init.body = options.body;
    }
    let response;
    try {
      response = await fetch(path, init);
    } catch (err) {
      throw new Error('无法连接本地服务，请确认启动窗口仍在运行');
    }
    let payload = null;
    const contentType = response.headers.get('content-type') || '';
    if (contentType.includes('application/json')) {
      try { payload = await response.json(); } catch (err) { payload = null; }
    } else {
      try { payload = await response.text(); } catch (err) { payload = null; }
    }
    if (!response.ok) {
      const message = payload && typeof payload === 'object' && payload.error
        ? payload.error
        : `请求失败（HTTP ${response.status}）`;
      const error = new Error(message);
      error.status = response.status;
      if (payload && typeof payload === 'object' && payload.code) error.code = payload.code;
      throw error;
    }
    return payload;
  }

  // ── Config + profile rendering ───────────────────────────────────────
  async function init() {
    $('versionLabel').textContent = `v${APP_VERSION} · Web · API v${API_VERSION}`;
    bindEvents();
    applyWorkflowStep();
    updateKeyNote();
    updateAdvancedHint();
    try {
      const config = await api('/api/config');
      state.config = config;
      Object.assign(KIND_LABELS, config.kind_labels || {});
      const first = config.profiles[0];
      if (first) state.profile = first.id;
      $('headerModel').textContent = `${config.provider} · ${config.model || '未设置模型'}`;
      $('chunkSizeInput').value = config.chunk_size;
      $('chunkSizeInput').min = config.chunk_size_min;
      $('chunkSizeInput').max = config.chunk_size_max;
      $('concurrencyInput').value = config.concurrency ?? 3;
      $('concurrencyInput').min = config.concurrency_min ?? 1;
      $('concurrencyInput').max = config.concurrency_max ?? 8;
      $('dzSub').textContent = `支持 Markdown / TXT / PDF；DOCX、PPTX 等需安装 markitdown · 单个文件 ≤ ${Math.round(config.max_upload_bytes / 1024 / 1024)} MB · 单次最多 ${config.max_uploads} 个`;
      renderProfiles();
      renderSamples();
      updateKeyNote();
      updateAdvancedHint();
      updateControls();
      if (config.config_warnings && config.config_warnings.length) {
        showBanner(config.config_warnings.join(' '));
      }
    } catch (err) {
      state.config = null;
      $('headerModel').textContent = '连接失败';
      showBanner(`无法加载配置：${err.message}`);
      updateControls();
    }
  }

  function renderProfiles() {
    const grid = $('profileGrid');
    grid.replaceChildren();
    if (!state.config) return;
    for (const profile of state.config.profiles) {
      const meta = PROFILE_META[profile.id] || { glyph: '科', short: profile.id, desc: profile.title };
      const button = el('button', `profile-option${profile.id === state.profile ? ' selected' : ''}`);
      button.type = 'button';
      button.dataset.profile = profile.id;
      button.setAttribute('role', 'radio');
      button.setAttribute('aria-checked', profile.id === state.profile ? 'true' : 'false');
      button.disabled = state.busy;
      button.appendChild(el('span', 'profile-glyph', meta.glyph));
      button.appendChild(el('span', 'profile-name', meta.short));
      button.appendChild(el('span', 'profile-sub', meta.desc));
      button.appendChild(el('span', 'profile-check', '✓'));
      grid.appendChild(button);
    }
  }

  function renderSamples() {
    const row = $('samplesRow');
    const wrap = $('sampleButtons');
    wrap.replaceChildren();
    if (!state.config || !state.config.samples.length) {
      row.classList.add('hidden');
      return;
    }
    row.classList.remove('hidden');
    for (const sample of state.config.samples) {
      const button = el('button', 'sample-btn', sample.label);
      button.type = 'button';
      button.dataset.sample = sample.name;
      button.disabled = state.busy;
      wrap.appendChild(button);
    }
  }

  function updateKeyNote() {
    const note = $('keyNote');
    const config = state.config;
    note.replaceChildren();
    if (!config) {
      note.className = 'key-note warn';
      note.appendChild(el('span', 'kn-icon', '!'));
      note.appendChild(el('span', '', '尚未连接到本地服务。'));
      return;
    }
    const mock = $('mockCheck').checked;
    if (mock) {
      note.className = 'key-note mock';
      note.appendChild(el('span', 'kn-icon', '◌'));
      note.appendChild(el('span', '', '离线演示已开启：不调用模型、不消耗额度，生成的是用于验证流程的模拟卡片。'));
      return;
    }
    if (config.live_ready) {
      note.className = 'key-note';
      note.appendChild(el('span', 'kn-icon', '✓'));
      const detail = config.has_key
        ? '密钥已由本地包装注入，不会发送到浏览器'
        : (config.key_optional ? '本地模型无需密钥' : '使用环境变量中的密钥');
      note.appendChild(el('span', '', `模型服务已就绪：${config.provider} / ${config.model}，${detail}。`));
      return;
    }
    note.className = 'key-note warn';
    note.appendChild(el('span', 'kn-icon', '!'));
    const text = el('span', '', `真实生成尚不可用：${config.warning || '模型配置不完整'}。`);
    text.appendChild(document.createTextNode(' 请检查配置或运行 '));
    text.appendChild(el('code', '', 'ankiauto-key.cmd set'));
    text.appendChild(document.createTextNode('，也可以先勾选“离线演示”。'));
    note.appendChild(text);
  }

  function updateAdvancedHint() {
    const config = state.config;
    const chunk = $('chunkSizeInput').value || (config ? config.chunk_size : '');
    const limit = $('limitInput').value.trim();
    const concurrency = $('concurrencyInput').value || (config ? config.concurrency : '');
    let hint = `分块 ${chunk} 字 · ${limit ? `最多 ${limit} 块` : '处理全部'} · 并发 ${concurrency || 3}`;
    if ($('mockCheck').checked) hint += ' · 离线演示';
    if ($('noCacheCheck').checked) hint += ' · 忽略缓存';
    $('advancedHint').textContent = hint;
  }

  // ── File uploads ─────────────────────────────────────────────────────
  function isLocked() {
    return state.busy || state.previewLoading;
  }

  async function handleFiles(fileList) {
    const files = Array.from(fileList || []);
    if (!files.length) return;
    for (const file of files) {
      const item = { uid: ++uploadSeq, id: null, name: file.name, size: file.size, status: 'uploading', error: null };
      state.uploads.push(item);
      const lower = file.name.toLowerCase();
      const allowed = state.config ? state.config.allowed_suffixes : [];
      if (!file.size) {
        item.status = 'error';
        item.error = '文件为空';
        renderUploads();
        updateControls();
        continue;
      }
      if (state.config && !allowed.some((suffix) => lower.endsWith(suffix))) {
        item.status = 'error';
        item.error = '不支持的文件类型';
        renderUploads();
        updateControls();
        continue;
      }
      if (state.config && file.size > state.config.max_upload_bytes) {
        item.status = 'error';
        item.error = `超过 ${Math.round(state.config.max_upload_bytes / 1024 / 1024)} MB 上限`;
        renderUploads();
        updateControls();
        continue;
      }
      renderUploads();
      updateControls();
      await uploadOne(file, item);
    }
    invalidatePreview();
    renderUploads();
    updateControls();
  }

  async function uploadOne(file, item) {
    try {
      const buffer = await file.arrayBuffer();
      const response = await fetch(`/api/uploads?filename=${encodeURIComponent(file.name)}`, {
        method: 'POST',
        headers: { 'X-AnkiAuto-Token': TOKEN, 'Content-Type': 'application/octet-stream' },
        body: buffer,
      });
      let data = null;
      try { data = await response.json(); } catch (err) { data = null; }
      if (!response.ok) throw new Error((data && data.error) || `上传失败（HTTP ${response.status}）`);
      item.id = data.id;
      item.name = data.name;
      item.size = data.size;
      item.status = 'ready';
    } catch (err) {
      item.status = 'error';
      item.error = err.message || '上传失败';
    }
    renderUploads();
    updateControls();
  }

  function renderUploads() {
    const list = $('fileList');
    list.replaceChildren();
    for (const item of state.uploads) {
      const li = el('li', `file-item${item.status === 'error' ? ' error' : ''}`);
      const dot = item.name.lastIndexOf('.');
      const rawExt = dot > 0 ? item.name.slice(dot + 1).toLowerCase() : 'file';
      const ext = rawExt === 'markdown' ? 'md' : rawExt;
      const typeClass = ['pdf', 'docx', 'pptx', 'xlsx', 'epub', 'md', 'txt'].includes(ext) ? ` ${ext}` : '';
      li.appendChild(el('span', `file-type${typeClass}`, ext.slice(0, 4).toUpperCase()));
      const info = el('div', 'file-info');
      info.appendChild(el('span', 'file-name', item.name));
      let sub = '';
      if (item.status === 'uploading') sub = `正在上传… ${formatBytes(item.size)}`;
      else if (item.status === 'ready') sub = item.source === 'zotero' ? `来自 Zotero · ${formatBytes(item.size)} · 已就绪` : `${formatBytes(item.size)} · 已就绪`;
      else sub = `无法使用：${item.error}`;
      info.appendChild(el('span', 'file-sub', sub));
      li.appendChild(info);
      const stateWrap = el('div', 'file-state');
      if (item.status === 'uploading') stateWrap.appendChild(el('span', 'spinner'));
      else if (item.status === 'ready') stateWrap.appendChild(el('span', 'file-ready', '✓'));
      li.appendChild(stateWrap);
      const remove = el('button', 'file-remove', '✕');
      remove.type = 'button';
      remove.title = '移除文件';
      remove.dataset.uid = String(item.uid);
      remove.disabled = isLocked();
      li.appendChild(remove);
      list.appendChild(li);
    }
  }

  function removeUpload(uid) {
    if (isLocked()) return;
    state.uploads = state.uploads.filter((item) => item.uid !== uid);
    invalidatePreview();
    renderUploads();
    updateControls();
  }

  function invalidatePreview() {
    if (state.preview !== null) {
      state.preview = null;
      renderPreview();
    }
  }

  // ── Controls ─────────────────────────────────────────────────────────
  function updateControls() {
    const config = state.config;
    const locked = isLocked();
    const ready = state.uploads.filter((item) => item.status === 'ready');
    const uploading = state.uploads.some((item) => item.status === 'uploading');
    const mock = $('mockCheck').checked;
    const liveOk = Boolean(config && config.live_ready);
    const canBuild = Boolean(config) && ready.length > 0 && !uploading && !locked && (mock || liveOk) && Boolean(state.preview);
    const canPreview = Boolean(config) && ready.length > 0 && !uploading && !locked;

    $('previewBtn').disabled = !canPreview;
    $('buildBtn').disabled = !canBuild;
    $('step2BuildBtn').disabled = !canBuild;
    $('previewBtn').classList.toggle('busy', state.previewLoading);
    $('buildBtn').classList.toggle('busy', state.busy);
    $('previewBtnLabel').textContent = state.previewLoading ? '正在切块…' : '预览切块 · 下一步';
    if (state.busy) $('buildBtnLabel').textContent = state.planDoc ? '等待选择知识点' : '正在处理…';
    else if (mock) $('buildBtnLabel').textContent = '开始离线演示';
    else if (state.profile === 'politics') $('buildBtnLabel').textContent = '① 生成知识计划（暂不制卡）';
    else $('buildBtnLabel').textContent = '生成 Anki 卡片';
    $('step2BuildLabel').textContent = state.busy ? '正在处理…' : (mock ? '开始离线演示' : (state.profile === 'politics' ? '生成知识计划（暂不制卡）' : '生成 Anki 卡片'));
    $('step2BuildBtn').classList.toggle('busy', state.busy);

    $('dropzone').classList.toggle('busy', locked);
    $('zoteroOpenBtn').disabled = locked;
    for (const id of ['deckInput', 'formatSelect', 'chunkSizeInput', 'limitInput', 'concurrencyInput', 'mockCheck', 'noCacheCheck', 'fileInput']) {
      $(id).disabled = locked;
    }
    for (const node of $('profileGrid').querySelectorAll('.profile-option')) node.disabled = locked;
    for (const node of $('sampleButtons').querySelectorAll('.sample-btn')) node.disabled = locked || uploading;
    for (const node of $('fileList').querySelectorAll('.file-remove')) node.disabled = locked;
    applyWorkflowStep();
  }

  // ── Preview ──────────────────────────────────────────────────────────
  async function doPreview() {
    const ready = state.uploads.filter((item) => item.status === 'ready');
    if (!ready.length || isLocked()) return;
    state.previewLoading = true;
    updateControls();
    try {
      const limitRaw = $('limitInput').value.trim();
      const data = await api('/api/preview', {
        method: 'POST',
        jsonBody: {
          upload_ids: ready.map((item) => item.id),
          profile: state.profile,
          chunk_size: $('chunkSizeInput').value === '' ? null : Number($('chunkSizeInput').value),
          limit: limitRaw === '' ? null : Number(limitRaw),
        },
      });
      state.preview = data;
      renderPreview();
      setWorkflowStep(2);
      const panel = $('previewPanel');
      if (panel.scrollIntoView) panel.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
    } catch (err) {
      showToast(`预览失败：${err.message}`, true);
    } finally {
      state.previewLoading = false;
      updateControls();
    }
  }

  function renderPreview() {
    const panel = $('previewPanel');
    const data = state.preview;
    if (!data) {
      panel.classList.add('hidden');
      return;
    }
    panel.classList.remove('hidden');
    const meta = PROFILE_META[data.profile] || { short: data.profile };
    let summary = `共 ${data.total_chunks} 块 · 本次计划处理 ${data.planned_chunks} 块 · ${meta.short} · 每块上限 ${data.chunk_size} 字`;
    if (data.planned_chunks < data.total_chunks) summary += ' · 已按“最多处理”截断';
    $('previewSummary').textContent = summary;
    const list = $('previewList');
    list.replaceChildren();
    for (const chunk of data.chunks) {
      const row = el('div', 'chunk-row expandable');
      row.title = '点击展开 / 收起预览';
      row.appendChild(el('span', 'chunk-index', String(chunk.index).padStart(2, '0')));
      const main = el('div', 'chunk-main');
      const line = el('div', 'chunk-label-line');
      line.appendChild(el('span', 'chunk-label', chunk.label));
      line.appendChild(el('span', 'chunk-chars', `${chunk.chars} 字符`));
      main.appendChild(line);
      main.appendChild(el('p', 'chunk-preview', chunk.preview));
      row.appendChild(main);
      row.addEventListener('click', () => row.classList.toggle('expanded'));
      list.appendChild(row);
    }
    if (data.shown < data.planned_chunks) {
      list.appendChild(el('div', 'chunk-chars', `仅显示前 ${data.shown} 块预览；全部 ${data.planned_chunks} 块都会按设置处理。`));
    }
  }

  // ── Job start + polling ──────────────────────────────────────────────
  async function doBuild(payloadOverride) {
    const ready = state.uploads.filter((item) => item.status === 'ready');
    if ((!ready.length && !payloadOverride) || isLocked()) return;
    clearTimeout(state.pollTimer);
    clearTimeout(state.auditPollTimer);
    state.auditPollTimer = null;
    state.auditStarting = false;
    state.auditApplying = null;
    state.auditIgnored = new Set();
    state.pausePending = false;
    resetPlanReview();
    state.busy = true;
    state.result = null;
    state.resultTab = 'cards';
    state.cardSearch = '';
    state.kindFilter = 'all';
    $('cardSearch').value = '';
    renderResults();
    const limitRaw = $('limitInput').value.trim();
    const mock = $('mockCheck').checked;
    const payload = payloadOverride || {
      upload_ids: ready.map((item) => item.id),
      profile: state.profile,
      format: $('formatSelect').value,
      deck: $('deckInput').value.trim() || null,
      chunk_size: $('chunkSizeInput').value === '' ? null : Number($('chunkSizeInput').value),
      concurrency: Number($('concurrencyInput').value || (state.config ? state.config.concurrency : 3)),
      limit: limitRaw === '' ? null : Number(limitRaw),
      mock,
      no_cache: $('noCacheCheck').checked,
      staged_plan: state.profile === 'politics' && !mock,
    };
    state.lastBuildPayload = payload;
    const willPlanFirst = Boolean(payload.staged_plan && !payload.mock);
    state.job = {
      id: null, status: 'queued', phase: 'queued', stage: willPlanFirst ? 'plan' : 'cards', profile: payload.profile, mock: Boolean(payload.mock),
      provider: state.config ? state.config.provider : '', model: state.config ? state.config.model : '',
      concurrency: payload.concurrency || (state.config ? state.config.concurrency : 3),
      elapsed: 0, total: 0, completed: 0, failed_chunks: 0, cached_chunks: 0, chunks: [], error: null,
      result_ready: false,
      audit: { status: 'idle', completed: 0, total: 0, cards_total: 0, error: null, summary: null, items: [] },
    };
    setWorkflowStep(willPlanFirst ? 3 : 4);
    renderProgress();
    updateControls();
    try {
      const data = await api('/api/jobs', { method: 'POST', jsonBody: payload });
      state.job.id = data.job_id;
      state.pollFailures = 0;
      renderProgress();
      const panel = $('progressPanel');
      if (panel.scrollIntoView) panel.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
      schedulePoll(data.job_id);
    } catch (err) {
      state.busy = false;
      state.job.status = 'failed';
      state.job.phase = 'failed';
      state.job.error = err.message;
      renderProgress();
      updateControls();
      showToast(`无法开始：${err.message}`, true);
    }
  }

  function retryFailedChunks() {
    if (state.job && state.job.stage === 'cards' && state.job.plan_selections) {
      retryCurrentJob();
      return;
    }
    if (!state.lastBuildPayload || isLocked()) return;
    showToast('正在重试失败分块；已成功的分块会直接使用缓存');
    doBuild(state.lastBuildPayload);
  }

  async function retryCurrentJob() {
    const job = state.job;
    if (!job || !job.id || state.planSubmitting || state.pausePending) return;
    state.planSubmitting = true;
    $('retryJobBtn').disabled = true;
    $('planRetryBtn').disabled = true;
    const retryingPlan = job.stage === 'plan';
    try {
      await api(`/api/jobs/${encodeURIComponent(job.id)}/retry`, { method: 'POST', jsonBody: {} });
      if (!state.job || state.job.id !== job.id) return;
      state.planSubmitting = false;
      state.busy = true;
      state.job.error = null;
      state.job.failed_chunks = 0;
      state.job.failure_details = [];
      state.chunkListSignature = '';
      if (retryingPlan) {
        resetPlanReview();
        state.job.status = 'running';
        state.job.phase = 'preparing';
        state.job.stage = 'plan';
        setWorkflowStep(3, false);
      } else {
        state.result = null;
        state.resultTab = 'cards';
        renderResults();
        state.job.status = 'running';
        state.job.phase = 'generating';
        state.job.stage = 'cards';
        setWorkflowStep(4, false);
      }
      renderProgress();
      updateControls();
      showToast('正在重新请求失败分块；已成功的分块命中缓存，不重复扣费');
      schedulePoll(job.id, 120);
    } catch (err) {
      state.planSubmitting = false;
      $('retryJobBtn').disabled = false;
      $('planRetryBtn').disabled = false;
      if (retryingPlan && state.planDoc) {
        $('planReviewError').textContent = `无法重试：${err.message}`;
        $('planReviewError').classList.remove('hidden');
      }
      showToast(`无法重新请求：${err.message}`, true);
    }
  }

  function schedulePoll(jobId, delay = 350) {
    clearTimeout(state.pollTimer);
    state.pollTimer = setTimeout(() => pollJob(jobId), delay);
  }

  async function setJobPaused(pause) {
    const jobId = state.job && state.job.id;
    if (!jobId || state.pausePending) return;
    state.pausePending = true;
    renderProgress();
    try {
      const data = await api(`/api/jobs/${encodeURIComponent(jobId)}/${pause ? 'pause' : 'resume'}`, {
        method: 'POST', jsonBody: {},
      });
      if (!state.job || state.job.id !== jobId) return;
      state.job = data.job;
      state.pausePending = false;
      renderProgress();
      updateControls();
      schedulePoll(jobId, pause ? 800 : 200);
      showToast(pause ? '已请求暂停：等进行中的模型请求收尾，不再发起新请求' : '已继续生成，从剩余分块接着跑');
    } catch (err) {
      if (!state.job || state.job.id !== jobId) return;
      state.pausePending = false;
      renderProgress();
      showToast(err.message, true);
      schedulePoll(jobId, 400);
    }
  }

  async function pollJob(jobId) {
    if (!state.job || state.job.id !== jobId) return;
    try {
      const snap = await api(`/api/jobs/${encodeURIComponent(jobId)}`);
      if (!state.job || state.job.id !== jobId) return;
      state.job = snap;
      state.pollFailures = 0;
      if (!['paused', 'succeeded', 'partial', 'failed'].includes(snap.status)) state.pausePending = false;
      renderProgress();
      if (snap.status === 'awaiting_review') {
        await loadPlanReview(jobId, snap);
        return;
      }
      if (['succeeded', 'partial', 'failed'].includes(snap.status)) {
        if (snap.result_ready) {
          const result = await api(`/api/jobs/${encodeURIComponent(jobId)}/result`);
          if (!state.job || state.job.id !== jobId) return;
          state.result = result;
          state.busy = false;
          setWorkflowStep(4, false);
          renderProgress();
          renderResults();
          updateControls();
          if (snap.status === 'succeeded') showToast(`生成完成：${result.summary.accepted} 张卡片通过校验`);
          else if (snap.status === 'partial') showToast(`部分完成：${result.summary.accepted} 张卡片通过校验，${snap.failed_chunks} 块失败`, true);
          else showToast(result.dropped.length ? '没有卡片通过校验，请查看被丢弃原因' : '生成失败', true);
        } else {
          state.busy = false;
          renderProgress();
          updateControls();
          showToast(snap.error || '生成失败', true);
        }
        return;
      }
      schedulePoll(jobId, snap.status === 'paused' ? 800 : 350);
    } catch (err) {
      if (!state.job || state.job.id !== jobId) return;
      state.pollFailures += 1;
      if (state.pollFailures <= 3) {
        state.pollTimer = setTimeout(() => pollJob(jobId), 1000);
        return;
      }
      state.busy = false;
      state.job.status = 'failed';
      state.job.phase = 'failed';
      state.job.error = `与本地服务的连接中断：${err.message}`;
      renderProgress();
      updateControls();
      showToast(state.job.error, true);
    }
  }

  // ── Progress rendering ───────────────────────────────────────────────
  function setProgressIcon(kind) {
    const icon = $('progressIcon');
    if (icon.dataset.kind === kind) return;
    icon.dataset.kind = kind;
    icon.replaceChildren();
    icon.className = 'panel-icon';
    if (kind === 'running') {
      icon.classList.add('icon-blue');
      icon.appendChild(el('span', 'spinner'));
    } else if (kind === 'success') {
      icon.classList.add('icon-green');
      icon.textContent = '✓';
    } else if (kind === 'partial') {
      icon.classList.add('icon-amber');
      icon.textContent = '!';
    } else if (kind === 'paused') {
      icon.classList.add('icon-amber');
      icon.textContent = 'Ⅱ';
    } else if (kind === 'failed') {
      icon.classList.add('icon-red');
      icon.textContent = '×';
    } else {
      icon.classList.add('icon-blue');
      icon.appendChild(el('span', 'spinner'));
    }
  }

  function renderProgress() {
    const panel = $('progressPanel');
    const job = state.job;
    if (!job) {
      state.chunkListSignature = '';
      panel.classList.add('hidden');
      applyWorkflowStep();
      return;
    }
    panel.classList.remove('hidden');
    const status = job.status;
    const planStage = job.stage === 'plan';
    const running = status === 'running' || status === 'queued';
    let iconKind = 'running';
    let title = '正在准备任务…';
    let note = '';
    if (status === 'queued') {
      title = '任务已排队…';
    } else if (running) {
      if (job.phase === 'preparing') title = planStage ? '正在读取材料、切块并准备知识计划…' : '正在读取材料并切块…';
      else if (job.phase === 'exporting') { title = '正在写出卡片文件…'; note = '正在写出 .apkg / .csv'; }
      else if (job.phase === 'finalizing') title = '正在整理结果…';
      else {
        const activeRows = (job.chunks || []).filter((row) => row.status === 'running');
        const active = activeRows[0];
        if (planStage) {
          title = activeRows.length > 1
            ? `正在并行生成知识计划 · ${Number(job.completed) || 0} / ${job.total || 0} 块已完成`
            : (active ? `正在生成知识计划 · 第 ${active.index} / ${job.total} 块` : '正在生成知识计划…');
          note = activeRows.length > 1
            ? `阶段 1 / 2 · 并发 ${job.concurrency || 3}，暂不生成卡片`
            : (active && active.cached ? '阶段 1 / 2 · 命中计划缓存，不重新请求' : '阶段 1 / 2 · 只提取候选知识点，暂不制卡');
        } else {
          title = activeRows.length > 1
            ? `正在并行生成卡片 · ${Number(job.completed) || 0} / ${job.total || 0} 块已完成`
            : (active ? `正在生成卡片 · 第 ${active.index} / ${job.total} 块` : '正在生成卡片…');
          note = activeRows.length > 1
            ? `阶段 2 / 2 · 并发 ${job.concurrency || 3} · 只处理你已确认的知识点`
            : (active && active.cached ? '命中缓存，无需重新请求' : '阶段 2 / 2 · 正在按已确认的计划制卡');
        }
      }
    } else if (status === 'awaiting_review') {
      iconKind = 'paused';
      title = '知识计划已生成，等待人工确认';
      note = '请在下方勾选要保留的知识点，再点击「确认并生成卡片」';
    } else if (status === 'paused') {
      iconKind = 'paused';
      title = planStage ? '知识计划生成已暂停' : '已暂停生成';
      note = '等待进行中的请求收尾；暂停期间不会发起新请求，点「继续生成」接着跑';
    } else if (status === 'succeeded') {
      iconKind = 'success';
      title = '全部完成';
      note = '所有分块已处理完毕';
    } else if (status === 'partial') {
      iconKind = 'partial';
      title = `部分完成 · ${job.failed_chunks} 个分块失败`;
      note = '其余通过校验的结果已保留，可下载';
    } else {
      iconKind = 'failed';
      title = job.error === '没有卡通过校验' ? '没有卡片通过校验' : (planStage ? '知识计划生成失败' : '生成失败');
      note = job.result_ready ? '可以查看下方的丢弃原因' : '可重新请求失败的分块；已成功的请求不会重复扣费';
    }
    setProgressIcon(iconKind);
    $('progressTitle').textContent = title;
    const modelLabel = job.mock ? '离线演示 · 不调用模型' : `${job.provider || '模型服务'} / ${job.model || '未设置模型'}`;
    const stageLabel = planStage ? '阶段 1 / 2 · 知识计划' : (job.profile === 'politics' ? '阶段 2 / 2 · 按确认计划制卡' : '');
    $('progressSubtitle').textContent = `${modelLabel} · 科目 ${(PROFILE_META[job.profile] || {}).short || job.profile || ''}${stageLabel ? ` · ${stageLabel}` : ''}`;
    $('progressElapsed').textContent = `耗时 ${formatDuration(job.elapsed)}`;

    const total = Number(job.total) || 0;
    const completed = Number(job.completed) || 0;
    const pct = total > 0 ? Math.min(100, Math.round((completed / total) * 100)) : 0;
    const bar = $('progressBar');
    bar.classList.remove('done', 'failed', 'partial', 'paused');
    let width = `${pct}%`;
    if (status === 'succeeded') { width = '100%'; bar.classList.add('done'); }
    else if (status === 'partial') { width = total > 0 ? `${pct}%` : '100%'; bar.classList.add('partial'); }
    else if (status === 'paused') { width = total > 0 ? `${pct}%` : '0%'; bar.classList.add('paused'); }
    else if (status === 'failed') { width = total > 0 ? `${pct}%` : '0%'; bar.classList.add('failed'); }
    else if (total === 0) width = '18%';
    bar.style.width = width;
    const track = $('progressTrack');
    track.setAttribute('aria-valuenow', String(status === 'succeeded' ? 100 : pct));
    let countText = total > 0 ? `${completed} / ${total} 块已处理` : '正在准备…';
    if (job.cached_chunks) countText += ` · 缓存命中 ${job.cached_chunks}`;
    if (job.failed_chunks) countText += ` · 失败 ${job.failed_chunks}`;
    $('progressCount').textContent = countText;
    $('progressNote').textContent = note;
    const controls = $('progressControls');
    const canControl = status === 'running' || status === 'paused';
    controls.classList.toggle('hidden', !canControl);
    $('pauseJobBtn').classList.toggle('hidden', status !== 'running');
    $('resumeJobBtn').classList.toggle('hidden', status !== 'paused');
    $('pauseJobBtn').disabled = state.pausePending;
    $('resumeJobBtn').disabled = state.pausePending;

    const errorBox = $('progressError');
    if (job.error && status === 'failed') {
      errorBox.textContent = job.error;
      errorBox.classList.remove('hidden');
    } else {
      errorBox.classList.add('hidden');
      errorBox.textContent = '';
    }
    const retryable = status === 'failed' && !job.result_ready && (planStage || Boolean(job.plan_selections));
    $('progressRetryRow').classList.toggle('hidden', !retryable);
    $('retryJobBtn').disabled = !retryable || state.busy;

    const list = $('chunkProgressList');
    applyWorkflowStep();
    const chunkRows = job.chunks || [];
    // Polls refresh elapsed time every few hundred ms. Rebuild rows only when a
    // visible field changes so spinners/CSS animations and focus are not reset.
    const signature = `${job.id}|${job.stage || 'cards'}|${chunkRows.map((row) => [
      row.index, row.label, row.chars, row.status, row.kept || 0, row.dropped || 0,
      row.points || 0, row.cached ? 1 : 0, row.recovered ? 1 : 0, row.error || '',
    ].join('\x1f')).join('\x1e')}`;
    if (signature === state.chunkListSignature) return;
    state.chunkListSignature = signature;
    const fragment = document.createDocumentFragment();
    for (const row of chunkRows) {
      const rowEl = el('div', `chunk-row ${row.status}`);
      rowEl.appendChild(el('span', 'chunk-index', String(row.index).padStart(2, '0')));
      const main = el('div', 'chunk-main');
      const line = el('div', 'chunk-label-line');
      line.appendChild(el('span', 'chunk-label', row.label));
      line.appendChild(el('span', 'chunk-chars', `${row.chars} 字符`));
      main.appendChild(line);
      rowEl.appendChild(main);
      const resultWrap = el('div', 'chunk-result');
      if (row.status === 'pending') {
        resultWrap.appendChild(el('span', 'chunk-status pending', '等待'));
      } else if (row.status === 'running') {
        const statusEl = el('span', 'chunk-status running');
        statusEl.appendChild(el('span', 'spinner'));
        statusEl.appendChild(document.createTextNode(planStage ? '提取知识点中…' : '生成卡片中…'));
        resultWrap.appendChild(statusEl);
      } else if (row.status === 'ok') {
        resultWrap.appendChild(el('span', 'chunk-status ok', planStage ? `✓ 提取 ${row.points} 条候选知识点` : `✓ 通过 ${row.kept} 张`));
        if (!planStage && row.points) resultWrap.appendChild(el('span', 'mini-badge plan', `计划 ${row.points} 点`));
        if (row.dropped) resultWrap.appendChild(el('span', 'mini-badge drop', `丢弃 ${row.dropped}`));
        if (row.cached) resultWrap.appendChild(el('span', 'mini-badge cached', '缓存'));
        if (row.recovered) resultWrap.appendChild(el('span', 'mini-badge recovered', '自动重试/拆分成功'));
      } else {
        resultWrap.appendChild(el('span', 'chunk-status failed', `失败：${row.error || '模型调用失败'}`));
      }
      rowEl.appendChild(resultWrap);
      fragment.appendChild(rowEl);
    }
    list.replaceChildren(fragment);
  }

  // ── Results rendering ────────────────────────────────────────────────
  function renderResults() {
    const panel = $('resultsPanel');
    const result = state.result;
    if (!result) {
      panel.classList.add('hidden');
      return;
    }
    panel.classList.remove('hidden');
    const summary = result.summary;
    const job = state.job || {};
    const lang = summary.profile === 'lang';
    let statusKind = job.status;
    if (!statusKind) statusKind = summary.exit_code === 0 ? 'succeeded' : (summary.accepted ? 'partial' : 'failed');
    if (summary.accepted === 0) statusKind = 'failed';

    const badge = $('resultBadge');
    badge.className = `status-badge ${statusKind === 'succeeded' ? 'success' : statusKind === 'partial' ? 'partial' : 'failed'}`;
    badge.textContent = statusKind === 'succeeded' ? '✓' : statusKind === 'partial' ? '!' : '×';

    let title = '';
    if (statusKind === 'succeeded') title = `生成完成 · ${summary.accepted} ${lang ? '个词条' : '张卡片'}通过校验`;
    else if (statusKind === 'partial') title = `部分完成 · ${summary.accepted} ${lang ? '个词条' : '张卡片'}通过校验`;
    else title = summary.accepted === 0 ? '没有卡片通过校验' : '生成未完全成功';
    $('resultTitle').textContent = title;
    const profileMeta = PROFILE_META[summary.profile] || { short: summary.profile };
    const via = summary.mock ? '离线演示（未调用模型）' : `${summary.provider} / ${summary.model}`;
    let subtitle = `牌组「${summary.deck}」 · ${profileMeta.short} · ${via}`;
    if (lang && summary.accepted) subtitle += ` · 每条词汇生成 3 张 Anki 卡片（共 ${summary.accepted * 3} 张）`;
    $('resultSubtitle').textContent = subtitle;

    renderResultActions(result);

    const stats = [
      { value: summary.accepted, label: lang ? '通过校验的词条' : '通过校验的卡片', cls: 'good' },
      { value: summary.dropped, label: '被丢弃（校验 / 重复）', cls: summary.dropped ? 'warn' : '' },
      { value: summary.chunks_ok, small: `/${summary.chunks_total}`, label: summary.chunks_failed ? `成功分块 · ${summary.chunks_failed} 块失败` : '成功分块', cls: summary.chunks_failed ? 'warn' : 'good' },
      { value: summary.cached, label: '缓存命中分块', cls: summary.cached ? 'info' : '' },
      { value: summary.elapsed.toFixed(1), small: 's', label: '耗时', cls: '' },
    ];
    const statGrid = $('statGrid');
    statGrid.replaceChildren();
    for (const stat of stats) {
      const box = el('div', `stat ${stat.cls}`.trim());
      const value = el('div', 'stat-value', stat.value);
      if (stat.small) value.appendChild(el('small', '', stat.small));
      box.appendChild(value);
      box.appendChild(el('div', 'stat-label', stat.label));
      statGrid.appendChild(box);
    }

    const warnings = [];
    if (summary.chunks_failed) {
      const details = (result.failures || []).map((f) => `${f.label}：${f.error}`).join('；');
      warnings.push(`有 ${summary.chunks_failed} 个分块调用失败，其余结果已保留。${details}`);
    }
    if (summary.dropped && summary.accepted) {
      warnings.push(`有 ${summary.dropped} 条结果未通过校验或重复，已列入「被丢弃」。`);
    }
    const warningBox = $('dropWarning');
    if (warnings.length) {
      warningBox.textContent = warnings.join(' ');
      warningBox.className = 'alert-inline warn';
    } else {
      warningBox.className = 'alert-inline warn hidden';
      warningBox.textContent = '';
    }
    renderAudit();

    $('tabCardsCount').textContent = summary.accepted;
    $('tabDroppedCount').textContent = summary.dropped;
    renderStudyMap(result);
    renderIntermediateFiles(result);
    if (summary.accepted === 0) state.resultTab = result.dropped && result.dropped.length ? 'dropped' : 'cards';
    renderCards(result);
    renderDropped(result);
    applyResultTab();
  }

  function renderResultActions(result) {
    const wrap = $('resultActions');
    wrap.replaceChildren();
    if (!result) return;
    const outputs = result.outputs || [];
    for (const output of outputs) {
      const primary = output.kind === 'apkg' || outputs.length === 1;
      const button = el('button', `download-btn${primary ? ' primary' : ''}`);
      button.type = 'button';
      button.dataset.url = output.url;
      button.dataset.name = output.name;
      button.title = `${output.name} · ${formatBytes(output.size)}`;
      button.appendChild(el('span', 'dl-ico', '↓'));
      const label = el('span');
      if (output.kind === 'apkg') {
        label.appendChild(document.createTextNode('下载 .apkg'));
        label.appendChild(el('small', '', '导入 Anki'));
      } else if (output.kind === 'csv') {
        label.appendChild(document.createTextNode('下载 .csv'));
        label.appendChild(el('small', '', '表格审阅'));
      } else if (output.kind === 'md') {
        if (output.name.includes('学习地图')) {
          label.appendChild(document.createTextNode('下载学习地图'));
          label.appendChild(el('small', '', '中间资料 · 不导入 Anki'));
        } else {
          label.appendChild(document.createTextNode(`下载 ${output.name}`));
        }
      } else {
        label.textContent = `下载 ${output.name}`;
      }
      button.appendChild(label);
      wrap.appendChild(button);
    }
    const summary = result.summary || {};
    if (summary.chunks_failed > 0) {
      const retry = el('button', 'download-btn retry-trigger');
      retry.type = 'button';
      retry.dataset.action = 'retry';
      retry.disabled = state.busy || state.auditStarting || ((state.job && state.job.audit && state.job.audit.status) === 'running');
      retry.appendChild(el('span', 'dl-ico', '↻'));
      const label = el('span');
      label.appendChild(document.createTextNode('重试失败分块'));
      label.appendChild(el('small', '', `${summary.chunks_failed} 块 · 成功块走缓存`));
      retry.appendChild(label);
      retry.title = '用相同设置重新运行：已成功的分块命中缓存，不再调用模型，只重试失败的分块';
      wrap.appendChild(retry);
    }
    if (summary.profile === 'politics' && !summary.mock) {
      const audit = (state.job && state.job.audit) || { status: 'idle' };
      const busy = state.auditStarting || audit.status === 'running';
      const button = el('button', `download-btn audit-trigger${busy ? ' busy' : ''}`);
      button.type = 'button';
      button.dataset.action = 'audit';
      button.dataset.force = audit.status === 'done' || audit.status === 'failed' ? '1' : '0';
      button.disabled = busy || state.auditApplying !== null;
      const icon = el('span', `dl-ico${busy ? ' spin-ico' : ''}`, busy ? '' : '◎');
      button.appendChild(icon);
      const label = el('span');
      if (state.auditStarting) {
        label.textContent = '正在准备校验…';
      } else if (audit.status === 'running') {
        label.textContent = '正在二次校验…';
      } else if (audit.status === 'done') {
        label.appendChild(document.createTextNode('重新二次校验'));
        label.appendChild(el('small', '', '再次调用模型'));
      } else if (audit.status === 'failed') {
        label.appendChild(document.createTextNode('重试二次校验'));
        label.appendChild(el('small', '', '再次调用模型'));
      } else {
        label.appendChild(document.createTextNode('二次校验 / 调整'));
        label.appendChild(el('small', '', '额外调用模型'));
      }
      button.appendChild(label);
      button.title = '用原模型对照原文复核卡片，并给出可采纳的调整建议';
      wrap.appendChild(button);
    }
  }

  // ── Optional second-pass review ─────────────────────────────────────
  async function startAudit(force) {
    const job = state.job;
    if (!job || !job.id || !state.result) return;
    const audit = job.audit || {};
    if (state.auditStarting || audit.status === 'running') return;
    state.auditStarting = true;
    renderResultActions(state.result);
    renderAudit();
    try {
      const data = await api(`/api/jobs/${encodeURIComponent(job.id)}/audit`, {
        method: 'POST',
        jsonBody: { force: Boolean(force) },
      });
      if (!state.job || state.job.id !== job.id) return;
      state.job.audit = data.audit;
      state.auditIgnored = new Set();
      state.auditStarting = false;
      renderResultActions(state.result);
      renderAudit();
      if (data.audit.status === 'running') {
        scheduleAuditPoll(job.id);
      } else {
        showToast('二次校验完成');
      }
    } catch (err) {
      state.auditStarting = false;
      if (state.result) renderResultActions(state.result);
      renderAudit();
      showToast(`二次校验无法开始：${err.message}`, true);
    }
  }

  function scheduleAuditPoll(jobId) {
    clearTimeout(state.auditPollTimer);
    state.auditPollTimer = setTimeout(() => pollAudit(jobId, 0), 450);
  }

  async function pollAudit(jobId, failures) {
    if (!state.job || state.job.id !== jobId) return;
    try {
      const snap = await api(`/api/jobs/${encodeURIComponent(jobId)}`);
      if (!state.job || state.job.id !== jobId) return;
      state.job = snap;
      renderProgress();
      if (state.result) renderResultActions(state.result);
      renderAudit();
      const audit = snap.audit || {};
      if (audit.status === 'running') {
        scheduleAuditPoll(jobId);
      } else if (audit.status === 'done') {
        const s = audit.summary || {};
        showToast(
          `二次校验完成：${s.suggested || 0} 条建议调整，${s.unresolved || 0} 条仍存疑`,
          (s.unresolved || 0) > 0 || Boolean(audit.error)
        );
      } else if (audit.status === 'failed') {
        showToast(audit.error || '二次校验失败', true);
      }
    } catch (err) {
      if (failures < 3) {
        state.auditPollTimer = setTimeout(() => pollAudit(jobId, failures + 1), 900);
        return;
      }
      if (state.job && state.job.id === jobId) {
        state.job.audit = { ...(state.job.audit || {}), status: 'failed', error: `获取校验进度失败：${err.message}` };
        if (state.result) renderResultActions(state.result);
        renderAudit();
        showToast('获取二次校验进度失败', true);
      }
    }
  }

  function buildAuditCardView(card, label, suggested) {
    const box = el('div', `audit-card ${suggested ? 'suggested' : 'original'}`);
    const tag = el('div', 'audit-card-label');
    tag.appendChild(document.createTextNode(label));
    const kind = card.kind || 'card';
    tag.appendChild(el('span', `kind-badge ${kind}`, KIND_LABELS[kind] || kind));
    box.appendChild(tag);
    const front = el('div', 'audit-card-front');
    appendHighlighted(front, card.front || '');
    box.appendChild(front);
    if (card.back) {
      const back = el('div', 'audit-card-back');
      appendHighlighted(back, card.back);
      box.appendChild(back);
    }
    if (card.evidence) {
      const evidence = el('div', 'audit-card-evidence');
      evidence.appendChild(el('b', '', '原文依据'));
      evidence.appendChild(document.createTextNode(card.evidence));
      box.appendChild(evidence);
    }
    return box;
  }

  function buildAuditItem(item) {
    const wrap = el('div', `audit-item ${item.status}${item.suggestion ? '' : ' single'}`);
    const head = el('div', 'audit-item-head');
    const statusLabels = {
      suggested: '建议调整', drop_suggested: '建议移除', unresolved: '仍需人工处理',
      accepted: item.resolution === 'removed' ? '已采纳移除' : '已采纳调整',
    };
    head.appendChild(el('span', `audit-status-badge ${item.status}`, statusLabels[item.status] || item.status));
    let origin = item.origin === 'dropped' ? '原卡在首轮被丢弃' : '已通过首轮校验的原卡';
      if (item.origin === 'dropped' && (item.reason_text || item.reason)) origin += `：${item.reason_text || item.reason}`;
    head.appendChild(el('span', 'audit-origin', origin));
    wrap.appendChild(head);
    if (item.issues && item.issues.length) {
      const issues = el('div', 'audit-issues');
      for (const issue of item.issues) issues.appendChild(el('div', 'audit-issue', issue));
      wrap.appendChild(issues);
    }
    const compare = el('div', 'audit-compare');
    compare.appendChild(buildAuditCardView(item.original, '原卡', false));
    if (item.suggestion && item.status !== 'unresolved') {
      compare.appendChild(
        buildAuditCardView(item.suggestion, item.status === 'accepted' ? '已采纳的调整' : '建议调整（复检通过）', true)
      );
    }
    wrap.appendChild(compare);
    if (item.status === 'suggested' || item.status === 'drop_suggested' || item.status === 'unresolved') {
      const actions = el('div', 'audit-actions');
      const ignore = el('button', 'btn btn-ghost btn-small', '保留原卡');
      ignore.type = 'button';
      ignore.dataset.auditAction = 'ignore';
      ignore.dataset.itemId = item.id;
      ignore.disabled = state.auditApplying !== null;
      actions.appendChild(ignore);
      if (item.status === 'suggested' || item.status === 'drop_suggested') {
        const accept = el('button', `btn btn-accept btn-small${item.status === 'drop_suggested' ? ' remove' : ''}`);
        accept.type = 'button';
        accept.dataset.auditAction = 'accept';
        accept.dataset.itemId = item.id;
        accept.disabled = state.auditApplying !== null;
        const removing = item.status === 'drop_suggested';
        accept.textContent = state.auditApplying !== null
          ? (state.auditApplying === item.id ? '正在处理并重新生成…' : '正在处理其他建议…')
          : (removing ? '采纳并移除该卡' : '采纳调整并更新牌组');
        actions.appendChild(accept);
      }
      wrap.appendChild(actions);
    }
    return wrap;
  }

  function renderAudit() {
    const panel = $('auditPanel');
    const result = state.result;
    const audit = state.job && state.job.audit;
    if (!result || result.summary.profile !== 'politics' || !audit || audit.status === 'idle') {
      panel.classList.add('hidden');
      return;
    }
    panel.classList.remove('hidden');
    const icon = $('auditIcon');
    icon.replaceChildren();
    icon.className = 'panel-icon';
    if (audit.status === 'running') {
      icon.classList.add('icon-blue');
      icon.appendChild(el('span', 'spinner'));
    } else if (audit.status === 'done') {
      icon.classList.add('icon-green');
      icon.textContent = '✓';
    } else {
      icon.classList.add('icon-red');
      icon.textContent = '×';
    }
    $('auditTitle').textContent =
      audit.status === 'running' ? '正在二次校验…' : audit.status === 'done' ? '二次校验完成' : '二次校验失败';
    $('auditSubtitle').textContent =
      '对照原教材逐块复核；只有再次通过原文校验、且当前确实可执行的建议才会列出，无法安全采纳的调整已自动过滤。采纳后自动重建牌组。';
    const progress = $('auditProgress');
    if (audit.status === 'running') {
      progress.classList.remove('hidden');
      const total = Number(audit.total) || 0;
      const completed = Number(audit.completed) || 0;
      const pct = total > 0 ? Math.min(100, Math.round((completed / total) * 100)) : 0;
      $('auditProgressBar').style.width = total > 0 ? `${pct}%` : '15%';
      $('auditProgressTrack').setAttribute('aria-valuenow', String(pct));
      $('auditProgressCount').textContent =
        total > 0 ? `${completed} / ${total} 块已复核` : '正在整理待复核的卡片…';
      $('auditProgressNote').textContent = audit.cards_total
        ? `共 ${audit.cards_total} 张候选卡（含被丢弃的卡片）`
        : '';
    } else {
      progress.classList.add('hidden');
    }
    const errorBox = $('auditError');
    if (audit.error) {
      errorBox.textContent = audit.error;
      errorBox.classList.remove('hidden');
    } else {
      errorBox.classList.add('hidden');
      errorBox.textContent = '';
    }
    const summaryBox = $('auditSummary');
    summaryBox.replaceChildren();
    const s = audit.summary || {};
    if (audit.status === 'done') {
      const addCount = (cls, label, value) => {
        const chip = el('span', `audit-count ${cls}`.trim());
        chip.appendChild(el('b', '', String(value || 0)));
        chip.appendChild(document.createTextNode(label));
        summaryBox.appendChild(chip);
      };
      addCount('good', '条无需调整', s.confirmed);
      addCount(s.suggested ? 'warn' : '', '条调整/移除建议', s.suggested);
      addCount('', '条已自动过滤', s.filtered);
      if (s.applied) addCount('good', '条已采纳', s.applied);
    }
    const list = $('auditList');
    list.replaceChildren();
    const allItems = audit.status === 'done' ? (audit.items || []) : [];
    const items = allItems.filter((item) =>
      !state.auditIgnored.has(item.id) &&
      ['suggested', 'drop_suggested', 'accepted'].includes(item.status)
    );
    const actionable = items.filter((item) => item.status === 'suggested' || item.status === 'drop_suggested');
    const acceptAll = $('auditAcceptAllBtn');
    acceptAll.classList.toggle('hidden', audit.status !== 'done' || actionable.length === 0);
    acceptAll.disabled = state.auditApplying !== null;
    acceptAll.textContent = state.auditApplying === '__all__'
      ? '正在全部采纳并重建…'
      : `全部采纳（${actionable.length}）`;
    if (audit.status !== 'done') return;
    if (!items.length) {
      const text =
        (s.suggested || s.filtered) && state.auditIgnored.size
          ? '审校建议已处理完毕。'
          : s.filtered
            ? '无法安全采纳的调整已自动过滤，当前没有需要处理的建议。'
          : '所有被复核的卡片都与原文一致，无需调整。';
      list.appendChild(el('div', 'audit-empty', text));
      return;
    }
    for (const item of items) list.appendChild(buildAuditItem(item));
  }

  async function acceptAuditSuggestion(itemId) {
    const job = state.job;
    if (!job || !job.id || state.auditApplying) return;
    state.auditApplying = itemId;
    renderAudit();
    try {
      const data = await api(
        `/api/jobs/${encodeURIComponent(job.id)}/audit/${encodeURIComponent(itemId)}/accept`,
        { method: 'POST', jsonBody: {} }
      );
      if (!state.job || state.job.id !== job.id) return;
      state.job = data.job;
      state.result = data.result;
      state.auditIgnored.delete(itemId);
      state.auditApplying = null;
      renderProgress();
      renderResults();
      updateControls();
      showToast('已采纳建议，并重新生成下载文件');
    } catch (err) {
      state.auditApplying = null;
      renderAudit();
      showToast(`无法采纳：${err.message}`, true);
    }
  }

  function ignoreAuditSuggestion(itemId) {
    state.auditIgnored.add(itemId);
    renderAudit();
  }

  async function acceptAllAuditSuggestions() {
    const job = state.job;
    if (!job || !job.id || state.auditApplying) return;
    state.auditApplying = '__all__';
    renderAudit();
    try {
      const data = await api(
        `/api/jobs/${encodeURIComponent(job.id)}/audit/accept-all`,
        { method: 'POST', jsonBody: { exclude_ids: [...state.auditIgnored] } }
      );
      if (!state.job || state.job.id !== job.id) return;
      state.job = data.job;
      state.result = data.result;
      state.auditApplying = null;
      renderProgress();
      renderResults();
      updateControls();
      renderAudit();
      showToast(data.applied
        ? `已全部采纳 ${data.applied} 条可用建议，并重新生成下载文件`
        : '当前没有可安全采纳的建议');
    } catch (err) {
      state.auditApplying = null;
      renderAudit();
      showToast(`无法全部采纳：${err.message}`, true);
    }
  }

  function cardMatches(card) {
    if (state.kindFilter !== 'all' && card.kind !== state.kindFilter) return false;
    if (!state.cardSearch) return true;
    const fields = card.fields || {};
    const haystack = [
      card.front, card.back, card.kind, card.source, (card.tags || []).join(' '),
      card.evidence, Object.values(fields).join(' '),
    ].join(' ').toLowerCase();
    return haystack.includes(state.cardSearch);
  }

  function renderCards(result) {
    const cards = result.cards || [];
    const tools = $('cardTools');
    const list = $('cardList');
    list.replaceChildren();
    if (!cards.length) {
      tools.classList.add('hidden');
      const empty = el('div', 'empty-state');
      empty.appendChild(el('b', '', '没有通过校验的卡片'));
      empty.appendChild(document.createTextNode('可以查看「被丢弃」了解原因，或调整材料 / 科目后重试。'));
      const wrap = el('div', 'review-list');
      wrap.appendChild(empty);
      list.appendChild(wrap);
      return;
    }
    tools.classList.remove('hidden');
    const kinds = [];
    for (const card of cards) if (!kinds.includes(card.kind)) kinds.push(card.kind);
    const filterWrap = $('kindFilters');
    filterWrap.replaceChildren();
    const allChip = el('button', `filter-chip${state.kindFilter === 'all' ? ' active' : ''}`, '全部');
    allChip.type = 'button';
    allChip.dataset.kind = 'all';
    filterWrap.appendChild(allChip);
    if (kinds.length > 1) {
      for (const kind of kinds) {
        const count = cards.filter((card) => card.kind === kind).length;
        const chip = el('button', `filter-chip${state.kindFilter === kind ? ' active' : ''}`, `${KIND_LABELS[kind] || kind} ${count}`);
        chip.type = 'button';
        chip.dataset.kind = kind;
        filterWrap.appendChild(chip);
      }
    } else {
      filterWrap.classList.add('hidden');
    }
    if (kinds.length > 1) filterWrap.classList.remove('hidden');

    const visible = cards.filter(cardMatches);
    if (!visible.length) {
      const empty = el('div', 'empty-state');
      empty.appendChild(el('b', '', '没有匹配的卡片'));
      empty.appendChild(document.createTextNode('试试更换关键词或选择「全部」类型。'));
      list.appendChild(empty);
      return;
    }
    const fragment = document.createDocumentFragment();
    for (const card of visible) fragment.appendChild(buildReviewCard(card, result));
    list.appendChild(fragment);
  }

  function buildReviewCard(card, result) {
    const article = el('article', 'review-card');
    const top = el('div', 'review-top');
    const meta = el('div', 'review-meta');
    const kind = card.kind || 'card';
    meta.appendChild(el('span', `kind-badge ${kind}`, KIND_LABELS[kind] || kind));
    if (card.source) meta.appendChild(el('span', 'review-source', `${card.source} #${card.chunk}`));
    top.appendChild(meta);
    article.appendChild(top);

    const fields = card.fields || {};
    if (result.summary.profile === 'lang' && fields.lemma) {
      const main = el('div', 'vocab-main');
      main.appendChild(el('span', 'vocab-lemma', fields.lemma));
      if (fields.pos) main.appendChild(el('span', 'vocab-pos', fields.pos));
      if (fields.reading) main.appendChild(el('span', 'vocab-reading', fields.reading));
      article.appendChild(main);
      if (fields.meaning) article.appendChild(el('p', 'vocab-meaning', fields.meaning));
      if (fields.example) {
        const example = el('p', 'vocab-example');
        appendHighlighted(example, fields.example);
        article.appendChild(example);
      }
      if (fields.example_cloze && fields.example_cloze !== fields.example) {
        const cloze = el('p', 'vocab-example');
        cloze.appendChild(el('span', '', '语境填空：'));
        appendHighlighted(cloze, fields.example_cloze);
        article.appendChild(cloze);
      }
      const extra = el('div', 'vocab-extra');
      if (fields.collocation) {
        const span = el('span');
        span.appendChild(el('b', '', '搭配 '));
        span.appendChild(document.createTextNode(fields.collocation));
        extra.appendChild(span);
      }
      if (extra.childNodes.length) article.appendChild(extra);
    } else {
      const front = el('p', 'review-front');
      appendHighlighted(front, card.front);
      article.appendChild(front);
      if (card.back) {
        const back = el('div', 'review-back');
        back.appendChild(el('span', 'arrow', '→'));
        const text = el('span');
        appendHighlighted(text, card.back);
        back.appendChild(text);
        article.appendChild(back);
      }
    }
    if (card.tags && card.tags.length) {
      const tags = el('div', 'review-tags');
      for (const tag of card.tags) tags.appendChild(el('span', 'tag', `#${tag}`));
      article.appendChild(tags);
    }
    return article;
  }

  function renderDropped(result) {
    const list = $('droppedList');
    list.replaceChildren();
    const dropped = result.dropped || [];
    if (!dropped.length) {
      const empty = el('div', 'empty-state');
      empty.appendChild(el('b', '', '没有被丢弃的卡片'));
      empty.appendChild(document.createTextNode('全部生成结果都通过了校验与去重。'));
      list.appendChild(empty);
      return;
    }
    for (const drop of dropped) {
      const card = el('div', 'drop-card');
      const top = el('div', 'drop-top');
      top.appendChild(el('span', `kind-badge ${drop.kind || 'card'}`, KIND_LABELS[drop.kind] || drop.kind || '卡片'));
      top.appendChild(el('span', 'drop-reason', drop.reason_text || drop.reason));
      if (drop.source) top.appendChild(el('span', 'review-source', `${drop.source} #${drop.chunk}`));
      card.appendChild(top);
      card.appendChild(el('div', 'drop-front', drop.front || '（空）'));
      if (drop.back) card.appendChild(el('div', 'drop-back', `背面 / 释义：${drop.back}`));
      list.appendChild(card);
    }
  }

  function renderStudyMap(result) {
    const tab = $('tabMap');
    const view = $('knowledgeMap');
    view.replaceChildren();
    const map = result && result.study_map;
    const hasMap = Boolean(map && Array.isArray(map.sections) && map.sections.length);
    tab.classList.toggle('hidden', !hasMap);
    const totals = (map && map.totals) || {};
    $('tabMapCount').textContent = totals.points || 0;
    if (!hasMap) return;
    const summary = el('div', 'map-summary');
    const chips = [
      ['计划知识点', totals.points || 0, ''],
      ['核心必背', totals.core || 0, 'core'],
      ['重要理解', totals.important || 0, 'important'],
      ['已生成卡片', totals.cards || 0, 'ready'],
    ];
    for (const [label, value, cls] of chips) {
      const chip = el('span', `map-chip ${cls}`.trim());
      chip.appendChild(el('b', '', value));
      chip.appendChild(document.createTextNode(label));
      summary.appendChild(chip);
    }
    const byKind = totals.by_kind || {};
    for (const [kind, count] of Object.entries(byKind)) {
      summary.appendChild(el('span', 'map-chip kind', `${KIND_LABELS[kind] || kind} ${count}`));
    }
    view.appendChild(summary);

    for (const section of map.sections) {
      const block = el('details', 'map-section');
      block.open = true;
      const head = el('summary', 'map-section-head');
      head.appendChild(el('span', 'map-heading', section.heading || section.plan_title || section.label || '未命名章节'));
      head.appendChild(el('span', 'map-section-meta', `${section.label || ''} · ${(section.points || []).length} 个知识点`));
      block.appendChild(head);
      if (section.theme) block.appendChild(el('div', 'map-theme', `本节主线：${section.theme}`));
      const points = [...(section.points || [])].sort((a, b) => (a.importance === 'core' ? 0 : 1) - (b.importance === 'core' ? 0 : 1));
      if (!points.length) block.appendChild(el('div', 'map-empty', '本节没有值得进入学习计划的知识点。'));
      for (const point of points) {
        const card = el('article', `map-point ${point.status || 'rejected'} ${point.importance || ''}`.trim());
        const top = el('div', 'map-point-top');
        top.appendChild(el('span', `map-priority ${point.importance || ''}`.trim(), point.importance === 'core' ? '核心必背' : '重要理解'));
        top.appendChild(el('span', `kind-badge kind-${point.kind}`, KIND_LABELS[point.kind] || point.kind));
        top.appendChild(el('span', `map-card-state ${point.status || 'rejected'}`, point.status === 'ready' ? '✓ 已制卡' : '未生成卡片'));
        card.appendChild(top);
        card.appendChild(el('h4', 'map-topic', point.topic || ''));
        card.appendChild(el('p', 'map-statement', point.statement || ''));
        const addRow = (label, value, cls) => {
          if (!value) return;
          const row = el('div', `map-row ${cls || ''}`.trim());
          row.appendChild(el('b', '', label));
          row.appendChild(document.createTextNode(value));
          card.appendChild(row);
        };
        addRow('为什么值得学：', point.why);
        addRow('为什么用这种卡型：', point.route_reason);
        addRow('易漏 / 易混：', point.miss_risk, 'risk');
        if (point.focus) addRow('精确记忆焦点：', point.focus, 'focus');
        if (point.contrast && point.contrast.length) addRow('辨析对象：', point.contrast.join(' / '));
        const evidence = el('blockquote', 'map-evidence', point.evidence || '');
        card.appendChild(evidence);
        if (point.status === 'ready' && point.card) {
          const preview = el('div', 'map-card-preview');
          preview.appendChild(el('div', 'map-card-front', point.card.front || ''));
          if (point.card.back) preview.appendChild(el('div', 'map-card-back', `背面：${point.card.back}`));
          card.appendChild(preview);
        } else if (point.reason) {
          card.appendChild(el('div', 'map-reject-reason', `未生成原因：${point.reason}`));
        }
        block.appendChild(card);
      }
      if (section.skipped && section.skipped.length) {
        const skipped = el('details', 'map-skipped');
        skipped.appendChild(el('summary', '', `未进入计划的 ${section.skipped.length} 条内容（背景 / 举例 / 重复等）`));
        const list = el('ul');
        for (const item of section.skipped) list.appendChild(el('li', '', `${item.topic || ''}：${item.reason || ''}`));
        skipped.appendChild(list);
        block.appendChild(skipped);
      }
      view.appendChild(block);
    }
  }

  function applyResultTab() {
    const map = state.result && state.result.study_map;
    const hasMap = Boolean(map && Array.isArray(map.sections) && map.sections.length);
    const hasFiles = Boolean(state.result && (state.result.outputs || []).some((output) => output.role === 'intermediate' && output.preview_url));
    let tab = state.resultTab;
    if (tab === 'map' && !hasMap) tab = 'cards';
    if (tab === 'files' && !hasFiles) tab = 'cards';
    if (tab !== 'dropped' && tab !== 'map' && tab !== 'files') tab = 'cards';
    $('tabCards').classList.toggle('active', tab === 'cards');
    $('tabDropped').classList.toggle('active', tab === 'dropped');
    $('tabMap').classList.toggle('active', tab === 'map');
    $('tabFiles').classList.toggle('active', tab === 'files');
    $('cardsView').classList.toggle('hidden', tab !== 'cards');
    $('droppedView').classList.toggle('hidden', tab !== 'dropped');
    $('mapView').classList.toggle('hidden', tab !== 'map');
    $('filesView').classList.toggle('hidden', tab !== 'files');
    $('tabCards').setAttribute('aria-selected', tab === 'cards' ? 'true' : 'false');
    $('tabDropped').setAttribute('aria-selected', tab === 'dropped' ? 'true' : 'false');
    $('tabMap').setAttribute('aria-selected', tab === 'map' ? 'true' : 'false');
    $('tabFiles').setAttribute('aria-selected', tab === 'files' ? 'true' : 'false');
  }

  function resetPlanReview() {
    state.planDoc = null;
    state.planFiles = null;
    state.planJobId = null;
    state.planSelected = null;
    state.planSubmitting = false;
    $('planReviewPanel').classList.add('hidden');
    $('planReviewList').replaceChildren();
    $('planRawContent').replaceChildren();
    $('planReviewError').classList.add('hidden');
    $('planApproveBtn').textContent = '确认并生成卡片';
  }

  function selectedPlanCount() {
    return (state.planSelected || []).reduce((total, group) => total + group.size, 0);
  }

  function updatePlanReviewControls() {
    const count = selectedPlanCount();
    const failed = Number(state.planDoc && state.planDoc.failures) || 0;
    $('planSelectedCount').textContent = `已选 ${count} 条`;
    $('planDockCount').textContent = `已选 ${count} 条知识点`;
    $('planApproveBtn').disabled = state.planSubmitting || count === 0 || failed > 0;
    $('planRetryBtn').disabled = state.planSubmitting;
    $('planSelectAllBtn').disabled = state.planSubmitting;
    $('planSelectNoneBtn').disabled = state.planSubmitting;
    $('planRestartBtn').disabled = state.planSubmitting;
    applyWorkflowStep();
  }

  function renderPlanReview() {
    const plan = state.planDoc;
    const list = $('planReviewList');
    list.replaceChildren();
    if (!plan || !state.planSelected) return;
    const failed = Number(plan.failures) || 0;
    $('planReviewSubtitle').textContent = failed
      ? `共 ${plan.total} 个分块，其中 ${failed} 块请求失败，已成功的分块保留。请先「重试失败分块」；全部成功并确认前不会制卡。`
      : `共 ${plan.total} 个分块、${plan.point_count} 条候选知识点。只有勾选的知识点才会调用模型制卡；未勾选的记录为人工跳过。`;
    $('planRetryBtn').classList.toggle('hidden', failed === 0);
    $('planDockStatus').textContent = failed
      ? `阶段 1 有 ${failed} 块失败 · 暂未调用制卡模型`
      : '阶段 1 已完成 · 暂未调用制卡模型';
    if (failed) {
      const detail = (plan.failure_details || []).map((item) => `${item.label}：${item.error}`).join('；');
      $('planReviewError').textContent = `请求失败：${detail || `${failed} 个分块失败`}`;
      $('planReviewError').classList.remove('hidden');
    } else {
      $('planReviewError').classList.add('hidden');
      $('planReviewError').textContent = '';
    }
    for (const section of plan.sections) {
      const group = state.planSelected[section.section - 1] || new Set();
      const box = el('div', 'plan-section');
      const head = el('div', 'plan-section-head');
      head.appendChild(el('strong', '', section.heading || section.plan_title || section.label));
      head.appendChild(el('span', '', `${section.label} · ${section.chars} 字符 · ${section.points.length} 条候选`));
      box.appendChild(head);
      if (!section.points.length) {
        box.appendChild(el('div', 'plan-section-meta', '本节没有进入计划的知识点。'));
      }
      for (const point of section.points) {
        const label = el('label', `plan-point${group.has(point.id) ? '' : ' excluded'}`);
        const checkbox = document.createElement('input');
        checkbox.type = 'checkbox';
        checkbox.checked = group.has(point.id);
        checkbox.dataset.planSection = String(section.section);
        checkbox.dataset.planPoint = point.id;
        label.appendChild(checkbox);
        const body = el('span', 'plan-point-body');
        const title = el('span', 'plan-point-title');
        title.appendChild(el('span', `kind-badge ${point.kind}`, KIND_LABELS[point.kind] || point.kind));
        title.appendChild(el('span', '', `${point.importance === 'core' ? '核心必背' : '重要理解'} · ${point.topic}`));
        body.appendChild(title);
        body.appendChild(el('span', 'plan-point-meta', `学什么：${point.statement}`));
        body.appendChild(el('span', 'plan-point-meta', `为什么值得学：${point.why}`));
        body.appendChild(el('span', 'plan-point-reason', `卡型理由：${point.route_reason}`));
        body.appendChild(el('span', 'plan-point-evidence', `原文依据：${point.evidence}`));
        label.appendChild(body);
        box.appendChild(label);
      }
      list.appendChild(box);
    }
    updatePlanReviewControls();
  }

  async function loadPlanRawFiles(jobId, files) {
    const wrap = $('planRawContent');
    wrap.replaceChildren();
    for (const output of files || []) {
      if (!output.preview_url) continue;
      const card = el('div', 'plan-raw-file');
      const head = el('div', 'plan-raw-file-head');
      head.appendChild(el('span', '', `${output.name} · ${formatBytes(output.size)}`));
      const download = el('button', 'btn-soft btn-small plan-file-download');
      download.type = 'button';
      download.textContent = '下载';
      download.dataset.url = output.url;
      download.dataset.name = output.name;
      head.appendChild(download);
      const preview = el('pre', '', '正在读取中间文件…');
      card.appendChild(head);
      card.appendChild(preview);
      wrap.appendChild(card);
      try {
        const data = await api(output.preview_url);
        if (state.planJobId === jobId) preview.textContent = data.content || '（文件为空）';
      } catch (err) {
        if (state.planJobId === jobId) preview.textContent = `无法读取：${err.message}`;
      }
    }
  }

  async function loadPlanReview(jobId, snap) {
    if (state.planJobId !== jobId || !state.planDoc) {
      try {
        const data = await api(`/api/jobs/${encodeURIComponent(jobId)}/plan`);
        if (!state.job || state.job.id !== jobId) return;
        state.planJobId = jobId;
        state.planDoc = data.plan;
        state.planFiles = data.files || [];
        state.planSelected = data.plan.sections.map((section) => new Set(section.points.map((point) => point.id)));
        $('planReviewError').classList.add('hidden');
        renderPlanReview();
        $('planReviewPanel').classList.remove('hidden');
        setWorkflowStep(3, false);
        loadPlanRawFiles(jobId, state.planFiles);
        if ($('planReviewPanel').scrollIntoView) $('planReviewPanel').scrollIntoView({ behavior: 'smooth', block: 'nearest' });
      } catch (err) {
        showToast(`无法读取待确认的知识计划：${err.message}`, true);
        schedulePoll(jobId, 900);
      }
    }
  }

  async function approvePlan() {
    const job = state.job;
    const plan = state.planDoc;
    if (!job || !job.id || !plan || !state.planSelected || state.planSubmitting) return;
    const selections = plan.sections.map((section) => Array.from(state.planSelected[section.section - 1] || []));
    if (!selections.some((group) => group.length)) {
      showToast('请至少勾选一条知识点，或放弃本次计划', true);
      return;
    }
    const chosenCount = selectedPlanCount();
    state.planSubmitting = true;
    $('planReviewError').classList.add('hidden');
    updatePlanReviewControls();
    $('planApproveBtn').textContent = '正在确认…';
    try {
      await api(`/api/jobs/${encodeURIComponent(job.id)}/plan/approve`, { method: 'POST', jsonBody: { selections } });
      if (!state.job || state.job.id !== job.id) return;
      state.planSubmitting = false;
      state.busy = true;
      state.job.status = 'running';
      state.job.phase = 'generating';
      state.job.plan_ready = false;
      resetPlanReview();
      setWorkflowStep(4, false);
      renderProgress();
      updateControls();
      showToast(`已按选中的 ${chosenCount} 条知识点开始生成卡片`);
      schedulePoll(job.id, 150);
    } catch (err) {
      state.planSubmitting = false;
      $('planApproveBtn').textContent = '确认并生成卡片';
      updatePlanReviewControls();
      $('planReviewError').textContent = `无法开始制卡：${err.message}`;
      $('planReviewError').classList.remove('hidden');
    }
  }

  async function renderIntermediateFiles(result) {
    const tab = $('tabFiles');
    const wrap = $('intermediateFiles');
    const outputs = ((result && result.outputs) || []).filter((output) => output.role === 'intermediate' && output.preview_url);
    tab.classList.toggle('hidden', !outputs.length);
    $('tabFilesCount').textContent = outputs.length;
    wrap.replaceChildren();
    if (!outputs.length) return;
    for (const output of outputs) {
      const file = el('article', 'intermediate-file');
      const head = el('div', 'intermediate-file-head');
      const info = el('div', 'intermediate-file-info');
      info.appendChild(el('strong', 'intermediate-file-name', output.name));
      const typeLabel = output.kind === 'json' ? 'JSON 结构化中间文件' : (output.kind === 'md' ? 'Markdown 中间文件' : '文本中间文件');
      const meta = el('span', 'intermediate-file-meta', `${typeLabel} · ${formatBytes(output.size)} · 不导入 Anki`);
      info.appendChild(meta);
      head.appendChild(info);
      const download = el('button', 'btn-soft btn-small intermediate-download');
      download.type = 'button';
      download.textContent = '下载文件';
      download.dataset.url = output.url;
      download.dataset.name = output.name;
      head.appendChild(download);
      file.appendChild(head);
      const preview = el('pre', 'intermediate-file-content', '正在读取中间文件…');
      preview.setAttribute('aria-label', `${output.name} 原文`);
      file.appendChild(preview);
      wrap.appendChild(file);
      try {
        const data = await api(output.preview_url);
        if (state.result !== result) return;
        preview.textContent = data.content || '（文件为空）';
      } catch (err) {
        if (state.result !== result) return;
        preview.textContent = `无法预览该中间文件：${err.message}。请使用「下载文件」查看。`;
      }
    }
  }

  async function downloadOutput(button) {
    const url = button.dataset.url;
    const name = button.dataset.name;
    if (!url || button.disabled) return;
    button.disabled = true;
    try {
      const response = await fetch(url, { headers: { 'X-AnkiAuto-Token': TOKEN } });
      if (!response.ok) {
        let message = `HTTP ${response.status}`;
        try {
          const data = await response.json();
          if (data && data.error) message = data.error;
        } catch (err) { /* keep status text */ }
        throw new Error(message);
      }
      const blob = await response.blob();
      const objectUrl = URL.createObjectURL(blob);
      const link = document.createElement('a');
      link.href = objectUrl;
      link.download = name;
      document.body.appendChild(link);
      link.click();
      link.remove();
      setTimeout(() => URL.revokeObjectURL(objectUrl), 2500);
      showToast(`已开始下载 ${name}`);
    } catch (err) {
      showToast(`下载失败：${err.message}`, true);
    } finally {
      button.disabled = false;
    }
  }

  async function loadSample(name, button) {
    if (isLocked()) return;
    const original = button.textContent;
    button.disabled = true;
    button.textContent = '载入中…';
    try {
      const data = await api(`/api/samples/${encodeURIComponent(name)}`);
      if (state.config && state.config.profiles.some((p) => p.id === data.profile)) {
        state.profile = data.profile;
        renderProfiles();
      }
      const file = new File([data.content], data.name, { type: 'text/markdown' });
      await handleFiles([file]);
    } catch (err) {
      showToast(`载入示例失败：${err.message}`, true);
    } finally {
      button.disabled = false;
      button.textContent = original;
      updateControls();
    }
  }

  // ── Zotero import (read-only local API) ──────────────────────────────
  function resetZoteroState() {
    state.zotero = {
      status: null,
      items: [],
      nextStart: null,
      query: '',
      selected: new Set(),
      loading: false,
      loadingMore: false,
      importing: false,
      requestSeq: 0,
      message: null,
      composing: false,
    };
  }

  function openZoteroModal() {
    if (isLocked()) return;
    clearTimeout(zoteroSearchTimer);
    resetZoteroState();
    $('zoteroSearchInput').value = '';
    hideZoteroMessage();
    $('zoteroModal').classList.remove('hidden');
    document.body.classList.add('modal-open');
    renderZoteroStatus('loading');
    renderZoteroList();
    refreshZotero();
    setTimeout(() => {
      if (!$('zoteroSearchInput').disabled) $('zoteroSearchInput').focus();
    }, 120);
  }

  function closeZoteroModal() {
    if (state.zotero && state.zotero.importing) return;
    if (state.zotero) {
      state.zotero.requestSeq += 1;
      state.zotero.composing = false;
    }
    $('zoteroModal').classList.add('hidden');
    document.body.classList.remove('modal-open');
    clearTimeout(zoteroSearchTimer);
  }

  function hideZoteroMessage() {
    const box = $('zoteroMessage');
    box.classList.add('hidden');
    box.textContent = '';
  }

  function showZoteroMessage(text) {
    const box = $('zoteroMessage');
    box.textContent = text;
    box.classList.remove('hidden');
  }

  async function refreshZotero() {
    const z = state.zotero;
    if (!z || z.importing) return;
    z.status = null;
    z.items = [];
    z.nextStart = null;
    z.selected = new Set();
    z.loading = false;
    z.loadingMore = false;
    const seq = ++z.requestSeq;
    hideZoteroMessage();
    renderZoteroStatus('loading');
    renderZoteroList();
    let status;
    try {
      status = await api('/api/zotero/status');
    } catch (err) {
      status = { connected: false, code: 'error', message: err.message };
    }
    if (z !== state.zotero || seq !== z.requestSeq) return;
    z.status = status;
    if (!status.connected) {
      renderZoteroStatus('offline', status);
      renderZoteroList();
      updateZoteroControls();
      return;
    }
    renderZoteroStatus('connected', status);
    updateZoteroControls();
    await loadZoteroItems(true);
  }

  async function loadZoteroItems(reset) {
    const z = state.zotero;
    if (!z || !z.status || !z.status.connected || z.importing) return;
    if (reset) {
      z.items = [];
      z.nextStart = null;
      z.selected = new Set();
      hideZoteroMessage();
    }
    const seq = ++z.requestSeq;
    if (reset) {
      z.loading = true;
      z.loadingMore = false;
    } else {
      z.loadingMore = true;
    }
    renderZoteroList();
    updateZoteroControls();
    const params = new URLSearchParams();
    params.set('limit', '20');
    params.set('start', String(reset ? 0 : (z.nextStart || 0)));
    if (z.query) params.set('q', z.query);
    try {
      const data = await api(`/api/zotero/items?${params.toString()}`);
      if (z !== state.zotero || seq !== z.requestSeq) return;
      z.items = reset ? data.items : z.items.concat(data.items);
      z.nextStart = data.next_start;
      z.loading = false;
      z.loadingMore = false;
    } catch (err) {
      if (z !== state.zotero || seq !== z.requestSeq) return;
      z.loading = false;
      z.loadingMore = false;
      if (!z.items.length) {
        z.status = { connected: false, code: err.code || 'error', message: err.message };
        renderZoteroStatus('offline', z.status);
      } else {
        showZoteroMessage(`加载 Zotero 条目失败：${err.message}`);
      }
    }
    renderZoteroList();
    updateZoteroControls();
  }

  function renderZoteroStatus(mode, info) {
    const wrap = $('zoteroStatus');
    const browser = $('zoteroBrowser');
    wrap.replaceChildren();
    if (mode === 'loading') {
      browser.classList.add('hidden');
      const line = el('div', 'zotero-loading-line');
      line.appendChild(el('span', 'spinner'));
      line.appendChild(document.createTextNode('正在连接本机 Zotero…'));
      wrap.appendChild(line);
      updateZoteroControls();
      return;
    }
    if (mode === 'connected') {
      browser.classList.remove('hidden');
      const bar = el('div', 'zotero-connected');
      bar.appendChild(el('span', 'pulse-dot'));
      bar.appendChild(el('span', '', `已连接 Zotero 本地 API（版本 ${(info && info.api_version) || '3'}） · 只读访问本机文库`));
      wrap.appendChild(bar);
      updateZoteroControls();
      return;
    }
    browser.classList.add('hidden');
    const status = info || {};
    let heading = '无法连接 Zotero';
    let detail = status.message || '请确认 Zotero 正在运行且本地 API 已开启。';
    let steps = [
      '确认 Zotero 桌面端正在运行，且本机 127.0.0.1:23119 没有被其他程序占用。',
      '在 Zotero 中打开 设置（编辑）→ 高级，勾选「允许此计算机上的其他应用程序与 Zotero 通信」。',
      '回到这里点击「重试连接」。',
    ];
    if (status.code === 'not_running') {
      heading = '没有检测到正在运行的 Zotero';
      detail = '请先打开 Zotero 桌面客户端；如果已经打开，请点击下方「重试连接」。';
      steps = [
        '打开 Zotero 桌面客户端并保持运行。',
        '确认已在 设置 → 高级 中勾选「允许此计算机上的其他应用程序与 Zotero 通信」。',
        '回到这里点击「重试连接」。',
      ];
    } else if (status.code === 'api_disabled') {
      heading = 'Zotero 正在运行，但本地 API 尚未开启';
      detail = '缺少本地 API 许可时，Zotero 会拒绝本机应用的读取请求（HTTP 403）。';
      steps = [
        '在 Zotero 中打开 编辑 → 设置（macOS 为 Zotero → 设置）→ 高级。',
        '勾选「允许此计算机上的其他应用程序与 Zotero 通信」。',
        '回到这里点击「重试连接」。',
      ];
    } else if (status.code === 'invalid_response') {
      heading = '23119 端口上的服务不是可识别的 Zotero 本地 API';
    } else if (status.code === 'timeout') {
      heading = 'Zotero 没有及时响应';
    }
    const box = el('div', 'zotero-offline');
    box.appendChild(el('div', 'zotero-offline-icon', '!'));
    const body = el('div', 'zotero-offline-body');
    body.appendChild(el('h3', '', heading));
    body.appendChild(el('p', '', detail));
    const list = el('ol');
    for (const step of steps) list.appendChild(el('li', '', step));
    body.appendChild(list);
    const retry = el('button', 'btn-soft', '重试连接');
    retry.type = 'button';
    retry.addEventListener('click', refreshZotero);
    body.appendChild(retry);
    box.appendChild(body);
    wrap.appendChild(box);
    updateZoteroControls();
  }

  function buildZoteroItem(item) {
    const z = state.zotero;
    const card = el('div', 'zotero-item');
    const head = el('div', 'zotero-item-head');
    const type = item.itemType || '';
    head.appendChild(el('span', `zotero-type-badge ${type}`, ZOTERO_TYPE_LABELS[type] || type || '条目'));
    if (item.year) head.appendChild(el('span', 'zotero-year', item.year));
    card.appendChild(head);
    card.appendChild(el('h4', 'zotero-item-title', item.title));
    if (item.creators) card.appendChild(el('p', 'zotero-item-creators', item.creators));
    const atts = el('div', 'zotero-atts');
    for (const att of item.attachments || []) {
      const label = el('label', 'zotero-att');
      const input = el('input');
      input.type = 'checkbox';
      input.dataset.attachment = att.key;
      input.checked = z.selected.has(att.key);
      input.disabled = z.importing;
      label.appendChild(input);
      label.appendChild(el('span', `att-ext ${att.suffix || ''}`, (att.suffix || 'file').toUpperCase()));
      const info = el('span', 'zotero-att-info');
      info.appendChild(el('span', 'att-title', att.title || att.filename || '附件'));
      if (att.filename && att.title && att.filename !== att.title) info.appendChild(el('span', 'att-file', att.filename));
      label.appendChild(info);
      atts.appendChild(label);
    }
    card.appendChild(atts);
    return card;
  }

  function renderZoteroList() {
    const z = state.zotero;
    const list = $('zoteroList');
    list.replaceChildren();
    if (!z || !z.status || !z.status.connected) return;
    if (z.loading && !z.items.length) {
      const row = el('div', 'zotero-load-row');
      row.appendChild(el('span', 'spinner'));
      row.appendChild(document.createTextNode('正在读取 Zotero 文库…'));
      list.appendChild(row);
      return;
    }
    if (!z.loading && !z.items.length && !z.message) {
      const empty = el('div', 'zotero-empty');
      empty.appendChild(el('b', '', z.query ? '没有找到匹配的条目' : '没有找到可导入的文件附件'));
      empty.appendChild(el('span', '', z.query ? '试试更换关键词，或只输入标题 / 作者的一部分。' : 'Zotero 文库中目前没有带 PDF、EPUB、Office、HTML 或文本附件的条目。'));
      list.appendChild(empty);
      return;
    }
    const fragment = document.createDocumentFragment();
    for (const item of z.items) fragment.appendChild(buildZoteroItem(item));
    list.appendChild(fragment);
  }

  function updateZoteroControls() {
    const z = state.zotero;
    if (!z) return;
    const connected = Boolean(z.status && z.status.connected);
    const count = z.selected.size;
    const importBtn = $('zoteroImportBtn');
    importBtn.disabled = !connected || count === 0 || z.importing || z.loading;
    importBtn.classList.toggle('busy', z.importing);
    $('zoteroImportLabel').textContent = z.importing ? '正在导入…' : (count ? `导入所选（${count}）` : '导入所选');
    $('zoteroSelection').textContent = !connected ? '等待连接 Zotero' : count ? `已选中 ${count} 个附件` : '请勾选要导入的附件';
    const moreRow = $('zoteroMoreRow');
    moreRow.classList.toggle('hidden', !(connected && z.nextStart !== null && z.nextStart !== undefined));
    $('zoteroMoreBtn').disabled = z.loadingMore || z.importing;
    $('zoteroMoreBtn').textContent = z.loadingMore ? '正在加载…' : '加载更多';
    $('zoteroRefreshBtn').disabled = z.importing || z.loading || z.loadingMore;
    // Keep the search box editable during requests: disabling it drops focus
    // (and cancels an active IME composition) while the user is still typing.
    $('zoteroSearchInput').disabled = !connected || z.importing;
    $('zoteroCloseBtn').disabled = z.importing;
    $('zoteroCancelBtn').disabled = z.importing;
  }

  async function importSelectedZotero() {
    const z = state.zotero;
    if (!z || z.importing || !z.selected.size) return;
    if (isLocked()) {
      showZoteroMessage('当前有生成任务正在进行，请等待完成后再导入。');
      return;
    }
    z.importing = true;
    hideZoteroMessage();
    renderZoteroList();
    updateZoteroControls();
    const keys = Array.from(z.selected);
    try {
      const data = await api('/api/zotero/import', { method: 'POST', jsonBody: { attachment_keys: keys } });
      const uploads = data.uploads || [];
      const errors = data.errors || [];
      for (const up of uploads) {
        state.uploads.push({
          uid: ++uploadSeq, id: up.id, name: up.name, size: up.size,
          status: 'ready', error: null, source: 'zotero',
        });
      }
      z.importing = false;
      if (uploads.length) {
        invalidatePreview();
        renderUploads();
        closeZoteroModal();
        updateControls();
        if (errors.length) {
          showToast(`已从 Zotero 导入 ${uploads.length} 个附件；${errors.length} 个失败：${errors[0].error}`, true);
        } else {
          showToast(`已从 Zotero 导入 ${uploads.length} 个附件`);
        }
      } else {
        const detail = errors.length
          ? errors.map((item) => `${item.title || item.key}：${item.error}`).join('；')
          : '没有导入任何文件。';
        showZoteroMessage(`导入失败：${detail}`);
        renderZoteroList();
        updateZoteroControls();
      }
    } catch (err) {
      z.importing = false;
      showZoteroMessage(`导入失败：${err.message}`);
      renderZoteroList();
      updateZoteroControls();
    }
  }

  // ── Model configuration panel ───────────────────────────────────────
  function updateConfigKeyStatus() {
    const config = state.config;
    const box = $('configKeyStatus');
    if (!config) return;
    box.className = 'config-key-status';
    if (config.key_optional && !config.has_key) {
      box.classList.add('ok');
      box.textContent = '本地模型服务无需 API 密钥；Ollama 仍需要启动本地服务。';
    } else if (config.has_key) {
      box.classList.add('ok');
      box.textContent = `已检测到服务端密钥（由 ANKIAUTO_API_KEY 或 ${config.key_env || '服务商对应的 API_KEY'} 注入）。密钥不会发送到页面，也不会写入 ankiauto.toml。`;
    } else {
      box.classList.add('warn');
      box.textContent = `未检测到 API 密钥：请先在终端运行 ankiauto-key.cmd set 保存密钥并重启服务，或设置环境变量 ${config.key_env || 'ANKIAUTO_API_KEY'}。这里不接收密钥输入。`;
    }
  }

  function openModelConfig() {
    if (!state.config) {
      showToast('尚未连接到本地服务，无法读取模型配置', true);
      return;
    }
    const config = state.config;
    const select = $('configProvider');
    select.replaceChildren();
    for (const provider of config.providers || []) {
      const option = document.createElement('option');
      option.value = provider.id;
      option.textContent = provider.id + (provider.key_optional ? ' · 本地 / 无需密钥' : '');
      select.appendChild(option);
    }
    select.value = config.provider;
    $('configModel').value = config.model || '';
    $('configBaseUrl').value = config.base_url || '';
    $('configTemperature').value = config.temperature ?? 0.2;
    $('configTimeout').value = config.timeout ?? 180;
    $('configConcurrency').value = config.concurrency ?? 3;
    $('configSaveNote').textContent = '';
    updateConfigKeyStatus();
    $('modelConfigModal').classList.remove('hidden');
    document.body.classList.add('modal-open');
  }

  function closeModelConfig() {
    $('modelConfigModal').classList.add('hidden');
    document.body.classList.remove('modal-open');
  }

  async function saveModelConfig() {
    if (state.configSaving) return;
    const note = $('configSaveNote');
    note.textContent = '';
    const provider = $('configProvider').value;
    const model = $('configModel').value.trim();
    const baseUrl = $('configBaseUrl').value.trim();
    const temperatureRaw = $('configTemperature').value.trim();
    const timeoutRaw = $('configTimeout').value.trim();
    const concurrencyRaw = $('configConcurrency').value.trim();
    if (!provider || !model || !baseUrl) {
      note.textContent = '请填写模型服务商、模型 ID 和 API Base URL。';
      return;
    }
    if (temperatureRaw === '' || timeoutRaw === '' || concurrencyRaw === '') {
      note.textContent = '请完整填写 Temperature、请求超时和并发分块。';
      return;
    }
    state.configSaving = true;
    $('configSaveBtn').disabled = true;
    try {
      const updated = await api('/api/config', {
        method: 'POST',
        jsonBody: {
          provider, model, base_url: baseUrl,
          temperature: Number(temperatureRaw),
          timeout: Number(timeoutRaw),
          concurrency: Number(concurrencyRaw),
        },
      });
      state.config = updated;
      $('headerModel').textContent = `${updated.provider} · ${updated.model || '未设置模型'}`;
      $('concurrencyInput').value = updated.concurrency ?? 3;
      $('chunkSizeInput').min = updated.chunk_size_min;
      $('chunkSizeInput').max = updated.chunk_size_max;
      updateKeyNote();
      updateAdvancedHint();
      updateControls();
      closeModelConfig();
      if (updated.config_warnings && updated.config_warnings.length) {
        showBanner(updated.config_warnings.join(' '));
        showToast(`配置已保存；${updated.config_warnings[0]}`, true);
      } else if (updated.warning) showToast(`配置已保存，但真实生成尚不可用：${updated.warning}`, true);
      else showToast('模型配置已保存，下个生成任务生效');
    } catch (err) {
      note.textContent = err.message;
    } finally {
      state.configSaving = false;
      $('configSaveBtn').disabled = false;
    }
  }

  // ── Event wiring ─────────────────────────────────────────────────────
  function bindEvents() {
    const dropzone = $('dropzone');
    const fileInput = $('fileInput');
    let dragDepth = 0;

    dropzone.addEventListener('click', () => { if (!isLocked()) fileInput.click(); });
    dropzone.addEventListener('keydown', (event) => {
      if (event.key === 'Enter' || event.key === ' ') {
        event.preventDefault();
        if (!isLocked()) fileInput.click();
      }
    });
    fileInput.addEventListener('change', () => {
      const files = Array.from(fileInput.files || []);
      fileInput.value = '';
      if (files.length) handleFiles(files);
    });
    dropzone.addEventListener('dragenter', (event) => {
      event.preventDefault();
      dragDepth += 1;
      if (!isLocked()) dropzone.classList.add('dragover');
    });
    dropzone.addEventListener('dragover', (event) => {
      event.preventDefault();
      if (event.dataTransfer) event.dataTransfer.dropEffect = isLocked() ? 'none' : 'copy';
    });
    dropzone.addEventListener('dragleave', () => {
      dragDepth = Math.max(0, dragDepth - 1);
      if (!dragDepth) dropzone.classList.remove('dragover');
    });
    dropzone.addEventListener('drop', (event) => {
      event.preventDefault();
      dragDepth = 0;
      dropzone.classList.remove('dragover');
      if (isLocked()) return;
      const files = event.dataTransfer ? Array.from(event.dataTransfer.files || []) : [];
      if (files.length) handleFiles(files);
    });
    // Dropping outside the zone should not navigate away from the app.
    window.addEventListener('dragover', (event) => event.preventDefault());
    window.addEventListener('drop', (event) => event.preventDefault());

    $('fileList').addEventListener('click', (event) => {
      const button = event.target.closest('.file-remove');
      if (button && button.dataset.uid) removeUpload(Number(button.dataset.uid));
    });

    $('sampleButtons').addEventListener('click', (event) => {
      const button = event.target.closest('.sample-btn');
      if (button && button.dataset.sample) loadSample(button.dataset.sample, button);
    });

    $('profileGrid').addEventListener('click', (event) => {
      const button = event.target.closest('.profile-option');
      if (!button || button.disabled || isLocked()) return;
      const next = button.dataset.profile;
      if (next === state.profile) return;
      state.profile = next;
      renderProfiles();
      invalidatePreview();
      updateAdvancedHint();
      updateControls();
    });

    $('chunkSizeInput').addEventListener('input', () => { invalidatePreview(); updateAdvancedHint(); });
    $('limitInput').addEventListener('input', () => { invalidatePreview(); updateAdvancedHint(); });
    $('concurrencyInput').addEventListener('input', () => { updateAdvancedHint(); });
    $('mockCheck').addEventListener('change', () => { updateKeyNote(); updateAdvancedHint(); updateControls(); });
    $('noCacheCheck').addEventListener('change', () => { updateAdvancedHint(); });
    $('formatSelect').addEventListener('change', () => { updateAdvancedHint(); });

    $('previewBtn').addEventListener('click', doPreview);
    $('buildBtn').addEventListener('click', () => doBuild());
    $('pauseJobBtn').addEventListener('click', () => setJobPaused(true));
    $('resumeJobBtn').addEventListener('click', () => setJobPaused(false));
    $('previewCloseBtn').addEventListener('click', () => { state.preview = null; renderPreview(); setWorkflowStep(1); });
    $('previewBackBtn').addEventListener('click', () => { setWorkflowStep(1); updateControls(); });
    $('step2BuildBtn').addEventListener('click', () => doBuild());
    for (const n of [1, 2, 3, 4]) {
      $(`workflowStep${n}`).addEventListener('click', () => {
        if ($(`workflowStep${n}`).disabled) return;
        setWorkflowStep(n);
        updateControls();
      });
    }

    $('modelConfigBtn').addEventListener('click', openModelConfig);
    $('modelConfigCloseBtn').addEventListener('click', closeModelConfig);
    $('configCancelBtn').addEventListener('click', closeModelConfig);
    $('configSaveBtn').addEventListener('click', saveModelConfig);
    $('modelConfigForm').addEventListener('submit', (event) => { event.preventDefault(); saveModelConfig(); });
    $('modelConfigModal').addEventListener('mousedown', (event) => {
      if (event.target === $('modelConfigModal')) closeModelConfig();
    });
    $('configProvider').addEventListener('change', () => {
      if (!state.config) return;
      const preset = (state.config.providers || []).find((item) => item.id === $('configProvider').value);
      if (!preset) return;
      $('configBaseUrl').value = preset.base_url || '';
      $('configModel').value = preset.model || '';
      $('configSaveNote').textContent = '已填入该服务商的默认地址与模型，可按需修改后保存。';
    });
    document.addEventListener('keydown', (event) => {
      if (event.key === 'Escape' && !$('modelConfigModal').classList.contains('hidden')) closeModelConfig();
    });

    $('tabCards').addEventListener('click', () => { state.resultTab = 'cards'; applyResultTab(); });
    $('tabDropped').addEventListener('click', () => { state.resultTab = 'dropped'; applyResultTab(); });
    $('tabMap').addEventListener('click', () => { state.resultTab = 'map'; applyResultTab(); });
    $('tabFiles').addEventListener('click', () => { state.resultTab = 'files'; applyResultTab(); });
    $('intermediateFiles').addEventListener('click', (event) => {
      const button = event.target.closest('.intermediate-download');
      if (button && !button.disabled) downloadOutput(button);
    });
    $('planSelectAllBtn').addEventListener('click', () => {
      if (!state.planDoc) return;
      state.planSelected = state.planDoc.sections.map((section) => new Set(section.points.map((point) => point.id)));
      renderPlanReview();
    });
    $('planSelectNoneBtn').addEventListener('click', () => {
      if (!state.planDoc) return;
      state.planSelected = state.planDoc.sections.map(() => new Set());
      renderPlanReview();
    });
    $('planApproveBtn').addEventListener('click', approvePlan);
    $('planRetryBtn').addEventListener('click', retryCurrentJob);
    $('retryJobBtn').addEventListener('click', retryCurrentJob);
    $('planRestartBtn').addEventListener('click', () => {
      if (state.lastBuildPayload && !state.planSubmitting) {
        clearTimeout(state.pollTimer);
        showToast('已放弃当前知识计划，重新读取材料并生成计划');
        doBuild(state.lastBuildPayload);
      }
    });
    $('planReviewList').addEventListener('change', (event) => {
      const checkbox = event.target.closest('input[data-plan-point]');
      if (!checkbox || !state.planSelected) return;
      const group = state.planSelected[Number(checkbox.dataset.planSection) - 1];
      if (!group) return;
      if (checkbox.checked) group.add(checkbox.dataset.planPoint);
      else group.delete(checkbox.dataset.planPoint);
      checkbox.closest('.plan-point').classList.toggle('excluded', !checkbox.checked);
      updatePlanReviewControls();
    });
    $('planRawContent').addEventListener('click', (event) => {
      const button = event.target.closest('.plan-file-download');
      if (button && !button.disabled) downloadOutput(button);
    });
    $('resultActions').addEventListener('click', (event) => {
      const button = event.target.closest('.download-btn');
      if (!button || button.disabled) return;
      if (button.dataset.action === 'retry') retryFailedChunks();
      else if (button.dataset.action === 'audit') startAudit(button.dataset.force === '1');
      else downloadOutput(button);
    });
    $('auditList').addEventListener('click', (event) => {
      const button = event.target.closest('[data-audit-action]');
      if (!button || button.disabled) return;
      if (button.dataset.auditAction === 'accept') acceptAuditSuggestion(button.dataset.itemId);
      else if (button.dataset.auditAction === 'ignore') ignoreAuditSuggestion(button.dataset.itemId);
    });
    $('auditAcceptAllBtn').addEventListener('click', acceptAllAuditSuggestions);
    $('cardSearch').addEventListener('input', (event) => {
      state.cardSearch = event.target.value.trim().toLowerCase();
      if (state.result) renderCards(state.result);
    });
    $('kindFilters').addEventListener('click', (event) => {
      const chip = event.target.closest('.filter-chip');
      if (!chip || chip.dataset.kind === undefined) return;
      state.kindFilter = chip.dataset.kind;
      if (state.result) renderCards(state.result);
    });

    $('zoteroOpenBtn').addEventListener('click', openZoteroModal);
    $('zoteroCloseBtn').addEventListener('click', closeZoteroModal);
    $('zoteroCancelBtn').addEventListener('click', closeZoteroModal);
    $('zoteroModal').addEventListener('mousedown', (event) => {
      if (event.target === $('zoteroModal')) closeZoteroModal();
    });
    document.addEventListener('keydown', (event) => {
      if (event.key === 'Escape' && !$('zoteroModal').classList.contains('hidden')) closeZoteroModal();
    });
    $('zoteroRefreshBtn').addEventListener('click', () => loadZoteroItems(true));
    $('zoteroMoreBtn').addEventListener('click', () => loadZoteroItems(false));
    $('zoteroImportBtn').addEventListener('click', importSelectedZotero);
    $('zoteroList').addEventListener('change', (event) => {
      const box = event.target.closest('input[data-attachment]');
      if (!box || !state.zotero) return;
      if (box.checked) state.zotero.selected.add(box.dataset.attachment);
      else state.zotero.selected.delete(box.dataset.attachment);
      updateZoteroControls();
    });
    const runZoteroSearch = () => {
      const z = state.zotero;
      if (!z || !z.status || !z.status.connected || z.importing || z.composing) return;
      const nextQuery = $('zoteroSearchInput').value.trim();
      if (nextQuery === z.query && !z.loading) return;
      z.query = nextQuery;
      loadZoteroItems(true);
    };
    const scheduleZoteroSearch = (delay = 650) => {
      clearTimeout(zoteroSearchTimer);
      const z = state.zotero;
      if (!z || z.composing) return;
      zoteroSearchTimer = setTimeout(runZoteroSearch, delay);
    };
    $('zoteroSearchInput').addEventListener('compositionstart', () => {
      const z = state.zotero;
      if (z) z.composing = true;
      clearTimeout(zoteroSearchTimer);
    });
    $('zoteroSearchInput').addEventListener('compositionend', () => {
      const z = state.zotero;
      if (z) z.composing = false;
      // Wait a little longer after an IME commit so the final input event lands first.
      scheduleZoteroSearch(450);
    });
    $('zoteroSearchInput').addEventListener('input', (event) => {
      if (event.isComposing) return;
      scheduleZoteroSearch(650);
    });
    $('zoteroSearchInput').addEventListener('keydown', (event) => {
      if (event.key !== 'Enter') return;
      if (event.isComposing || event.keyCode === 229) return;
      event.preventDefault();
      clearTimeout(zoteroSearchTimer);
      runZoteroSearch();
    });

    window.addEventListener('beforeunload', (event) => {
      if (state.busy) {
        event.preventDefault();
        event.returnValue = '生成仍在进行中，确定离开吗？';
      }
    });
  }

  document.addEventListener('DOMContentLoaded', init);
})();
