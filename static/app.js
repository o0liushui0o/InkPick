'use strict';

/* =========================================================================
 * InkPick · 墨选 控制台前端（原生 JS，无外部依赖）
 * ========================================================================= */

const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));
const contentEl = () => document.getElementById('content');

const state = {
  page: 'dashboard',
  overview: null,
  settings: null,
  defaults: null,
  albums: [],
  channels: [],
  providers: [],
  faceModelPacks: [],
  faceStatus: null,
  faceSettings: {},
  persons: [],
  unassignedFaces: [],
  unassignedTotal: 0,
  pollTimer: null,
  modalTimer: null,
  backupTimer: null,
  reviewObserver: null,
  reviewLoading: false,
  reviewDone: false,
  reviewItems: [],
  reviewTotal: 0,
  reviewAfterId: 0,
  frameSettings: null,
  frameStatus: null,
  pickObserver: null,
  pickLoading: false,
  pickDone: false,
  pickItems: [],
  pickTotal: 0,
  pickAfterId: 0,
  pickThreshold: 70,
};

const JOB_LABELS = {
  full: '全量分析',
  incremental: '增量分析',
  album: '相册分析',
  single: '单张重分析',
};

/* ------------------------------ 基础工具 ------------------------------ */

function esc(v) {
  return String(v === null || v === undefined ? '' : v).replace(/[&<>"']/g, (c) => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
  }[c]));
}

function fmtNum(v, digits = 1) {
  if (v === null || v === undefined || v === '') return '—';
  const n = Number(v);
  return Number.isFinite(n) ? n.toFixed(digits) : esc(v);
}

function fmtBytes(n) {
  if (n === null || n === undefined) return '—';
  let x = Number(n);
  if (!Number.isFinite(x)) return '—';
  const units = ['B', 'KB', 'MB', 'GB', 'TB'];
  let i = 0;
  while (x >= 1024 && i < units.length - 1) { x /= 1024; i++; }
  return `${x.toFixed(i === 0 ? 0 : 1)} ${units[i]}`;
}

