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
  pollTimer: null,
  modalTimer: null,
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
  };
  const [label, cls] = map[s] || [s || '—', ''];
  return `<span class="badge ${cls}">${label}</span>`;
}

function jobCardHtml(j, showCancel = true) {
  const total = Number(j.total || 0);
  const processed = Number(j.processed || 0);
  const pct = total > 0 ? Math.min(100, Math.round((processed / total) * 100)) : (j.status === 'running' ? 0 : 100);
  const canCancel = ['queued', 'running'].includes(j.status) && showCancel && !j.cancel_requested;
  return `<div class="job-card" data-job-id="${j.id}">
    <div class="job-head">
      <div class="job-title">${esc(JOB_LABELS[j.kind] || j.kind)} <span class="muted small">#${j.id}</span> ${jobStatusBadge(j.status)}</div>
      <div class="job-actions">
        <button class="btn small" data-action="job-logs" data-id="${j.id}">日志</button>
        ${canCancel ? `<button class="btn small danger" data-action="job-cancel" data-id="${j.id}">取消</button>` : ''}
      </div>
    </div>
    <div class="progress" style="margin-top:8px"><div class="progress-bar" style="width:${pct}%"></div></div>
    <div class="progress-meta">
      <span>${processed}/${total || '?'}（成功 ${j.succeeded || 0} · 失败 ${j.failed || 0} · 跳过 ${j.skipped || 0}）${j.cancel_requested ? ' · 正在取消…' : ''}</span>
      <span>${pct}%</span>
    </div>
    ${j.current_path ? `<div class="job-current">当前：${esc(j.current_path)}</div>` : ''}
    ${j.message ? `<div class="job-current">${esc(j.message)}</div>` : ''}
    ${j.error ? `<div class="alert err" style="margin-top:8px">${esc(j.error)}</div>` : ''}
  </div>`;
}

function renderJobsLive(jobs) {
  const active = (jobs || []).filter((j) => ['queued', 'running'].includes(j.status));
  if (!active.length) return '<div class="empty">当前没有排队或运行中的任务</div>';
  return active.map((j) => jobCardHtml(j)).join('');
}

function jobsTableHtml(jobs) {
  if (!jobs || !jobs.length) return '<div class="empty">暂无任务记录</div>';
  return `<div class="table-wrap"><table class="table">
    <thead><tr><th>#</th><th>类型</th><th>状态</th><th>进度</th><th>结果</th><th>开始</th><th>结束</th><th>操作</th></tr></thead>
    <tbody>${jobs.map((j) => `<tr>
      <td>${j.id}</td>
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
}

async function startJob(kind, albumIds = [], options = {}) {
  const r = await api('/api/jobs', { method: 'POST', body: { kind, album_ids: albumIds, options } });
  toast(`任务 #${r.job_id} 已加入队列`);
  return r.job_id;
}

function afterJobStarted() {
  if (state.page === 'tasks') renderTasks();
  else location.hash = '#/tasks';
}