function fmtDate(s) {
  if (!s) return '—';
  const raw = String(s);
  if (/^\d{4}-\d{2}-\d{2}$/.test(raw)) return raw;
  const d = new Date(raw);
  if (isNaN(d.getTime())) return esc(raw);
  const p = (n) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`;
}

function truncate(s, n) {
  const str = String(s || '');
  return str.length > n ? str.slice(0, n) + '…' : str;
}

const fv = (form, name) => {
  const el = form && form.elements ? form.elements[name] : null;
  return el ? el.value : '';
};
const fb = (form, name) => {
  const el = form && form.elements ? form.elements[name] : null;
  return el ? el.checked : false;
};

function toast(message, type = 'ok') {
  const root = document.getElementById('toast-root');
  if (!root) return;
  const el = document.createElement('div');
  el.className = `toast ${type === 'err' ? 'err' : 'ok'}`;
  el.textContent = String(message || '');
  root.appendChild(el);
  setTimeout(() => {
    el.style.opacity = '0';
    el.style.transition = 'opacity .25s';
    setTimeout(() => el.remove(), 260);
  }, type === 'err' ? 5000 : 3000);
}

async function api(path, { method = 'GET', body = null } = {}) {
  const init = { method, headers: {} };
  if (body !== null && body !== undefined) {
    init.headers['Content-Type'] = 'application/json';
    init.body = JSON.stringify(body);
  }
  const res = await fetch(path, init);
  if (res.status === 401) {
    window.location.href = '/login';
    throw new Error('未登录');
  }
  const ct = res.headers.get('content-type') || '';
  let data = null;
  if (ct.includes('application/json')) {
    data = await res.json();
  } else {
    data = await res.text();
  }
  if (!res.ok) {
    const msg = (data && data.error) || res.statusText || '请求失败';
    throw new Error(msg);
  }
  return data;
}

/* ------------------------------ 主题 ------------------------------ */

function applyTheme(theme) {
  document.documentElement.dataset.theme = theme;
  const btn = document.getElementById('theme-btn');
  if (btn) btn.textContent = theme === 'dark' ? '☾' : '☀';
  try { localStorage.setItem('inkpick-theme', theme); } catch (e) { /* ignore */ }
}

function initTheme() {
  let t = 'dark';
  try { t = localStorage.getItem('inkpick-theme') || 'dark'; } catch (e) { /* ignore */ }
  applyTheme(t);
}

/* ------------------------------ 弹窗 / Toast ------------------------------ */

function closeModal() {
  if (state.modalTimer) {
    clearInterval(state.modalTimer);
    state.modalTimer = null;
  }
  if (typeof state.modalOnClose === 'function') {
    const fn = state.modalOnClose;
    state.modalOnClose = null;
    try { fn(); } catch (e) { /* ignore */ }
  }
  const root = document.getElementById('modal-root');
  if (root) root.innerHTML = '';
}

function openModal(title, html, opts = {}) {
  closeModal();
  const root = document.getElementById('modal-root');
  if (!root) return null;
  const sizeCls = opts.size === 'wide' ? 'modal-wide' : opts.size === 'narrow' ? 'modal-narrow' : '';
  const overlay = document.createElement('div');
  overlay.className = 'modal-overlay';
  overlay.innerHTML = `<div class="modal ${sizeCls}" role="dialog" aria-modal="true">
    <div class="modal-head"><h3>${esc(title)}</h3><button class="modal-close" data-modal-close aria-label="关闭">&times;</button></div>
    <div class="modal-body">${html}</div>
    ${opts.footer ? `<div class="modal-foot">${opts.footer}</div>` : ''}
  </div>`;
  root.appendChild(overlay);
  overlay.addEventListener('click', (e) => {
    if (e.target === overlay || e.target.closest('[data-modal-close]')) {
      closeModal();
    }
  });
  state.modalOnClose = opts.onClose || null;
  if (opts.onMount) opts.onMount(overlay, overlay.querySelector('.modal'));
  return overlay;
}

function confirmDialog(message, { title = '请确认', okText = '确定', danger = false } = {}) {
  return new Promise((resolve) => {
    let settled = false;
    openModal(title, `<div style="line-height:1.75">${message}</div>`, {
      size: 'narrow',
      footer: `<button class="btn" data-modal-close>取消</button>
        <button class="btn ${danger ? 'danger' : 'primary'}" id="confirm-ok">${esc(okText)}</button>`,
      onClose: () => {
        if (!settled) { settled = true; resolve(false); }
      },
      onMount: (overlay) => {
        const btn = overlay.querySelector('#confirm-ok');
        btn.addEventListener('click', () => {
          settled = true;
          resolve(true);
          closeModal();
        });
      },
    });
  });
}

/* ------------------------------ 全局操作 ------------------------------ */

const actions = {};

document.addEventListener('click', (e) => {
  const el = e.target.closest('[data-action]');
  if (!el) return;
  const fn = actions[el.dataset.action];
  if (!fn) return;
  if (el.tagName === 'A' && el.getAttribute('href') === '#') e.preventDefault();
  try {
    const r = fn(el, e);
    if (r && typeof r.catch === 'function') r.catch((err) => toast(err.message || String(err), 'err'));
  } catch (err) {
    toast(err.message || String(err), 'err');
  }
});

/* ------------------------------ 数据库徽标 ------------------------------ */

function updateDbBadge(db) {
  const el = document.getElementById('db-badge');
  if (!el) return;
  if (db && db.ok) {
    el.className = 'badge db-badge ok';
    el.textContent = `数据库 ● ${fmtNum(db.latency_ms, 0)}ms`;
    el.title = `已连接 ${db.database} · PostgreSQL ${db.server_version}`;
  } else {
    el.className = 'badge db-badge err';
    el.textContent = '数据库 ● 未连接';
    el.title = (db && db.error) || '无法连接数据库';
  }
}

async function refreshDbBadge() {
  try {
    const d = await api('/api/db/status');
    updateDbBadge(d.db);
  } catch (e) {
    updateDbBadge({ ok: false, error: e.message });
  }
}

/* ------------------------------ 状态徽标 ------------------------------ */

function jobStatusBadge(s) {
  const map = {
    queued: ['排队中', ''],
    running: ['运行中', 'blue'],
    completed: ['已完成', 'ok'],
    failed: ['失败', 'err'],
    cancelled: ['已取消', 'warn'],
  };
  const [label, cls] = map[s] || [s || '—', ''];
  return `<span class="badge ${cls}">${label}</span>`;
}

function photoStatusBadge(s) {
  const map = {
    analyzed: ['已分析', 'ok'],
    pending: ['待分析', ''],
    failed: ['失败', 'err'],
    duplicate: ['重复副本', 'warn'],
  };
  const [label, cls] = map[s] || [s || '—', ''];
  return `<span class="badge ${cls}">${label}</span>`;
}

function faceStatusBadge(s) {
  const map = {
    pending: ['待识别人脸', ''],
    processing: ['人脸识别中', 'blue'],
    done: ['已识别人脸', 'ok'],
    failed: ['人脸识别失败', 'err'],
  };
  const [label, cls] = map[s] || ['未识别人脸', ''];
  return `<span class="badge ${cls}">${label}</span>`;
}

function faceThumbUrl(faceId) {
  return `/api/faces/${encodeURIComponent(faceId)}/thumb`;
}

function parseTags(value) {
  return String(value || '')
    .replace(/，/g, ',')
    .split(',')
    .map((x) => x.trim())
    .filter(Boolean);
}

function jobCardHtml(j, showCancel = true) {
  const total = Number(j.total || 0);
  const processed = Number(j.processed || 0);
  const unknownTotal = total <= 0 && ['queued', 'running'].includes(j.status);
  const pct = unknownTotal ? 0 : (total > 0 ? Math.min(100, Math.round((processed / total) * 100)) : 100);
  const countText = unknownTotal
    ? (j.status === 'running' ? '扫描/准备中…' : '等待中…')
    : `${processed}/${total}（成功 ${j.succeeded || 0} · 失败 ${j.failed || 0} · 跳过 ${j.skipped || 0}）${j.cancel_requested ? ' · 正在取消…' : ''}`;
  const canCancel = ['queued', 'running'].includes(j.status) && showCancel && !j.cancel_requested;
  return `<div class="job-card" data-job-id="${j.id}">
    <div class="job-head">
      <div class="job-title">${esc(JOB_LABELS[j.kind] || j.kind)} ${j.queue_position ? `<span class="muted small">任务 ${j.queue_position}</span>` : ''} ${jobStatusBadge(j.status)}</div>
      <div class="job-actions">
        <button class="btn small" data-action="job-logs" data-id="${j.id}">日志</button>
        ${canCancel ? `<button class="btn small danger" data-action="job-cancel" data-id="${j.id}">取消</button>` : ''}
      </div>
    </div>
    <div class="progress" style="margin-top:8px"><div class="progress-bar" style="width:${pct}%"></div></div>
    <div class="progress-meta">
      <span>${countText}</span>
      <span>${unknownTotal ? '' : `${pct}%`}</span>
    </div>
    ${j.current_path ? `<div class="job-current">当前：${esc(j.current_path)}</div>` : ''}
    ${j.message ? `<div class="job-current">${esc(j.message)}</div>` : ''}
    ${j.error ? `<div class="alert err" style="margin-top:8px">${esc(j.error)}</div>` : ''}
  </div>`;
}

function renderJobsLive(jobs) {
  const active = (jobs || []).filter((j) => ['queued', 'running'].includes(j.status))
    .sort((a, b) => Number(a.queue_position || 9999) - Number(b.queue_position || 9999));
  if (!active.length) return '<div class="empty">当前没有排队或运行中的任务</div>';
  return active.map((j) => jobCardHtml(j)).join('');
}

function taskCardProgressHtml({ title, badge, pct, total, completed, failed, detail, current, extra }) {
  return `<div class="job-card">
    <div class="job-head">
      <div class="job-title">${esc(title)} ${badge || ''}</div>
    </div>
    <div class="progress" style="margin-top:8px"><div class="progress-bar" style="width:${Math.max(0, Math.min(100, pct))}%"></div></div>
    <div class="progress-meta">
      <span>总量 ${total || 0} · 已完成 ${completed || 0}${failed ? ` · 失败 ${failed}` : ''}${detail ? ` · ${esc(detail)}` : ''}</span>
      <span>${Math.round(pct)}%</span>
    </div>
    ${current ? `<div class="job-current">${esc(current)}</div>` : ''}
    ${extra ? `<div class="job-current">${esc(extra)}</div>` : ''}
  </div>`;
}

function renderFaceTask(face) {
  const p = (face && face.progress) || {};
  const state = (face && face.state) || 'disabled';
  const labels = {
    disabled: ['未启用', ''], idle: ['空闲', ''], processing: ['运行中', 'blue'],
    paused: ['已暂停', 'warn'], loading: ['加载模型', 'blue'], error: ['异常', 'err'],
  };
  const [stateLabel, cls] = labels[state] || [state, ''];
  const total = Number(p.total || 0);
  const completed = Number(p.completed || 0);
  const pct = total > 0 ? Number(p.percent || 0) : 0;
  const current = face && face.current_photo ? `当前：${face.current_photo.filename || '#' + face.current_photo.id}` : '';
  const extra = face && face.guard_reason ? `资源保护：${face.guard_reason}` : '';
  return taskCardProgressHtml({
    title: '人脸识别',
    badge: `<span class="badge ${cls}">${esc(stateLabel)}</span>`,
    pct, total, completed,
    failed: Number(p.failed || 0),
    detail: `待识别 ${p.pending || 0} · 识别中 ${p.processing || 0}`,
    current, extra,
  });
}

function renderFrameTask(frame) {
  const st = (frame && frame.state) || {};
  const summary = st.last_summary || (frame && frame.last_summary) || {};
  let total = Number(st.total || summary.total_days || frame.days || 0);
  let completed = Number(st.completed !== undefined && st.completed !== null ? st.completed : (summary.completed_days || 0));
  if (!total && frame.enabled && frame.days) total = Number(frame.days);
  const failed = Number(st.failed || 0);
  const pct = total > 0 ? (Number.isFinite(Number(st.percent)) ? Number(st.percent) : Math.round((completed / total) * 100)) : 0;
  const running = !!(st.running || (frame.state && frame.state.running));
  const active = st.action || (frame.state && frame.state.action);
  const label = running ? (active === 'reselect' ? '重新选片' : '自动选片') : (frame.enabled ? '待命' : '未开启');
  const current = running && st.date ? `当前日期：${st.date}` : '';
  const extras = [];
  if (st.last_success_date || frame.last_success_date) extras.push(`上次成功：${st.last_success_date || frame.last_success_date}`);
  if (st.queued && st.queued.length) extras.push(`排队：${st.queued.length}`);
  if (st.last_error || frame.last_error) extras.push(`最近错误：${st.last_error || frame.last_error}`);
  return taskCardProgressHtml({
    title: '电子相框选片',
    badge: `<span class="badge ${running ? 'blue' : (frame.enabled ? '' : '')}">${esc(label)}</span>`,
    pct, total, completed, failed,
    detail: st.message || '',
    current,
    extra: extras.join(' · '),
  });
}

function renderAllTasks(jobs, face, frame) {
  const active = (jobs || []).filter((j) => ['queued', 'running'].includes(j.status))
    .sort((a, b) => Number(a.queue_position || 9999) - Number(b.queue_position || 9999));
  const parts = [];
  parts.push(renderFaceTask(face));
  parts.push(renderFrameTask(frame));
  if (active.length) parts.push(...active.map((j) => jobCardHtml(j)));
  else parts.push('<div class="empty" style="margin-top:8px">分析任务：当前没有排队或运行中的任务</div>');
  return parts.join('');
}

function jobsTableHtml(jobs) {
  if (!jobs || !jobs.length) return '<div class="empty">暂无任务记录</div>';
  return `<div class="table-wrap"><table class="table">
    <thead><tr><th>类型</th><th>状态</th><th>进度</th><th>结果</th><th>开始</th><th>结束</th><th>操作</th></tr></thead>
    <tbody>${jobs.map((j) => `<tr>
      <td>${esc(JOB_LABELS[j.kind] || j.kind)}</td>
      <td>${jobStatusBadge(j.status)}</td>
      <td>${j.processed || 0}/${j.total || 0}</td>
      <td>成功 ${j.succeeded || 0} / 失败 ${j.failed || 0}</td>
      <td class="small">${fmtDate(j.started_at)}</td>
      <td class="small">${fmtDate(j.finished_at)}</td>
      <td><div class="row-actions"><button class="btn small" data-action="job-logs" data-id="${j.id}">日志</button></div></td>
    </tr>`).join('')}</tbody>
  </table></div>`;
}

function schedulerSummary(settings, nextInc) {
  const s = (settings && settings.schedule) || {};
  if (!s.incremental_enabled && !s.daily_full_enabled) {
    return '<div class="empty">自动化未启用（可在“任务与调度”中开启）</div>';
  }
  const rows = [];
  if (s.incremental_enabled) {
    rows.push(`<div>增量分析：每 <b>${esc(s.incremental_interval_minutes)}</b> 分钟 · 上次 <span class="muted">${fmtDate(s.last_incremental_at)}</span>${nextInc ? ` · 下次约 <span class="muted">${fmtDate(nextInc)}</span>` : ''}</div>`);
  }
  if (s.daily_full_enabled) {
    rows.push(`<div>每日全量：每天 <b>${esc(s.daily_full_time)}</b> · 上次日期 <span class="muted">${esc(s.last_daily_full_date || '—')}</span></div>`);
  }
  return `<div class="small" style="line-height:1.95">${rows.join('')}</div>`;
}

function clearTimers() {
  if (state.pollTimer) { clearInterval(state.pollTimer); state.pollTimer = null; }
  if (state.backupTimer) { clearTimeout(state.backupTimer); state.backupTimer = null; }
  if (state.reviewObserver) { state.reviewObserver.disconnect(); state.reviewObserver = null; }
  if (state.pickObserver) { state.pickObserver.disconnect(); state.pickObserver = null; }
}

async function aiWindowDecision() {
  try {
    const r = await api('/api/ai/availability');
    if (!r.enabled_count || r.available) return { proceed: true, allow: false };
    const ok = await confirmDialog('当前时间段不在已启用模型的可用时段内。继续手动开始会使用非可用时段的模型渠道，可能产生较高费用。是否继续？', {
      title: 'AI 可用时段提醒', okText: '仍然开始', danger: true,
    });
    return { proceed: !!ok, allow: !!ok };
  } catch (e) {
    return { proceed: true, allow: false };
  }
}

async function startJob(kind, albumIds = [], options = {}) {
  const decision = await aiWindowDecision();
  if (!decision.proceed) return null;
  if (decision.allow) options.allow_outside_window = true;
  const r = await api('/api/jobs', { method: 'POST', body: { kind, album_ids: albumIds, options } });
  toast('分析任务已加入队列');
  return r.job_id;
}

function afterJobStarted() {
  if (state.page === 'tasks') renderTasks();
  else location.hash = '#/tasks';
}

function jobLogsModal(jobId) {
  openModal('分析任务日志', '<div class="loading">读取日志…</div>', {
    size: 'wide',
    onMount: (overlay) => {
      const body = overlay.querySelector('.modal-body');
      async function load() {
        try {
          const d = await api(`/api/jobs/${jobId}`);
          const j = d.job;
          const lines = (d.logs || []).map((l) => `[${fmtDate(l.ts)}] ${String(l.level || 'info').toUpperCase()} ${l.message}`).join('\n');
          body.innerHTML = `
            <div class="row-title" style="margin-bottom:10px">${jobStatusBadge(j.status)} <span class="muted small">${processedText(j)}</span></div>
            ${j.error ? `<div class="alert err">${esc(j.error)}</div>` : ''}
            <pre class="log-pre" style="max-height:55vh">${esc(lines || '（暂无日志）')}</pre>`;
          if (!['queued', 'running'].includes(j.status) && state.modalTimer) {
            clearInterval(state.modalTimer);
            state.modalTimer = null;
          }
        } catch (e) {
          body.innerHTML = `<div class="alert err">${esc(e.message)}</div>`;
        }
      }
      load();
      if (state.modalTimer) clearInterval(state.modalTimer);
      state.modalTimer = setInterval(load, 2500);
    },
  });
}

function processedText(j) {
  return `进度 ${j.processed || 0}/${j.total || 0} · 成功 ${j.succeeded || 0} · 失败 ${j.failed || 0}`;
}

actions['job-logs'] = (el) => jobLogsModal(Number(el.dataset.id));

actions['job-cancel'] = async (el) => {
  const id = Number(el.dataset.id);
  const ok = await confirmDialog('确定取消这个分析任务？正在处理中的照片会完成后停止。', { title: '取消任务', okText: '取消任务', danger: true });
  if (!ok) return;
  try {
    await api(`/api/jobs/${id}/cancel`, { method: 'POST' });
    toast('已发送取消请求');
    if (state.page === 'tasks') renderTasks();
    else if (state.page === 'dashboard') renderDashboard(true);
  } catch (e) { toast(e.message, 'err'); }
};

/* =========================================================================
 * 概览
 * ========================================================================= */

async function renderDashboard(silent = false) {
  clearTimers();
  if (!silent) contentEl().innerHTML = '<div class="loading">加载中…</div>';
  try {
    const d = await api('/api/overview');
    state.overview = d;
    state.settings = d.settings;
    updateDbBadge(d.db);
    const c = d.counts || {};
    const db = d.db || {};
    const activeJobs = d.active_jobs || [];
    const noChannels = !c.channels_enabled;
    const noAlbums = !c.albums;
    contentEl().innerHTML = `
      <div class="hero card">
        <div>
          <div class="eyebrow">INKPICK · 墨选</div>
          <h2>把相册交给 AI，重新发现值得回忆的照片</h2>
          <p class="muted">沿用 InkTime 的打分与一句话文案标准；数据保存在你的 PostgreSQL 中。</p>
        </div>
        <div class="hero-actions">
          <button class="btn primary" data-action="quick-incremental">增量分析</button>
          <button class="btn" data-action="quick-full">全量重分析</button>
        </div>
      </div>
      ${noChannels ? '<div class="alert warn">还没有启用的模型渠道，请先到 <a href="#/channels">模型渠道</a> 添加并启用至少一个（内置了常用服务商）。</div>' : ''}
      ${noAlbums ? '<div class="alert warn">还没有添加相册，请先到 <a href="#/albums">相册</a> 添加已挂载到容器的照片目录。</div>' : ''}
      ${!db.ok ? `<div class="alert err">数据库连接异常：${esc(db.error || '未知错误')}</div>` : ''}
      <div class="stats-grid">
        <div class="stat"><div class="stat-label">相册</div><div class="stat-value">${c.albums || 0}</div><div class="stat-sub">启用 ${c.albums_enabled || 0} 个</div></div>
        <div class="stat"><div class="stat-label">照片总数</div><div class="stat-value">${c.photos || 0}</div><div class="stat-sub">有 GPS ${c.with_gps || 0} 张</div></div>
        <div class="stat"><div class="stat-label">已分析</div><div class="stat-value green">${c.photos_analyzed || 0}</div><div class="stat-sub">最近 ${fmtDate(d.last_analyzed_at)}</div></div>
        <div class="stat"><div class="stat-label">待分析</div><div class="stat-value blue">${c.photos_pending || 0}</div><div class="stat-sub">新增 / 变更 / 失败重试</div></div>
        <div class="stat"><div class="stat-label">失败</div><div class="stat-value red">${c.photos_failed || 0}</div><div class="stat-sub">可在图库筛选查看</div></div>
        <div class="stat"><div class="stat-label">一句话文案</div><div class="stat-value accent">${c.with_side_caption || 0}</div><div class="stat-sub">已写旁白短句</div></div>
        <div class="stat"><div class="stat-label">人物</div><div class="stat-value accent">${c.persons || 0}</div><div class="stat-sub">${c.faces || 0} 张人脸 · 未分组 ${c.unassigned_faces || 0}</div></div>
      </div>
      <div class="grid-2">
        <div class="card">
          <div class="card-head"><h3>当前任务</h3><a class="link small" href="#/tasks">全部任务 →</a></div>
          ${activeJobs.length ? activeJobs.map((j) => jobCardHtml(j)).join('') : '<div class="empty">暂无运行中的任务</div>'}
          <div class="hint">模型渠道 ${c.channels_enabled || 0}/${c.channels || 0} 已启用 · 自动化：${schedulerSummary(d.settings, d.next_incremental_at).replace(/<[^>]+>/g, '').trim()}</div>
        </div>
        <div class="card">
          <div class="card-head"><h3>自动化计划</h3><a class="link small" href="#/tasks">设置 →</a></div>
          ${schedulerSummary(d.settings, d.next_incremental_at)}
          <div class="hint">任务完成后会自动刷新状态；定时任务由应用内调度器按周期执行。</div>
        </div>
      </div>
      <div class="card">
        <div class="card-head"><h3>最近任务</h3><a class="link small" href="#/tasks">历史任务 →</a></div>
        ${jobsTableHtml(d.recent_jobs)}
      </div>
      <div class="card">
        <div class="card-head"><h3>数据库</h3><span class="badge ${db.ok ? 'ok' : 'err'}">${db.ok ? '连接正常' : '连接失败'}</span></div>
        <div class="kv-grid">
          <div class="kv"><div class="k">PostgreSQL</div><div class="v">${esc(db.server_version || '—')}</div></div>
          <div class="kv"><div class="k">数据库 / 响应</div><div class="v">${esc(db.database || '—')} · ${fmtNum(db.latency_ms, 1)} ms</div></div>
          <div class="kv"><div class="k">数据库大小</div><div class="v">${fmtBytes(db.size_bytes)}</div></div>
        </div>
      </div>`;
    if (activeJobs.length) {
      state.pollTimer = setInterval(() => {
        if (state.page === 'dashboard') renderDashboard(true);
      }, 3000);
    }
  } catch (e) {
    contentEl().innerHTML = `<div class="alert err">${esc(e.message)}</div>`;
  }
}

actions['quick-incremental'] = async () => {
  try {
    if (await startJob('incremental', [], {})) afterJobStarted();
  } catch (e) { toast(e.message, 'err'); }
};

actions['quick-full'] = async () => {
  const ok = await confirmDialog('全量重分析会重新调用模型分析所有启用相册中的全部照片，耗时与 API 费用较多。确认继续？', {
    title: '确认全量重分析', okText: '开始全量重分析', danger: true,
  });
  if (!ok) return;
  try {
    if (await startJob('full', [], {})) afterJobStarted();
  } catch (e) { toast(e.message, 'err'); }
};

/* =========================================================================
 * 相册
 * ========================================================================= */

async function renderAlbums() {
  contentEl().innerHTML = '<div class="loading">加载相册…</div>';
  try {
    const d = await api('/api/albums');
    state.albums = d.albums;
    const albums = d.albums;
    const discovered = d.discovered || [];
    const discoveredHtml = discovered.length ? discovered.map((dir) => `
      <div class="discover-item">
        <div>
          <div class="name"><b>${esc(dir.name)}</b></div>
          <div class="path mono">${esc(dir.path)}</div>
          <div class="muted small">${dir.count_truncated ? `${dir.image_count}+` : dir.image_count} 张图片${dir.added ? ' · 已添加' : ''}</div>
        </div>
        ${dir.added ? '<span class="badge ok">已添加</span>' : `<button class="btn small primary" data-action="album-add-discovered" data-name="${esc(dir.name)}" data-path="${esc(dir.path)}">添加相册</button>`}
      </div>`).join('') : `<div class="empty">${esc(d.albums_dir)} 下没有发现子目录。请在 docker-compose 的 volumes 中挂载相册目录，例如 <code>/mnt/nas/family:/albums/family:ro</code>。</div>`;

    contentEl().innerHTML = `
      <div class="card">
        <div class="card-head"><h3>挂载发现</h3><button class="btn small" data-action="albums-reload">刷新</button></div>
        <p class="muted small" style="margin-top:0">应用只能看到挂载进容器的目录。把相册挂载到 <code>/albums/&lt;名称&gt;</code> 后，这里会自动发现。</p>
        <div class="discover-list">${discoveredHtml}</div>
      </div>
      <div class="card">
        <div class="card-head"><h3>添加相册</h3></div>
        <form id="album-add-form" class="form-grid">
          <label>名称<input name="name" placeholder="例如：家庭相册（留空用目录名）"></label>
          <label>容器内路径<input name="path" placeholder="/albums/family" required></label>
          <label class="check"><input type="checkbox" name="recursive" checked> 递归扫描子目录</label>
          <label class="check"><input type="checkbox" name="skip_screenshots" checked> 跳过截图（路径含 screenshot）</label>
          <label class="wide">备注<input name="note" placeholder="可选"></label>
          <div class="form-actions"><button class="btn primary" type="submit">添加相册</button></div>
        </form>
        <p class="hint">扩展名过滤、排除模式在 <a href="#/prompts">打分与文案</a> 的“扫描设置”中统一配置。</p>
      </div>
      <div class="card">
        <div class="card-head"><h3>已配置相册</h3><span class="muted small">${albums.length} 个</span></div>
        ${albums.length ? albums.map(albumRowHtml).join('') : '<div class="empty">还没有相册。</div>'}
      </div>`;

    const form = document.getElementById('album-add-form');
    form.addEventListener('submit', async (e) => {
      e.preventDefault();
      try {
        await api('/api/albums', {
          method: 'POST',
          body: {
            name: fv(form, 'name'),
            path: fv(form, 'path'),
            recursive: fb(form, 'recursive'),
            skip_screenshots: fb(form, 'skip_screenshots'),
            note: fv(form, 'note'),
          },
        });
        toast('相册已添加，可点击“扫描”或直接开始分析');
        renderAlbums();
      } catch (err) { toast(err.message, 'err'); }
    });
  } catch (e) {
    contentEl().innerHTML = `<div class="alert err">${esc(e.message)}</div>`;
  }
}

function albumRowHtml(a) {
  const pct = a.total > 0 ? Math.round((a.analyzed / a.total) * 100) : 0;
  return `<div class="album-row">
    <div class="album-main">
      <div class="row-title"><span class="name">${esc(a.name)}</span> ${a.enabled ? '' : '<span class="badge">已停用</span>'} ${a.recursive ? '' : '<span class="badge">非递归</span>'} ${a.skip_screenshots ? '<span class="badge">跳过截图</span>' : ''}</div>
      <div class="path mono">${esc(a.path)}</div>
      <div class="album-stats muted small">共 ${a.total} · 已分析 ${a.analyzed} · 待分析 ${a.pending} · 失败 ${a.failed}${a.last_scan_at ? ' · 上次扫描 ' + fmtDate(a.last_scan_at) : ''}</div>
      <div class="progress" style="max-width:420px"><div class="progress-bar" style="width:${pct}%"></div></div>
    </div>
    <div class="album-actions">
      <button class="btn small" data-action="album-toggle" data-id="${a.id}" data-enabled="${a.enabled ? 0 : 1}">${a.enabled ? '停用' : '启用'}</button>
      <button class="btn small" data-action="album-scan" data-id="${a.id}">扫描</button>
      <button class="btn small" data-action="album-face" data-id="${a.id}" title="只处理已扫描照片；新增照片请先扫描">人脸识别</button>
      <button class="btn small primary" data-action="album-analyze" data-id="${a.id}" data-mode="pending">分析未分析</button>
      <button class="btn small" data-action="album-analyze" data-id="${a.id}" data-mode="full">全量重分析</button>
      <button class="btn small" data-action="album-edit" data-id="${a.id}">编辑</button>
      <button class="btn small danger" data-action="album-delete" data-id="${a.id}">删除</button>
    </div>
  </div>`;
}

function findAlbum(id) {
  return (state.albums || []).find((a) => Number(a.id) === Number(id));
}

actions['albums-reload'] = () => renderAlbums();

actions['album-add-discovered'] = async (el) => {
  try {
    await api('/api/albums', {
      method: 'POST',
      body: { name: el.dataset.name, path: el.dataset.path, enabled: true },
    });
    toast('相册已添加');
    renderAlbums();
  } catch (e) { toast(e.message, 'err'); }
};

actions['album-toggle'] = async (el) => {
  try {
    await api(`/api/albums/${el.dataset.id}`, { method: 'PATCH', body: { enabled: el.dataset.enabled === '1' } });
    toast('已更新');
    renderAlbums();
  } catch (e) { toast(e.message, 'err'); }
};

actions['album-face'] = async (el) => {
  el.disabled = true;
  const original = el.textContent;
  el.textContent = '人脸排队中…';
  try {
    const d = await api(`/api/albums/${el.dataset.id}/face`, { method: 'POST', body: {} });
    toast(d.queued ? `已优先加入人脸识别 ${d.queued} 张；新增照片请先扫描` : '本相册没有待识别的人脸照片（新增照片请先扫描）');
  } catch (e) {
    toast(e.message, 'err');
  } finally {
    el.disabled = false;
    el.textContent = original;
  }
};

actions['album-scan'] = async (el) => {
  el.disabled = true;
  el.textContent = '扫描中…';
  try {
    const d = await api(`/api/albums/${el.dataset.id}/scan`, { method: 'POST' });
    const c = d.counts;
    toast(`扫描完成：发现 ${c.found} 张，新增 ${c.added}，变更 ${c.changed}，清理 ${c.removed}`);
    renderAlbums();
  } catch (e) {
    el.disabled = false;
    el.textContent = '扫描';
    toast(e.message, 'err');
  }
};

actions['album-analyze'] = async (el) => {
  const id = Number(el.dataset.id);
  const mode = el.dataset.mode;
  if (mode === 'full') {
    const ok = await confirmDialog('全量重分析会重新调用模型分析该相册下的所有照片，确认继续？', {
      title: '确认全量重分析', okText: '开始全量重分析', danger: true,
    });
    if (!ok) return;
  }
  try {
    const decision = await aiWindowDecision();
    if (!decision.proceed) return;
    const d = await api(`/api/albums/${id}/analyze`, { method: 'POST', body: { mode, allow_outside_window: decision.allow } });
    toast('分析任务已加入队列');
    afterJobStarted();
  } catch (e) { toast(e.message, 'err'); }
};

actions['album-edit'] = (el) => {
  const a = findAlbum(el.dataset.id);
  if (!a) return;
  const exts = Array.isArray(a.extensions) ? a.extensions.join(', ') : '';
  const html = `<form id="album-edit-form" class="form-grid">
    <label>名称<input name="name" value="${esc(a.name)}" required></label>
    <label>路径<div class="path mono" style="padding:8px 2px">${esc(a.path)}</div></label>
    <label class="check"><input type="checkbox" name="enabled" ${a.enabled ? 'checked' : ''}> 启用</label>
    <label class="check"><input type="checkbox" name="recursive" ${a.recursive ? 'checked' : ''}> 递归扫描子目录</label>
    <label class="check"><input type="checkbox" name="skip_screenshots" ${a.skip_screenshots ? 'checked' : ''}> 跳过截图</label>
    <label>自定义扩展名（逗号分隔，留空用全局设置）<input name="extensions" value="${esc(exts)}" placeholder=".jpg, .png, .heic"></label>
    <label class="wide">备注<input name="note" value="${esc(a.note || '')}"></label>
    <div class="form-actions"><button class="btn" type="button" data-modal-close>取消</button><button class="btn primary" type="submit">保存</button></div>
  </form>`;
  openModal(`编辑相册 · ${a.name}`, html, {
    size: 'narrow',
    onMount: (overlay) => {
      const form = overlay.querySelector('#album-edit-form');
      form.addEventListener('submit', async (e) => {
        e.preventDefault();
        try {
          await api(`/api/albums/${a.id}`, {
            method: 'PATCH',
            body: {
              name: fv(form, 'name'),
              enabled: fb(form, 'enabled'),
              recursive: fb(form, 'recursive'),
              skip_screenshots: fb(form, 'skip_screenshots'),
              extensions: fv(form, 'extensions'),
              note: fv(form, 'note'),
            },
          });
          toast('相册已更新');
          closeModal();
          renderAlbums();
        } catch (err) { toast(err.message, 'err'); }
      });
    },
  });
};

actions['album-delete'] = async (el) => {
  const a = findAlbum(el.dataset.id);
  if (!a) return;
  const ok = await confirmDialog(`删除相册「${esc(a.name)}」？该相册在数据库中的 ${a.total || 0} 条照片记录也会被删除（磁盘上的原图不受影响）。`, {
    title: '删除相册', okText: '删除', danger: true,
  });
  if (!ok) return;
  try {
    await api(`/api/albums/${a.id}`, { method: 'DELETE' });
    toast('相册已删除');
    renderAlbums();
  } catch (e) { toast(e.message, 'err'); }
};

/* =========================================================================
 * 模型渠道
 * ========================================================================= */

async function renderChannels() {
  contentEl().innerHTML = '<div class="loading">加载模型渠道…</div>';
  try {
    const [cd, pd] = await Promise.all([api('/api/channels'), api('/api/providers')]);
    state.channels = cd.channels;
    state.providers = pd.providers || [];
    const channels = cd.channels;
    contentEl().innerHTML = `
      <div class="card">
        <div class="card-head"><h3>已配置模型渠道</h3><div class="form-row"><button class="btn small" data-action="channels-reload">刷新</button><button class="btn small primary" data-action="channel-add-custom">添加模型渠道</button></div></div>
        ${channels.length ? channels.map(channelRowHtml).join('') : '<div class="empty">还没有配置模型渠道。点击右上角“添加模型渠道”，选择服务商并填写 API Key 即可。</div>'}
        <div class="hint">多个启用渠道按“优先级”从小到大排列，调用失败时自动切换并冷却（冷却秒数见分析参数）。<br>本应用不需要思考模式：内置服务商会自动附带关闭思考的参数；选择“自定义”时可在高级设置里填写<b>额外请求体参数</b>来关闭对应模型的思考。</div>
      </div>`;
  } catch (e) {
    contentEl().innerHTML = `<div class="alert err">${esc(e.message)}</div>`;
  }
}

function availabilityText(list) {
  return (list || []).map((r) => `${(r.days || []).join(',')} ${r.start}-${r.end}`).join('\n');
}

function availabilitySummary(list) {
  return (list || []).map((r) => `${(r.days || []).join(',')} ${r.start}-${r.end}`).join('；');
}

function channelRowHtml(ch) {
  const availability = availabilitySummary(ch.availability);
  return `<div class="channel-row">
    <div class="channel-main">
      <div class="row-title"><span class="channel-name">${esc(ch.name)}</span> ${ch.enabled ? '<span class="badge ok">已启用</span>' : '<span class="badge">已停用</span>'} <span class="badge">优先级 ${ch.priority}</span> ${ch.provider ? `<span class="muted small">${esc(ch.provider)}</span>` : ''}</div>
      <div class="channel-tags"><span class="badge blue">${esc(ch.model_name)}</span></div>
      <div class="path mono">${esc(ch.base_url)}</div>
      <div class="channel-meta"><span>Key：${ch.api_key_set ? esc(ch.api_key_hint) : '未设置'}</span><span>超时 ${ch.timeout_sec}s</span><span>温度 ${ch.temperature_main}/${ch.temperature_side}</span>${availability ? `<span>AI 可用时段：${esc(availability)}</span>` : ''}</div>
    </div>
    <div class="channel-actions">
      <button class="btn small" data-action="channel-toggle" data-id="${ch.id}" data-enabled="${ch.enabled ? 0 : 1}">${ch.enabled ? '停用' : '启用'}</button>
      <button class="btn small" data-action="channel-test" data-id="${ch.id}">测试</button>
      <button class="btn small" data-action="channel-edit" data-id="${ch.id}">编辑</button>
      <button class="btn small danger" data-action="channel-delete" data-id="${ch.id}">删除</button>
    </div>
  </div>`;
}

function findChannel(id) {
  return (state.channels || []).find((c) => Number(c.id) === Number(id));
}

function findProviderForChannel(ch) {
  const list = state.providers || [];
  if (!ch) return { key: list[0] ? list[0].key : 'custom', custom: false };
  const norm = (s) => String(s || '').trim().toLowerCase();
  const match = list.find((p) => norm(p.provider) === norm(ch.provider) || norm(p.key) === norm(ch.provider));
  if (match) return { key: match.key, custom: false };
  return { key: 'custom', custom: true };
}

actions['channels-reload'] = () => renderChannels();

actions['channel-toggle'] = async (el) => {
  try {
    await api(`/api/channels/${el.dataset.id}`, { method: 'PUT', body: { enabled: el.dataset.enabled === '1' } });
    toast('已更新');
    renderChannels();
  } catch (e) { toast(e.message, 'err'); }
};

actions['channel-delete'] = async (el) => {
  const ok = await confirmDialog('确定删除这个模型渠道？', { title: '删除模型渠道', okText: '删除', danger: true });
  if (!ok) return;
  try {
    await api(`/api/channels/${el.dataset.id}`, { method: 'DELETE' });
    toast('已删除');
    renderChannels();
  } catch (e) { toast(e.message, 'err'); }
};

actions['channel-edit'] = (el) => {
  const ch = findChannel(el.dataset.id);
  if (!ch) return;
  openChannelModal(ch);
};

actions['channel-add-custom'] = () => openChannelModal(null);

function openChannelModal(ch) {
  const isEdit = !!ch;
  const providers = state.providers || [];
  const matched = findProviderForChannel(ch);
  const selectedKey = matched.key;
  const initialProviderName = matched.custom ? (isEdit ? (ch.provider || '') : '') : '';
  const initialBase = isEdit ? (ch.base_url || '') : (providers[0] ? providers[0].base_url : '');
  const initialModel = isEdit ? (ch.model_name || '') : (providers[0] ? providers[0].default_model : '');
  const extraHeaders = ch && ch.extra_headers ? JSON.stringify(ch.extra_headers, null, 2) : '';
  const extraBody = ch && ch.extra_body ? JSON.stringify(ch.extra_body, null, 2) : '';
  const initialAvailability = availabilityText(ch && ch.availability);
  const providerOptions = providers.map((p) => `<option value="${esc(p.key)}" ${p.key === selectedKey ? 'selected' : ''}>${esc(p.provider)}</option>`).join('')
    + `<option value="custom" ${selectedKey === 'custom' ? 'selected' : ''}>自定义（自己填写服务商名称与地址）</option>`;
  const html = `<form id="channel-form" class="form-grid">
    <label>服务商<select name="provider_key">${providerOptions}</select></label>
    <label id="provider-name-wrap">服务商名称<input name="provider_name" value="${esc(initialProviderName)}" placeholder="例如：我的中转站"></label>
    <label class="wide">API 地址（选择服务商后自动填入，可修改）<input name="base_url" value="${esc(initialBase)}" placeholder="https://.../v1/chat/completions" required></label>
    <label>模型（默认模型，可修改）<input name="model_name" value="${esc(initialModel)}" placeholder="模型名称" required></label>
    <label>API Key<input name="api_key" type="password" placeholder="${isEdit && ch.api_key_set ? '留空保持现有密钥' : '本地模型可留空'}" autocomplete="new-password"></label>
    <label>优先级（越小越优先）<input name="priority" type="number" value="${esc(isEdit ? ch.priority : 100)}"></label>
    <label class="check"><input type="checkbox" name="enabled" ${isEdit && ch.enabled ? 'checked' : ''}> 启用该渠道</label>
    <label class="wide">AI 可用时段（可选，每行一条；留空=全天可用）
      <textarea name="availability" rows="2" placeholder="1-5 18:00-09:00&#10;6-7 00:00-24:00">${esc(initialAvailability)}</textarea>
      <span class="small muted">星期 1~7（1=周一），可写 1-5 或 6,7；时间用 18:00-09:00，结束可写 24:00；跨午夜表示到次日结束。</span>
    </label>
    ${isEdit && ch.api_key_set ? '<label class="check"><input type="checkbox" name="clear_api_key"> 清除已保存的 API Key</label>' : ''}
    <details class="wide">
      <summary>高级设置（显示名称 / 超时 / 温度 / 额外请求头与请求体 / 备注）</summary>
      <div class="form-grid" style="margin-top:10px">
        <label>显示名称（可选，留空自动生成）<input name="name" value="${esc(isEdit ? ch.name : '')}" placeholder="可选"></label>
        <label>超时（秒）<input name="timeout_sec" type="number" min="5" max="3600" value="${esc(isEdit ? ch.timeout_sec : 600)}"></label>
        <label>温度（主分析）<input name="temperature_main" type="number" min="0" max="2" step="0.1" value="${esc(isEdit ? ch.temperature_main : 0.2)}"></label>
        <label>温度（一句话文案）<input name="temperature_side" type="number" min="0" max="2" step="0.1" value="${esc(isEdit ? ch.temperature_side : 0.7)}"></label>
        <label class="wide">额外请求头（JSON，可选）<textarea name="extra_headers" rows="2" placeholder='{"X-Custom": "value"}'>${esc(extraHeaders)}</textarea></label>
        <label class="wide">额外请求体参数（JSON，可选；高级用途，例如自定义渠道关闭思考）<textarea name="extra_body" rows="2" placeholder='{"thinking": {"type": "disabled"}}'>${esc(extraBody)}</textarea></label>
        <label class="wide">备注<input name="note" value="${esc(isEdit ? (ch.note || '') : '')}"></label>
      </div>
    </details>
    <div class="form-actions"><button class="btn" type="button" data-modal-close>取消</button><button class="btn primary" type="submit">${isEdit ? '保存修改' : '添加渠道'}</button></div>
  </form>`;
  openModal(isEdit ? '编辑模型渠道' : '添加模型渠道', html, {
    onMount: (overlay) => {
      const form = overlay.querySelector('#channel-form');
      const providerNameWrap = form.querySelector('#provider-name-wrap');
      const updateProviderNameVisibility = () => {
        providerNameWrap.style.display = fv(form, 'provider_key') === 'custom' ? '' : 'none';
      };
      updateProviderNameVisibility();
      const providerSelect = form.elements['provider_key'];
      providerSelect.addEventListener('change', () => {
        const key = providerSelect.value;
        const p = (state.providers || []).find((x) => x.key === key);
        if (p) {
          form.elements['base_url'].value = p.base_url || '';
          form.elements['model_name'].value = p.default_model || '';
          form.elements['provider_name'].value = '';
        } else {
          form.elements['base_url'].value = '';
          form.elements['model_name'].value = '';
          form.elements['provider_name'].value = '';
        }
        updateProviderNameVisibility();
      });
      form.addEventListener('submit', async (e) => {
        e.preventDefault();
        try {
          const key = fv(form, 'provider_key');
          let provider, base_url, model_name;
          if (key === 'custom') {
            provider = fv(form, 'provider_name').trim();
            if (!provider) throw new Error('请填写自定义服务商名称');
            base_url = fv(form, 'base_url').trim();
            model_name = fv(form, 'model_name').trim();
          } else {
            const p = (state.providers || []).find((x) => x.key === key);
            provider = p ? p.provider : key;
            base_url = fv(form, 'base_url').trim() || (p ? p.base_url : '');
            model_name = fv(form, 'model_name').trim() || (p ? p.default_model : '');
          }
          const parseJsonField = (name, label) => {
            const raw = fv(form, name).trim();
            if (!raw) return null;
            try { return JSON.parse(raw); } catch (err) { throw new Error(`${label} 不是合法 JSON：${err.message}`); }
          };
          const body = {
            name: fv(form, 'name').trim(),
            provider,
            base_url,
            model_name,
            api_key: fv(form, 'api_key'),
            priority: Number(fv(form, 'priority') || 100),
            enabled: fb(form, 'enabled'),
            timeout_sec: Number(fv(form, 'timeout_sec') || 600),
            temperature_main: Number(fv(form, 'temperature_main') || 0.2),
            temperature_side: Number(fv(form, 'temperature_side') || 0.7),
            extra_headers: parseJsonField('extra_headers', '额外请求头'),
            extra_body: parseJsonField('extra_body', '额外请求体参数'),
            availability: fv(form, 'availability').trim(),
            note: fv(form, 'note').trim(),
          };
          if (isEdit && form.elements['clear_api_key']) body.clear_api_key = fb(form, 'clear_api_key');
          if (isEdit) await api(`/api/channels/${ch.id}`, { method: 'PUT', body });
          else await api('/api/channels', { method: 'POST', body });
          toast('渠道已保存');
          closeModal();
          renderChannels();
        } catch (err) { toast(err.message, 'err'); }
      });
    },
  });
}

actions['channel-test'] = async (el) => {
  const original = el.textContent;
  el.disabled = true;
  el.textContent = '测试中…';
  try {
    const r = await api(`/api/channels/${el.dataset.id}/test`, { method: 'POST' });
    if (r.ok) {
      openModal('渠道测试结果', `<div class="alert ok">调用成功 · 延迟 ${fmtNum(r.latency_ms, 0)} ms</div>
        <div class="small muted">模型回复：</div><pre class="json-pre">${esc(r.reply || '（空）')}</pre>`, { size: 'narrow' });
    } else {
      openModal('渠道测试结果', `<div class="alert err">调用失败</div><pre class="json-pre">${esc(r.error || '未知错误')}</pre>`, { size: 'narrow' });
    }
  } catch (e) {
    toast(e.message, 'err');
  } finally {
    el.disabled = false;
    el.textContent = original;
  }
};

/* =========================================================================
 * 打分与文案 / 参数设置
 * ========================================================================= */

const SETTING_SPECS = {
  prompts: { scoring_system: 'text', scoring_user: 'text', side_system: 'text', side_user: 'text' },
  analysis: {
    concurrency: 'number', batch_limit: 'number', timeout_sec: 'number', failover_cooldown_sec: 'number',
    vlm_max_long_edge: 'number', jpeg_quality: 'number', temperature_main: 'number', temperature_side: 'number',
    side_caption_enabled: 'bool', side_caption_max_tokens: 'number', retry_failed: 'bool', max_attempts: 'number',
  },
  scoring: {
    travel_bonus: 'number', home_lat: 'number', home_lon: 'number', home_radius_km: 'number',
    city_max_distance_km: 'number', city_grid_deg: 'number',
  },
  scan: { extensions: 'list', skip_screenshots: 'bool', recursive: 'bool', exclude_patterns: 'list', cleanup_deleted: 'bool' },
  face: {
    enabled: 'bool', require_before_analysis: 'bool', model_pack: 'text', download_accelerator_url: 'text', download_proxy: 'text', match_threshold: 'number',
    cluster_threshold: 'number', auto_cluster: 'bool', small_group_size: 'number', det_size: 'number', det_score_threshold: 'number', min_face_size_px: 'number',
    max_faces_per_photo: 'number', image_max_edge: 'number', threads: 'number', idle_unload_seconds: 'number', max_attempts: 'number',
    resource_guard_enabled: 'bool', guard_resume_seconds: 'number', cpu_threshold_percent: 'number',
    memory_threshold_percent: 'number', min_free_memory_mb: 'number',
  },
  photo_frame: {
    enabled: 'bool', memory_threshold: 'number', candidate_count: 'number', days_ahead: 'number',
    webdav_url: 'text', webdav_username: 'text', webdav_password: 'text', webdav_directory: 'text',
    viewing_distance_cm: 'number', dither_dbs: 'bool', ai_crop_check: 'bool', font_path: 'text',
  },
  backup: { enabled: 'bool', interval_days: 'number', webdav_directory: 'text' },
};

function collectBySpec(form, spec) {
  const out = {};
  for (const [name, type] of Object.entries(spec)) {
    const el = form.elements[name];
    if (!el) continue;
    if (type === 'bool') out[name] = el.checked;
    else if (type === 'number') {
      if (el.value === '') continue;
      out[name] = Number(el.value);
    } else if (type === 'list') {
      out[name] = el.value.split(/[,\n]+/).map((x) => x.trim()).filter(Boolean);
    } else {
      out[name] = el.value;
    }
  }
  return out;
}

function fillBySpec(form, section, spec, values) {
  for (const [name, type] of Object.entries(spec)) {
    const el = form.elements[name];
    if (!el) continue;
    const v = values ? values[name] : undefined;
    if (type === 'bool') el.checked = !!v;
    else if (type === 'list') el.value = Array.isArray(v) ? v.join(', ') : (v || '');
    else el.value = v === null || v === undefined ? '' : String(v);
  }
  updateCounters();
}

function updateCounters() {
  $$('textarea[data-counter]').forEach((ta) => {
    const target = document.getElementById(ta.dataset.counter);
    if (target) target.textContent = `${ta.value.length} 字`;
  });
}

async function saveSection(section, values) {
  const r = await api(`/api/settings/${section}`, { method: 'PUT', body: values });
  if (state.settings) state.settings[section] = r.settings;
  toast('设置已保存');
}

function promptPreviewHtml(prompts, kind) {
  const system = String((kind === 'scoring' ? prompts.scoring_system : prompts.side_system) || '');
  const user = String((kind === 'scoring' ? prompts.scoring_user : prompts.side_user) || '');
  const preview = system.trim() || '（空）';
  return `<div class="prompt-preview">${esc(truncate(preview, 420))}</div>
    <div class="small muted" style="margin-top:6px">system ${system.length} 字 · user ${user.length} 字 · 点击右上角“编辑”打开完整内容</div>`;
}

function analysisSummaryHtml(a) {
  const onOff = (v) => (v ? '开' : '关');
  const items = [
    ['并发线程', a.concurrency],
    ['单次上限', a.batch_limit ? a.batch_limit : '不限'],
    ['请求超时', `${a.timeout_sec}s`],
    ['发送长边', a.vlm_max_long_edge ? `${a.vlm_max_long_edge}px` : '不缩放'],
    ['JPEG 质量', a.jpeg_quality],
    ['主分析温度', a.temperature_main],
    ['文案温度', a.temperature_side],
    ['一句话文案', `${onOff(a.side_caption_enabled)} / ${a.side_caption_max_tokens} tokens`],
    ['失败重试', `${onOff(a.retry_failed)} / ${a.max_attempts} 次`],
  ];
  return `<div class="summary-chips">${items.map(([k, v]) => `<span><b>${esc(k)}</b>${esc(v)}</span>`).join('')}</div>`;
}

function analysisFieldsHtml(a) {
  return `<label>并发线程数（1-32）<input type="number" name="concurrency" min="1" max="32" value="${esc(a.concurrency)}"></label>
    <label>单次任务最多处理张数（0=不限）<input type="number" name="batch_limit" min="0" value="${esc(a.batch_limit)}"></label>
    <label>请求超时（秒）<input type="number" name="timeout_sec" min="5" max="3600" value="${esc(a.timeout_sec)}"></label>
    <label>失败渠道冷却（秒）<input type="number" name="failover_cooldown_sec" min="0" max="86400" value="${esc(a.failover_cooldown_sec)}"></label>
    <label>发送前长边缩放（像素，0=不缩放）<input type="number" name="vlm_max_long_edge" min="0" max="20000" value="${esc(a.vlm_max_long_edge)}"></label>
    <label>JPEG 质量（50-100）<input type="number" name="jpeg_quality" min="50" max="100" value="${esc(a.jpeg_quality)}"></label>
    <label>主分析温度<input type="number" name="temperature_main" min="0" max="2" step="0.1" value="${esc(a.temperature_main)}"></label>
    <label>一句话文案温度<input type="number" name="temperature_side" min="0" max="2" step="0.1" value="${esc(a.temperature_side)}"></label>
    <label>一句话文案 max_tokens<input type="number" name="side_caption_max_tokens" min="1" max="4096" value="${esc(a.side_caption_max_tokens)}"></label>
    <label>失败照片最大重试次数（增量）<input type="number" name="max_attempts" min="1" max="20" value="${esc(a.max_attempts)}"></label>
    <label class="check"><input type="checkbox" name="side_caption_enabled" ${a.side_caption_enabled ? 'checked' : ''}> 启用一句话文案（第二次视觉模型调用）</label>
    <label class="check"><input type="checkbox" name="retry_failed" ${a.retry_failed ? 'checked' : ''}> 增量分析时重试失败照片</label>`;
}

function openPromptEditor(kind) {
  const prompts = (state.settings && state.settings.prompts) || {};
  const defaults = (state.defaults && state.defaults.prompts) || {};
  const isScoring = kind === 'scoring';
  const fields = isScoring
    ? [
      { name: 'scoring_system', label: '打分 system 提示词（要求模型输出 JSON：caption / type / memory_score / beauty_score / reason）', rows: 22, counter: 'cnt-edit-scoring-system' },
      { name: 'scoring_user', label: '打分 user 提示词（随图片一起发送）', rows: 4, counter: 'cnt-edit-scoring-user' },
    ]
    : [
      { name: 'side_system', label: '文案 system 提示词', rows: 18, counter: 'cnt-edit-side-system' },
      { name: 'side_user', label: '文案 user 提示词', rows: 4, counter: 'cnt-edit-side-user' },
    ];
  const html = `<form id="prompt-editor-form">
    <p class="hint" style="margin-top:0">修改后点击底部“保存”，对后续分析生效。提示词可以自由改写或追加自定义规则。</p>
    ${fields.map((f) => `<label style="display:block;margin-top:12px">${esc(f.label)}
      <textarea name="${f.name}" rows="${f.rows}" data-counter="${f.counter}">${esc(prompts[f.name] || '')}</textarea>
    </label><div class="small muted" id="${f.counter}" style="text-align:right"></div>`).join('')}
  </form>`;
  openModal(isScoring ? '编辑打分提示词' : '编辑一句话文案提示词', html, {
    size: 'wide',
    footer: `<button class="btn" type="button" id="prompt-editor-fill">填入内置默认</button>
      <button class="btn" type="button" data-modal-close>取消</button>
      <button class="btn primary" type="submit" form="prompt-editor-form">保存</button>`,
    onMount: (overlay) => {
      const form = overlay.querySelector('#prompt-editor-form');
      form.addEventListener('input', updateCounters);
      overlay.querySelector('#prompt-editor-fill').addEventListener('click', () => {
        fields.forEach((f) => { form.elements[f.name].value = defaults[f.name] || ''; });
        updateCounters();
        toast('已填入内置默认（点击“保存”生效）');
      });
      form.addEventListener('submit', async (e) => {
        e.preventDefault();
        const body = {};
        fields.forEach((f) => { body[f.name] = form.elements[f.name].value; });
        try {
          await saveSection('prompts', body);
          closeModal();
          await renderPrompts();
        } catch (err) { toast(err.message, 'err'); }
      });
      updateCounters();
    },
  });
}

function openAnalysisEditor() {
  const analysis = (state.settings && state.settings.analysis) || {};
  const html = `<form id="analysis-editor-form" class="settings-grid">${analysisFieldsHtml(analysis)}</form>`;
  openModal('编辑分析参数', html, {
    size: 'wide',
    footer: `<button class="btn" type="button" id="analysis-editor-fill">填入默认</button>
      <button class="btn" type="button" data-modal-close>取消</button>
      <button class="btn primary" type="submit" form="analysis-editor-form">保存</button>`,
    onMount: (overlay) => {
      const form = overlay.querySelector('#analysis-editor-form');
      overlay.querySelector('#analysis-editor-fill').addEventListener('click', () => {
        fillBySpec(form, 'analysis', SETTING_SPECS.analysis, state.defaults.analysis);
        toast('已填入默认分析参数（点击“保存”生效）');
      });
      form.addEventListener('submit', async (e) => {
        e.preventDefault();
        try {
          await saveSection('analysis', collectBySpec(form, SETTING_SPECS.analysis));
          closeModal();
          await renderPrompts();
        } catch (err) { toast(err.message, 'err'); }
      });
    },
  });
}

function faceDownloadActive(d) {
  return ['preparing', 'downloading', 'extracting'].includes(String(d && d.state));
}

function faceDownloadSourceLabel(d) {
  if (!d) return '';
  if (d.source === 'accelerated') return `HF 镜像${d.accelerator_url ? '（' + d.accelerator_url + '）' : ''}`;
  if (d.source === 'github') return 'GitHub 官方';
  return '';
}

function renderFaceDownloadBox(md) {
  const box = document.getElementById('face-download-box');
  if (!box) return;
  const d = (md && md.download) || {};
  const installed = !!(md && md.installed);
  const active = faceDownloadActive(d);
  const pack = d.pack || (md && md.model_pack) || (state.settings && state.settings.face && state.settings.face.model_pack) || '模型';
  const pct = Math.max(0, Math.min(100, Number(d.percent) || 0));
  const bar = document.getElementById('face-download-bar');
  const stateEl = document.getElementById('face-download-state');
  const detail = document.getElementById('face-download-detail');
  const btn = document.getElementById('face-download-btn');
  if (bar) bar.style.width = `${pct}%`;
  if (btn) {
    btn.disabled = active;
    btn.textContent = active ? '下载中…' : '下载模型';
  }
  if (stateEl) {
    if (active) stateEl.textContent = `正在下载 ${pack}`;
    else if (d.state === 'failed' && !installed) stateEl.textContent = '下载失败';
    else if (installed || d.state === 'done') stateEl.textContent = '模型已下载';
    else stateEl.textContent = '模型尚未下载';
  }
  if (detail) {
    if (active) {
      const total = Number(d.total_bytes) || 0;
      const got = Number(d.downloaded_bytes) || 0;
      const speed = Number(d.speed_bps) || 0;
      const parts = [];
      if (d.state === 'extracting') parts.push('正在校验并安装模型文件');
      else parts.push(`${pct.toFixed(1)}%`);
      if (total > 0) parts.push(`${fmtBytes(got)} / ${fmtBytes(total)}`);
      if (speed > 0) parts.push(`${fmtBytes(speed)}/s`);
      if (d.current_file) parts.push(`当前文件：${d.current_file}`);
      if (d.message && d.state !== 'downloading') parts.push(d.message);
      detail.textContent = parts.join(' · ');
    } else if (d.state === 'failed' && !installed) {
      detail.textContent = `下载失败：${d.error || '未知错误'}。可检查加速地址或代理后重试。`;
    } else if (installed || d.state === 'done') {
      const source = faceDownloadSourceLabel(d);
      detail.textContent = `模型已就绪${source ? '（来源：' + source + '）' : ''}。可继续启用或保存人脸设置。`;
    } else {
      detail.textContent = `点击“下载模型”会先保存上方人脸设置，再下载 ${pack}。`;
    }
  }
}

async function refreshFaceDownloadStatus() {
  const md = await api('/api/faces/model/status');
  state.faceModelStatus = md;
  renderFaceDownloadBox(md);
  return md;
}

function ensureFaceDownloadPolling() {
  if (state.pollTimer) return;
  state.pollTimer = setInterval(async () => {
    try {
      const md = await refreshFaceDownloadStatus();
      if (!faceDownloadActive(md.download)) {
        clearInterval(state.pollTimer);
        state.pollTimer = null;
        if (md.installed) toast('人脸模型下载完成');
        else if (md.download && md.download.state === 'failed') toast(`模型下载失败：${md.download.error || '未知错误'}`, 'err');
      }
    } catch (e) {
      /* 下载状态查询失败时保持页面可用，用户可手动刷新 */
    }
  }, 1000);
}

async function renderPrompts() {
  clearTimers();
  contentEl().innerHTML = '<div class="loading">加载设置…</div>';
  try {
    const [sd, dd, md] = await Promise.all([
      api('/api/settings'),
      api('/api/defaults'),
      api('/api/faces/model/status').catch(() => null),
    ]);
    state.settings = sd.settings;
    state.defaults = dd.settings;
    state.faceModelPacks = dd.face_model_packs || [];
    state.faceModelStatus = md;
    const s = sd.settings;
    const prompts = s.prompts;
    const analysis = s.analysis;
    const scoring = s.scoring;
    const scan = s.scan;
    const face = s.face;
    const facePackOptions = (state.faceModelPacks.length
      ? state.faceModelPacks.map((p) => `<option value="${esc(p.key)}" ${face.model_pack === p.key ? 'selected' : ''}>${esc(p.label || p.key)}</option>`).join('')
      : `<option value="${esc(face.model_pack)}">${esc(face.model_pack)}</option>`);
    const facePackNotes = (state.faceModelPacks || []).map((p) => `${p.key}：${p.note || ''}`).join('；');

    contentEl().innerHTML = `
      <div class="card">
        <div class="card-head"><h3>打分标准（提示词）</h3><div class="form-row"><button class="btn small primary" type="button" data-action="prompt-edit" data-kind="scoring">编辑</button></div></div>
        ${promptPreviewHtml(prompts, 'scoring')}
      </div>

      <div class="card">
        <div class="card-head"><h3>一句话文案标准（提示词）</h3><div class="form-row"><button class="btn small primary" type="button" data-action="prompt-edit" data-kind="side">编辑</button></div></div>
        ${promptPreviewHtml(prompts, 'side')}
      </div>

      <div class="card">
        <div class="card-head"><h3>分析参数</h3><div class="form-row"><button class="btn small primary" type="button" data-action="analysis-edit">编辑</button></div></div>
        ${analysisSummaryHtml(analysis)}
        <div class="hint" style="margin-top:8px">并发、超时、长边、温度、文案与失败重试等参数；点击右上角“编辑”打开完整窗口。</div>
      </div>

      <div class="card" id="face-settings">
        <div class="card-head"><h3>本地人脸识别</h3><div class="form-row"><button class="btn small" type="button" id="face-fill-defaults">填入默认</button><button class="btn small primary" type="button" id="face-save">保存</button></div></div>
        <p class="hint" style="margin-top:0">本地离线识别，使用 InsightFace 模型；默认关闭。第一次启用会下载模型到 <code>/data/models/insightface</code>（需要联网），模型包可随时切换。极低配用 buffalo_sc，资源紧张用 buffalo_s，默认 buffalo_l 更利于宝宝跨年龄识别；antelopev2 更慢更占内存。模型来自 InsightFace，其预训练模型仅限非商业研究用途，商业使用需向 InsightFace 取得授权。</p>
        <form id="form-face" class="settings-grid">
          <label class="check"><input type="checkbox" name="enabled" ${face.enabled ? 'checked' : ''}> 启用人脸识别（后台自动识别未处理照片）</label>
          <label class="check"><input type="checkbox" name="require_before_analysis" ${face.require_before_analysis ? 'checked' : ''}> 仅对已人脸识别的照片打分（未识别会等待）</label>
          <label class="check"><input type="checkbox" name="auto_cluster" ${face.auto_cluster ? 'checked' : ''}> 自动聚合未分组人脸（新建未命名人物）</label>
          <label>模型包<select name="model_pack">${facePackOptions}</select></label>
          <label>人物匹配阈值（0.1-0.95，越低越宽松）<input type="number" name="match_threshold" min="0.1" max="0.95" step="0.01" value="${esc(face.match_threshold)}"></label>
          <label>自动聚合阈值（0.1-0.95）<input type="number" name="cluster_threshold" min="0.1" max="0.95" step="0.01" value="${esc(face.cluster_threshold)}"></label>
          <label>小脸组阈值（少于 N 张人脸的未命名人物折叠）<input type="number" name="small_group_size" min="1" max="100" step="1" value="${esc(face.small_group_size)}"></label>
          <label>推理线程数（1-16，建议 2-4 或可用 CPU 核数）<input type="number" name="threads" min="1" max="16" step="1" value="${esc(face.threads)}"></label>
          <label>无任务时释放模型（秒，0=不释放；默认 300）<input type="number" name="idle_unload_seconds" min="0" max="86400" step="30" value="${esc(face.idle_unload_seconds)}"></label>
          <label class="span-2">模型下载加速地址（默认 HF 镜像，可修改；留空=GitHub 官方）<input name="download_accelerator_url" value="${esc(face.download_accelerator_url || '')}" placeholder="https://hf-mirror.com"></label>
          <label>模型下载代理（可选）<input name="download_proxy" value="${esc(face.download_proxy || '')}" placeholder="http://host.docker.internal:7890"></label>
          <div class="span-3 small muted">默认使用 <code>https://hf-mirror.com</code> 下载识别所需的检测+识别模型，也可以改成其他 Hugging Face 兼容镜像；留空则下载 GitHub 官方 zip。代理和加速地址可同时使用；代理只影响模型下载，不会改变 AI 接口请求。Docker 容器访问宿主机代理通常填 <code>http://host.docker.internal:7890</code>。</div>
          <div class="span-3 small muted">${esc(facePackNotes)}</div>
          <div class="span-3 small muted">线程数越大识别越快，但会占用更多 CPU；建议设为 2-4 或等于容器可用 CPU 核数。空闲释放设为 0 可一直保留模型；默认无待处理照片 300 秒后释放，下次有新照片会自动重新加载。</div>
          <details class="span-3">
            <summary>高级识别参数（一般不用改）</summary>
            <div class="settings-grid" style="margin-top:10px">
              <label>检测输入尺寸（像素，320-1280）<input type="number" name="det_size" min="320" max="1280" step="32" value="${esc(face.det_size)}"></label>
              <label>检测置信度阈值<input type="number" name="det_score_threshold" min="0.1" max="0.95" step="0.01" value="${esc(face.det_score_threshold)}"></label>
              <label>最小人脸边长（像素）<input type="number" name="min_face_size_px" min="8" max="512" value="${esc(face.min_face_size_px)}"></label>
              <label>每张照片最多人脸数<input type="number" name="max_faces_per_photo" min="1" max="100" value="${esc(face.max_faces_per_photo)}"></label>
              <label>识别前缩放长边（0=不缩放）<input type="number" name="image_max_edge" min="0" max="20000" value="${esc(face.image_max_edge)}"></label>
              <label>失败照片最多尝试次数<input type="number" name="max_attempts" min="1" max="20" value="${esc(face.max_attempts)}"></label>
            </div>
          </details>
          <details class="span-3">
            <summary>资源保护（系统占用超过阈值自动暂停人脸识别）</summary>
            <div class="settings-grid" style="margin-top:10px">
              <label class="check"><input type="checkbox" name="resource_guard_enabled" ${face.resource_guard_enabled ? 'checked' : ''}> 启用资源保护</label>
              <label>系统 CPU 占用阈值（%）<input type="number" name="cpu_threshold_percent" min="1" max="100" step="1" value="${esc(face.cpu_threshold_percent)}"></label>
              <label>系统内存占用阈值（%）<input type="number" name="memory_threshold_percent" min="1" max="100" step="1" value="${esc(face.memory_threshold_percent)}"></label>
              <label>最少可用内存（MB）<input type="number" name="min_free_memory_mb" min="0" step="32" value="${esc(face.min_free_memory_mb)}"></label>
              <label>暂停后重试间隔（秒）<input type="number" name="guard_resume_seconds" min="1" max="3600" value="${esc(face.guard_resume_seconds)}"></label>
            </div>
          </details>
        </form>
        <div class="face-download-box" id="face-download-box">
          <div class="form-row">
            <button class="btn small primary" type="button" id="face-download-btn">下载模型</button>
            <span id="face-download-state" class="small muted"></span>
          </div>
          <div class="progress" style="margin-top:8px"><div class="progress-bar" id="face-download-bar" style="width:0%"></div></div>
          <div class="small muted" id="face-download-detail"></div>
          <div class="small muted" style="margin-top:6px">点击“下载模型”会先保存上方人脸设置，再开始下载；下载中会显示进度、速度和当前文件。</div>
        </div>
        <div class="hint">资源保护同时检查整机 CPU、内存占用和可用内存；超限时人脸后台会暂停并在资源恢复后继续。人脸识别只在后台单线程执行，不会阻塞其他分析任务；开启“仅对已人脸识别照片打分”后，分析任务会等待对应照片识别完成。</div>
      </div>

      <div class="card">
        <div class="card-head"><h3>打分规则参数</h3><div class="form-row"><button class="btn small" type="button" id="scoring-fill-defaults">填入默认</button><button class="btn small primary" type="button" id="scoring-save">保存</button></div></div>
        <form id="form-scoring" class="settings-grid">
          <label>异地加分（离开常驻地半径后加到 memory_score）<input type="number" name="travel_bonus" min="0" max="50" step="0.1" value="${esc(scoring.travel_bonus)}"></label>
          <label>常驻地纬度 HOME_LAT<input type="number" name="home_lat" step="0.000001" min="-90" max="90" value="${esc(scoring.home_lat)}"></label>
          <label>常驻地经度 HOME_LON<input type="number" name="home_lon" step="0.000001" min="-180" max="180" value="${esc(scoring.home_lon)}"></label>
          <label>常驻地半径（公里）<input type="number" name="home_radius_km" step="0.1" min="0" max="20000" value="${esc(scoring.home_radius_km)}"></label>
          <label>城市匹配最大距离（公里）<input type="number" name="city_max_distance_km" step="1" min="1" max="5000" value="${esc(scoring.city_max_distance_km)}"></label>
          <label>城市网格大小（度）<input type="number" name="city_grid_deg" step="0.05" min="0.05" max="30" value="${esc(scoring.city_grid_deg)}"></label>
        </form>
        <div class="hint">评分 0-100 的区间、人物/宠物/旅行加分等规则在“打分标准”提示词中调整；这里控制落库前的 GPS 后处理。</div>
      </div>

      <div class="card">
        <div class="card-head"><h3>扫描设置</h3><div class="form-row"><button class="btn small" type="button" id="scan-fill-defaults">填入默认</button><button class="btn small primary" type="button" id="scan-save">保存</button></div></div>
        <form id="form-scan" class="settings-grid">
          <label class="span-2">支持的扩展名（逗号分隔）<input name="extensions" value="${esc((scan.extensions || []).join(', '))}"></label>
          <label>排除关键字（逗号分隔，路径包含则跳过）<input name="exclude_patterns" value="${esc((scan.exclude_patterns || []).join(', '))}"></label>
          <label class="check"><input type="checkbox" name="skip_screenshots" ${scan.skip_screenshots ? 'checked' : ''}> 默认跳过路径含 screenshot 的图片</label>
          <label class="check"><input type="checkbox" name="recursive" ${scan.recursive ? 'checked' : ''}> 默认递归扫描子目录</label>
          <label class="check"><input type="checkbox" name="cleanup_deleted" ${scan.cleanup_deleted ? 'checked' : ''}> 扫描时清理磁盘上已删除的照片记录</label>
        </form>
        <div class="hint">扫描设置对新建相册的默认值生效；已有相册的“递归 / 跳过截图 / 自定义扩展名”在相册编辑中单独设置。</div>
      </div>`;

    const formScoring = document.getElementById('form-scoring');
    const formScan = document.getElementById('form-scan');
    const formFace = document.getElementById('form-face');

    document.getElementById('scoring-save').addEventListener('click', async () => {
      try { await saveSection('scoring', collectBySpec(formScoring, SETTING_SPECS.scoring)); } catch (e) { toast(e.message, 'err'); }
    });
    document.getElementById('scoring-fill-defaults').addEventListener('click', () => {
      fillBySpec(formScoring, 'scoring', SETTING_SPECS.scoring, state.defaults.scoring);
      toast('已填入默认打分参数（点击“保存”生效）');
    });
    document.getElementById('scan-save').addEventListener('click', async () => {
      try { await saveSection('scan', collectBySpec(formScan, SETTING_SPECS.scan)); } catch (e) { toast(e.message, 'err'); }
    });
    document.getElementById('scan-fill-defaults').addEventListener('click', () => {
      fillBySpec(formScan, 'scan', SETTING_SPECS.scan, state.defaults.scan);
      toast('已填入默认扫描设置（点击“保存”生效）');
    });
    document.getElementById('face-save').addEventListener('click', async () => {
      try { await saveSection('face', collectBySpec(formFace, SETTING_SPECS.face)); } catch (e) { toast(e.message, 'err'); }
    });
    document.getElementById('face-fill-defaults').addEventListener('click', () => {
      fillBySpec(formFace, 'face', SETTING_SPECS.face, state.defaults.face);
      toast('已填入默认人脸设置（点击“保存”生效）');
    });
    document.getElementById('face-download-btn').addEventListener('click', async (e) => {
      const btn = e.currentTarget;
      btn.disabled = true;
      btn.textContent = '保存中…';
      try {
        await saveSection('face', collectBySpec(formFace, SETTING_SPECS.face));
        const r = await api('/api/faces/model/download', { method: 'POST' });
        state.faceModelStatus = r;
        renderFaceDownloadBox(r);
        if (faceDownloadActive(r.download)) ensureFaceDownloadPolling();
        else if (r.installed) toast('当前模型已下载，无需重复下载');
        else toast('已开始下载人脸模型');
      } catch (err) {
        toast(err.message, 'err');
        try { await refreshFaceDownloadStatus(); } catch (e2) { /* ignore */ }
      }
    });
    renderFaceDownloadBox(md);
    if (faceDownloadActive(md && md.download)) ensureFaceDownloadPolling();
    $$('textarea[data-counter]').forEach((ta) => ta.addEventListener('input', updateCounters));
    updateCounters();
  } catch (e) {
    contentEl().innerHTML = `<div class="alert err">${esc(e.message)}</div>`;
  }
}

actions['prompt-edit'] = (el) => openPromptEditor(el.dataset.kind);
actions['analysis-edit'] = () => openAnalysisEditor();

/* =========================================================================
 * 任务与调度
 * ========================================================================= */

async function renderTasks() {
  clearTimers();
  contentEl().innerHTML = '<div class="loading">加载任务…</div>';
  try {
    const [jd, ad, sd, fd, frm] = await Promise.all([
      api('/api/jobs'), api('/api/albums'), api('/api/settings'),
      api('/api/faces/status'), api('/api/inkframe/status'),
    ]);
    state.albums = ad.albums;
    state.settings = sd.settings;
    const jobs = jd.jobs;
    const settings = sd.settings;
    const albums = ad.albums;
    const faceTask = fd.face;
    const frameTask = frm;
    const albumChecks = albums.length
      ? albums.map((a) => `<label class="check"><input type="checkbox" class="job-album" value="${a.id}" ${a.enabled ? 'checked' : ''}> ${esc(a.name)}${a.enabled ? '' : ' <span class="badge">已停用</span>'}</label>`).join('')
      : '<span class="muted small">暂无相册，请先到“相册”页添加。</span>';
    const active = jobs.some((j) => ['queued', 'running'].includes(j.status));

    contentEl().innerHTML = `
      <div class="card">
        <div class="card-head"><h3>开始分析</h3></div>
        <form id="job-start-form">
          <div class="form-grid">
            <label>分析类型
              <select name="kind">
                <option value="incremental">增量分析（新照片 / 变更 / 重试失败）</option>
                <option value="full">全量分析（重新分析全部照片）</option>
              </select>
            </label>
            <label>并发线程（留空用“分析参数”默认：${esc(String(settings.analysis.concurrency))}）<input type="number" name="concurrency" min="1" max="32" placeholder="默认 ${esc(String(settings.analysis.concurrency))}"></label>
            <label>本次最多处理张数（0=不限；留空用默认：${esc(String(settings.analysis.batch_limit))}）<input type="number" name="batch_limit" min="0" placeholder="默认 ${esc(String(settings.analysis.batch_limit))}"></label>
            <div class="wide">
              <div class="small muted" style="margin-bottom:5px">选择相册（不勾选则处理全部启用相册）</div>
              <div class="form-row">${albumChecks}</div>
            </div>
            <div class="form-actions"><button class="btn primary" type="submit">加入分析队列</button></div>
          </div>
        </form>
        <div class="hint">照片分析任务按队列顺序执行，只有分析任务使用队列序号（任务 1、2、3……，前面的完成后自动补位）；人脸识别和电子相框选片是独立后台任务，可与分析同时进行。分析开始时会自动扫描相册目录，同步新增、变更、删除的照片记录。</div>
      </div>

      <div class="card">
        <div class="card-head"><h3>任务队列（全部类型）</h3><button class="btn small" data-action="tasks-refresh">刷新</button></div>
        <div id="jobs-live">${renderAllTasks(jobs, faceTask, frameTask)}</div>
      </div>

      <div class="card">
        <div class="card-head"><h3>自动化调度</h3></div>
        <form id="schedule-form" class="form-grid">
          <label class="check"><input type="checkbox" name="incremental_enabled" ${settings.schedule.incremental_enabled ? 'checked' : ''}> 启用定时增量分析</label>
          <label>增量周期（分钟）<input type="number" name="incremental_interval_minutes" min="1" value="${esc(String(settings.schedule.incremental_interval_minutes))}"></label>
          <label class="check"><input type="checkbox" name="daily_full_enabled" ${settings.schedule.daily_full_enabled ? 'checked' : ''}> 启用每日全量分析</label>
          <label>每日全量时间（HH:MM）<input type="time" name="daily_full_time" value="${esc(String(settings.schedule.daily_full_time))}"></label>
          <div class="form-actions"><button class="btn primary" type="submit">保存调度</button><button class="btn" type="button" id="schedule-run-now">立即执行增量</button></div>
        </form>
        <div class="hint">上次增量：${fmtDate(settings.schedule.last_incremental_at)} · 上次每日全量日期：${esc(settings.schedule.last_daily_full_date || '—')} · 调度器每 30 秒检查一次；有任务在运行时不会重复入队。</div>
      </div>

      <div class="card">
        <div class="card-head"><h3>历史任务</h3></div>
        <div id="jobs-history">${jobsTableHtml(jobs)}</div>
      </div>`;

    const jobForm = document.getElementById('job-start-form');
    jobForm.addEventListener('submit', async (e) => {
      e.preventDefault();
      const kind = fv(jobForm, 'kind');
      const albumIds = $$('.job-album:checked', jobForm).map((el) => Number(el.value));
      const options = {};
      if (fv(jobForm, 'concurrency')) options.concurrency = Number(fv(jobForm, 'concurrency'));
      if (fv(jobForm, 'batch_limit') !== '') options.batch_limit = Number(fv(jobForm, 'batch_limit'));
      if (kind === 'full') {
        const ok = await confirmDialog('全量分析会重新分析所选相册（未选则全部启用相册）的所有照片，耗时与 API 费用取决于照片数量。确认继续？', {
          title: '确认全量分析', okText: '开始全量分析', danger: true,
        });
        if (!ok) return;
      }
      try {
        await startJob(kind, albumIds, options);
        renderTasks();
      } catch (err) { toast(err.message, 'err'); }
    });

    const schedForm = document.getElementById('schedule-form');
    schedForm.addEventListener('submit', async (e) => {
      e.preventDefault();
      try {
        await saveSection('schedule', {
          incremental_enabled: fb(schedForm, 'incremental_enabled'),
          incremental_interval_minutes: Number(fv(schedForm, 'incremental_interval_minutes')),
          daily_full_enabled: fb(schedForm, 'daily_full_enabled'),
          daily_full_time: fv(schedForm, 'daily_full_time'),
        });
        renderTasks();
      } catch (err) { toast(err.message, 'err'); }
    });

    document.getElementById('schedule-run-now').addEventListener('click', async () => {
      try {
        await startJob('incremental', [], {});
        renderTasks();
      } catch (err) { toast(err.message, 'err'); }
    });

    const faceBusy = faceTask && faceTask.state !== 'disabled' && (
      faceTask.state === 'processing' || faceTask.state === 'paused' || faceTask.state === 'loading' ||
      Number(faceTask.progress && faceTask.progress.pending || 0) + Number(faceTask.progress && faceTask.progress.processing || 0) > 0
    );
    const frameBusy = !!(frameTask && frameTask.state && frameTask.state.running);
    if (active || faceBusy || frameBusy) {
      state.pollTimer = setInterval(pollJobs, 2500);
    }
  } catch (e) {
    contentEl().innerHTML = `<div class="alert err">${esc(e.message)}</div>`;
  }
}

async function pollJobs() {
  if (state.page !== 'tasks') return;
  try {
    const [jd, fd, frm] = await Promise.all([
      api('/api/jobs'), api('/api/faces/status'), api('/api/inkframe/status'),
    ]);
    const live = document.getElementById('jobs-live');
    if (live) live.innerHTML = renderAllTasks(jd.jobs, fd.face, frm);
    const hist = document.getElementById('jobs-history');
    if (hist) hist.innerHTML = jobsTableHtml(jd.jobs);
    const face = fd.face;
    const faceBusy = face && face.state !== 'disabled' && (
      face.state === 'processing' || face.state === 'paused' || face.state === 'loading' ||
      Number(face.progress && face.progress.pending || 0) + Number(face.progress && face.progress.processing || 0) > 0
    );
    const frameBusy = !!(frm && frm.state && frm.state.running);
    const active = jd.jobs.some((j) => ['queued', 'running'].includes(j.status));
    if (!active && !faceBusy && !frameBusy) clearTimers();
  } catch (e) { /* ignore polling errors */ }
}

actions['tasks-refresh'] = () => renderTasks();

/* =========================================================================
 * 照片图库
 * ========================================================================= */

async function renderGallery() {
  contentEl().innerHTML = '<div class="loading">加载相册列表…</div>';
  try {
    const ad = await api('/api/albums');
    state.albums = ad.albums;
  } catch (e) {
    state.albums = [];
  }
  const albums = state.albums || [];
  const types = ['人物', '孩子', '猫咪', '家庭', '旅行', '风景', '美食', '宠物', '日常', '文档', '杂物', '其他'];
  contentEl().innerHTML = `
    <div class="card">
      <div class="card-head"><h3>筛选</h3><span class="result-count" id="gallery-count"></span></div>
      <form id="gallery-filter" class="filter-bar">
        <div class="filter-grid">
          <label>相册<select name="album_id"><option value="">全部相册</option>${albums.map((a) => `<option value="${a.id}">${esc(a.name)}</option>`).join('')}</select></label>
          <label>状态<select name="status"><option value="">全部状态</option><option value="analyzed">已分析</option><option value="pending">待分析</option><option value="failed">失败</option><option value="duplicate">重复副本</option></select></label>
          <label>人脸<select name="face_status"><option value="">不限</option><option value="pending">待识别</option><option value="processing">识别中</option><option value="done">已识别</option><option value="failed">识别失败</option></select></label>
          <label>相框展示<select name="displayed"><option value="">不限</option><option value="no">未展示</option><option value="yes">已展示</option></select></label>
          <label>去重状态<select name="dedupe"><option value="">不限</option><option value="normal">正常</option><option value="burst">连拍组</option><option value="duplicate">重复副本</option></select></label>
          <label>回忆分 ≥<input type="number" name="min_memory" min="0" max="100" step="0.1" placeholder="0"></label>
          <label>美观分 ≥<input type="number" name="min_beauty" min="0" max="100" step="0.1" placeholder="0"></label>
          <label>一句话文案<select name="has_side"><option value="">不限</option><option value="yes">已有</option><option value="no">没有</option></select></label>
          <label>GPS<select name="has_gps"><option value="">不限</option><option value="yes">有 GPS</option><option value="no">无 GPS</option></select></label>
          <label>类型<select name="type"><option value="">全部类型</option>${types.map((t) => `<option value="${t}">${t}</option>`).join('')}</select></label>
          <label>拍摄日期起<input type="date" name="date_from"></label>
          <label>拍摄日期止<input type="date" name="date_to"></label>
          <label>分析日期起<input type="date" name="analyzed_from"></label>
          <label>分析日期止<input type="date" name="analyzed_to"></label>
          <label>排序<select name="sort">
            <option value="analyzed_desc">最近分析</option>
            <option value="memory_desc">回忆分从高到低</option>
            <option value="memory_asc">回忆分从低到高</option>
            <option value="beauty_desc">美观分从高到低</option>
            <option value="beauty_asc">美观分从低到高</option>
            <option value="date_desc">拍摄日期从新到旧</option>
            <option value="date_asc">拍摄日期从旧到新</option>
            <option value="filename_asc">文件名</option>
          </select></label>
          <label class="filter-wide">搜索<input type="search" name="search" placeholder="搜索描述 / 一句话 / 理由 / 类型 / 城市 / 文件名"></label>
        </div>
        <div class="filter-actions">
          <div class="form-row"><button class="btn primary" type="submit">查询</button><button class="btn" type="button" id="gallery-reset">重置</button></div>
          <div class="form-row"><button class="btn" type="button" data-action="gallery-export">导出当前筛选为 CSV</button></div>
        </div>
      </form>
    </div>
    <div id="gallery-results"><div class="loading">加载中…</div></div>`;

  const form = document.getElementById('gallery-filter');
  form.addEventListener('submit', (e) => {
    e.preventDefault();
    loadGallery(1);
  });
  form.addEventListener('change', (e) => {
    if (e.target.tagName === 'SELECT') loadGallery(1);
  });
  document.getElementById('gallery-reset').addEventListener('click', () => {
    form.reset();
    loadGallery(1);
  });
  loadGallery(1);
}

function galleryParams(page) {
  const form = document.getElementById('gallery-filter');
  const params = new URLSearchParams();
  if (!form) return params;
  for (const name of ['album_id', 'status', 'face_status', 'displayed', 'dedupe', 'min_memory', 'min_beauty', 'has_side', 'has_gps', 'type', 'date_from', 'date_to', 'analyzed_from', 'analyzed_to', 'sort', 'search']) {
    const v = fv(form, name);
    if (v) params.set(name, v);
  }
  if (page !== undefined) {
    params.set('page', String(page));
    params.set('page_size', '24');
  }
  return params;
}

async function loadGallery(page = 1) {
  const results = document.getElementById('gallery-results');
  if (!results) return;
  results.innerHTML = '<div class="loading">加载中…</div>';
  try {
    const params = galleryParams(page);
    const data = await api('/api/photos?' + params.toString());
    const cnt = document.getElementById('gallery-count');
    if (cnt) cnt.textContent = `共 ${data.total} 张`;
    if (!data.items.length) {
      results.innerHTML = '<div class="empty">没有符合条件的照片</div>';
      return;
    }
    results.innerHTML = `
      <div class="photo-grid">${data.items.map(photoCardHtml).join('')}</div>
      <div class="pagination">
        <button class="btn small" data-action="gallery-page" data-page="${data.page - 1}" ${data.page <= 1 ? 'disabled' : ''}>上一页</button>
        <span class="page-info">第 ${data.page} / ${data.pages} 页</span>
        <button class="btn small" data-action="gallery-page" data-page="${data.page + 1}" ${data.page >= data.pages ? 'disabled' : ''}>下一页</button>
      </div>`;
  } catch (e) {
    results.innerHTML = `<div class="alert err">${esc(e.message)}</div>`;
  }
}

function photoCardHtml(it) {
  const hasScore = it.memory_score !== null && it.memory_score !== undefined;
  const hasBeauty = it.beauty_score !== null && it.beauty_score !== undefined;
  const scoreHtml = `${hasScore ? `<span class="score memory">回忆 ${fmtNum(it.memory_score)}</span>` : ''}${hasBeauty ? `<span class="score beauty">美观 ${fmtNum(it.beauty_score)}</span>` : ''}`;
  const statusHtml = it.status === 'analyzed' ? '' : photoStatusBadge(it.status);
  const faceHtml = it.face_count
    ? `<span class="badge blue">人脸 ${it.face_count}</span>`
    : (it.face_status === 'failed' ? '<span class="badge err">人脸失败</span>' : '');
  const displayedHtml = it.frame_displayed ? '<span class="badge ok">相框已展示</span>' : '';
  const dupHtml = it.duplicate_of
    ? `<span class="badge warn">重复副本 #${it.duplicate_of}</span>`
    : (it.burst_group ? '<span class="badge warn">连拍组</span>' : '');
  return `<div class="photo-card" data-action="photo-open" data-id="${it.id}">
    <div class="photo-thumb">
      <img loading="lazy" src="/api/photos/${it.id}/thumbnail?w=480" alt="${esc(it.filename)}" onerror="this.style.display='none'">
      <div class="photo-score">${scoreHtml}</div>
      ${statusHtml ? `<div style="position:absolute;top:8px;right:8px">${statusHtml}</div>` : ''}
    </div>
    <div class="photo-body">
      <div class="photo-side ${it.side_caption ? '' : 'empty-side'}">${esc(it.side_caption || '暂无一句话文案')}</div>
      <div class="photo-caption">${esc(truncate(it.caption || '', 80) || '暂无描述')}</div>
      <div class="photo-meta muted small">${esc(it.album_name)} · ${esc(it.filename)}${it.exif_city ? ' · ' + esc(it.exif_city) : ''} ${faceHtml} ${displayedHtml} ${dupHtml}</div>
    </div>
  </div>`;
}

actions['gallery-page'] = (el) => loadGallery(Number(el.dataset.page));

actions['gallery-export'] = () => {
  const params = galleryParams(undefined);
  window.location.href = '/api/photos/export?' + params.toString();
};

actions['photo-open'] = (el) => openPhotoModal(Number(el.dataset.id));

function exifRow(k, v) {
  return `<div><span class="ek">${esc(k)}：</span><span class="ev">${esc(v === null || v === undefined || v === '' ? '—' : v)}</span></div>`;
}

function fi(root, name) {
  const el = root.querySelector(`[name="${name}"]`);
  return el ? el.value : '';
}

async function openPhotoModal(id) {
  let d;
  try {
    d = await api(`/api/photos/${id}`);
  } catch (e) {
    toast(e.message, 'err');
    return;
  }
  const p = d.photo;
  const faceRows = d.faces || [];
  const faceChips = faceRows.map((f) => {
    const tags = (f.person_tags || []).slice(0, 3).map((t) => `<span class="tag">${esc(t)}</span>`).join('');
    if (f.person_id) {
      return `<span class="face-chip" data-action="person-open" data-id="${f.person_id}" title="打开人物"><img src="/api/faces/${f.id}/thumb" alt=""><span>${esc(f.person_name || `未命名人物 #${f.person_id}`)}</span>${tags}</span>`;
    }
    return `<span class="face-chip unassigned"><img src="/api/faces/${f.id}/thumb" alt=""><span>未分组</span></span>`;
  }).join('');
  const html = `<div class="detail-layout">
    <div class="detail-image"><img src="/api/photos/${p.id}/image" alt="${esc(p.filename)}"></div>
    <div class="detail-form">
      <div class="row-title">${photoStatusBadge(p.status)} ${p.frame_displayed ? '<span class="badge ok">相框已展示</span>' : '<span class="badge">相框未展示</span>'} ${p.duplicate_of ? `<span class="badge warn">与照片 #${p.duplicate_of} 完全相同</span>` : ''} ${p.burst_group ? `<span class="badge warn">连拍组 ${esc(p.burst_group)}</span>` : ''} <span class="muted small">#${p.id} · ${esc(p.album_name)}</span></div>
      <div class="path mono">${esc(p.path)}</div>
      <div class="field-row">
        <label>回忆分 memory_score<input type="number" name="memory_score" step="0.1" min="0" max="100" value="${p.memory_score ?? ''}"></label>
        <label>美观分 beauty_score<input type="number" name="beauty_score" step="0.1" min="0" max="100" value="${p.beauty_score ?? ''}"></label>
      </div>
      <label>类型<input name="type" value="${esc(p.type || '')}"></label>
      <label>一句话文案<textarea name="side_caption" rows="2">${esc(p.side_caption || '')}</textarea></label>
      <label>画面描述 caption<textarea name="caption" rows="4">${esc(p.caption || '')}</textarea></label>
      <label>理由 reason<textarea name="reason" rows="2">${esc(p.reason || '')}</textarea></label>
      <div class="form-row">
        <button class="btn primary" id="photo-save">保存修改</button>
        <button class="btn" id="photo-reanalyze">重新分析</button>
        <button class="btn danger" id="photo-delete">删除记录</button>
      </div>
      <div class="face-section">
        <h4>人脸 ${faceStatusBadge(p.face_status)} <button class="btn small" id="photo-face-redetect">重新识别人脸</button></h4>
        ${faceRows.length ? `<div class="face-chip-row">${faceChips}</div>` : '<div class="small muted">未检测到人脸；可点击“重新识别人脸”让后台重试。</div>'}
        ${p.face_error ? `<div class="small muted" style="margin-top:6px">最近人脸错误：${esc(p.face_error)}</div>` : ''}
      </div>
      <div class="small muted">分析模型：${esc(p.model_used || '—')} · 旁白模型：${esc(p.side_model_used || '—')} · 分析时间：${fmtDate(p.analyzed_at)}${p.edited_at ? ' · 手工修改：' + fmtDate(p.edited_at) : ''}${p.cost_seconds !== null && p.cost_seconds !== undefined ? ' · 耗时 ' + fmtNum(p.cost_seconds, 2) + 's' : ''}</div>
      ${p.error ? `<div class="alert err">${esc(p.error)}</div>` : ''}
      <div class="exif-grid">
        ${exifRow('拍摄时间', p.exif_datetime)}
        ${exifRow('拍摄日期', p.exif_date)}
        ${exifRow('相机', [p.exif_make, p.exif_model].filter(Boolean).join(' '))}
        ${exifRow('ISO', p.exif_iso)}
        ${exifRow('曝光时间', p.exif_exposure_time)}
        ${exifRow('光圈', p.exif_f_number)}
        ${exifRow('焦距', p.exif_focal_length)}
        ${exifRow('尺寸', p.width ? `${p.width}×${p.height}` : '')}
        ${exifRow('方向', p.orientation)}
        ${exifRow('GPS', p.exif_gps_lat !== null && p.exif_gps_lat !== undefined ? `${p.exif_gps_lat}, ${p.exif_gps_lon}${p.exif_gps_alt !== null && p.exif_gps_alt !== undefined ? ' · 海拔 ' + p.exif_gps_alt : ''}` : '')}
        ${exifRow('城市', p.exif_city)}
        ${exifRow('文件大小', fmtBytes(p.file_size))}
      </div>
      <details><summary>EXIF 原始 JSON</summary><pre class="json-pre">${esc(JSON.stringify(p.exif_json || {}, null, 2))}</pre></details>
      <details><summary>模型原始返回 JSON</summary><pre class="json-pre">${esc(JSON.stringify(p.raw_json || {}, null, 2))}</pre></details>
    </div>
  </div>`;

  openModal(`照片详情 · ${p.filename}`, html, {
    size: 'wide',
    onMount: (overlay) => {
      overlay.querySelector('#photo-save').addEventListener('click', async () => {
        const ms = fi(overlay, 'memory_score');
        const bs = fi(overlay, 'beauty_score');
        const body = {
          caption: fi(overlay, 'caption'),
          side_caption: fi(overlay, 'side_caption'),
          reason: fi(overlay, 'reason'),
          type: fi(overlay, 'type'),
          memory_score: ms === '' ? null : Number(ms),
          beauty_score: bs === '' ? null : Number(bs),
        };
        try {
          await api(`/api/photos/${id}`, { method: 'PATCH', body });
          toast('已保存修改');
          closeModal();
          loadGallery();
        } catch (e) { toast(e.message, 'err'); }
      });
      overlay.querySelector('#photo-face-redetect').addEventListener('click', async () => {
        const ok = await confirmDialog('重新检测这张照片的人脸？会清除这张照片当前的人脸归属（人物姓名、标签、关系不会删除），识别在后台进行。', {
          title: '重新识别人脸', okText: '重新识别', danger: false,
        });
        if (!ok) return;
        try {
          await api(`/api/photos/${id}/face`, { method: 'POST' });
          toast('已加入人脸识别队列');
          closeModal();
          loadGallery();
        } catch (e) { toast(e.message, 'err'); }
      });
      overlay.querySelector('#photo-reanalyze').addEventListener('click', async () => {
        const ok = await confirmDialog('重新分析这张照片？会调用模型并覆盖当前的描述、评分与文案。', {
          title: '重新分析', okText: '重新分析', danger: false,
        });
        if (!ok) return;
        try {
          const decision = await aiWindowDecision();
          if (!decision.proceed) return;
          const r = await api(`/api/photos/${id}/analyze`, { method: 'POST', body: { allow_outside_window: decision.allow } });
          toast('分析任务已加入队列');
          closeModal();
        } catch (e) { toast(e.message, 'err'); }
      });
      overlay.querySelector('#photo-delete').addEventListener('click', async () => {
        const ok = await confirmDialog('删除这张照片的分析记录？原图文件不会被删除。', {
          title: '删除记录', okText: '删除', danger: true,
        });
        if (!ok) return;
        try {
          await api(`/api/photos/${id}`, { method: 'DELETE' });
          toast('记录已删除');
          closeModal();
          loadGallery();
        } catch (e) { toast(e.message, 'err'); }
      });
    },
  });
}

/* =========================================================================
 * 人脸管理
 * ========================================================================= */

function personLabel(p) {
  if (p && p.name) return p.name;
  return `未命名人物${p && p.id ? ' #' + p.id : ''}`;
}

function personCardHtml(p) {
  const cover = p.cover_face_id
    ? `<img src="/api/faces/${p.cover_face_id}/thumb" alt="" loading="lazy" onerror="this.style.display='none'">`
    : '';
  const tags = (p.tags || []).slice(0, 4).map((t) => `<span class="tag">${esc(t)}</span>`).join('');
  return `<div class="person-card" data-action="person-open" data-id="${p.id}">
    <div class="person-cover">${cover || '<span>?</span>'}</div>
    <div class="person-info">
      <div class="person-name">${esc(personLabel(p))}</div>
      ${tags ? `<div class="tag-list">${tags}</div>` : ''}
      <div class="person-meta">${p.face_count || 0} 张人脸 · ${p.relation_count || 0} 个关系</div>
    </div>
  </div>`;
}

function unassignedFaceTileHtml(f) {
  return `<div class="face-tile">
    <label class="face-check"><input type="checkbox" value="${f.id}"></label>
    <img class="face-thumb" loading="lazy" src="/api/faces/${f.id}/thumb" alt="${esc(f.filename || '')}" data-action="photo-open" data-id="${f.photo_id}">
    <div class="face-tile-meta">${esc(f.filename || `#${f.photo_id}`)}</div>
  </div>`;
}

function selectedUnassignedFaceIds() {
  return $$('.face-check input:checked').map((el) => Number(el.value)).filter((n) => Number.isFinite(n));
}

async function renderFaces(silent = false) {
  clearTimers();
  if (!silent) contentEl().innerHTML = '<div class="loading">加载人脸数据…</div>';
  try {
    const [fsd, pd, ufd] = await Promise.all([
      api('/api/faces/status'),
      api('/api/persons?limit=1000'),
      api('/api/faces?limit=120'),
    ]);
    state.faceStatus = fsd.face || {};
    state.faceSettings = fsd.settings || {};
    state.persons = pd.persons || [];
    state.unassignedFaces = ufd.faces || [];
    state.unassignedTotal = ufd.total || 0;
    const f = state.faceStatus;
    const c = f.counts || {};
    const fs = state.faceSettings;
    const enabled = !!fs.enabled;
    const smallGroupSize = Math.max(1, Number(fs.small_group_size || 3));
    const byFaceCount = (a, b) => Number(b.face_count || 0) - Number(a.face_count || 0) || Number(a.id) - Number(b.id);
    const namedPersons = state.persons.filter((p) => String(p.name || '').trim()).sort(byFaceCount);
    const unnamedPersons = state.persons.filter((p) => !String(p.name || '').trim()).sort(byFaceCount);
    const largeUnnamed = unnamedPersons.filter((p) => Number(p.face_count || 0) >= smallGroupSize);
    const smallUnnamed = unnamedPersons.filter((p) => Number(p.face_count || 0) < smallGroupSize);
    const smallFaces = smallUnnamed.reduce((sum, p) => sum + Number(p.face_count || 0), 0);
    const stateMap = {
      disabled: '未启用', idle: '空闲', loading: '下载/加载模型…', processing: '识别中',
      paused: '已暂停（资源保护）', error: '出错',
    };
    const stateLabel = !enabled ? '未启用' : (stateMap[f.state] || f.state || '未知');
    const progressPct = c.photos ? Math.min(100, Math.round(((c.face_done || 0) / c.photos) * 100)) : 0;
    const res = f.resource || {};
    contentEl().innerHTML = `
      <div class="card face-status-panel">
        <div class="card-head"><h3>本地人脸识别</h3><div class="form-row">
          <button class="btn small" data-action="faces-refresh">刷新</button>
          <a class="btn small" href="#/prompts">识别设置</a>
        </div></div>
        ${!enabled ? '<div class="alert warn">人脸识别未启用。到“打分与文案 → 本地人脸识别”开启后，后台会以低资源模式自动识别；本页仍可查看已有数据或执行聚合/重新匹配。</div>' : ''}
        ${enabled && f.state === 'paused' ? `<div class="alert warn">已自动暂停：${esc(f.guard_reason || '系统资源占用超过阈值')}。资源恢复后会自动继续。</div>` : ''}
        ${enabled && f.state === 'error' ? `<div class="alert err">人脸模型/任务出错：${esc(f.last_error || '未知错误')}</div>` : ''}
        ${f.current_photo
          ? `<div class="hint">当前处理：${esc(f.current_photo.filename || ('#' + f.current_photo.id))} · 状态：${esc(stateLabel)}</div>`
          : `<div class="hint">后台状态：${esc(stateLabel)}${f.engine_loaded ? ' · 模型已加载' : (enabled ? ' · 模型未加载（有任务时自动加载）' : '')}${f.engine === 'mock' ? ' · 测试引擎' : ''}</div>`}
        <div class="progress"><div class="progress-bar" style="width:${progressPct}%"></div></div>
        <div class="face-stats">
          <div class="face-stat"><div class="k">照片</div><div class="v">${c.photos || 0}</div></div>
          <div class="face-stat"><div class="k">已识别照片</div><div class="v green">${c.face_done || 0}</div></div>
          <div class="face-stat"><div class="k">待识别</div><div class="v blue">${c.face_pending || 0}</div></div>
          <div class="face-stat"><div class="k">识别失败</div><div class="v red">${c.face_failed || 0}</div></div>
          <div class="face-stat"><div class="k">人物</div><div class="v accent">${c.persons || 0}</div></div>
          <div class="face-stat"><div class="k">人脸 / 未分组</div><div class="v">${c.faces || 0} / ${c.unassigned_faces || 0}</div></div>
        </div>
        <div class="face-actions">
          <button class="btn small primary" data-action="faces-redetect-open">重新识别人脸</button>
          <button class="btn small" data-action="faces-rematch">重新匹配</button>
          <button class="btn small" data-action="faces-cluster">自动聚合</button>
          <span class="face-mini-hint">${res.cpu_percent !== undefined ? `最近采样：CPU ${res.cpu_percent}% · 内存 ${res.memory_percent}% · 可用 ${fmtBytes((res.available_mb || 0) * 1048576)}` : ''}${fs.resource_guard_enabled ? ` · 保护阈值 ${fs.cpu_threshold_percent}% / ${fs.memory_threshold_percent}%` : ' · 资源保护已关闭'}</span>
        </div>
      </div>
      <div class="face-layout">
        <div class="card">
          <div class="card-head"><h3>人物 <span class="muted small">${namedPersons.length} 已命名 · ${unnamedPersons.length} 未命名</span></h3></div>
          <div class="face-actions"><span class="face-mini-hint">点击人物查看/编辑姓名、标签、关系和人脸；未命名人物按人脸数从多到少排列；“自动聚合”会匹配或新建未命名人物。</span></div>
          ${namedPersons.length ? `<div class="person-grid">${namedPersons.map(personCardHtml).join('')}</div>` : '<div class="empty">还没有已命名人物。展开未命名人物，补充姓名或标签。</div>'}
          ${largeUnnamed.length ? `
            <div style="margin-top:16px">
              <div class="card-head"><h3>未命名人物 <span class="muted small">${largeUnnamed.length}</span></h3></div>
              <div class="person-grid">${largeUnnamed.map(personCardHtml).join('')}</div>
            </div>` : ''}
          ${smallUnnamed.length ? `
            <details class="small-face-group" style="margin-top:16px">
              <summary><b>人脸少于 ${smallGroupSize} 张</b> <span class="muted small">${smallUnnamed.length} 个未命名人物 · ${smallFaces} 张人脸 · 已自动聚合，展开后可命名/合并</span></summary>
              <div class="person-grid" style="margin-top:10px">${smallUnnamed.map(personCardHtml).join('')}</div>
            </details>` : ''}
          ${!namedPersons.length && !unnamedPersons.length ? '<div class="empty">还没有人物。识别出人脸后，后台会自动聚合未分组人脸；也可以手动点击“自动聚合”。</div>' : ''}
        </div>
        <div class="card">
          <div class="card-head"><h3>未分组人脸 <span class="muted small">${state.unassignedTotal}</span></h3></div>
          ${state.unassignedFaces.length ? `
            <div class="face-actions">
              <label class="face-select-all"><input type="checkbox" id="faces-select-all"> 全选</label>
              <button class="btn small" data-action="faces-new-person">合并为新人物</button>
              <button class="btn small" data-action="faces-assign-person">指定到人物</button>
            </div>
            <div class="face-grid">${state.unassignedFaces.map(unassignedFaceTileHtml).join('')}</div>
            ${state.unassignedTotal > state.unassignedFaces.length ? `<div class="hint">仅显示前 ${state.unassignedFaces.length} 张，共 ${state.unassignedTotal} 张。</div>` : ''}
          ` : '<div class="empty">没有未分组的人脸</div>'}
        </div>
      </div>`;
    const selectAll = document.getElementById('faces-select-all');
    if (selectAll) selectAll.addEventListener('change', () => {
      $$('.face-check input').forEach((el) => { el.checked = selectAll.checked; });
    });
    if (enabled && (['loading', 'processing', 'paused'].includes(f.state) || (c.face_pending || 0) > 0)) {
      state.pollTimer = setInterval(() => {
        if (state.page !== 'faces') return;
        if ((document.getElementById('modal-root') || {}).children?.length) return;
        if (document.querySelectorAll('.face-check input:checked').length) return;
        renderFaces(true);
      }, 5000);
    }
  } catch (e) {
    contentEl().innerHTML = `<div class="alert err">${esc(e.message)}</div>`;
  }
}

actions['faces-refresh'] = () => renderFaces();

actions['faces-cluster'] = async () => {
  const ok = await confirmDialog('将未分组人脸先匹配到现有人物，再把剩余相似人脸聚合为新人物。确认继续？', { title: '自动聚合', okText: '开始聚合' });
  if (!ok) return;
  try {
    const r = await api('/api/faces/cluster', { method: 'POST', body: {} });
    const res = r.result || {};
    toast(`匹配已有 ${res.matched || 0} 张，新建 ${res.created_persons || 0} 个人物，聚入 ${res.faces || 0} 张`);
    renderFaces();
  } catch (e) { toast(e.message, 'err'); }
};

actions['faces-rematch'] = async () => {
  try {
    const r = await api('/api/faces/rematch', { method: 'POST', body: {} });
    toast(`已重新匹配 ${r.matched || 0} 张未分组人脸`);
    renderFaces();
  } catch (e) { toast(e.message, 'err'); }
};

function openFaceRedetectModal() {
  const html = `<form id="face-redetect-form" class="form-grid">
    <div class="wide small muted">重新识别会删除照片当前的人脸记录后重新检测；人物姓名、标签、关系会保留，但需要重新聚合。人脸识别未启用时只会重置状态。</div>
    <label class="wide"><select name="scope">
      <option value="failed">只重新识别失败的照片</option>
      <option value="all">重新识别全部照片（清空现有人脸分组，慎重）</option>
    </select></label>
    <div class="form-actions"><button class="btn" type="button" data-modal-close>取消</button><button class="btn primary" type="submit">开始重新识别</button></div>
  </form>`;
  openModal('重新识别人脸', html, {
    onMount: (overlay) => {
      const form = overlay.querySelector('#face-redetect-form');
      form.addEventListener('submit', async (e) => {
        e.preventDefault();
        const scope = fv(form, 'scope');
        if (scope === 'all') {
          const ok = await confirmDialog('重新识别全部照片会清空当前所有人脸记录与分组（人物姓名/标签/关系保留），之后需要重新聚合。确认继续？', {
            title: '重新识别全部照片', okText: '继续', danger: true,
          });
          if (!ok) return;
        }
        try {
          const r = await api('/api/faces/redetect', { method: 'POST', body: { scope } });
          toast(`已重置 ${r.reset || 0} 张照片，等待后台识别`);
          closeModal();
          renderFaces();
        } catch (err) { toast(err.message, 'err'); }
      });
    },
  });
}
actions['faces-redetect-open'] = () => openFaceRedetectModal();

function faceNewPersonModal() {
  const ids = selectedUnassignedFaceIds();
  if (!ids.length) { toast('请先勾选未分组人脸', 'err'); return; }
  const html = `<form id="face-new-person-form" class="form-grid">
    <div class="wide small muted">已选择 ${ids.length} 张人脸</div>
    <label>姓名（可选，之后也能改）<input name="name" placeholder="例如：小雨"></label>
    <label>标签（逗号分隔）<input name="tags" placeholder="例如：宝宝, 女儿"></label>
    <div class="form-actions"><button class="btn" type="button" data-modal-close>取消</button><button class="btn primary" type="submit">创建人物</button></div>
  </form>`;
  openModal('合并为新人物', html, {
    onMount: (overlay) => {
      const form = overlay.querySelector('#face-new-person-form');
      form.addEventListener('submit', async (e) => {
        e.preventDefault();
        try {
          await api('/api/persons', { method: 'POST', body: {
            face_ids: ids, name: fv(form, 'name').trim(), tags: parseTags(fv(form, 'tags')),
          } });
          toast('已创建人物');
          closeModal();
          renderFaces();
        } catch (err) { toast(err.message, 'err'); }
      });
    },
  });
}
actions['faces-new-person'] = () => faceNewPersonModal();

function faceAssignPersonModal() {
  const ids = selectedUnassignedFaceIds();
  if (!ids.length) { toast('请先勾选未分组人脸', 'err'); return; }
  if (!state.persons.length) { toast('还没有人物，请先创建人物', 'err'); return; }
  const options = state.persons.map((p) => `<option value="${p.id}">${esc(personLabel(p))}（${p.face_count || 0} 张脸）</option>`).join('');
  const html = `<form id="face-assign-form" class="form-grid">
    <div class="wide small muted">已选择 ${ids.length} 张人脸</div>
    <label class="wide">指定到人物<select name="person_id">${options}</select></label>
    <div class="form-actions"><button class="btn" type="button" data-modal-close>取消</button><button class="btn primary" type="submit">指定</button></div>
  </form>`;
  openModal('指定到人物', html, {
    onMount: (overlay) => {
      const form = overlay.querySelector('#face-assign-form');
      form.addEventListener('submit', async (e) => {
        e.preventDefault();
        try {
          await api('/api/faces/assign', { method: 'POST', body: { face_ids: ids, person_id: Number(fv(form, 'person_id')) } });
          toast('已指定人物');
          closeModal();
          renderFaces();
        } catch (err) { toast(err.message, 'err'); }
      });
    },
  });
}
actions['faces-assign-person'] = () => faceAssignPersonModal();

actions['person-open'] = (el) => openPersonModal(Number(el.dataset.id));

function personFaceTileHtml(f) {
  return `<div class="face-tile">
    <label class="face-check"><input type="checkbox" class="person-face-check" value="${f.id}"></label>
    <img class="face-thumb" loading="lazy" src="/api/faces/${f.id}/thumb" alt="" data-action="photo-open" data-id="${f.photo_id}">
    <div class="face-tile-meta"><button class="btn small" data-cover-face="${f.id}" type="button">设为封面</button></div>
  </div>`;
}

async function openPersonModal(pid) {
  let d;
  let allPersons = [];
  try {
    const [pd, ps] = await Promise.all([api(`/api/persons/${pid}`), api('/api/persons')]);
    d = pd;
    allPersons = ps.persons || [];
  } catch (e) { toast(e.message, 'err'); return; }
  const person = d.person;
  const others = allPersons.filter((p) => Number(p.id) !== Number(pid));
  const faceCount = (person.faces || []).length;
  const relations = (person.relations || []).map((r) => {
    const thisName = person.name || `未命名人物 #${person.id}`;
    const otherName = r.other_name || `未命名人物${r.other_id ? ' #' + r.other_id : ''}`;
    const text = r.direction === 'out'
      ? `${esc(thisName)} 是 ${esc(otherName)} 的 ${esc(r.relation)}`
      : `${esc(otherName)} 是 ${esc(thisName)} 的 ${esc(r.relation)}`;
    return `<div class="relation-row"><span>${text}${r.note ? ` <span class="muted small">（${esc(r.note)}）</span>` : ''}</span><button class="btn small danger relation-del" type="button" data-id="${r.id}">删除</button></div>`;
  }).join('');
  const relOptions = others.map((p) => `<option value="${p.id}">${esc(personLabel(p))}</option>`).join('');
  const mergeOptions = others.map((p) => `<option value="${p.id}">${esc(personLabel(p))}</option>`).join('');
  const cover = person.cover_face_id
    ? `<img src="/api/faces/${person.cover_face_id}/thumb" alt="" onerror="this.style.display='none'">`
    : '<span>?</span>';
  const html = `<div class="person-detail-grid">
    <div>
      <div class="person-cover-big">${cover}</div>
      <div class="small muted" style="margin-top:8px;line-height:1.7">${faceCount} 张人脸<br>人物 #${person.id}</div>
    </div>
    <form id="person-form" class="form-grid">
      <label>姓名<input name="name" value="${esc(person.name || '')}" placeholder="给人物起名"></label>
      <label>标签（逗号分隔）<input name="tags" value="${esc((person.tags || []).join(', '))}" placeholder="宝宝, 女儿"></label>
      <label class="wide">备注<input name="note" value="${esc(person.note || '')}"></label>
      <div class="form-actions"><button class="btn primary" type="submit">保存人物资料</button><button class="btn danger" id="person-delete" type="button">删除人物</button></div>
    </form>
  </div>
  <div class="face-section">
    <h4>人物关系</h4>
    ${relations || '<div class="small muted">还没有人物关系。可以在下面添加，例如“父亲”“女儿”“配偶”。</div>'}
    ${others.length ? `<form id="relation-form" class="form-grid" style="margin-top:10px">
      <label>关系对象<select name="related_person_id">${relOptions}</select></label>
      <label>关系（如 父亲 / 女儿 / 配偶）<input name="relation" placeholder="关系"></label>
      <label class="wide">备注（可选）<input name="note"></label>
      <div class="form-actions"><button class="btn small" type="submit">添加关系</button></div>
    </form>` : ''}
  </div>
  <div class="face-section">
    <h4>人脸 ${faceCount} <button class="btn small" id="person-faces-remove" type="button">移出所选人脸</button></h4>
    ${faceCount ? `<div class="face-grid">${person.faces.map(personFaceTileHtml).join('')}</div>` : '<div class="small muted">这个人物还没有人脸。</div>'}
  </div>
  ${others.length ? `<div class="face-section">
    <h4>合并人物</h4>
    <form id="merge-person-form" class="form-row">
      <span class="small muted">把当前人物合并到：</span>
      <select name="target_id" style="min-width:180px">${mergeOptions}</select>
      <button class="btn small" type="submit">合并</button>
    </form>
    <div class="hint">合并后当前人物的姓名/标签/关系会按规则合并到目标人物，当前人物会被删除。</div>
  </div>` : ''}`;
  openModal(`人物详情 · ${personLabel(person)}`, html, {
    size: 'wide',
    onMount: (overlay) => {
      const form = overlay.querySelector('#person-form');
      form.addEventListener('submit', async (e) => {
        e.preventDefault();
        try {
          await api(`/api/persons/${pid}`, { method: 'PATCH', body: {
            name: fv(form, 'name').trim(), tags: parseTags(fv(form, 'tags')), note: fv(form, 'note').trim(),
          } });
          toast('人物资料已保存');
          openPersonModal(pid);
        } catch (err) { toast(err.message, 'err'); }
      });
      overlay.querySelector('#person-delete').addEventListener('click', async () => {
        const ok = await confirmDialog('删除这个人物？其下的人脸会变成未分组，照片记录不会删除。', {
          title: '删除人物', okText: '删除', danger: true,
        });
        if (!ok) return;
        try {
          await api(`/api/persons/${pid}`, { method: 'DELETE' });
          toast('人物已删除');
          closeModal();
          renderFaces();
        } catch (err) { toast(err.message, 'err'); }
      });
      const relForm = overlay.querySelector('#relation-form');
      if (relForm) relForm.addEventListener('submit', async (e) => {
        e.preventDefault();
        try {
          await api('/api/person-relations', { method: 'POST', body: {
            person_id: pid,
            related_person_id: Number(fv(relForm, 'related_person_id')),
            relation: fv(relForm, 'relation').trim(),
            note: fv(relForm, 'note').trim(),
          } });
          toast('关系已添加');
          openPersonModal(pid);
        } catch (err) { toast(err.message, 'err'); }
      });
      overlay.querySelectorAll('.relation-del').forEach((btn) => btn.addEventListener('click', async () => {
        const ok = await confirmDialog('删除这条人物关系？', { title: '删除关系', okText: '删除', danger: true });
        if (!ok) return;
        try {
          await api(`/api/person-relations/${btn.dataset.id}`, { method: 'DELETE' });
          toast('关系已删除');
          openPersonModal(pid);
        } catch (err) { toast(err.message, 'err'); }
      }));
      overlay.querySelectorAll('[data-cover-face]').forEach((btn) => btn.addEventListener('click', async () => {
        try {
          await api(`/api/persons/${pid}`, { method: 'PATCH', body: { cover_face_id: Number(btn.dataset.coverFace) } });
          toast('封面已更新');
          openPersonModal(pid);
        } catch (err) { toast(err.message, 'err'); }
      }));
      const removeBtn = overlay.querySelector('#person-faces-remove');
      if (removeBtn) removeBtn.addEventListener('click', async () => {
        const ids = $$('.person-face-check:checked', overlay).map((el) => Number(el.value));
        if (!ids.length) { toast('请先勾选要移出的人脸', 'err'); return; }
        const ok = await confirmDialog(`把所选 ${ids.length} 张人脸移出这个人物？它们会变为未分组。`, {
          title: '移出人脸', okText: '移出', danger: true,
        });
        if (!ok) return;
        try {
          await api('/api/faces/unassign', { method: 'POST', body: { face_ids: ids } });
          toast('已移出');
          openPersonModal(pid);
        } catch (err) { toast(err.message, 'err'); }
      });
      const mergeForm = overlay.querySelector('#merge-person-form');
      if (mergeForm) mergeForm.addEventListener('submit', async (e) => {
        e.preventDefault();
        const targetId = Number(fv(mergeForm, 'target_id'));
        if (!targetId) return;
        const ok = await confirmDialog('确认把当前人物合并到所选人物？当前人物的数据会被并过去并删除。', {
          title: '合并人物', okText: '合并', danger: true,
        });
        if (!ok) return;
        try {
          await api('/api/persons/merge', { method: 'POST', body: { source_id: pid, target_id: targetId } });
          toast('人物已合并');
          closeModal();
          renderFaces();
        } catch (err) { toast(err.message, 'err'); }
      });
    },
  });
}