function jobLogsModal(jobId) {
  openModal(`任务 #${jobId} 日志`, '<div class="loading">读取日志…</div>', {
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
  const ok = await confirmDialog(`确定取消任务 #${id}？正在处理中的照片会完成后停止。`, { title: '取消任务', okText: '取消任务', danger: true });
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
      ${noChannels ? '<div class="alert warn">还没有启用的模型渠道，请先到 <a href="#/channels">模型渠道</a> 添加并启用至少一个（内置了常用模型预置）。</div>' : ''}
      ${noAlbums ? '<div class="alert warn">还没有添加相册，请先到 <a href="#/albums">相册</a> 添加已挂载到容器的照片目录。</div>' : ''}
      ${!db.ok ? `<div class="alert err">数据库连接异常：${esc(db.error || '未知错误')}</div>` : ''}
      <div class="stats-grid">
        <div class="stat"><div class="stat-label">相册</div><div class="stat-value">${c.albums || 0}</div><div class="stat-sub">启用 ${c.albums_enabled || 0} 个</div></div>
        <div class="stat"><div class="stat-label">照片总数</div><div class="stat-value">${c.photos || 0}</div><div class="stat-sub">有 GPS ${c.with_gps || 0} 张</div></div>
        <div class="stat"><div class="stat-label">已分析</div><div class="stat-value green">${c.photos_analyzed || 0}</div><div class="stat-sub">最近 ${fmtDate(d.last_analyzed_at)}</div></div>
        <div class="stat"><div class="stat-label">待分析</div><div class="stat-value blue">${c.photos_pending || 0}</div><div class="stat-sub">新增 / 变更 / 失败重试</div></div>
        <div class="stat"><div class="stat-label">失败</div><div class="stat-value red">${c.photos_failed || 0}</div><div class="stat-sub">可在图库筛选查看</div></div>
        <div class="stat"><div class="stat-label">一句话文案</div><div class="stat-value accent">${c.with_side_caption || 0}</div><div class="stat-sub">已写旁白短句</div></div>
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
    await startJob('incremental', [], {});
    afterJobStarted();
  } catch (e) { toast(e.message, 'err'); }
};

actions['quick-full'] = async () => {
  const ok = await confirmDialog('全量重分析会重新调用模型分析所有启用相册中的全部照片，耗时与 API 费用较多。确认继续？', {
    title: '确认全量重分析', okText: '开始全量重分析', danger: true,
  });
  if (!ok) return;
  try {
    await startJob('full', [], {});
    afterJobStarted();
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
    const d = await api(`/api/albums/${id}/analyze`, { method: 'POST', body: { mode } });
    toast(`任务 #${d.job_id} 已加入队列`);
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

function channelRowHtml(ch) {
  return `<div class="channel-row">
    <div class="channel-main">
      <div class="row-title"><span class="channel-name">${esc(ch.name)}</span> ${ch.enabled ? '<span class="badge ok">已启用</span>' : '<span class="badge">已停用</span>'} <span class="badge">优先级 ${ch.priority}</span> ${ch.provider ? `<span class="muted small">${esc(ch.provider)}</span>` : ''}</div>
      <div class="channel-tags"><span class="badge blue">${esc(ch.model_name)}</span></div>
      <div class="path mono">${esc(ch.base_url)}</div>
      <div class="channel-meta"><span>Key：${ch.api_key_set ? esc(ch.api_key_hint) : '未设置'}</span><span>超时 ${ch.timeout_sec}s</span><span>温度 ${ch.temperature_main}/${ch.temperature_side}</span></div>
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

async function renderPrompts() {
  contentEl().innerHTML = '<div class="loading">加载设置…</div>';
  try {
    const [sd, dd] = await Promise.all([api('/api/settings'), api('/api/defaults')]);
    state.settings = sd.settings;
    state.defaults = dd.settings;
    const s = sd.settings;
    const prompts = s.prompts;
    const analysis = s.analysis;
    const scoring = s.scoring;
    const scan = s.scan;

    contentEl().innerHTML = `
      <div class="card">
        <div class="card-head"><h3>打分标准（提示词）</h3><div class="form-row"><button class="btn small" type="button" id="prompts-fill-defaults">填入内置默认</button><button class="btn small primary" type="button" id="prompts-save">保存提示词</button></div></div>
        <p class="hint" style="margin-top:0">默认内容来自 InkTime 原项目的 <code>call_vlm</code> / <code>generate_side_caption</code> 提示词，可自由改写或追加自定义规则。修改后对后续分析生效。</p>
        <form id="form-prompts">
          <label>打分 system 提示词（要求模型输出 JSON：caption / type / memory_score / beauty_score / reason）
            <textarea name="scoring_system" rows="20" data-counter="cnt-scoring-system">${esc(prompts.scoring_system || '')}</textarea>
          </label>
          <div class="small muted" id="cnt-scoring-system" style="text-align:right"></div>
          <label style="margin-top:8px">打分 user 提示词（随图片一起发送）
            <textarea name="scoring_user" rows="2" data-counter="cnt-scoring-user">${esc(prompts.scoring_user || '')}</textarea>
          </label>
          <div class="small muted" id="cnt-scoring-user" style="text-align:right"></div>
        </form>
      </div>

      <div class="card">
        <div class="card-head"><h3>一句话文案标准（提示词）</h3><div class="form-row"><button class="btn small" type="button" id="side-fill-defaults">填入内置默认</button><button class="btn small primary" type="button" id="side-save">保存文案提示词</button></div></div>
        <form id="form-side-prompts">
          <label>文案 system 提示词
            <textarea name="side_system" rows="16" data-counter="cnt-side-system">${esc(prompts.side_system || '')}</textarea>
          </label>
          <div class="small muted" id="cnt-side-system" style="text-align:right"></div>
          <label style="margin-top:8px">文案 user 提示词
            <textarea name="side_user" rows="2" data-counter="cnt-side-user">${esc(prompts.side_user || '')}</textarea>
          </label>
          <div class="small muted" id="cnt-side-user" style="text-align:right"></div>
        </form>
      </div>

      <div class="card">
        <div class="card-head"><h3>分析参数</h3><div class="form-row"><button class="btn small" type="button" id="analysis-fill-defaults">填入默认</button><button class="btn small primary" type="button" id="analysis-save">保存</button></div></div>
        <form id="form-analysis" class="settings-grid">
          <label>并发线程数（1-32）<input type="number" name="concurrency" min="1" max="32" value="${esc(analysis.concurrency)}"></label>
          <label>单次任务最多处理张数（0=不限）<input type="number" name="batch_limit" min="0" value="${esc(analysis.batch_limit)}"></label>
          <label>请求超时（秒）<input type="number" name="timeout_sec" min="5" max="3600" value="${esc(analysis.timeout_sec)}"></label>
          <label>失败渠道冷却（秒）<input type="number" name="failover_cooldown_sec" min="0" max="86400" value="${esc(analysis.failover_cooldown_sec)}"></label>
          <label>发送前长边缩放（像素，0=不缩放）<input type="number" name="vlm_max_long_edge" min="0" max="20000" value="${esc(analysis.vlm_max_long_edge)}"></label>
          <label>JPEG 质量（50-100）<input type="number" name="jpeg_quality" min="50" max="100" value="${esc(analysis.jpeg_quality)}"></label>
          <label>主分析温度<input type="number" name="temperature_main" min="0" max="2" step="0.1" value="${esc(analysis.temperature_main)}"></label>
          <label>一句话文案温度<input type="number" name="temperature_side" min="0" max="2" step="0.1" value="${esc(analysis.temperature_side)}"></label>
          <label>一句话文案 max_tokens<input type="number" name="side_caption_max_tokens" min="1" max="4096" value="${esc(analysis.side_caption_max_tokens)}"></label>
          <label>失败照片最大重试次数（增量）<input type="number" name="max_attempts" min="1" max="20" value="${esc(analysis.max_attempts)}"></label>
          <label class="check"><input type="checkbox" name="side_caption_enabled" ${analysis.side_caption_enabled ? 'checked' : ''}> 启用一句话文案（第二次视觉模型调用）</label>
          <label class="check"><input type="checkbox" name="retry_failed" ${analysis.retry_failed ? 'checked' : ''}> 增量分析时重试失败照片</label>
        </form>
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

    const formPrompts = document.getElementById('form-prompts');
    const formSide = document.getElementById('form-side-prompts');
    const formAnalysis = document.getElementById('form-analysis');
    const formScoring = document.getElementById('form-scoring');
    const formScan = document.getElementById('form-scan');

    document.getElementById('prompts-save').addEventListener('click', async () => {
      try {
        await saveSection('prompts', {
          scoring_system: fv(formPrompts, 'scoring_system'),
          scoring_user: fv(formPrompts, 'scoring_user'),
          side_system: fv(formSide, 'side_system'),
          side_user: fv(formSide, 'side_user'),
        });
      } catch (e) { toast(e.message, 'err'); }
    });
    document.getElementById('side-save').addEventListener('click', async () => {
      try {
        await saveSection('prompts', {
          scoring_system: fv(formPrompts, 'scoring_system'),
          scoring_user: fv(formPrompts, 'scoring_user'),
          side_system: fv(formSide, 'side_system'),
          side_user: fv(formSide, 'side_user'),
        });
      } catch (e) { toast(e.message, 'err'); }
    });
    document.getElementById('prompts-fill-defaults').addEventListener('click', () => {
      formPrompts.elements['scoring_system'].value = state.defaults.prompts.scoring_system || '';
      formPrompts.elements['scoring_user'].value = state.defaults.prompts.scoring_user || '';
      updateCounters();
      toast('已填入内置打分提示词（点击“保存提示词”生效）');
    });
    document.getElementById('side-fill-defaults').addEventListener('click', () => {
      formSide.elements['side_system'].value = state.defaults.prompts.side_system || '';
      formSide.elements['side_user'].value = state.defaults.prompts.side_user || '';
      updateCounters();
      toast('已填入内置文案提示词（点击“保存文案提示词”生效）');
    });
    document.getElementById('analysis-save').addEventListener('click', async () => {
      try { await saveSection('analysis', collectBySpec(formAnalysis, SETTING_SPECS.analysis)); } catch (e) { toast(e.message, 'err'); }
    });
    document.getElementById('analysis-fill-defaults').addEventListener('click', () => {
      fillBySpec(formAnalysis, 'analysis', SETTING_SPECS.analysis, state.defaults.analysis);
      toast('已填入默认分析参数（点击“保存”生效）');
    });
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
    $$('textarea[data-counter]').forEach((ta) => ta.addEventListener('input', updateCounters));
    updateCounters();
  } catch (e) {
    contentEl().innerHTML = `<div class="alert err">${esc(e.message)}</div>`;
  }
}

/* =========================================================================
 * 任务与调度
 * ========================================================================= */

async function renderTasks() {
  clearTimers();
  contentEl().innerHTML = '<div class="loading">加载任务…</div>';
  try {
    const [jd, ad, sd] = await Promise.all([api('/api/jobs'), api('/api/albums'), api('/api/settings')]);
    state.albums = ad.albums;
    state.settings = sd.settings;
    const jobs = jd.jobs;
    const settings = sd.settings;
    const albums = ad.albums;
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
        <div class="hint">任务按队列顺序执行，同一时间只运行一个任务；开始时会自动扫描相册目录，同步新增、变更、删除的照片记录。</div>
      </div>

      <div class="card">
        <div class="card-head"><h3>任务队列</h3><button class="btn small" data-action="tasks-refresh">刷新</button></div>
        <div id="jobs-live">${renderJobsLive(jobs)}</div>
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

    if (active) {
      state.pollTimer = setInterval(pollJobs, 2500);
    }
  } catch (e) {
    contentEl().innerHTML = `<div class="alert err">${esc(e.message)}</div>`;
  }
}

async function pollJobs() {
  if (state.page !== 'tasks') return;
  try {
    const jd = await api('/api/jobs');
    const live = document.getElementById('jobs-live');
    if (live) live.innerHTML = renderJobsLive(jd.jobs);
    const hist = document.getElementById('jobs-history');
    if (hist) hist.innerHTML = jobsTableHtml(jd.jobs);
    const active = jd.jobs.some((j) => ['queued', 'running'].includes(j.status));
    if (!active) clearTimers();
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
          <label>状态<select name="status"><option value="">全部状态</option><option value="analyzed">已分析</option><option value="pending">待分析</option><option value="failed">失败</option></select></label>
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
  for (const name of ['album_id', 'status', 'min_memory', 'min_beauty', 'has_side', 'has_gps', 'type', 'date_from', 'date_to', 'analyzed_from', 'analyzed_to', 'sort', 'search']) {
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
  return `<div class="photo-card" data-action="photo-open" data-id="${it.id}">
    <div class="photo-thumb">
      <img loading="lazy" src="/api/photos/${it.id}/thumbnail?w=480" alt="${esc(it.filename)}" onerror="this.style.display='none'">
      <div class="photo-score">${scoreHtml}</div>
      ${statusHtml ? `<div style="position:absolute;top:8px;right:8px">${statusHtml}</div>` : ''}
    </div>
    <div class="photo-body">
      <div class="photo-side ${it.side_caption ? '' : 'empty-side'}">${esc(it.side_caption || '暂无一句话文案')}</div>
      <div class="photo-caption">${esc(truncate(it.caption || '', 80) || '暂无描述')}</div>
      <div class="photo-meta muted small">${esc(it.album_name)} · ${esc(it.filename)}${it.exif_city ? ' · ' + esc(it.exif_city) : ''}</div>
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
  const html = `<div class="detail-layout">
    <div class="detail-image"><img src="/api/photos/${p.id}/image" alt="${esc(p.filename)}"></div>
    <div class="detail-form">
      <div class="row-title">${photoStatusBadge(p.status)} <span class="muted small">#${p.id} · ${esc(p.album_name)}</span></div>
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
      overlay.querySelector('#photo-reanalyze').addEventListener('click', async () => {
        const ok = await confirmDialog('重新分析这张照片？会调用模型并覆盖当前的描述、评分与文案。', {
          title: '重新分析', okText: '重新分析', danger: false,
        });
        if (!ok) return;
        try {
          const r = await api(`/api/photos/${id}/analyze`, { method: 'POST' });
          toast(`任务 #${r.job_id} 已加入队列`);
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
 * 数据库与系统
 * ========================================================================= */

async function renderDatabase() {
  contentEl().innerHTML = '<div class="loading">检测数据库…</div>';
  try {
    const [dd, sd] = await Promise.all([api('/api/db/status'), api('/api/system')]);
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
  } catch (e) {
    contentEl().innerHTML = `<div class="alert err">${esc(e.message)}</div>`;
  }
}

actions['database-refresh'] = () => renderDatabase();

/* =========================================================================
 * 日志
 * ========================================================================= */

async function renderLogs() {
  contentEl().innerHTML = '<div class="loading">读取日志…</div>';
  try {
    const d = await api('/api/logs?lines=300');
    contentEl().innerHTML = `
      <div class="card">
        <div class="card-head"><h3>应用日志</h3><div class="form-row"><button class="btn small" data-action="logs-refresh">刷新</button><a class="btn small" href="/api/logs/download">下载日志</a></div></div>
        <div class="small muted">${esc(d.file)} · 显示最近 ${d.count} 行（单文件最大 5MB，自动轮转保留 3 份）</div>
        <pre class="log-pre">${esc((d.lines || []).join('\n'))}</pre>
      </div>
      <div class="card">
        <div class="card-head"><h3>任务日志</h3></div>
        <div class="hint">每张照片的处理结果、扫描统计、渠道失败与冷却、取消等情况记录在任务日志里；在“概览 / 任务与调度”的任务行点击“日志”即可查看。</div>
      </div>`;
  } catch (e) {
    contentEl().innerHTML = `<div class="alert err">${esc(e.message)}</div>`;
  }
}

actions['logs-refresh'] = () => renderLogs();

/* =========================================================================
 * 路由
 * ========================================================================= */

const routes = {
  dashboard: { title: '概览', sub: '总体状态与快捷入口', render: () => renderDashboard() },
  albums: { title: '相册', sub: '挂载与相册管理', render: renderAlbums },
  channels: { title: '模型渠道', sub: '服务商与模型 API 配置', render: renderChannels },
  prompts: { title: '打分与文案', sub: '打分标准、一句话标准与各项参数', render: renderPrompts },
  tasks: { title: '任务与调度', sub: '全量 / 增量分析、队列与定时任务', render: renderTasks },
  gallery: { title: '照片图库', sub: '查看已打分与已写文案的照片', render: renderGallery },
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