/* =========================================================================
 * 数据库与系统
 * ========================================================================= */

function backupCloudDetailHtml(item, local) {
  if (!item) return '<div class="empty">云端还没有数据库备份。</div>';
  const c = item.counts || {};
  const localCounts = local.counts || {};
  const disabled = !item.dump_present || state.backupData?.in_progress || state.backupData?.restoring;
  return `
    <div class="kv-grid" style="margin-top:10px">
      <div class="kv"><div class="k">云端备份</div><div class="v">PostgreSQL ${esc(item.pg_version || '—')} · InkPick ${esc(item.app_version || '—')}<br><span class="muted small">${esc(fmtDate(item.created_at))}</span></div></div>
      <div class="kv"><div class="k">本机数据库</div><div class="v">PostgreSQL ${esc(local.pg_version || '—')} · InkPick ${esc(local.app_version || '—')}<br><span class="muted small">${esc(local.database || '—')} · ${fmtBytes(local.size_bytes)}</span></div></div>
      <div class="kv"><div class="k">备份内容</div><div class="v">照片 ${Number(c.photos || 0)} · 相册 ${Number(c.albums || 0)} · 人物 ${Number(c.persons || 0)} · 人脸 ${Number(c.faces || 0)} · 设置 ${Number(c.settings || 0)}</div></div>
      <div class="kv"><div class="k">备份文件</div><div class="v">${esc(item.dump_name || 'inkpick-database.dump')} · ${fmtBytes(item.dump_size || item.remote_dump_size)}<br><span class="muted small">SHA-256 ${esc(String(item.dump_sha256 || '').slice(0, 16))}${item.dump_present ? '' : ' · 云端 dump 缺失'}</span></div></div>
    </div>
    <div class="form-row" style="margin-top:12px">
      <button class="btn small danger" data-action="backup-restore" ${disabled ? 'disabled' : ''}>恢复此备份</button>
      <span class="small muted">恢复会用云端备份覆盖当前数据库（包括设置、照片记录、人物、任务和审核记录）。</span>
    </div>`;
}

function updateBackupCloudDetail() {
  const sel = document.getElementById('backup-select');
  const box = document.getElementById('backup-cloud-detail');
  if (!box || !state.backupData) return;
  const items = state.backupData.cloud?.items || [];
  const idx = sel ? Math.max(0, Number(sel.value || 0)) : 0;
  box.innerHTML = backupCloudDetailHtml(items[idx], state.backupData.local || {});
}

async function renderDatabase() {
  clearTimers();
  contentEl().innerHTML = '<div class="loading">检测数据库…</div>';
  try {
    const [dd, sd, bd] = await Promise.all([
      api('/api/db/status'), api('/api/system'), api('/api/database/backups'),
    ]);
    state.backupData = bd;
    const db = dd.db;
    const sys = sd;
    updateDbBadge(db);
    const c = db.counts || {};
    const tables = db.tables || [];
    const diskAlbums = sys.disk_albums || null;
    contentEl().innerHTML = `
      <div class="card">
        <div class="card-head"><h3>数据库连接检测</h3><button class="btn small" data-action="database-refresh">重新检测</button></div>
        <div class="db-hero">
          <span class="badge ${db.ok ? 'ok' : 'err'}" style="font-size:14px;padding:6px 12px">${db.ok ? '● 连接正常' : '● 连接失败'}</span>
          ${db.ok ? `<span class="muted">PostgreSQL ${esc(db.server_version)} · 库 ${esc(db.database)} · 响应 ${fmtNum(db.latency_ms, 2)} ms</span>` : `<span class="muted">${esc(db.error || '')}</span>`}
        </div>
        <div class="kv-grid" style="margin-top:14px">
          <div class="kv"><div class="k">连接地址（已脱敏）</div><div class="v mono">${esc(db.url || '—')}</div></div>
          <div class="kv"><div class="k">数据库大小</div><div class="v">${fmtBytes(db.size_bytes)}</div></div>
          <div class="kv"><div class="k">单容器健康检查</div><div class="v">/healthz 返回 ${db.ok ? '200' : '503'}</div></div>
        </div>
        <div class="stat-mini-grid">
          <div class="stat-mini"><div class="k">相册</div><div class="v">${c.albums || 0}</div></div>
          <div class="stat-mini"><div class="k">照片</div><div class="v">${c.photos || 0}</div></div>
          <div class="stat-mini"><div class="k">已分析 / 待分析 / 失败</div><div class="v">${c.photos_analyzed || 0} / ${c.photos_pending || 0} / ${c.photos_failed || 0}</div></div>
          <div class="stat-mini"><div class="k">模型渠道（启用/总数）</div><div class="v">${c.channels_enabled || 0} / ${c.channels || 0}</div></div>
          <div class="stat-mini"><div class="k">任务记录</div><div class="v">${c.jobs || 0}</div></div>
          <div class="stat-mini"><div class="k">任务日志</div><div class="v">${c.job_logs || 0}</div></div>
          <div class="stat-mini"><div class="k">设置项</div><div class="v">${c.settings || 0}</div></div>
          <div class="stat-mini"><div class="k">表数量</div><div class="v">${tables.length}</div></div>
        </div>
        ${tables.length ? `<details style="margin-top:14px"><summary>数据表与占用空间</summary><div class="table-wrap"><table class="table"><thead><tr><th>表名</th><th>占用空间</th></tr></thead><tbody>${tables.map((t) => `<tr><td class="mono">${esc(t.relname)}</td><td>${fmtBytes(t.size_bytes)}</td></tr>`).join('')}</tbody></table></div></details>` : ''}
      </div>
      <div class="card" id="backup-card">
        <div class="card-head"><h3>数据库备份与恢复（坚果云）</h3><button class="btn small" data-action="database-refresh">刷新</button></div>
        ${bd.configured ? '' : '<div class="alert warn">还没有可用的坚果云 WebDAV 账号，请先到 <a href="#/frame">电子相框</a> 配置 WebDAV；备份会复用该账号。</div>'}
        <form id="form-backup" class="settings-grid">
          <label class="check"><input type="checkbox" name="enabled" ${bd.backup?.enabled ? 'checked' : ''}> 启用自动备份（默认关闭）</label>
          <label>备份周期（天，默认 10）<input type="number" name="interval_days" min="1" max="365" step="1" value="${esc(bd.backup?.interval_days ?? 10)}"></label>
          <label>云端备份目录<input name="webdav_directory" value="${esc(bd.backup?.webdav_directory || '/InkPick/backup')}" placeholder="/InkPick/backup"></label>
          <div class="span-3 small muted">复用电子相框的坚果云 WebDAV 账号；备份目录默认 <code>/InkPick/backup</code>。每次备份直接覆盖云端固定的 <code>inkpick-database.dump</code> 与元数据 JSON，不保留历史版本。</div>
        </form>
        <div class="form-row" style="margin-top:8px">
          <button class="btn small primary" data-action="backup-save">保存备份设置</button>
          <button class="btn small" data-action="backup-run" ${(!bd.configured || bd.in_progress || bd.restoring) ? 'disabled' : ''}>立即备份</button>
          ${bd.in_progress ? '<span class="badge blue">正在备份…</span>' : ''}
        </div>
        <div class="hint" style="margin-top:10px">
          最近备份：${bd.backup?.last_backup_status === 'failed' ? '<span class="badge err">失败</span>' : (bd.backup?.last_backup_at ? '<span class="badge ok">成功</span>' : '<span class="badge">尚未备份</span>')}
          ${bd.backup?.last_backup_at ? ` ${esc(fmtDate(bd.backup.last_backup_at))}` : ''}
          ${bd.backup?.last_backup_size ? ` · ${fmtBytes(bd.backup.last_backup_size)}` : ''}
        </div>
        ${bd.backup?.last_backup_error ? `<div class="alert err">${esc(bd.backup.last_backup_error)}</div>` : ''}
        ${bd.cloud?.error ? `<div class="alert err">云端读取失败：${esc(bd.cloud.error)}</div>` : ''}
        <div class="grid-2" style="margin-top:12px">
          <div>
            <div class="small muted">本机数据库</div>
            <div style="margin-top:4px">PostgreSQL <b>${esc(bd.local?.pg_version || '—')}</b> · InkPick <b>${esc(bd.local?.app_version || '—')}</b></div>
            <div class="small muted" style="margin-top:4px">${esc(bd.local?.database || '—')} · ${fmtBytes(bd.local?.size_bytes)}</div>
          </div>
          <div>
            <div class="small muted">云端备份（选中后显示版本与内容）</div>
            ${(bd.cloud?.items || []).length ? `<select id="backup-select" style="width:100%;margin-top:4px">${bd.cloud.items.map((it, i) => `<option value="${i}">${esc(fmtDate(it.created_at))} · PostgreSQL ${esc(it.pg_version || '—')} · InkPick ${esc(it.app_version || '—')}</option>`).join('')}</select>` : '<div class="empty" style="padding:8px">云端还没有备份。</div>'}
            <div id="backup-cloud-detail"></div>
          </div>
        </div>
      </div>
      <div class="card">
        <div class="card-head"><h3>运行环境</h3></div>
        <div class="kv-grid">
          <div class="kv"><div class="k">应用</div><div class="v">${esc(sys.app.name)} ${esc(sys.app.name_zh)} v${esc(sys.app.version)}</div></div>
          <div class="kv"><div class="k">Python / 平台</div><div class="v">${esc(sys.python)} · ${esc(sys.platform)}</div></div>
          <div class="kv"><div class="k">主机名 / CPU</div><div class="v">${esc(sys.hostname)} · ${esc(String(sys.cpu_count))} 核</div></div>
          <div class="kv"><div class="k">内存</div><div class="v">${fmtBytes(sys.memory.available)} 可用 / ${fmtBytes(sys.memory.total)}（${fmtNum(sys.memory.percent, 1)}%）</div></div>
          <div class="kv"><div class="k">数据盘（/data）</div><div class="v">${fmtBytes(sys.disk_data.free)} 可用 / ${fmtBytes(sys.disk_data.total)}</div></div>
          <div class="kv"><div class="k">相册盘</div><div class="v">${diskAlbums ? `${fmtBytes(diskAlbums.free)} 可用 / ${fmtBytes(diskAlbums.total)}` : '—'}</div></div>
          <div class="kv"><div class="k">运行时长</div><div class="v">${fmtNum(sys.uptime_seconds / 60, 1)} 分钟</div></div>
          <div class="kv"><div class="k">后台任务/调度</div><div class="v">${sys.background_enabled ? '已启用' : '已禁用'} · 每 ${esc(String(sys.scheduler_tick_seconds))} 秒检查</div></div>
          <div class="kv"><div class="k">相册目录</div><div class="v mono">${esc(sys.paths.albums_dir)}</div></div>
          <div class="kv"><div class="k">数据目录</div><div class="v mono">${esc(sys.paths.data_dir)}</div></div>
          <div class="kv"><div class="k">日志文件</div><div class="v mono">${esc(sys.paths.log_file)}</div></div>
          <div class="kv"><div class="k">数据库连接（已脱敏）</div><div class="v mono">${esc(sys.database.url)}</div></div>
        </div>
      </div>`;
    const backupSelect = document.getElementById('backup-select');
    if (backupSelect) backupSelect.addEventListener('change', updateBackupCloudDetail);
    updateBackupCloudDetail();
    if (bd.in_progress) {
      state.backupTimer = setTimeout(() => {
        if (state.page === 'database') renderDatabase();
      }, 2000);
    }
  } catch (e) {
    contentEl().innerHTML = `<div class="alert err">${esc(e.message)}</div>`;
  }
}

actions['database-refresh'] = () => renderDatabase();

actions['backup-save'] = async () => {
  const form = document.getElementById('form-backup');
  if (!form) return;
  try {
    await saveSection('backup', collectBySpec(form, SETTING_SPECS.backup));
    renderDatabase();
  } catch (e) {
    toast(e.message, 'err');
  }
};

actions['backup-run'] = async (el) => {
  el.disabled = true;
  try {
    await api('/api/database/backups/run', { method: 'POST', body: {} });
    toast('备份已开始，正在生成并上传…');
    renderDatabase();
  } catch (e) {
    toast(e.message, 'err');
    el.disabled = false;
  }
};

actions['backup-restore'] = async (el) => {
  const items = state.backupData?.cloud?.items || [];
  const select = document.getElementById('backup-select');
  const item = items[Math.max(0, Number((select && select.value) || 0))];
  if (!item) return;
  const ok = await confirmDialog(
    `确定用云端备份覆盖当前数据库？<br><br>云端：PostgreSQL <b>${esc(item.pg_version || '—')}</b> · InkPick <b>${esc(item.app_version || '—')}</b><br>本机：PostgreSQL <b>${esc(state.backupData?.local?.pg_version || '—')}</b> · InkPick <b>${esc(state.backupData?.local?.app_version || '—')}</b><br><br>当前数据库的所有数据都会被替换，建议先点“立即备份”。`,
    { title: '恢复数据库', okText: '恢复并覆盖', danger: true },
  );
  if (!ok) return;
  el.disabled = true;
  try {
    await api('/api/database/backups/restore', {
      method: 'POST',
      body: { confirm: true, meta_name: item.meta_name, dump_name: item.dump_name },
    });
    toast('数据库已恢复，正在刷新页面…');
    setTimeout(() => location.reload(), 1200);
  } catch (e) {
    toast(e.message, 'err');
    el.disabled = false;
  }
};

/* =========================================================================
 * 电子相框 / 墨水屏
 * ========================================================================= */

function frameStateLine(st) {
  const state = st.state || {};
  if (state.running) return state.message || '正在处理…';
  if (st.webdav_configured && st.remote_error) return `WebDAV 连接失败：${st.remote_error}`;
  if (state.last_error) return `最近一次失败：${state.last_error}`;
  if (state.message) return st.enabled ? state.message : `${state.message}（自动选片未开启）`;
  if (st.webdav_configured) return st.enabled ? '已配置，等待每天 0 点自动检查' : '自动选片未开启；可手动补齐或重新选片';
  return '尚未配置坚果云 WebDAV';
}

function frameDateLabel(day) {
  const d = new Date(`${day}T00:00:00`);
  const week = '日一二三四五六';
  if (isNaN(d.getTime())) return day;
  return `${day} · 周${week[d.getDay()]}`;
}

function frameSettingsFormHtml(f) {
  return `<form id="form-frame" class="settings-grid">
    <label class="check span-3"><input type="checkbox" name="enabled" ${f.enabled ? 'checked' : ''}> 开启每日自动选片（每天 0 点清理过期并补齐未来日期）</label>
    <label>回忆分阈值（只选大于该值；InkTime 默认 70）<input type="number" name="memory_threshold" min="0" max="100" step="0.1" value="${esc(f.memory_threshold)}"></label>
    <label>坚果云 WebDAV 地址 <input name="webdav_url" value="${esc(f.webdav_url || '')}" placeholder="https://dav.jianguoyun.com/dav/"></label>
    <label>数据目录（WebDAV 内路径）<input name="webdav_directory" value="${esc(f.webdav_directory || '')}" placeholder="/InkPick"></label>
    <label>坚果云账号（登录邮箱）<input name="webdav_username" autocomplete="username" value="${esc(f.webdav_username || '')}" placeholder="you@example.com"></label>
    <label>应用密码（不是登录密码）<input type="password" name="webdav_password" autocomplete="new-password" value="" placeholder="${f.webdav_password_set ? '已设置，留空不修改' : '坚果云 WebDAV 应用密码'}"></label>
    <div class="span-3 small muted">坚果云应用密码在坚果云网页“账户信息 → 安全选项 → 第三方应用管理”中生成；WebDAV 地址通常为 <code>https://dav.jianguoyun.com/dav/</code>。密码不会在接口中回显。</div>
    <details class="span-3">
      <summary>高级选项（自动选片数量 / 未来天数 / 抖动 / 字体）</summary>
      <div class="settings-grid" style="margin-top:10px">
        <label>每轮候选照片数（InkTime 默认 5）<input type="number" name="candidate_count" min="1" max="20" value="${esc(f.candidate_count)}"></label>
        <label>未来覆盖天数（含今天，默认 30）<input type="number" name="days_ahead" min="1" max="60" value="${esc(f.days_ahead)}"></label>
        <label class="check"><input type="checkbox" name="ai_crop_check" ${f.ai_crop_check ? 'checked' : ''}> 启用 AI 裁剪复检（默认关闭；关闭时按固定中心 0.49/0.52、1× 取景）</label>
        <label class="span-2">字体文件路径（留空=内置 Noto Serif CJK）<input name="font_path" value="${esc(f.font_path || '')}" placeholder="留空自动选择"></label>
      </div>
      <div class="small muted" style="margin-top:8px">抖动使用实测的 Waveshare 7.3" Spectra 6 v2 调色板：Sierra 误差扩散 + 轻 DBS（50cm / 127ppi / 4 passes），固定曝光 0.05EV、饱和度 0.96、阴影 0.16、高光 0.14、tone 0.08、gamut 0.45、anchor/snap；文字和留白区域保持纯色。</div>
    </details>
  </form>`;
}

async function openFrameSettings() {
  try {
    if (!state.frameSettings) {
      const [sd, st] = await Promise.all([api('/api/settings'), api('/api/inkframe/status')]);
      state.frameSettings = sd.settings.photo_frame || {};
      state.frameStatus = st;
    }
    const f = state.frameSettings || {};
    openModal('电子相框设置', frameSettingsFormHtml(f), {
      size: 'wide',
      footer: '<button class="btn" data-modal-close>取消</button><button class="btn primary" id="frame-modal-save">保存设置</button>',
      onMount: (overlay) => {
        const form = overlay.querySelector('#form-frame');
        const saveBtn = overlay.querySelector('#frame-modal-save');
        if (!form || !saveBtn) return;
        saveBtn.addEventListener('click', async () => {
          saveBtn.disabled = true;
          try {
            await saveSection('photo_frame', collectBySpec(form, SETTING_SPECS.photo_frame));
            closeModal();
            await renderFrame();
          } catch (e) {
            toast(e.message, 'err');
            saveBtn.disabled = false;
          }
        });
      },
    });
  } catch (e) {
    toast(e.message, 'err');
  }
}

actions['frame-settings'] = openFrameSettings;
actions['frame-picks'] = () => { location.hash = '#/frame_picks'; };

async function renderFrame() {
  clearTimers();
  contentEl().innerHTML = '<div class="loading">加载电子相框…</div>';
  try {
    const [sd, st] = await Promise.all([
      api('/api/settings'),
      api('/api/inkframe/status?refresh=1'),
    ]);
    state.settings = sd.settings;
    const f = sd.settings.photo_frame || {};
    state.frameSettings = f;
    state.frameStatus = st;
    const dates = st.dates || [];
    const running = !!(st.state && st.state.running);
    const cards = dates.map((row) => {
      const local = row.local || null;
      const remote = row.remote || null;
      const isToday = row.date === st.today;
      let badge = '待生成';
      let badgeCls = 'warn';
      if (local && local.status === 'done') { badge = '已生成'; badgeCls = 'ok'; }
      else if (remote && remote.exists) { badge = '仅在云端'; badgeCls = 'blue'; }
      else if (local && local.error) { badge = '生成失败'; badgeCls = 'err'; }
      const previewSrc = `${row.preview_url}?v=${encodeURIComponent((local && local.updated_at) || 'remote')}`;
      const preview = row.preview_exists
        ? `<img class="frame-preview" loading="lazy" src="${esc(previewSrc)}" data-action="frame-view" data-url="${esc(previewSrc)}" data-title="${esc(row.date)} 成品预览" alt="${esc(row.date)} 预览" onerror="this.replaceWith(Object.assign(document.createElement('div'),{className:'frame-preview placeholder',textContent:'预览不可用'}))">`
        : '<div class="frame-preview placeholder">待选片</div>';
      let remoteText = '云端未检查';
      if (remote) {
        if (remote.exists && remote.size_ok) remoteText = `云端 ${fmtBytes(remote.size)}`;
        else if (remote.exists) remoteText = `云端文件异常 ${fmtBytes(remote.size)}`;
        else remoteText = '云端缺失';
      } else if (!st.webdav_configured) remoteText = '未配置 WebDAV';
      const source = local && local.photo_filename
        ? `<div class="frame-source" title="${esc(local.photo_path || '')}">${esc(local.photo_filename)}</div>
           <div class="frame-meta">回忆分 ${fmtNum(local.memory_score, 1)} · ${esc(local.used_md || '历史日期')}${local.fallback_global ? ' · 全局兜底' : ''}</div>`
        : '';
      const err = (local && local.error) || '';
      const actionDisabled = running ? 'disabled' : '';
      const binBtn = row.bin_exists ? `<a class="btn small ghost" href="${esc(row.bin_url)}">.bin</a>` : '';
      return `<article class="frame-card ${isToday ? 'today' : ''}">
        <div class="frame-card-head">
          <div><div class="frame-date">${esc(frameDateLabel(row.date))}</div>${isToday ? '<span class="frame-today-tag">今天</span>' : ''}</div>
          <span class="badge ${badgeCls}">${esc(badge)}</span>
        </div>
        ${preview}
        <div class="frame-card-body">
          <div class="small muted">${esc(row.filename)} · ${esc(remoteText)}</div>
          ${source}
          ${err ? `<div class="small frame-error">${esc(err)}</div>` : ''}
          <div class="frame-card-actions">
            <button class="btn small" type="button" data-action="frame-reselect" data-date="${esc(row.date)}" ${actionDisabled}>重新选片</button>
            ${binBtn}
          </div>
        </div>
      </article>`;
    }).join('');
    const stateText = frameStateLine(st);
    contentEl().innerHTML = `
      <div class="card" id="frame-settings">
        <div class="card-head">
          <h3>电子相框 · Waveshare 7.3" 6 色（480×800）</h3>
          <div class="form-row">
            <button class="btn small" type="button" data-action="frame-settings">电子相框设置</button>
            <button class="btn small" type="button" data-action="frame-picks">选片库</button>
            <button class="btn small" type="button" id="frame-refresh">刷新</button>
          </div>
        </div>
        <p class="hint" style="margin-top:0">每天 0 点（Asia/Shanghai）清理今天之前的日期文件并补齐未来 ${esc(String(st.days || 30))} 天。只有“选片库”中人工确认的照片才会进入自动选片；AI 裁剪默认关闭。成品为 Waveshare E6 4bpp（192,000 字节，黑白黄红蓝绿）。</p>
        ${st.webdav_configured ? '' : '<div class="alert err">尚未配置坚果云 WebDAV；请点击“电子相框设置”填写地址、账号和应用密码。</div>'}
        ${st.webdav_configured && st.remote_error ? `<div class="alert err">WebDAV 检查失败：${esc(st.remote_error)}</div>` : ''}
        <div class="frame-toolbar">
          <button class="btn small primary" type="button" id="frame-run">立即补齐未来 ${esc(String(st.days || 30))} 天</button>
          <span class="small muted" id="frame-state-line">${esc(stateText)}</span>
        </div>
        <div class="small muted" style="margin-top:6px">“重新选片”使用已保存的设置；如果失败，云端旧文件保留。选片库中的待确认照片不会参与选片。</div>
      </div>
      <div class="card">
        <div class="card-head">
          <h3>未来 ${esc(String(st.days || 30))} 天成品</h3>
          <div class="small muted">${esc(st.today || '')} 起 · ${running ? '后台任务运行中' : '可逐日重新选片'}</div>
        </div>
        ${cards ? `<div class="frame-grid">${cards}</div>` : '<div class="empty-state">还没有未来日期，请检查设置。</div>'}
      </div>`;
    const runFrameAction = async (path, body, message) => {
      try {
        const decision = await aiWindowDecision();
        if (!decision.proceed) return;
        await api(path, { method: 'POST', body: { ...(body || {}), allow_outside_window: decision.allow } });
        toast(message);
        await renderFrame();
        ensureFramePolling();
      } catch (e) {
        toast(e.message, 'err');
      }
    };
    document.getElementById('frame-refresh').addEventListener('click', () => renderFrame());
    document.getElementById('frame-run').addEventListener('click', () => {
      runFrameAction('/api/inkframe/run', {}, '已开始检查并补齐未来日期');
    });
    $$('[data-action="frame-reselect"]').forEach((btn) => {
      btn.addEventListener('click', () => {
        btn.disabled = true;
        runFrameAction('/api/inkframe/reselect', { date: btn.dataset.date }, `已开始重新选片 ${btn.dataset.date}`);
      });
    });
    if (running) ensureFramePolling();
  } catch (e) {
    contentEl().innerHTML = `<div class="alert err">${esc(e.message)}</div>`;
  }
}

async function pollFrameStatus() {
  try {
    const st = await api('/api/inkframe/status');
    const line = document.getElementById('frame-state-line');
    if (line) line.textContent = frameStateLine(st);
    if (!(st.state && st.state.running)) {
      if (state.pollTimer) { clearInterval(state.pollTimer); state.pollTimer = null; }
      await renderFrame();
    }
  } catch (e) {
    if (state.pollTimer) { clearInterval(state.pollTimer); state.pollTimer = null; }
    const line = document.getElementById('frame-state-line');
    if (line) line.textContent = `状态刷新失败：${e.message}`;
  }
}

function ensureFramePolling() {
  if (state.pollTimer) return;
  state.pollTimer = setInterval(pollFrameStatus, 2000);
}

actions['frame-view'] = (el) => {
  const url = el.dataset.url || el.getAttribute('src') || '';
  if (!url) return;
  openModal(el.dataset.title || '相框预览', `<div class="frame-lightbox">
    <img src="${esc(url)}" alt="${esc(el.dataset.title || '相框预览')}">
    <div class="small muted">480×800 · Waveshare E6 4bpp（192,000 字节）最终抖动预览</div>
  </div>`, { size: 'wide' });
};

/* =========================================================================
 * 日志
 * ========================================================================= */

function logsDebugPreference() {
  try { return localStorage.getItem('inkpick-log-mode') === 'debug'; } catch (e) { return false; }
}

async function renderLogs() {
  contentEl().innerHTML = '<div class="loading">读取日志…</div>';
  try {
    const debug = logsDebugPreference();
    const d = await api(`/api/logs?lines=300&mode=${debug ? 'debug' : 'simple'}`);
    contentEl().innerHTML = `
      <div class="card">
        <div class="card-head"><h3>应用日志</h3><div class="form-row"><button class="btn small" data-action="logs-refresh">刷新</button><a class="btn small" href="/api/logs/download">下载原始日志</a></div></div>
        <div class="log-mode-bar">
          <label class="switch-label"><input type="checkbox" id="logs-debug-toggle" ${debug ? 'checked' : ''}> 调试模式（显示原始日志和错误堆栈）</label>
          <span class="mode-caption muted">当前：${debug ? '调试模式' : '简洁模式'} · ${debug ? '适合排查问题' : '只显示能看懂的运行事件'}</span>
        </div>
        <div class="small muted" style="margin-top:8px">${esc(d.file)} · 显示最近 ${d.count} 条${debug ? '原始日志' : '整理后的事件'}（单文件最大 5MB，自动轮转保留 3 份）。${debug ? '可直接下载原始日志发给开发者排查。' : '错误会折叠为一句提示；需要详细信息时打开上面的调试模式。'}</div>
        <pre class="log-pre ${debug ? '' : 'simple'}">${esc((d.lines || []).join('\n') || '（暂无日志）')}</pre>
      </div>
      <div class="card">
        <div class="card-head"><h3>任务日志</h3></div>
        <div class="hint">每张照片的处理结果、扫描统计、渠道失败与冷却、取消等情况记录在任务日志里；在“概览 / 任务与调度”的任务行点击“日志”即可查看。</div>
      </div>`;
    const toggle = document.getElementById('logs-debug-toggle');
    if (toggle) {
      toggle.addEventListener('change', () => {
        try { localStorage.setItem('inkpick-log-mode', toggle.checked ? 'debug' : 'simple'); } catch (e) { /* ignore */ }
        renderLogs();
      });
    }
  } catch (e) {
    contentEl().innerHTML = `<div class="alert err">${esc(e.message)}</div>`;
  }
}

actions['logs-refresh'] = () => renderLogs();

/* =========================================================================
 * 扣分审核
 * ========================================================================= */

const REVIEW_ACTION_LABELS = {
  discard: '弃片',
  discard_above: '以上全弃片',
  approve: '优质片（恢复 20 分）',
};

function reviewCardHtml(item) {
  const id = Number(item.id);
  return `<div class="review-card" data-review-card="${id}">
    <img loading="lazy" src="/api/photos/${id}/thumbnail?w=720" alt="审核照片" data-action="photo-open" data-id="${id}">
    <div class="review-actions">
      <button class="btn small review-discard" type="button" data-action="review-action" data-id="${id}" data-review-action="discard">弃片</button>
      <button class="btn small review-above" type="button" data-action="review-action" data-id="${id}" data-review-action="discard_above">以上全弃片</button>
      <button class="btn small review-approve" type="button" data-action="review-action" data-id="${id}" data-review-action="approve">优质片</button>
    </div>
  </div>`;
}

function updateReviewCount() {
  const total = document.getElementById('review-total');
  if (total) total.textContent = String(state.reviewTotal || 0);
  const empty = document.getElementById('review-empty');
  if (empty) empty.style.display = state.reviewItems.length ? 'none' : '';
}

function updateReviewEmptyText() {
  const empty = document.getElementById('review-empty');
  if (!empty) return;
  empty.textContent = state.reviewTotal ? '继续向下滚动加载…' : '没有需要人工审核的扣分照片。';
  empty.style.display = state.reviewItems.length ? 'none' : '';
}

async function loadReviewPage(reset = false) {
  if (state.reviewLoading || (!reset && state.reviewDone)) return;
  state.reviewLoading = true;
  let shouldMore = false;
  try {
    const d = await api(`/api/photo-reviews?limit=10&after_id=${reset ? 0 : state.reviewAfterId}`);
    const items = d.items || [];
    if (reset) {
      state.reviewItems = [];
      state.reviewAfterId = 0;
      state.reviewDone = false;
      const list = document.getElementById('review-list');
      if (list) list.innerHTML = '';
    }
    state.reviewTotal = Number(d.total || 0);
    const list = document.getElementById('review-list');
    if (items.length && list) {
      for (const item of items) state.reviewItems.push(item);
      list.insertAdjacentHTML('beforeend', items.map(reviewCardHtml).join(''));
      state.reviewAfterId = Number(d.next_after_id || items[items.length - 1].id);
    }
    state.reviewDone = !d.has_more || items.length < 10 || state.reviewItems.length >= state.reviewTotal;
    shouldMore = state.reviewTotal - state.reviewItems.length <= 10 && !state.reviewDone;
    updateReviewCount();
    updateReviewEmptyText();
  } catch (e) {
    toast(e.message, 'err');
  } finally {
    state.reviewLoading = false;
  }
  if (shouldMore) await loadReviewPage(false);
}

async function renderReview() {
  clearTimers();
  state.reviewItems = [];
  state.reviewAfterId = 0;
  state.reviewTotal = 0;
  state.reviewDone = false;
  state.reviewLoading = false;
  contentEl().innerHTML = `
    <div class="review-top">
      <h3>一共 <span id="review-total">0</span> 张待审核</h3>
      <button class="btn small" data-action="review-history">处理历史</button>
    </div>
    <div id="review-list" class="review-feed"></div>
    <div id="review-empty" class="empty">加载中…</div>
    <div id="review-sentinel" style="height:1px"></div>`;
  await loadReviewPage(true);
  const sentinel = document.getElementById('review-sentinel');
  if (sentinel && 'IntersectionObserver' in window) {
    state.reviewObserver = new IntersectionObserver((entries) => {
      if (entries.some((e) => e.isIntersecting)) loadReviewPage(false);
    }, { rootMargin: '2500px 0px' });
    state.reviewObserver.observe(sentinel);
  }
}

function reviewHistoryLabel(action) {
  return REVIEW_ACTION_LABELS[action] || action;
}

async function openReviewHistory() {
  openModal('扣分审核处理历史', '<div class="loading">读取处理历史…</div>', {
    size: 'wide',
    onMount: async (overlay) => {
      const body = overlay.querySelector('.modal-body');
      async function load() {
        try {
          const d = await api('/api/photo-reviews/history');
          const rows = d.items || [];
          body.innerHTML = rows.length ? `<div class="review-history-list">${rows.map((row) => {
            const undone = !!row.undone_at;
            const trigger = row.trigger_filename ? ` · ${esc(row.trigger_filename)}` : '';
            return `<div class="review-history-row">
              <div>
                <strong>${esc(reviewHistoryLabel(row.action))}</strong>
                <span class="muted small">${esc(fmtDate(row.created_at))}${trigger} · ${Number(row.affected_count || 0)} 张</span>
              </div>
              <div>${undone ? '<span class="badge">已撤销</span>' : `<button class="btn small" data-action="review-undo" data-id="${Number(row.id)}">撤销</button>`}</div>
            </div>`;
          }).join('')}</div>` : '<div class="empty">还没有处理记录。</div>';
        } catch (e) {
          body.innerHTML = `<div class="alert err">${esc(e.message)}</div>`;
        }
      }
      await load();
    },
  });
}

actions['review-action'] = async (el) => {
  const id = Number(el.dataset.id);
  const action = el.dataset.reviewAction;
  if (!id || !action) return;
  el.disabled = true;
  try {
    const d = await api(`/api/photo-reviews/${id}/action`, { method: 'POST', body: { action } });
    const affected = new Set((d.ids || [id]).map(Number));
    state.reviewItems = state.reviewItems.filter((it) => !affected.has(Number(it.id)));
    for (const rid of affected) {
      const card = document.querySelector(`[data-review-card="${rid}"]`);
      if (card) card.remove();
    }
    state.reviewTotal = Number(d.review_total || 0);
    updateReviewCount();
    updateReviewEmptyText();
    if (state.reviewTotal > 0 && state.reviewItems.length === 0) {
      await loadReviewPage(false);
    } else if (state.reviewTotal - state.reviewItems.length <= 10 && !state.reviewDone) {
      await loadReviewPage(false);
    }
  } catch (e) {
    toast(e.message, 'err');
    el.disabled = false;
  }
};

actions['review-history'] = () => openReviewHistory();

actions['review-undo'] = async (el) => {
  const id = Number(el.dataset.id);
  if (!id) return;
  el.disabled = true;
  try {
    await api(`/api/photo-reviews/history/${id}/undo`, { method: 'POST' });
    toast('已撤销该次处理');
    closeModal();
    await renderReview();
    openReviewHistory();
  } catch (e) {
    toast(e.message, 'err');
    el.disabled = false;
  }
};

/* =========================================================================
 * 电子相框选片库
 * ========================================================================= */

const PICK_ACTION_LABELS = {
  confirm: '确认',
  confirm_above: '以上全部确认',
  remove: '移除选片库',
};

function pickCardHtml(item) {
  const id = Number(item.id);
  return `<div class="review-card" data-pick-card="${id}">
    <img loading="lazy" src="/api/photos/${id}/thumbnail?w=720" alt="选片库照片" data-action="photo-open" data-id="${id}">
    <div class="pick-caption">${esc(item.side_caption || '暂无一句话文案')}</div>
    <div class="review-actions">
      <button class="btn small pick-confirm" type="button" data-action="pick-action" data-id="${id}" data-pick-action="confirm">确认</button>
      <button class="btn small pick-above" type="button" data-action="pick-action" data-id="${id}" data-pick-action="confirm_above">以上全部确认</button>
      <button class="btn small pick-remove" type="button" data-action="pick-action" data-id="${id}" data-pick-action="remove">移除选片库</button>
    </div>
  </div>`;
}

function updatePickCount() {
  const total = document.getElementById('pick-total');
  if (total) total.textContent = String(state.pickTotal || 0);
  const threshold = document.getElementById('pick-threshold');
  if (threshold) threshold.textContent = String(state.pickThreshold);
  const empty = document.getElementById('pick-empty');
  if (empty) empty.style.display = state.pickItems.length ? 'none' : '';
}

function updatePickEmptyText() {
  const empty = document.getElementById('pick-empty');
  if (!empty) return;
  empty.textContent = state.pickTotal ? '继续向下滚动加载…' : '选片库里没有待确认照片。';
  empty.style.display = state.pickItems.length ? 'none' : '';
}

async function loadPickPage(reset = false) {
  if (state.pickLoading || (!reset && state.pickDone)) return;
  state.pickLoading = true;
  let shouldMore = false;
  try {
    const d = await api(`/api/frame-selection?limit=10&after_id=${reset ? 0 : state.pickAfterId}`);
    const items = d.items || [];
    if (reset) {
      state.pickItems = [];
      state.pickAfterId = 0;
      state.pickDone = false;
      const list = document.getElementById('pick-list');
      if (list) list.innerHTML = '';
    }
    state.pickTotal = Number(d.total || 0);
    state.pickThreshold = Number(d.threshold || 70);
    const list = document.getElementById('pick-list');
    if (items.length && list) {
      for (const item of items) state.pickItems.push(item);
      list.insertAdjacentHTML('beforeend', items.map(pickCardHtml).join(''));
      state.pickAfterId = Number(d.next_after_id || items[items.length - 1].id);
    }
    state.pickDone = !d.has_more || items.length < 10 || state.pickItems.length >= state.pickTotal;
    shouldMore = state.pickTotal - state.pickItems.length <= 10 && !state.pickDone;
    updatePickCount();
    updatePickEmptyText();
  } catch (e) {
    toast(e.message, 'err');
  } finally {
    state.pickLoading = false;
  }
  if (shouldMore) await loadPickPage(false);
}

async function renderFrameSelection() {
  clearTimers();
  contentEl().innerHTML = '<div class="loading">加载选片库…</div>';
  state.pickItems = [];
  state.pickAfterId = 0;
  state.pickTotal = 0;
  state.pickDone = false;
  state.pickLoading = false;
  contentEl().innerHTML = `
    <div class="review-top">
      <div>
        <h3>一共有 <span id="pick-total">0</span> 张待确认</h3>
        <div class="small muted">回忆分高于 <span id="pick-threshold">70</span> 分 · 未确认的照片不会参与电子相框选片</div>
      </div>
      <div class="form-row">
        <a class="btn small" href="#/frame">返回电子相框</a>
        <button class="btn small" type="button" data-action="pick-history">处理历史</button>
      </div>
    </div>
    <div id="pick-list" class="review-feed"></div>
    <div id="pick-empty" class="empty">加载中…</div>
    <div id="pick-sentinel" style="height:1px"></div>`;
  await loadPickPage(true);
  const sentinel = document.getElementById('pick-sentinel');
  if (sentinel && 'IntersectionObserver' in window) {
    state.pickObserver = new IntersectionObserver((entries) => {
      if (entries.some((e) => e.isIntersecting)) loadPickPage(false);
    }, { rootMargin: '2500px 0px' });
    state.pickObserver.observe(sentinel);
  }
}

function pickHistoryLabel(action) {
  return PICK_ACTION_LABELS[action] || action;
}

async function openPickHistory() {
  openModal('选片库处理历史', '<div class="loading">读取处理历史…</div>', {
    size: 'wide',
    onMount: async (overlay) => {
      const body = overlay.querySelector('.modal-body');
      try {
        const d = await api('/api/frame-selection/history');
        const rows = d.items || [];
        body.innerHTML = rows.length ? `<div class="review-history-list">${rows.map((row) => {
          const undone = !!row.undone_at;
          const trigger = row.trigger_filename ? ` · ${esc(row.trigger_filename)}` : '';
          return `<div class="review-history-row">
            <div>
              <strong>${esc(pickHistoryLabel(row.action))}</strong>
              <span class="muted small">${esc(fmtDate(row.created_at))}${trigger} · ${Number(row.affected_count || 0)} 张</span>
            </div>
            <div>${undone ? '<span class="badge">已撤销</span>' : `<button class="btn small" type="button" data-action="pick-undo" data-id="${Number(row.id)}">撤销</button>`}</div>
          </div>`;
        }).join('')}</div>` : '<div class="empty">还没有处理记录。</div>';
      } catch (e) {
        body.innerHTML = `<div class="alert err">${esc(e.message)}</div>`;
      }
    },
  });
}

actions['pick-action'] = async (el) => {
  const id = Number(el.dataset.id);
  const action = el.dataset.pickAction;
  if (!id || !action) return;
  el.disabled = true;
  try {
    const d = await api(`/api/frame-selection/${id}/action`, { method: 'POST', body: { action } });
    const affected = new Set((d.ids || [id]).map(Number));
    state.pickItems = state.pickItems.filter((it) => !affected.has(Number(it.id)));
    for (const rid of affected) {
      const card = document.querySelector(`[data-pick-card="${rid}"]`);
      if (card) card.remove();
    }
    state.pickTotal = Number(d.selection_total || 0);
    updatePickCount();
    updatePickEmptyText();
    if (state.pickTotal > 0 && state.pickItems.length === 0) {
      await loadPickPage(false);
    } else if (state.pickTotal - state.pickItems.length <= 10 && !state.pickDone) {
      await loadPickPage(false);
    }
  } catch (e) {
    toast(e.message, 'err');
    el.disabled = false;
  }
};

actions['pick-history'] = () => openPickHistory();

actions['pick-undo'] = async (el) => {
  const id = Number(el.dataset.id);
  if (!id) return;
  el.disabled = true;
  try {
    await api(`/api/frame-selection/history/${id}/undo`, { method: 'POST' });
    toast('已撤销该次选片库处理');
    closeModal();
    await renderFrameSelection();
    openPickHistory();
  } catch (e) {
    toast(e.message, 'err');
    el.disabled = false;
  }
};

/* =========================================================================
 * 路由
 * ========================================================================= */

const routes = {
  dashboard: { title: '概览', sub: '总体状态与快捷入口', render: () => renderDashboard() },
  albums: { title: '相册', sub: '挂载与相册管理', render: renderAlbums },
  channels: { title: '模型渠道', sub: '服务商与模型 API 配置', render: renderChannels },
  prompts: { title: '打分与文案', sub: '打分标准、一句话标准与各项参数', render: renderPrompts },
  tasks: { title: '任务与调度', sub: '全量 / 增量分析、队列与定时任务', render: renderTasks },
  frame: { title: '电子相框', sub: '7.3 寸六色墨水屏选片、预览与坚果云同步', render: renderFrame },
  frame_picks: { title: '选片库', sub: '人工确认可进入电子相框的高分照片', render: renderFrameSelection },
  gallery: { title: '照片图库', sub: '查看已打分与已写文案的照片', render: renderGallery },
  faces: { title: '人脸管理', sub: '本地人脸识别、人物聚合、标签与关系', render: renderFaces },
  review: { title: '扣分审核', sub: '因非家人/非亲属标签被扣 20 分的高分照片人工复核', render: renderReview },
  database: { title: '数据库与系统', sub: '连接检测、运行环境与数据统计', render: renderDatabase },
  logs: { title: '日志', sub: '应用运行日志', render: renderLogs },
};

function currentRoute() {
  const h = location.hash.replace(/^#\/?/, '');
  return routes[h] ? h : 'dashboard';
}

function navigate() {
  clearTimers();
  closeModal();
  const name = currentRoute();
  state.page = name;
  const route = routes[name];
  document.getElementById('page-title').textContent = route.title;
  document.getElementById('page-sub').textContent = route.sub;
  $$('.nav-item').forEach((a) => a.classList.toggle('active', a.dataset.route === name));
  route.render();
  refreshDbBadge();
}

window.addEventListener('hashchange', navigate);

const themeBtn = document.getElementById('theme-btn');
if (themeBtn) {
  themeBtn.addEventListener('click', () => {
    const cur = document.documentElement.dataset.theme || 'dark';
    applyTheme(cur === 'dark' ? 'light' : 'dark');
  });
}

initTheme();
navigate();
