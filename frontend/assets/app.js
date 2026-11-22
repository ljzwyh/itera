'use strict';

/* ============================== 状态与基础工具 ============================== */

const ROLE_LABELS = {
  project_admin: '项目管理员',
  requirement_admin: '需求管理员',
  reviewer: '评审人',
  executor: '执行成员',
  agent_member: 'Agent 成员',
  observer: '观察者',
};

const ITERATION_CLASS = {
  DRAFT: 'gray', PENDING_REVIEW: 'amber', APPROVED: 'blue', IN_EXECUTION: 'green',
  DEV_DONE: 'purple', RELEASED: 'green', ABORTED: 'red',
};
const FEEDBACK_CLASS = {
  RECEIVED: 'amber', TRIAGING: 'blue', NEED_INFO: 'amber', PROMOTED: 'green', CLOSED: 'gray',
};
const ITEM_CLASS = { PENDING: 'amber', SCHEDULED: 'blue', DONE: 'green', CLOSED: 'gray' };
const STAGE_CLASS = { IN_DEV: 'blue', INTEGRATING: 'amber', READY_RELEASE: 'purple' };
const IMPACT_LABELS = { SINGLE: '单个用户', SOME: '部分用户', MOST: '多数用户', ALL: '全部用户' };
const SEVERITY_LABELS = { LOW: '轻微', MEDIUM: '一般', HIGH: '严重', BLOCKER: '阻断' };
const REASON_HINT = {
  SELECTED: '已入选', NOT_SELECTED: '未入选', PENDING_INFO: '信息不足', DEFERRED: '推迟',
};

const state = {
  token: localStorage.getItem('itera.token') || '',
  account: null,
  memberships: [],
  projectKey: localStorage.getItem('itera.project') || '',
  showArchived: false,
  me: null,
  members: [],
  meta: null,
  unread: 0,
};

const feedbackFilter = { status: '', q: '' };
const itemFilter = { status: 'PENDING', type: '', q: '' };

const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

function esc(value) {
  return String(value == null ? '' : value)
    .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
}

function fmtTime(iso) {
  if (!iso) return '—';
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return esc(iso);
  return date.toLocaleString('zh-CN', { hour12: false, month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' });
}

function fmtDate(iso) {
  if (!iso) return '—';
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return esc(iso);
  return date.toLocaleDateString('zh-CN');
}

function initials(name) {
  return (name || '?').trim().slice(0, 1);
}

function badge(text, cls) {
  return `<span class="badge ${cls || 'gray'}">${esc(text)}</span>`;
}

/* Markdown 渲染：本地打包 marked + DOMPurify，支持 GFM 表格与代码块 */
function renderMarkdown(source) {
  const text = String(source || '').replace(/\r\n?/g, '\n');
  if (!window.marked) return `<pre class="md-code">${esc(text)}</pre>`;
  const raw = window.marked.parse(text, { gfm: true, breaks: false });
  const safe = window.DOMPurify
    ? window.DOMPurify.sanitize(raw, { FORBID_TAGS: ['style'], FORBID_ATTR: ['style'] })
    : raw;
  return safe
    .replace(/<table>/g, '<div class="md-table-wrap"><table>')
    .replace(/<\/table>/g, '</table></div>')
    .replace(/<a /g, '<a target="_blank" rel="noopener noreferrer" ');
}

const REPORT_SKELETON = [
  '# 迭代概述', '', '一句话说明本轮目标、结果与关键结论。', '',
  '# 范围与条目清单', '', '- 计划内条目与迭代内新增条目', '',
  '# 产品设计', '', '关键交互、范围边界与取舍。', '',
  '# 技术实现', '', '方案、改动点、数据与接口变化。', '',
  '# 测试与验收', '', '验证方式、覆盖范围与结果。', '',
  '# 遗留与风险', '', '未完成事项、已知风险与后续建议。',
].join('\n');

function iterationBadge(it) {
  return badge(it.status_label || it.status, ITERATION_CLASS[it.status] || 'gray');
}

function executorCell(row) {
  if (!row.executor) return '—';
  if (row.executor.kind === 'agent') {
    return `<div class="cell-title">${esc(row.executor.name)}</div><div class="cell-sub">负责人 ${esc(row.executor.owner_name || (row.executor_owner && row.executor_owner.name) || '—')}</div>`;
  }
  return esc(row.executor.name);
}

function feedbackBadge(fb) {
  return badge(fb.status_label || fb.status, FEEDBACK_CLASS[fb.status] || 'gray');
}

function itemBadge(item) {
  return badge(item.status_label || item.status, ITEM_CLASS[item.status] || 'gray');
}

function stageBadge(it) {
  if (!it.stage) return '<span class="hint">—</span>';
  return badge(it.stage_label || it.stage, STAGE_CLASS[it.stage] || 'gray');
}

function typeBadge(item) {
  return badge(item.type_label || item.type, item.type === 'BUG' ? 'red' : 'blue');
}

function empty(title, note) {
  return `<div class="empty"><div class="empty-title">${esc(title)}</div><div>${esc(note || '')}</div></div>`;
}

function roles() {
  return state.me ? state.me.roles || [] : [];
}

function hasRole(...names) {
  const list = roles();
  return list.includes('project_admin') || names.some((r) => list.includes(r));
}

function isAdmin() {
  return roles().includes('project_admin');
}

function isArchived() {
  return Boolean(state.me && state.me.status === 'ARCHIVED');
}

function activeMemberships() {
  return state.memberships.filter((m) => m.status !== 'ARCHIVED');
}

function canCreateProject() {
  return state.memberships.some((m) => (m.roles || []).includes('project_admin'));
}

function toast(message, kind = '') {
  const root = $('#toast-root');
  const node = document.createElement('div');
  node.className = `toast ${kind}`;
  node.textContent = message;
  root.appendChild(node);
  setTimeout(() => node.remove(), 4200);
}

function errorToast(err) {
  let message = err && err.message ? err.message : '操作失败';
  if (err && err.details) {
    const detail = typeof err.details === 'string' ? err.details : JSON.stringify(err.details);
    if (detail && detail !== 'null') message += `（${detail}）`;
  }
  toast(message, 'error');
}

async function api(path, options = {}) {
  const { method = 'GET', body = null } = options;
  const headers = {};
  if (state.token) headers.Authorization = `Bearer ${state.token}`;
  if (state.projectKey) headers['X-Project-Key'] = state.projectKey;
  if (body !== null) headers['Content-Type'] = 'application/json';
  let response;
  try {
    response = await fetch(path, { method, headers, body: body === null ? undefined : JSON.stringify(body) });
  } catch (err) {
    throw new Error('无法连接服务器，请确认后端已启动');
  }
  let payload = null;
  try { payload = await response.json(); } catch (err) { payload = null; }
  if (response.status === 401) {
    clearSession();
    renderLogin('会话已失效，请重新登录');
    throw new Error('会话已失效');
  }
  if (!response.ok || !payload || payload.ok === false) {
    const info = (payload && payload.error) || {};
    const error = new Error(info.message || `请求失败（HTTP ${response.status}）`);
    error.code = info.code;
    error.details = info.details;
    if (info.code === 'PROJECT_ARCHIVED' && state.me) {
      state.me.status = 'ARCHIVED';
      const membership = state.memberships.find((m) => m.project_key === state.projectKey);
      if (membership) membership.status = 'ARCHIVED';
      renderShell();
      toast('该项目已被归档，当前为只读', 'error');
    }
    throw error;
  }
  return payload.data;
}

function clearSession() {
  state.token = '';
  state.account = null;
  state.memberships = [];
  state.me = null;
  state.members = [];
  localStorage.removeItem('itera.token');
}

/* ============================== 弹窗 ============================== */

function closeModal() {
  $('#modal-root').innerHTML = '';
}

function openModal({ title, sub = '', body = '', footer = '', wide = false, onMount = null }) {
  const root = $('#modal-root');
  root.innerHTML = `
    <div class="modal-overlay">
      <div class="modal ${wide ? 'wide' : ''}">
        <div class="modal-head">
          <div><div class="modal-title">${esc(title)}</div>${sub ? `<div class="modal-sub">${esc(sub)}</div>` : ''}</div>
          <button class="modal-close" data-close="1" aria-label="关闭">×</button>
        </div>
        <div class="modal-body">${body}</div>
        <div class="modal-foot">${footer}</div>
      </div>
    </div>`;
  root.querySelectorAll('[data-close]').forEach((el) => el.addEventListener('click', closeModal));
  const overlay = root.querySelector('.modal-overlay');
  overlay.addEventListener('mousedown', (event) => {
    if (event.target === overlay) closeModal();
  });
  if (onMount) onMount(root);
}

/* ============================== 登录 ============================== */

function renderLogin(message = '') {
  document.title = '登录 · itera';
  $('#root').innerHTML = `
    <div class="login-page">
      <div class="login-brand">
        <div>
          <div class="brand" style="padding:0">
            <div class="brand-mark">it</div>
            <div><div class="brand-name" style="color:#fff">itera</div><div class="brand-sub" style="color:rgba(255,255,255,.55)">Intelligent Iteration</div></div>
          </div>
          <h1>把反馈、需求与 BUG，编排成一轮可闭环的迭代。</h1>
          <p>问题反馈池 → 需求/BUG 池 → 迭代评审 → Agent 执行 → 研发完成 → 发布。所有动作留痕，规模约束由系统守住。</p>
          <div class="login-points">
            <span>两级池与一人拍板转正</span>
            <span>同一项目同时只有一个未闭环迭代</span>
            <span>Agent 通过十二条命令与 MCP 工具接入</span>
          </div>
        </div>
        <div class="login-foot" style="color:rgba(255,255,255,.5)">itera · 单机可跑的迭代管理内核</div>
      </div>
      <div class="login-panel">
        <div class="login-card">
          <h2>登录</h2>
          <div class="hint">使用项目成员账号进入工作台</div>
          ${message ? `<div class="notice error" style="margin-bottom:14px">${esc(message)}</div>` : ''}
          <form id="login-form" class="form">
            <div class="form-row">
              <label>账号</label>
              <input type="text" id="login-username" autocomplete="username" placeholder="请输入账号" autofocus>
            </div>
            <div class="form-row">
              <label>密码</label>
              <input type="password" id="login-password" autocomplete="current-password" placeholder="请输入密码">
            </div>
            <div class="form-error" id="login-error" style="display:none"></div>
            <button class="btn primary" type="submit" style="width:100%;margin-top:4px">进入工作台</button>
          </form>
          <div class="login-foot">首次运行请先执行 <span class="mono">python seed_demo.py</span> 初始化演示数据。</div>
        </div>
      </div>
    </div>`;

  $('#login-form').addEventListener('submit', async (event) => {
    event.preventDefault();
    const errorBox = $('#login-error');
    errorBox.style.display = 'none';
    try {
      const data = await fetch('/api/auth/login', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ username: $('#login-username').value.trim(), password: $('#login-password').value }),
      }).then(async (res) => {
        const payload = await res.json();
        if (!res.ok || !payload.ok) throw new Error((payload.error && payload.error.message) || '登录失败');
        return payload.data;
      });
      state.token = data.token;
      state.account = data.account;
      state.memberships = data.memberships || [];
      localStorage.setItem('itera.token', data.token);
      if (!state.memberships.some((m) => m.project_key === state.projectKey)) {
        state.projectKey = state.memberships.length ? state.memberships[0].project_key : '';
      }
      if (state.projectKey) localStorage.setItem('itera.project', state.projectKey);
      await boot();
    } catch (err) {
      errorBox.textContent = err.message;
      errorBox.style.display = 'block';
    }
  });
}

/* ============================== 启动与外壳 ============================== */

async function boot() {
  if (!state.token) return renderLogin();
  try {
    const me = await api('/api/auth/me', {});
    state.account = me.account;
    state.memberships = me.memberships || [];
    if (!state.memberships.length) {
      clearSession();
      return renderLogin('该账号还没有加入任何项目');
    }
    if (!state.memberships.some((m) => m.project_key === state.projectKey)) {
      state.projectKey = state.memberships[0].project_key;
      localStorage.setItem('itera.project', state.projectKey);
    }
    state.me = state.memberships.find((m) => m.project_key === state.projectKey);
    renderShell();
    await loadContext();
    await loadMemoryBadge();
    await route();
    loadNotifications();
  } catch (err) {
    if (state.token) errorToast(err);
  }
}

function renderShell() {
  const currentMembership = state.memberships.find((m) => m.project_key === state.projectKey);
  const visibleMemberships = state.showArchived
    ? state.memberships
    : activeMemberships();
  const archivedOption = currentMembership && currentMembership.status === 'ARCHIVED' && !state.showArchived
    ? `<option value="${esc(currentMembership.project_key)}" selected>（已归档）${esc(currentMembership.project_name)}</option>`
    : '';
  const options = archivedOption + visibleMemberships.map((m) =>
    `<option value="${esc(m.project_key)}" ${m.project_key === state.projectKey ? 'selected' : ''}>${m.status === 'ARCHIVED' ? '（已归档）' : ''}${esc(m.project_name)}</option>`
  ).join('');
  $('#root').innerHTML = `
    <div class="app">
      <aside class="sidebar">
        <div class="brand">
          <div class="brand-mark">it</div>
          <div><div class="brand-name">itera</div><div class="brand-sub">智能迭代系统</div></div>
        </div>
        <div class="project-switch">
          <label>当前项目</label>
          <select id="project-select">${options}</select>
          ${state.memberships.some((m) => m.status === 'ARCHIVED') ? `<label class="check" style="margin-top:6px"><input type="checkbox" id="show-archived" ${state.showArchived ? 'checked' : ''}>显示已归档</label>` : ''}
          ${canCreateProject() ? '<button class="btn sm ghost" id="new-project-btn" style="width:100%;margin-top:6px">＋ 新建项目</button>' : ''}
        </div>
        <nav class="nav" id="nav">
          <a href="#/dashboard" data-nav="dashboard"><span class="nav-icon">◧</span>迭代看板</a>
          <a href="#/feedback" data-nav="feedback"><span class="nav-icon">✎</span>问题反馈池</a>
          <a href="#/items" data-nav="items"><span class="nav-icon">▤</span>需求/BUG 池</a>
          <a href="#/iterations" data-nav="iterations"><span class="nav-icon">◫</span>迭代</a>
          <a href="#/memory" data-nav="memory"><span class="nav-icon">◇</span>项目记忆<span class="badge amber" id="memory-pending-badge" style="display:none;margin-left:auto">0</span></a>
          <a href="#/agent-guide" data-nav="agent-guide"><span class="nav-icon">⌁</span>Agent 接入</a>
          <a href="#/settings" data-nav="settings"><span class="nav-icon">⚙</span>成员与设置</a>
        </nav>
        <div class="sidebar-foot">
          <div class="who">
            <div class="avatar">${esc(initials(state.account && state.account.display_name))}</div>
            <div style="min-width:0">
              <div class="who-name">${esc((state.account && state.account.display_name) || '')}</div>
              <div class="who-role">${esc((state.me && state.me.role_labels || []).join(' / '))}</div>
            </div>
          </div>
          <button class="btn sm ghost logout" id="logout-btn">退出登录</button>
        </div>
      </aside>
      <main class="main">
        <header class="topbar">
          <div><div class="page-title" id="page-title">迭代看板</div><div class="page-sub" id="page-sub"></div></div>
          <div class="topbar-actions">
            <button class="btn sm" id="notify-btn">通知 <span id="notify-count" class="badge gray" style="display:none">0</span></button>
          </div>
        </header>
        ${isArchived() ? `<div class="notice" style="margin:12px 16px 0;display:flex;gap:12px;align-items:center;justify-content:space-between"><span>该项目已归档，页面为只读。可在「成员与设置」中恢复，或切换到其他项目。</span>${isAdmin() ? '<a class="btn sm" href="#/settings">恢复项目</a>' : ''}</div>` : ''}
        <div class="content" id="view"></div>
      </main>
    </div>`;

  $('#project-select').addEventListener('change', async (event) => {
    state.projectKey = event.target.value;
    localStorage.setItem('itera.project', state.projectKey);
    state.me = state.memberships.find((m) => m.project_key === state.projectKey);
    renderShell();
    await loadContext();
    await loadMemoryBadge();
    await route();
    loadNotifications();
  });
  $('#show-archived')?.addEventListener('change', (event) => {
    state.showArchived = event.target.checked;
    renderShell();
    route();
  });
  $('#new-project-btn')?.addEventListener('click', openCreateProject);
  $('#logout-btn').addEventListener('click', async () => {
    try { await api('/api/auth/logout', { method: 'POST' }); } catch (err) { /* 忽略 */ }
    clearSession();
    renderLogin();
  });
  $('#notify-btn').addEventListener('click', openNotifications);
}

async function loadContext() {
  const [members, meta] = await Promise.all([
    api(`/api/projects/${encodeURIComponent(state.projectKey)}/members`),
    api(`/api/projects/${encodeURIComponent(state.projectKey)}/meta`),
  ]);
  state.members = members;
  state.meta = meta;
}

function setPage(title, sub) {
  const titleEl = $('#page-title');
  if (titleEl) titleEl.textContent = title;
  const subEl = $('#page-sub');
  if (subEl) subEl.textContent = sub || '';
  document.title = `${title} · itera`;
}

/* ============================== 路由 ============================== */

async function route() {
  if (!state.token) return renderLogin();
  if (!$('#view')) {
    renderShell();
    await loadContext();
  }
  const raw = (location.hash || '#/dashboard').replace(/^#\/?/, '');
  const parts = raw.split('/').filter(Boolean);
  const page = parts[0] || 'dashboard';
  $$('#nav a').forEach((link) => link.classList.toggle('active', link.dataset.nav === page));
  const view = $('#view');
  view.innerHTML = '<div class="empty">加载中…</div>';
  try {
    if (page === 'dashboard') await viewDashboard();
    else if (page === 'feedback') await viewFeedback();
    else if (page === 'items') await viewItems();
    else if (page === 'iterations' && parts[1] && parts[2] === 'feedback') await viewIterationFeedback(parts[1]);
    else if (page === 'iterations' && parts[1]) await viewIterationDetail(parts[1]);
    else if (page === 'iterations') await viewIterations();
    else if (page === 'memory') await viewMemory();
    else if (page === 'agent-guide') await viewAgentGuide();
    else if (page === 'settings') await viewSettings();
    else { view.innerHTML = empty('页面不存在', '请从左侧导航进入。'); }
  } catch (err) {
    view.innerHTML = `<div class="notice error">加载失败：${esc(err.message)}</div>`;
  }
}

window.addEventListener('hashchange', route);

/* ============================== 迭代看板 ============================== */

async function viewDashboard() {
  setPage('迭代看板', '当前项目的池子健康度与迭代进展');
  const data = await api(`/api/projects/${encodeURIComponent(state.projectKey)}/overview`);
  const it = data.current_iteration;
  const fc = data.feedback_counts || {};
  const ic = data.item_counts || {};
  const pendingFeedback = (fc.RECEIVED || 0) + (fc.TRIAGING || 0) + (fc.NEED_INFO || 0);
  const pendingItems = ic.PENDING || 0;

  const iterationCard = it ? `
    <div class="card">
      <div class="it-hero">
        <div style="min-width:0">
          <div class="hint">当前未闭环迭代</div>
          <h2 style="margin-top:3px">${esc(it.iteration_no)}</h2>
          <div class="sub">${esc(it.goal_period || '未设置阶段目标')} · 策略版本 v${it.strategy_version} · 第 ${it.revision} 版</div>
          <div class="item-badges" style="margin-top:10px">${iterationBadge(it)} ${stageBadge(it)} ${it.executor ? badge(`执行：${it.executor.name}`, 'gray') : badge('尚未接取', 'gray')}</div>
        </div>
        <div class="it-hero-right">
          <div class="count-strip">
            <div><div class="n">${it.counts.total}</div><div class="l">条目 / 上限 ${it.counts.limit}</div></div>
            <div><div class="n">${it.counts.extra}</div><div class="l">迭代内新增</div></div>
            <div><div class="n">${it.counts.below_min ? it.counts.below_min : 0}</div><div class="l">距最小填充</div></div>
          </div>
          <a class="btn primary" href="#/iterations/${encodeURIComponent(it.iteration_no)}">查看迭代</a>
        </div>
      </div>
      <div class="card-body" style="padding-top:0">
        ${it.progress.text ? `
          <div class="progress-line">
            <span class="progress-mark"></span>
            <div><div class="progress-text">${esc(it.progress.text)}</div>
              <div class="progress-meta">${esc((it.progress.by && it.progress.by.name) || '')} · ${fmtTime(it.progress.updated_at)}</div>
            </div>
          </div>` : '<div class="notice">执行主理还没有写入一句话进展。</div>'}
      </div>
    </div>` : `
    <div class="card"><div class="card-body">
      <div class="empty" style="padding:18px 0">
        <div class="empty-title">当前没有未闭环迭代</div>
        <div style="margin-bottom:14px">可以从需求/BUG 池挑选条目，人工创建；也可以由 Agent 通过 C3 命令创建草案。</div>
        <div class="btn-row" style="justify-content:center">
          <button class="btn primary" id="dash-create-iteration">创建迭代</button>
          <a class="btn" href="#/items">查看需求/BUG 池</a>
        </div>
      </div>
    </div></div>`;

  $('#view').innerHTML = `
    ${iterationCard}
    <div class="grid cols-4 section-gap">
      <div class="card stat"><div class="stat-label">待处理反馈</div><div class="stat-value">${pendingFeedback}</div><div class="stat-note">已接收 ${fc.RECEIVED || 0} · 评估中 ${fc.TRIAGING || 0} · 待补充 ${fc.NEED_INFO || 0}</div></div>
      <div class="card stat"><div class="stat-label">池内待处理条目</div><div class="stat-value">${pendingItems}</div><div class="stat-note">需求 ${(data.pending_type_counts || {}).REQ || 0} · 缺陷 ${(data.pending_type_counts || {}).BUG || 0}</div></div>
      <div class="card stat"><div class="stat-label">已转正反馈</div><div class="stat-value">${fc.PROMOTED || 0}</div><div class="stat-note">本项目的累计转正数</div></div>
      <div class="card stat"><div class="stat-label">已完成条目</div><div class="stat-value">${ic.DONE || 0}</div><div class="stat-note">已随迭代完成</div></div>
    </div>
    <div class="split section-gap">
      <div class="card">
        <div class="card-head"><div><div class="card-title">最近反馈</div><div class="card-sub">点击查看详情并评估、转正或结案</div></div>
          <div class="btn-row"><button class="btn sm" id="dash-new-feedback">录入反馈</button><a class="btn sm ghost" href="#/feedback">全部</a></div>
        </div>
        <div class="list" id="dash-feedback-list">
          ${(data.recent_feedback || []).length ? data.recent_feedback.map((fb) => `
            <div class="list-item clickable" data-feedback="${esc(fb.feedback_no)}">
              <div style="min-width:0"><div class="list-title">${esc(fb.title)}</div><div class="list-meta">${esc(fb.feedback_no)} · ${esc(fb.source_label)} · ${fmtTime(fb.created_at)}</div></div>
              <div>${feedbackBadge(fb)}</div>
            </div>`).join('') : empty('暂无反馈', '客户可通过项目的公开反馈入口提交。')}
        </div>
      </div>
      <div class="card">
        <div class="card-head"><div><div class="card-title">池内待处理</div><div class="card-sub">按象限优先级查看</div></div><a class="btn sm ghost" href="#/items">全部</a></div>
        <div class="list">
          ${(data.pending_items || []).length ? data.pending_items.map((item) => `
            <div class="list-item clickable" data-item="${esc(item.item_no)}">
              <div style="min-width:0"><div class="list-title">${esc(item.title)}</div><div class="list-meta">${esc(item.item_no)} · ${esc(item.domain || '未定功能域')} · ${esc(item.quadrant)}</div></div>
              <div class="item-badges">${typeBadge(item)} ${badge(item.priority, 'gray')}</div>
            </div>`).join('') : empty('池内没有待处理条目', '可以从问题反馈池转正，或直接录入需求/BUG。')}
        </div>
      </div>
    </div>
    <div class="card section-gap">
      <div class="card-head"><div><div class="card-title">最近迭代</div><div class="card-sub">同一项目同时只允许一个未闭环迭代</div></div><a class="btn sm ghost" href="#/iterations">全部</a></div>
      <div class="table-wrap"><table>
        <thead><tr><th>迭代</th><th>状态</th><th>条目</th><th>执行主理</th><th>创建时间</th></tr></thead>
        <tbody>${(data.recent_iterations || []).length ? data.recent_iterations.map((row) => `
          <tr class="clickable" data-iteration="${esc(row.iteration_no)}">
            <td><div class="cell-title">${esc(row.iteration_no)}</div><div class="cell-sub">${esc(row.goal_period || '')}</div>
          ${['DEV_DONE', 'RELEASED'].includes(row.status) ? `<div class="cell-sub">${row.has_report ? badge('已附报告', 'green') : badge('未附报告', 'gray')}</div>` : ''}</td>
            <td>${iterationBadge(row)}</td>
            <td>${row.counts.total}</td>
            <td>${executorCell(row)}</td>
            <td class="nowrap">${fmtTime(row.created_at)}</td>
          </tr>`).join('') : `<tr><td colspan="5">${empty('还没有迭代', '')}</td></tr>`}</tbody>
      </table></div>
    </div>`;

  $$('[data-feedback]').forEach((el) => el.addEventListener('click', () => openFeedback(el.dataset.feedback)));
  $$('[data-item]').forEach((el) => el.addEventListener('click', () => openItem(el.dataset.item)));
  $$('[data-iteration]').forEach((el) => el.addEventListener('click', () => { location.hash = `#/iterations/${el.dataset.iteration}`; }));
  const createBtn = $('#dash-create-iteration');
  if (createBtn) createBtn.addEventListener('click', openCreateIteration);
  $('#dash-new-feedback').addEventListener('click', openCreateFeedback);
}

/* ============================== 问题反馈池 ============================== */

async function viewFeedback() {
  setPage('问题反馈池', '客户提交的问题先在这里评估与补齐信息，再转正为需求/BUG');
  const params = new URLSearchParams();
  if (feedbackFilter.status) params.set('status', feedbackFilter.status);
  if (feedbackFilter.q) params.set('q', feedbackFilter.q);
  const data = await api(`/api/projects/${encodeURIComponent(state.projectKey)}/feedback?${params.toString()}`);
  const counts = data.counts || {};
  const statuses = data.statuses || {};
  const total = Object.values(counts).reduce((sum, n) => sum + n, 0);
  const tabs = [['', '全部', total], ...Object.entries(statuses).map(([key, label]) => [key, label, counts[key] || 0])];

  $('#view').innerHTML = `
    <div class="toolbar">
      <div class="filters">
        <div class="tabs" id="fb-tabs">${tabs.map(([key, label, n]) => `<button data-status="${key}" class="${feedbackFilter.status === key ? 'active' : ''}">${esc(label)} <span class="hint">${n}</span></button>`).join('')}</div>
      </div>
      <div class="filters">
        <input class="search" id="fb-search" placeholder="搜索编号、标题或描述" value="${esc(feedbackFilter.q)}">
        <button class="btn primary" id="fb-new">录入反馈</button>
      </div>
    </div>
    <div class="card">
      <div class="table-wrap"><table>
        <thead><tr><th>反馈编号</th><th>标题</th><th>状态</th><th>来源</th><th>联系人</th><th>提交时间</th></tr></thead>
        <tbody>${(data.items || []).length ? data.items.map((fb) => `
          <tr class="clickable" data-feedback="${esc(fb.feedback_no)}">
            <td class="mono nowrap">${esc(fb.feedback_no)}</td>
            <td><div class="cell-title">${esc(fb.title)}</div><div class="cell-sub">${esc((fb.description || '').slice(0, 48))}</div></td>
            <td>${feedbackBadge(fb)}</td>
            <td class="nowrap">${esc(fb.source_label)}</td>
            <td class="nowrap">${esc(fb.contact || '—')}</td>
            <td class="nowrap">${fmtTime(fb.created_at)}</td>
          </tr>`).join('') : `<tr><td colspan="6">${empty('没有符合条件的反馈', '调整筛选条件或从公开入口提交新反馈。')}</td></tr>`}</tbody>
      </table></div>
    </div>`;

  $$('#fb-tabs button').forEach((button) => button.addEventListener('click', () => {
    feedbackFilter.status = button.dataset.status;
    viewFeedback().catch(errorToast);
  }));
  let timer = null;
  $('#fb-search').addEventListener('input', (event) => {
    clearTimeout(timer);
    timer = setTimeout(() => { feedbackFilter.q = event.target.value.trim(); viewFeedback().catch(errorToast); }, 260);
  });
  $('#fb-new').addEventListener('click', openCreateFeedback);
  $$('[data-feedback]').forEach((el) => el.addEventListener('click', () => openFeedback(el.dataset.feedback)));
}

function evaluationHtml(evaluations) {
  if (!evaluations || !evaluations.length) return '<div class="hint">还没有评估记录。</div>';
  return evaluations.map((evaluation) => {
    const data = evaluation.data || {};
    const bits = [];
    if (data.conclusion) bits.push(`<div><strong>结论：</strong>${esc(data.conclusion)}</div>`);
    if (data.reproduced !== undefined) bits.push(`<div><strong>复现：</strong>${data.reproduced ? '可复现' : '未复现'}</div>`);
    if (data.risk) bits.push(`<div><strong>风险：</strong>${esc(data.risk)}</div>`);
    if (Array.isArray(data.missing) && data.missing.length) bits.push(`<div><strong>缺失：</strong>${esc(data.missing.join('、'))}</div>`);
    const known = ['conclusion', 'reproduced', 'risk', 'missing'];
    const extra = Object.fromEntries(Object.entries(data).filter(([key]) => !known.includes(key)));
    return `<div style="padding:10px 0;border-bottom:1px solid var(--line)">
      <div class="hint">${esc((evaluation.evaluator && evaluation.evaluator.name) || '')} · ${fmtTime(evaluation.updated_at)}</div>
      <div style="font-size:13px;margin-top:4px;display:grid;gap:2px">${bits.join('') || '<span class="hint">未填写结论字段</span>'}</div>
      ${Object.keys(extra).length ? `<details style="margin-top:6px"><summary class="hint">完整评估字段</summary><pre class="report" style="margin-top:6px">${esc(JSON.stringify(extra, null, 2))}</pre></details>` : ''}
    </div>`;
  }).join('');
}

const MAX_IMAGE_FILES = 6;
const MAX_IMAGE_BYTES = 10 * 1024 * 1024;

function imageSrc(image, thumb = true) {
  const raw = (thumb ? image.signed_thumb_url : image.signed_url) || image.original_url || '';
  try {
    const parsed = new URL(raw, window.location.origin);
    return window.location.origin + parsed.pathname + parsed.search;
  } catch (err) { return raw; }
}

function imageGalleryHtml(images, canWrite) {
  const list = images || [];
  const thumbs = list.map((image, index) => `
    <div class="image-thumb">
      <button type="button" class="image-open" data-image-index="${index}" title="${esc(`${image.width}×${image.height} · ${Math.round((image.size || 0) / 1024)}KB`)}">
        <img src="${esc(imageSrc(image, true))}" alt="图片 ${index + 1}" loading="lazy">
      </button>
      ${canWrite ? `<button type="button" class="image-del" data-image-delete="${esc(image.id)}" title="删除">×</button>` : ''}
    </div>`).join('');
  const add = canWrite
    ? `<label class="image-add"><input type="file" accept="image/png,image/jpeg,image/webp,image/gif" multiple hidden data-image-input>＋ 添加图片</label>`
    : '';
  return `<div class="image-gallery">${thumbs}${add}</div>
    <div class="hint" style="margin-top:6px">最多 ${MAX_IMAGE_FILES} 张，单张不超过 10MB；点击缩略图查看原图。</div>`;
}

function openLightbox(images, startIndex) {
  const list = images || [];
  if (!list.length) return;
  let current = Math.max(0, Math.min(startIndex || 0, list.length - 1));
  const overlay = document.createElement('div');
  overlay.className = 'lightbox';
  overlay.innerHTML = `
    <button type="button" class="lightbox-close" title="关闭">×</button>
    <button type="button" class="lightbox-nav prev" title="上一张">‹</button>
    <img alt="原图">
    <button type="button" class="lightbox-nav next" title="下一张">›</button>
    <div class="lightbox-caption"></div>`;
  document.body.appendChild(overlay);
  const img = overlay.querySelector('img');
  const caption = overlay.querySelector('.lightbox-caption');
  const render = () => {
    const image = list[current];
    img.src = imageSrc(image, false);
    caption.textContent = `${current + 1} / ${list.length} · ${image.width}×${image.height} · ${Math.round((image.size || 0) / 1024)}KB`;
  };
  const step = (delta) => { current = (current + delta + list.length) % list.length; render(); };
  const close = () => {
    overlay.remove();
    document.removeEventListener('keydown', onKey);
  };
  const onKey = (event) => {
    if (event.key === 'Escape') close();
    if (event.key === 'ArrowLeft') step(-1);
    if (event.key === 'ArrowRight') step(1);
  };
  overlay.addEventListener('click', (event) => { if (event.target === overlay) close(); });
  overlay.querySelector('.lightbox-close').addEventListener('click', close);
  overlay.querySelector('.prev').addEventListener('click', () => step(-1));
  overlay.querySelector('.next').addEventListener('click', () => step(1));
  document.addEventListener('keydown', onKey);
  render();
}

function mountImageGallery(root, { ownerType, ownerNo, images, canWrite, onChanged }) {
  const list = images || [];
  $$('[data-image-index]', root).forEach((button) => {
    button.addEventListener('click', () => openLightbox(list, Number(button.dataset.imageIndex)));
  });
  $$('[data-image-delete]', root).forEach((button) => {
    button.addEventListener('click', async () => {
      if (!confirm('确认删除这张图片？')) return;
      try {
        await api(`/api/images/${encodeURIComponent(button.dataset.imageDelete)}`, { method: 'DELETE' });
        toast('图片已删除', 'success');
        if (onChanged) onChanged();
      } catch (err) { errorToast(err); }
    });
  });
  const input = $('[data-image-input]', root);
  if (!input) return;
  input.addEventListener('change', async () => {
    const files = Array.from(input.files || []);
    input.value = '';
    for (const file of files) {
      if (!['image/png', 'image/jpeg', 'image/webp', 'image/gif'].includes(file.type)) {
        toast(`「${file.name}」不是支持的图片格式`, 'error');
        continue;
      }
      if (file.size > MAX_IMAGE_BYTES) {
        toast(`「${file.name}」超过 10MB`, 'error');
        continue;
      }
      try {
        const content = await new Promise((resolve, reject) => {
          const reader = new FileReader();
          reader.onload = () => resolve(String(reader.result || ''));
          reader.onerror = () => reject(new Error('读取图片失败'));
          reader.readAsDataURL(file);
        });
        await api(`/api/projects/${encodeURIComponent(state.projectKey)}/images`, {
          method: 'POST',
          body: { owner_type: ownerType, owner_no: ownerNo, filename: file.name, content_base64: content },
        });
        toast('图片已上传', 'success');
      } catch (err) { errorToast(err); }
    }
    if (onChanged) onChanged();
  });
}

async function openFeedback(feedbackNo) {
  try {
    const fb = await api(`/api/feedback/${encodeURIComponent(feedbackNo)}`);
    const terminal = ['PROMOTED', 'CLOSED'].includes(fb.status);
    const canWrite = !isArchived() && !roles().includes('observer');
    const actions = [];
    if (!terminal && canWrite) {
      actions.push('<button class="btn" data-eval>写入评估</button>');
      if (['RECEIVED', 'NEED_INFO'].includes(fb.status)) actions.push('<button class="btn" data-triaging>开始评估</button>');
      if (fb.status === 'TRIAGING') actions.push('<button class="btn" data-needinfo>标记待补充</button>');
      if (['TRIAGING', 'NEED_INFO'].includes(fb.status) && !roles().includes('observer')) {
        actions.push('<button class="btn primary" data-promote>转正为需求/BUG</button>');
      }
      actions.push('<button class="btn danger" data-close>结案</button>');
    }
    openModal({
      title: fb.title,
      sub: `${fb.feedback_no} · ${fb.source_label} · ${fmtTime(fb.created_at)}`,
      wide: true,
      body: `
        <div class="item-badges" style="margin-bottom:14px">${feedbackBadge(fb)} ${fb.promoted_to ? badge(`已转正：${fb.promoted_to}`, 'green') : ''} ${fb.close_reason ? badge(`结案：${fb.close_reason}`, 'gray') : ''}</div>
        <dl class="kv">
          <dt>问题描述</dt><dd style="white-space:pre-wrap">${esc(fb.description)}</dd>
          <dt>联系人</dt><dd>${esc(fb.contact || '—')}</dd>
          <dt>环境信息</dt><dd>${esc(fb.environment || '—')}</dd>
          <dt>转正条目</dt><dd>${fb.promoted_to ? `<a href="#/items">${esc(fb.promoted_to)}</a>` : '—'}</dd>
          <dt>结案原因</dt><dd>${esc(fb.close_reason || '—')}</dd>
        </dl>
        <div style="margin-top:18px"><div class="card-title" style="font-size:13px;margin-bottom:6px">图片附件</div>${imageGalleryHtml(fb.images, canWrite)}</div>
        <div style="margin-top:18px"><div class="card-title" style="font-size:13px;margin-bottom:4px">关联条目</div>
          ${(fb.related_items || []).length ? `<div class="list">${fb.related_items.map((item) => `<div class="list-item" style="padding:9px 0"><div><div class="list-title">${esc(item.title)}</div><div class="list-meta">${esc(item.item_no)}</div></div>${typeBadge(item)}</div>`).join('')}</div>` : '<div class="hint">暂无关联条目</div>'}
        </div>
        <div style="margin-top:18px"><div class="card-title" style="font-size:13px;margin-bottom:4px">评估记录</div>${evaluationHtml(fb.evaluations)}</div>`,
      footer: `<div class="left btn-row">${actions.join('')}</div><button class="btn ghost" data-close>关闭</button>`,
      onMount: (root) => {
        const evalBtn = $('[data-eval]', root);
        if (evalBtn) evalBtn.addEventListener('click', () => openEvaluationForm('feedback', fb.feedback_no, () => openFeedback(fb.feedback_no)));
        const triaging = $('[data-triaging]', root);
        if (triaging) triaging.addEventListener('click', () => changeFeedbackStatus(fb.feedback_no, 'TRIAGING'));
        const needInfo = $('[data-needinfo]', root);
        if (needInfo) needInfo.addEventListener('click', () => changeFeedbackStatus(fb.feedback_no, 'NEED_INFO'));
        const promote = $('[data-promote]', root);
        if (promote) promote.addEventListener('click', () => openPromoteForm(fb));
        const closeBtn = $('[data-close]', root);
        if (closeBtn) closeBtn.addEventListener('click', () => openCloseFeedback(fb));
        mountImageGallery(root, {
          ownerType: 'feedback',
          ownerNo: fb.feedback_no,
          images: fb.images || [],
          canWrite,
          onChanged: () => { closeModal(); openFeedback(fb.feedback_no); },
        });
      },
    });
  } catch (err) { errorToast(err); }
}

async function changeFeedbackStatus(feedbackNo, status) {
  try {
    await api(`/api/feedback/${encodeURIComponent(feedbackNo)}/status`, { method: 'POST', body: { status } });
    closeModal();
    toast('反馈状态已更新', 'success');
    await route();
  } catch (err) { errorToast(err); }
}

function openEvaluationForm(targetType, targetNo, onDone) {
  openModal({
    title: '写入评估',
    sub: targetType === 'feedback' ? '记录评估结论，不改变反馈状态' : '需求/BUG 池条目评估',
    body: `
      <form class="form" id="eval-form">
        <div class="form-row"><label>评估结论<span class="req">*</span></label><textarea id="eval-conclusion" placeholder="例如：可复现，属缺陷；或需求成立，建议纳入本轮"></textarea></div>
        <div class="form-row two">
          <div class="form-row"><label>是否复现</label><select id="eval-reproduced"><option value="true">可复现</option><option value="false">未复现</option></select></div>
          <div class="form-row"><label>风险提示</label><input type="text" id="eval-risk" placeholder="可选"></div>
        </div>
        <div class="form-row"><label>缺失信息（逗号分隔）</label><input type="text" id="eval-missing" placeholder="可选，例如：复现步骤, 浏览器版本"></div>
        <div class="form-row"><label>建议动作</label><input type="text" id="eval-suggestion" placeholder="可选，例如：转正为 BUG，纳入下一轮"></div>
      </form>`,
    footer: '<button class="btn ghost" data-close>取消</button><button class="btn primary" id="eval-save">保存评估</button>',
    onMount: (root) => {
      $('#eval-save', root).addEventListener('click', async () => {
        const conclusion = $('#eval-conclusion', root).value.trim();
        if (!conclusion) return toast('请填写评估结论', 'error');
        const missing = $('#eval-missing', root).value.split(',').map((s) => s.trim()).filter(Boolean);
        const evaluation = {
          conclusion,
          reproduced: $('#eval-reproduced', root).value === 'true',
          risk: $('#eval-risk', root).value.trim() || undefined,
          missing: missing.length ? missing : undefined,
          suggestion: $('#eval-suggestion', root).value.trim() || undefined,
        };
        try {
          const path = targetType === 'feedback'
            ? `/api/feedback/${encodeURIComponent(targetNo)}/evaluate`
            : `/api/work-items/${encodeURIComponent(targetNo)}/evaluate`;
          await api(path, { method: 'POST', body: { evaluation } });
          closeModal();
          toast('评估已保存', 'success');
          await route();
          if (onDone) onDone();
        } catch (err) { errorToast(err); }
      });
    },
  });
}

function openPromoteForm(fb) {
  openModal({
    title: '转正为需求/BUG',
    sub: `${fb.feedback_no} · 转正后进入需求/BUG 池，来源反馈会一并挂载`,
    wide: true,
    body: `
      <form class="form" id="promote-form">
        <div class="form-row two">
          <div class="form-row"><label>类型<span class="req">*</span></label><select id="pm-type"><option value="BUG">缺陷</option><option value="REQ">需求</option></select></div>
          <div class="form-row"><label>功能域<span class="req">*</span></label><input type="text" id="pm-domain" placeholder="例如：客户管理"></div>
        </div>
        <div class="form-row"><label>标题<span class="req">*</span></label><input type="text" id="pm-title" value="${esc(fb.title)}"></div>
        <div class="form-row"><label>描述<span class="req">*</span></label><textarea id="pm-description">${esc(fb.description)}</textarea></div>
        <div class="form-row three">
          <div class="form-row"><label>影响面</label><select id="pm-impact"><option value="SOME">部分用户</option><option value="MOST">多数用户</option><option value="ALL">全部用户</option><option value="SINGLE">单个用户</option></select></div>
          <div class="form-row"><label>严重度</label><select id="pm-severity"><option value="MEDIUM">一般</option><option value="HIGH">严重</option><option value="BLOCKER">阻断</option><option value="LOW">轻微</option></select></div>
          <div class="form-row"><label>标签</label>
            <div style="display:flex;gap:12px;padding-top:7px"><label class="check"><input type="checkbox" id="pm-important">重要</label><label class="check"><input type="checkbox" id="pm-urgent">紧急</label></div>
          </div>
        </div>
        <div class="form-row"><label>验收口径<span class="req">*</span></label><textarea id="pm-acceptance" placeholder="写明可判定的验收标准"></textarea></div>
        <div class="form-row"><label>前置说明</label><input type="text" id="pm-prereq" placeholder="可选，例如：依赖客户资料字段确认"></div>
        <div class="form-error" id="pm-error" style="display:none"></div>
      </form>`,
    footer: '<button class="btn ghost" data-close>取消</button><button class="btn primary" id="pm-save">确认转正</button>',
    onMount: (root) => {
      $('#pm-save', root).addEventListener('click', async () => {
        const errorBox = $('#pm-error', root);
        errorBox.style.display = 'none';
        const body = {
          type: $('#pm-type', root).value,
          domain: $('#pm-domain', root).value.trim(),
          title: $('#pm-title', root).value.trim(),
          description: $('#pm-description', root).value.trim(),
          impact: $('#pm-impact', root).value,
          severity: $('#pm-severity', root).value,
          importance: $('#pm-important', root).checked,
          urgency: $('#pm-urgent', root).checked,
          acceptance: $('#pm-acceptance', root).value.trim(),
          prereq_note: $('#pm-prereq', root).value.trim() || undefined,
        };
        if (!body.domain || !body.acceptance) {
          errorBox.textContent = '功能域与验收口径是转正硬条件';
          errorBox.style.display = 'block';
          return;
        }
        try {
          const result = await api(`/api/feedback/${encodeURIComponent(fb.feedback_no)}/promote`, { method: 'POST', body });
          closeModal();
          toast(`已转正为 ${result.work_item.item_no}`, 'success');
          await route();
        } catch (err) { errorToast(err); }
      });
    },
  });
}

function openCloseFeedback(fb) {
  const reasons = (state.meta && state.meta.close_reasons) || ['非问题', '无法复现', '重复', '提交方撤回'];
  openModal({
    title: '结案反馈',
    sub: fb.feedback_no,
    body: `<div class="form"><div class="form-row"><label>结案原因<span class="req">*</span></label><select id="close-reason">${reasons.map((r) => `<option value="${esc(r)}">${esc(r)}</option>`).join('')}</select></div></div>`,
    footer: '<button class="btn ghost" data-close>取消</button><button class="btn danger" id="close-save">确认结案</button>',
    onMount: (root) => {
      $('#close-save', root).addEventListener('click', async () => {
        try {
          await api(`/api/feedback/${encodeURIComponent(fb.feedback_no)}/close`, { method: 'POST', body: { reason: $('#close-reason', root).value } });
          closeModal();
          toast('反馈已结案', 'success');
          await route();
        } catch (err) { errorToast(err); }
      });
    },
  });
}

function openCreateFeedback() {
  openModal({
    title: '录入反馈',
    sub: '成员代客户录入，来源标记为成员录入',
    body: `
      <form class="form" id="feedback-create-form">
        <div class="form-row"><label>标题<span class="req">*</span></label><input type="text" id="cf-title"></div>
        <div class="form-row"><label>描述<span class="req">*</span></label><textarea id="cf-description"></textarea></div>
        <div class="form-row two">
          <div class="form-row"><label>联系人</label><input type="text" id="cf-contact" placeholder="可选"></div>
          <div class="form-row"><label>环境信息</label><input type="text" id="cf-environment" placeholder="可选"></div>
        </div>
        <div class="form-error" id="cf-error" style="display:none"></div>
      </form>`,
    footer: '<button class="btn ghost" data-close>取消</button><button class="btn primary" id="cf-save">保存</button>',
    onMount: (root) => {
      $('#cf-save', root).addEventListener('click', async () => {
        const title = $('#cf-title', root).value.trim();
        const description = $('#cf-description', root).value.trim();
        if (!title || !description) return toast('标题与描述必填', 'error');
        try {
          await api(`/api/projects/${encodeURIComponent(state.projectKey)}/feedback`, {
            method: 'POST',
            body: { title, description, contact: $('#cf-contact', root).value.trim(), environment: $('#cf-environment', root).value.trim() },
          });
          closeModal();
          toast('反馈已录入', 'success');
          await route();
        } catch (err) { errorToast(err); }
      });
    },
  });
}

/* ============================== 需求 / BUG 池 ============================== */

async function viewItems() {
  setPage('需求/BUG 池', '评估、编辑并维护准备进入迭代的条目');
  const params = new URLSearchParams();
  if (itemFilter.status) params.set('status', itemFilter.status);
  if (itemFilter.type) params.set('type', itemFilter.type);
  if (itemFilter.q) params.set('q', itemFilter.q);
  const data = await api(`/api/projects/${encodeURIComponent(state.projectKey)}/work-items?${params.toString()}`);
  const counts = data.counts || {};
  const tabs = [['', '全部'], ['PENDING', '待处理'], ['SCHEDULED', '已排期'], ['DONE', '已完成'], ['CLOSED', '已关闭']];

  $('#view').innerHTML = `
    <div class="toolbar">
      <div class="filters">
        <div class="tabs" id="item-tabs">${tabs.map(([key, label]) => `<button data-status="${key}" class="${itemFilter.status === key ? 'active' : ''}">${label} <span class="hint">${key ? (counts[key] || 0) : ''}</span></button>`).join('')}</div>
        <select id="item-type" style="width:110px"><option value="">全部类型</option><option value="REQ" ${itemFilter.type === 'REQ' ? 'selected' : ''}>需求</option><option value="BUG" ${itemFilter.type === 'BUG' ? 'selected' : ''}>缺陷</option></select>
      </div>
      <div class="filters">
        <input class="search" id="item-search" placeholder="搜索编号、标题或描述" value="${esc(itemFilter.q)}">
        ${hasRole('requirement_admin') ? '<button class="btn primary" id="item-new">录入条目</button>' : ''}
      </div>
    </div>
    <div class="card">
      <div class="table-wrap"><table>
        <thead><tr><th>条目</th><th>类型</th><th>象限</th><th>状态</th><th>所属迭代</th><th>来源</th><th>更新时间</th></tr></thead>
        <tbody>${(data.items || []).length ? data.items.map((item) => `
          <tr class="clickable" data-item="${esc(item.item_no)}">
            <td><div class="cell-title">${esc(item.title)}</div><div class="cell-sub mono">${esc(item.item_no)} · ${esc(item.domain || '未定功能域')}</div></td>
            <td>${typeBadge(item)}</td>
            <td class="nowrap">${badge(item.priority, item.quadrant === 'Q1' ? 'red' : item.quadrant === 'Q2' ? 'amber' : 'gray')} <span class="hint">${esc(item.quadrant)}</span></td>
            <td>${itemBadge(item)}</td>
            <td class="nowrap">${item.iteration_no ? `<a href="#/iterations/${encodeURIComponent(item.iteration_no)}">${esc(item.iteration_no)}</a>` : '—'}</td>
            <td class="nowrap">${esc(item.source_label)}</td>
            <td class="nowrap">${fmtTime(item.updated_at)}</td>
          </tr>`).join('') : `<tr><td colspan="7">${empty('没有符合条件的条目', '调整筛选条件，或从反馈池转正。')}</td></tr>`}</tbody>
      </table></div>
    </div>`;

  $$('#item-tabs button').forEach((button) => button.addEventListener('click', () => {
    itemFilter.status = button.dataset.status;
    viewItems().catch(errorToast);
  }));
  $('#item-type').addEventListener('change', (event) => { itemFilter.type = event.target.value; viewItems().catch(errorToast); });
  let timer = null;
  $('#item-search').addEventListener('input', (event) => {
    clearTimeout(timer);
    timer = setTimeout(() => { itemFilter.q = event.target.value.trim(); viewItems().catch(errorToast); }, 260);
  });
  const newBtn = $('#item-new');
  if (newBtn) newBtn.addEventListener('click', openCreateItem);
  $$('[data-item]').forEach((el) => el.addEventListener('click', () => openItem(el.dataset.item)));
}

async function openItem(itemNo) {
  try {
    const item = await api(`/api/work-items/${encodeURIComponent(itemNo)}`);
    const editable = hasRole('requirement_admin');
    const canWrite = !isArchived() && !roles().includes('observer');
    const canMerge = editable || (item.iteration_no && item.owner && item.owner.member_id === state.me.member_id);
    openModal({
      title: item.title,
      sub: `${item.item_no} · ${item.type_label} · ${item.source_label}`,
      wide: true,
      body: `
        <div class="item-badges" style="margin-bottom:14px">
          ${itemBadge(item)} ${typeBadge(item)} ${badge(`${item.quadrant} · 建议 ${item.priority}`, 'gray')}
          ${item.importance ? badge('重要', 'red') : ''} ${item.urgency ? badge('紧急', 'amber') : ''}
          ${item.merged_into ? badge(`已合并至 ${item.merged_into}`, 'gray') : ''}
        </div>
        <dl class="kv">
          <dt>描述</dt><dd style="white-space:pre-wrap">${esc(item.description)}</dd>
          <dt>功能域</dt><dd>${esc(item.domain || '—')}</dd>
          <dt>影响面 / 严重度</dt><dd>${esc(IMPACT_LABELS[item.impact] || item.impact || '—')} / ${esc(SEVERITY_LABELS[item.severity] || item.severity || '—')}</dd>
          <dt>验收口径</dt><dd style="white-space:pre-wrap">${esc(item.acceptance || '—')}</dd>
          <dt>前置说明</dt><dd>${esc(item.prereq_note || '—')}</dd>
          <dt>来源反馈</dt><dd>${item.source_feedback ? esc(item.source_feedback) : '—'}</dd>
          <dt>所属迭代</dt><dd>${item.iteration_no ? `<a href="#/iterations/${encodeURIComponent(item.iteration_no)}">${esc(item.iteration_no)}</a>` : '—'}</dd>
          <dt>创建 / 负责人</dt><dd>${esc((item.creator && item.creator.name) || '—')} / ${esc((item.owner && item.owner.name) || '—')}</dd>
        </dl>
        <div style="margin-top:18px"><div class="card-title" style="font-size:13px;margin-bottom:6px">图片附件</div>${imageGalleryHtml(item.images, canWrite)}</div>
        <div style="margin-top:18px"><div class="card-title" style="font-size:13px;margin-bottom:4px">评估记录</div>${evaluationHtml(item.evaluations)}</div>`,
      footer: `<div class="left btn-row">
        <button class="btn" data-eval>写入评估</button>
        ${editable ? '<button class="btn" data-edit>编辑字段</button>' : ''}
        ${canMerge ? '<button class="btn" data-merge>标记重复</button>' : ''}
        ${editable && !['CLOSED', 'DONE'].includes(item.status) ? '<button class="btn danger" data-close-item>关闭条目</button>' : ''}
      </div><button class="btn ghost" data-close>关闭</button>`,
      onMount: (root) => {
        $('[data-eval]', root).addEventListener('click', () => openEvaluationForm('work_item', item.item_no, () => openItem(item.item_no)));
        const editBtn = $('[data-edit]', root);
        if (editBtn) editBtn.addEventListener('click', () => openEditItem(item));
        const mergeBtn = $('[data-merge]', root);
        if (mergeBtn) mergeBtn.addEventListener('click', () => openMergeItem(item));
        const closeBtn = $('[data-close-item]', root);
        if (closeBtn) closeBtn.addEventListener('click', () => closeWorkItem(item.item_no));
        mountImageGallery(root, {
          ownerType: 'work_item',
          ownerNo: item.item_no,
          images: item.images || [],
          canWrite,
          onChanged: () => { closeModal(); openItem(item.item_no); },
        });
      },
    });
  } catch (err) { errorToast(err); }
}

function openEditItem(item) {
  openModal({
    title: '编辑条目',
    sub: item.item_no,
    wide: true,
    body: `
      <form class="form" id="item-edit-form">
        <div class="form-row two">
          <div class="form-row"><label>类型</label><select id="ei-type"><option value="BUG" ${item.type === 'BUG' ? 'selected' : ''}>缺陷</option><option value="REQ" ${item.type === 'REQ' ? 'selected' : ''}>需求</option></select></div>
          <div class="form-row"><label>功能域</label><input type="text" id="ei-domain" value="${esc(item.domain)}"></div>
        </div>
        <div class="form-row"><label>标题</label><input type="text" id="ei-title" value="${esc(item.title)}"></div>
        <div class="form-row"><label>描述</label><textarea id="ei-description">${esc(item.description)}</textarea></div>
        <div class="form-row three">
          <div class="form-row"><label>影响面</label><select id="ei-impact">${Object.entries(IMPACT_LABELS).map(([k, v]) => `<option value="${k}" ${item.impact === k ? 'selected' : ''}>${v}</option>`).join('')}</select></div>
          <div class="form-row"><label>严重度</label><select id="ei-severity">${Object.entries(SEVERITY_LABELS).map(([k, v]) => `<option value="${k}" ${item.severity === k ? 'selected' : ''}>${v}</option>`).join('')}</select></div>
          <div class="form-row"><label>标签</label><div style="display:flex;gap:12px;padding-top:7px"><label class="check"><input type="checkbox" id="ei-important" ${item.importance ? 'checked' : ''}>重要</label><label class="check"><input type="checkbox" id="ei-urgent" ${item.urgency ? 'checked' : ''}>紧急</label></div></div>
        </div>
        <div class="form-row"><label>验收口径</label><textarea id="ei-acceptance">${esc(item.acceptance)}</textarea></div>
        <div class="form-row"><label>前置说明</label><input type="text" id="ei-prereq" value="${esc(item.prereq_note || '')}"></div>
      </form>`,
    footer: '<button class="btn ghost" data-close>取消</button><button class="btn primary" id="ei-save">保存</button>',
    onMount: (root) => {
      $('#ei-save', root).addEventListener('click', async () => {
        try {
          await api(`/api/work-items/${encodeURIComponent(item.item_no)}`, {
            method: 'PATCH',
            body: {
              type: $('#ei-type', root).value,
              title: $('#ei-title', root).value.trim(),
              description: $('#ei-description', root).value.trim(),
              domain: $('#ei-domain', root).value.trim(),
              impact: $('#ei-impact', root).value,
              severity: $('#ei-severity', root).value,
              importance: $('#ei-important', root).checked,
              urgency: $('#ei-urgent', root).checked,
              acceptance: $('#ei-acceptance', root).value.trim(),
              prereq_note: $('#ei-prereq', root).value.trim(),
            },
          });
          closeModal();
          toast('条目已更新', 'success');
          await route();
        } catch (err) { errorToast(err); }
      });
    },
  });
}

function openCreateItem() {
  openModal({
    title: '录入需求 / BUG',
    sub: '直接进入需求/BUG 池，来源标记为成员录入',
    wide: true,
    body: `
      <form class="form" id="item-create-form">
        <div class="form-row two">
          <div class="form-row"><label>类型<span class="req">*</span></label><select id="ci-type"><option value="REQ">需求</option><option value="BUG">缺陷</option></select></div>
          <div class="form-row"><label>功能域<span class="req">*</span></label><input type="text" id="ci-domain"></div>
        </div>
        <div class="form-row"><label>标题<span class="req">*</span></label><input type="text" id="ci-title"></div>
        <div class="form-row"><label>描述<span class="req">*</span></label><textarea id="ci-description"></textarea></div>
        <div class="form-row three">
          <div class="form-row"><label>影响面</label><select id="ci-impact"><option value="SOME">部分用户</option><option value="MOST">多数用户</option><option value="ALL">全部用户</option><option value="SINGLE">单个用户</option></select></div>
          <div class="form-row"><label>严重度</label><select id="ci-severity"><option value="MEDIUM">一般</option><option value="HIGH">严重</option><option value="BLOCKER">阻断</option><option value="LOW">轻微</option></select></div>
          <div class="form-row"><label>标签</label><div style="display:flex;gap:12px;padding-top:7px"><label class="check"><input type="checkbox" id="ci-important">重要</label><label class="check"><input type="checkbox" id="ci-urgent">紧急</label></div></div>
        </div>
        <div class="form-row"><label>验收口径<span class="req">*</span></label><textarea id="ci-acceptance"></textarea></div>
        <div class="form-row"><label>前置说明</label><input type="text" id="ci-prereq"></div>
      </form>`,
    footer: '<button class="btn ghost" data-close>取消</button><button class="btn primary" id="ci-save">保存</button>',
    onMount: (root) => {
      $('#ci-save', root).addEventListener('click', async () => {
        const body = {
          type: $('#ci-type', root).value,
          domain: $('#ci-domain', root).value.trim(),
          title: $('#ci-title', root).value.trim(),
          description: $('#ci-description', root).value.trim(),
          impact: $('#ci-impact', root).value,
          severity: $('#ci-severity', root).value,
          importance: $('#ci-important', root).checked,
          urgency: $('#ci-urgent', root).checked,
          acceptance: $('#ci-acceptance', root).value.trim(),
          prereq_note: $('#ci-prereq', root).value.trim(),
        };
        if (!body.title || !body.description || !body.domain || !body.acceptance) return toast('类型、标题、描述、功能域与验收口径必填', 'error');
        try {
          const item = await api(`/api/projects/${encodeURIComponent(state.projectKey)}/work-items`, { method: 'POST', body });
          closeModal();
          toast(`已创建 ${item.item_no}`, 'success');
          await route();
        } catch (err) { errorToast(err); }
      });
    },
  });
}

function openMergeItem(item) {
  openModal({
    title: '标记重复',
    sub: `${item.item_no} 将关闭并合并到主条目`,
    body: `<div class="form"><div class="form-row"><label>主条目编号<span class="req">*</span></label><input type="text" id="merge-target" placeholder="例如 REQ-DEMO-0001"></div><div class="hint">被合并条目的来源反馈会挂到主条目上。</div></div>`,
    footer: '<button class="btn ghost" data-close>取消</button><button class="btn danger" id="merge-save">确认合并</button>',
    onMount: (root) => {
      $('#merge-save', root).addEventListener('click', async () => {
        const target = $('#merge-target', root).value.trim();
        if (!target) return toast('请填写主条目编号', 'error');
        try {
          await api(`/api/work-items/${encodeURIComponent(item.item_no)}/mark-duplicate`, { method: 'POST', body: { target_no: target } });
          closeModal();
          toast('已标记为重复并合并', 'success');
          await route();
        } catch (err) { errorToast(err); }
      });
    },
  });
}

async function closeWorkItem(itemNo) {
  if (!confirm(`确认关闭条目 ${itemNo}？`)) return;
  try {
    await api(`/api/work-items/${encodeURIComponent(itemNo)}/close`, { method: 'POST', body: {} });
    toast('条目已关闭', 'success');
    await route();
  } catch (err) { errorToast(err); }
}

/* ============================== 迭代列表与创建 ============================== */

async function viewIterations() {
  setPage('迭代', '同一项目同时只允许一个未闭环迭代');
  const [rows, members] = await Promise.all([
    api(`/api/projects/${encodeURIComponent(state.projectKey)}/iterations`),
    Promise.resolve(state.members),
  ]);
  const open = rows.filter((row) => !['RELEASED', 'ABORTED'].includes(row.status));
  const closed = rows.filter((row) => ['RELEASED', 'ABORTED'].includes(row.status));
  const table = (list) => `<div class="table-wrap"><table>
    <thead><tr><th>迭代</th><th>状态</th><th>条目</th><th>执行主理</th><th>评审人</th><th>创建时间</th></tr></thead>
    <tbody>${list.length ? list.map((row) => `
      <tr class="clickable" data-iteration="${esc(row.iteration_no)}">
        <td><div class="cell-title">${esc(row.iteration_no)}</div><div class="cell-sub">${esc(row.goal_period || '')}</div>
          ${['DEV_DONE', 'RELEASED'].includes(row.status) ? `<div class="cell-sub">${row.has_report ? badge('已附报告', 'green') : badge('未附报告', 'gray')}</div>` : ''}</td>
        <td>${iterationBadge(row)}</td>
        <td>${row.counts.total} <span class="hint">/ ${row.counts.limit}</span></td>
        <td>${executorCell(row)}</td>
        <td>${row.reviewer ? esc(row.reviewer.name) : '—'}</td>
        <td class="nowrap">${fmtTime(row.created_at)}</td>
      </tr>`).join('') : `<tr><td colspan="6">${empty('暂无迭代', '')}</td></tr>`}</tbody>
  </table></div>`;

  $('#view').innerHTML = `
    <div class="toolbar">
      <div class="filters"><span class="hint">未闭环 ${open.length} 个 · 已闭环 ${closed.length} 个</span></div>
      <div class="filters">
        ${hasRole('executor', 'requirement_admin') ? '<button class="btn primary" id="it-new">创建迭代</button>' : ''}
      </div>
    </div>
    <div class="card">
      <div class="card-head"><div><div class="card-title">未闭环迭代</div><div class="card-sub">草案、待评审、已通过、执行中、研发完成</div></div></div>
      ${table(open)}
    </div>
    <div class="card section-gap">
      <div class="card-head"><div><div class="card-title">已闭环迭代</div><div class="card-sub">已发布或已中止，已让出唯一名额</div></div></div>
      ${table(closed)}
    </div>`;

  $$('[data-iteration]').forEach((el) => el.addEventListener('click', () => { location.hash = `#/iterations/${el.dataset.iteration}`; }));
  const newBtn = $('#it-new');
  if (newBtn) newBtn.addEventListener('click', openCreateIteration);
}

async function openCreateIteration() {
  try {
    const [data, pool] = await Promise.all([
      api(`/api/projects/${encodeURIComponent(state.projectKey)}/overview`),
      api(`/api/projects/${encodeURIComponent(state.projectKey)}/work-items?status=PENDING`),
    ]);
    if (data.current_iteration) {
      toast(`已有未闭环迭代 ${data.current_iteration.iteration_no}`, 'error');
      return;
    }
    const reviewers = state.members.filter((m) => m.kind === 'human' && (m.roles.includes('reviewer') || m.roles.includes('project_admin')));
    const items = pool.items || [];
    openModal({
      title: '创建迭代',
      sub: `人工创建至少 1 条；提交评审须达到最小填充 ${data.project.min_fill} 条且不超过上限 ${data.project.item_limit} 条`,
      wide: true,
      body: `
        <div class="form">
          <div class="form-row"><label>阶段目标</label><input type="text" id="ni-goal" placeholder="例如：第 24 周（11-16 ~ 11-29）登录与导出稳定性"></div>
          <div class="form-row"><label>评审人（可稍后指定）</label><select id="ni-reviewer"><option value="">暂不指定</option>${reviewers.map((m) => `<option value="${m.member_id}">${esc(m.name)}（${esc((m.role_labels || []).join(' / '))}）</option>`).join('')}</select></div>
          <div class="form-row"><label>选择条目 <span id="ni-count" class="hint">已选 0 条</span></label>
            <div style="max-height:330px;overflow:auto;border:1px solid var(--line);border-radius:10px">
              ${items.length ? items.map((item) => `
                <label class="check" style="padding:9px 12px;border-bottom:1px solid var(--line);align-items:flex-start;cursor:pointer">
                  <input type="checkbox" class="ni-item" value="${esc(item.item_no)}" style="margin-top:3px">
                  <span style="flex:1;min-width:0">
                    <span style="display:flex;gap:6px;align-items:center;flex-wrap:wrap">${typeBadge(item)} ${badge(`${item.quadrant} · ${item.priority}`, item.quadrant === 'Q1' ? 'red' : 'gray')} <strong style="font-weight:600">${esc(item.title)}</strong></span>
                    <span class="hint" style="display:block">${esc(item.item_no)} · ${esc(item.domain || '未定功能域')}${(!item.domain || !item.acceptance) ? ' · 信息不足' : ''}</span>
                  </span>
                </label>`).join('') : '<div class="empty">池内没有待处理条目</div>'}
            </div>
          </div>
          <div class="notice">创建后仍为草案，条目状态保持待处理；评审通过后才置为已排期。</div>
        </div>`,
      footer: '<button class="btn ghost" data-close>取消</button><button class="btn primary" id="ni-save">创建草案</button>',
      onMount: (root) => {
        const updateCount = () => {
          const n = $$('.ni-item:checked', root).length;
          $('#ni-count', root).textContent = `已选 ${n} 条`;
        };
        $$('.ni-item', root).forEach((box) => box.addEventListener('change', updateCount));
        $('#ni-save', root).addEventListener('click', async () => {
          const itemNos = $$('.ni-item:checked', root).map((box) => box.value);
          if (!itemNos.length) return toast('至少选择 1 条条目', 'error');
          try {
            const body = { item_nos: itemNos, goal_period: $('#ni-goal', root).value.trim() };
            const reviewerId = $('#ni-reviewer', root).value;
            if (reviewerId) body.reviewer_member_id = Number(reviewerId);
            const iteration = await api(`/api/projects/${encodeURIComponent(state.projectKey)}/iterations`, { method: 'POST', body });
            closeModal();
            toast(`已创建 ${iteration.iteration_no}`, 'success');
            location.hash = `#/iterations/${iteration.iteration_no}`;
          } catch (err) { errorToast(err); }
        });
      },
    });
  } catch (err) { errorToast(err); }
}

/* ============================== 迭代详情 ============================== */

async function viewIterationDetail(iterationNo) {
  const it = await api(`/api/iterations/${encodeURIComponent(iterationNo)}`);
  const report = await api(`/api/iterations/${encodeURIComponent(iterationNo)}/report`);
  setPage(it.iteration_no, `${it.goal_period || '未设置阶段目标'} · 策略版本 v${it.strategy_version}`);
  const actions = it.available_actions || [];
  const planned = (it.items || []).filter((item) => !item.is_extra);
  const extras = (it.items || []).filter((item) => item.is_extra);
  const canRemove = actions.includes('SWITCH_STAGE') || hasRole('requirement_admin');

  const renderItemRow = (item) => `
    <tr>
      <td><div class="cell-title">${esc(item.title)}</div><div class="cell-sub mono">${esc(item.item_no)} · ${esc(item.domain || '未定功能域')}</div></td>
      <td>${typeBadge(item)}</td>
      <td class="nowrap">${badge(item.priority, item.quadrant === 'Q1' ? 'red' : 'gray')} <span class="hint">${esc(item.quadrant)}</span></td>
      <td>${itemBadge(item)}</td>
      <td class="nowrap">${item.is_extra ? badge('迭代内新增', 'purple') : badge('计划内', 'gray')}</td>
      <td class="nowrap">${esc(item.source_label)}</td>
      <td class="nowrap">${fmtTime(item.added_at)}</td>
      <td class="nowrap">
        <button class="btn sm ghost" data-open-item="${esc(item.item_no)}">详情</button>
        ${(canRemove && it.status === 'IN_EXECUTION') ? `<button class="btn sm ghost" data-remove-item="${esc(item.item_no)}">移出</button>` : ''}
      </td>
    </tr>`;

  const actionButtons = [];
  if (actions.includes('SUBMIT_REVIEW')) actionButtons.push('<button class="btn primary" data-submit-review>提交评审</button>');
  if (actions.includes('REVIEW')) actionButtons.push('<button class="btn primary" data-review>评审</button>');
  if (actions.includes('TAKE')) actionButtons.push('<button class="btn primary" data-take>接取执行</button>');
  if (actions.includes('CONFIRM_COMPLETION')) actionButtons.push('<button class="btn" data-confirm>确认研发完成</button>');
  if (actions.includes('COMPLETE')) actionButtons.push('<button class="btn" data-complete>上报研发完成</button>');
  if (actions.includes('RELEASE')) actionButtons.push('<button class="btn primary" data-release>发布迭代</button>');
  if (actions.includes('ABORT')) actionButtons.push('<button class="btn danger" data-abort>中止迭代</button>');
  if (actions.includes('ADD_ITEM')) actionButtons.push(`<a class="btn" href="#/iterations/${encodeURIComponent(it.iteration_no)}/feedback">迭代反馈页</a>`);

  const releaseNote = it.release_note && it.release_note.content;
  const canReviseReport = actions.includes('REVISE_REPORT');
  const canWrite = !isArchived() && !roles().includes('observer');

  $('#view').innerHTML = `
    <div class="card">
      <div class="it-hero">
        <div style="min-width:0">
          <div class="item-badges" style="margin-bottom:8px">${iterationBadge(it)} ${stageBadge(it)} ${it.creation_path === 'MANUAL' ? badge('人工创建', 'gray') : badge('Agent C3 草案', 'blue')}</div>
          <h2>${esc(it.iteration_no)}</h2>
          <div class="sub">${esc(it.goal_period || '未设置阶段目标')} · 第 ${it.revision} 版 · 策略版本 v${it.strategy_version}</div>
          <div class="hint" style="margin-top:6px">创建人：${esc((it.created_by && it.created_by.name) || '—')} · ${fmtTime(it.created_at)}</div>
        </div>
        <div class="it-hero-right">
          <div class="count-strip">
            <div><div class="n">${it.counts.total}</div><div class="l">条目 / 上限 ${it.counts.limit}</div></div>
            <div><div class="n">${it.counts.planned}</div><div class="l">计划内</div></div>
            <div><div class="n">${it.counts.extra}</div><div class="l">迭代内新增</div></div>
          </div>
          <div class="btn-row" style="justify-content:flex-end">${actionButtons.join('')}</div>
        </div>
      </div>
      ${(it.counts.over_limit || it.counts.below_min) ? `<div class="card-body" style="padding-top:0">
        <div class="notice warn">${it.counts.over_limit ? `超上限 ${it.counts.over_limit} 条，可保存但不得提交评审。` : ''}${it.counts.below_min ? `还差 ${it.counts.below_min} 条达到最小填充 ${it.counts.min_fill} 条，不得提交评审。` : ''}</div>
      </div>` : ''}
      ${it.status === 'IN_EXECUTION' ? `<div class="card-body" style="padding-top:0">
        <div class="grid cols-2">
          <div>
            <div class="hint" style="margin-bottom:5px">一句话进展（任何人可写，覆盖上一句）</div>
            <div style="display:flex;gap:8px">
              <input type="text" id="progress-input" maxlength="200" value="${esc(it.progress.text || '')}" placeholder="例如：主链路开发完成，联调自测中">
              <button class="btn primary" id="progress-save">保存</button>
            </div>
            ${it.progress.updated_at ? `<div class="hint" style="margin-top:6px">${esc((it.progress.by && it.progress.by.name) || '')} · ${fmtTime(it.progress.updated_at)}</div>` : ''}
          </div>
          <div>
            <div class="hint" style="margin-bottom:5px">进展阶段</div>
            <div class="btn-row">
              <button class="btn ${it.stage === 'IN_DEV' ? 'primary' : ''}" data-stage="IN_DEV" ${actions.includes('SWITCH_STAGE') ? '' : 'disabled'}>开发中</button>
              <button class="btn ${it.stage === 'INTEGRATING' ? 'primary' : ''}" data-stage="INTEGRATING" ${actions.includes('SWITCH_STAGE') ? '' : 'disabled'}>联调自测</button>
              ${it.stage === 'READY_RELEASE' ? badge('待发布', 'purple') : ''}
            </div>
            <div class="hint" style="margin-top:6px">接取后自动进入开发中，研发完成自动进入待发布；中间可手动切换。</div>
          </div>
        </div>
      </div>` : ''}
    </div>

    <div class="grid cols-3 section-gap">
      <div class="card"><div class="card-body">
        <div class="stat-label">评审</div>
        <div style="margin-top:6px">${it.review.conclusion === 'APPROVED' ? badge('已通过', 'green') : it.review.conclusion === 'REJECTED' ? badge('已驳回', 'red') : it.status === 'PENDING_REVIEW' ? badge('待评审', 'amber') : badge('尚未评审', 'gray')}</div>
        <div class="hint" style="margin-top:8px">评审人：${esc((it.reviewer && it.reviewer.name) || '未指定')}</div>
        ${it.review.at ? `<div class="hint">${fmtTime(it.review.at)}</div>` : ''}
        ${it.review.comment ? `<div class="hint" style="margin-top:6px;white-space:pre-wrap">${esc(it.review.comment)}</div>` : ''}
        ${it.review.reject_type ? `<div class="hint">驳回类型：${esc(it.review.reject_type)}</div>` : ''}
      </div></div>
      <div class="card"><div class="card-body">
        <div class="stat-label">执行</div>
        <div style="margin-top:6px;font-weight:600">${esc((it.executor && it.executor.name) || '尚未接取')}</div>
        <div class="hint">${it.executor && it.executor.kind === 'agent' ? `Agent · 负责人 ${esc(it.executor.owner_name || (it.executor_owner && it.executor_owner.name) || '—')}` : it.executor ? '自然人执行' : ''}</div>
        <div class="hint" style="margin-top:8px">开始：${fmtTime(it.started_at)}</div>
        <div class="hint">结束：${fmtTime(it.ended_at)}</div>
      </div></div>
      <div class="card"><div class="card-body">
        <div class="stat-label">研发完成确认</div>
        <div style="margin-top:6px;font-weight:600">${it.completion.confirmed_by ? esc(it.completion.confirmed_by.name) : '尚未确认'}</div>
        <div class="hint">${it.completion.confirmed_at ? fmtTime(it.completion.confirmed_at) : 'Agent 上报研发完成前须由所属人确认'}</div>
        <div class="hint" style="margin-top:8px">发布：${it.release.released_at ? `${esc((it.release.released_by && it.release.released_by.name) || '')} · ${fmtTime(it.release.released_at)}` : '未发布'}</div>
        ${it.abort.reason ? `<div class="error-text" style="margin-top:6px">中止：${esc(it.abort.reason)}</div>` : ''}
      </div></div>
    </div>

    ${(it.draft_notes && it.draft_notes.length) ? `<div class="card section-gap">
      <div class="card-head"><div><div class="card-title">草案未入选说明</div><div class="card-sub">Agent C3 组草案时给出的理由</div></div></div>
      <div class="table-wrap"><table><thead><tr><th>条目</th><th>原因</th><th>说明</th></tr></thead>
        <tbody>${it.draft_notes.map((note) => `<tr><td><div class="cell-title">${esc(note.title || note.item_no)}</div><div class="cell-sub mono">${esc(note.item_no)}</div></td><td>${badge(note.reason_label || REASON_HINT[note.reason_code] || note.reason_code, 'gray')}</td><td>${esc(note.reason || '')}</td></tr>`).join('')}</tbody>
      </table></div>
    </div>` : ''}

    <div class="card section-gap">
      <div class="card-head"><div><div class="card-title">迭代条目</div><div class="card-sub">计划内 ${planned.length} 条 · 迭代内新增 ${extras.length} 条</div></div>
        ${it.status === 'IN_EXECUTION' ? `<a class="btn sm" href="#/iterations/${encodeURIComponent(it.iteration_no)}/feedback">成员登记条目</a>` : ''}
      </div>
      <div class="table-wrap"><table>
        <thead><tr><th>条目</th><th>类型</th><th>象限</th><th>状态</th><th>来源</th><th>登记来源</th><th>加入时间</th><th></th></tr></thead>
        <tbody>${(it.items || []).length ? it.items.map(renderItemRow).join('') : `<tr><td colspan="8">${empty('迭代还没有条目', '')}</td></tr>`}</tbody>
      </table></div>
    </div>

    <div class="card section-gap">
      <div class="card-head">
        <div><div class="card-title">完成报告</div><div class="card-sub">Markdown 内部文档 · 与更新说明分开，完成后不可直接改写</div></div>
        <div class="btn-row">
          ${report.has_report ? '<button class="btn sm" data-report-download>下载原文</button>' : ''}
          ${report.has_report && canReviseReport ? '<button class="btn sm" data-report-revise>追加修订</button>' : ''}
        </div>
      </div>
      <div class="card-body">
        ${report.has_report ? `
          ${report.missing_sections.length
            ? `<div class="notice warn">缺少小节：${esc(report.missing_sections.join('、'))}（仅提示，不影响流程）</div>`
            : '<div class="notice">六节骨架齐全</div>'}
          <div class="hint" style="margin:10px 0">提交人：${esc((report.submitted_by && report.submitted_by.name) || '—')} · ${fmtTime(report.submitted_at)} · ${report.chars} 字${report.revisions.length ? ` · 已追加修订 ${report.revisions.length} 次` : ''}</div>
          <div class="md">${renderMarkdown(report.markdown)}</div>
          ${report.revisions.length ? `<details style="margin-top:14px">
            <summary class="hint">修订记录（${report.revisions.length}）</summary>
            ${report.revisions.map((rev) => `<div style="padding:8px 0;border-top:1px solid var(--line)">
              <div class="cell-sub">第 ${rev.revision_no} 次 · ${esc((rev.editor && rev.editor.name) || '—')} · ${fmtTime(rev.created_at)} · ${rev.chars} 字</div>
              <div style="margin-top:2px">${esc(rev.diff_note)}</div>
            </div>`).join('')}
          </details>` : ''}
        ` : '<div class="empty"><div class="empty-title">尚未提交完成报告</div><div>由执行主理在「上报研发完成」或 C4 COMPLETE 时随完成操作提交。</div></div>'}
      </div>
    </div>

    <div class="card section-gap">
      <div class="card-head">
        <div><div class="card-title">图片附件</div><div class="card-sub">完成报告可引用这里的图片地址；随完成操作上传的图片也归入此处</div></div>
      </div>
      <div class="card-body">${imageGalleryHtml(it.images, canWrite)}</div>
    </div>

    ${releaseNote ? `<div class="card section-gap">
      <div class="card-head"><div><div class="card-title">更新说明（外部短文案）</div><div class="card-sub">由 ${esc((it.release_note.generated_by && it.release_note.generated_by.name) || '—')} 于 ${fmtTime(it.release_note.generated_at)} 生成${it.release_note.adopted ? ' · 已随发布采用' : ' · 尚未发布'}</div></div>
        <button class="btn sm" id="copy-release">复制更新说明</button>
      </div>
      <div class="card-body">
        <div class="md">${renderMarkdown(releaseNote.text || '')}</div>
      </div>
    </div>` : ''}
  `;

  $$('[data-open-item]').forEach((el) => el.addEventListener('click', () => openItem(el.dataset.openItem)));
  $$('[data-remove-item]').forEach((el) => el.addEventListener('click', () => removeIterationItem(it.iteration_no, el.dataset.removeItem)));
  mountImageGallery($('#view'), {
    ownerType: 'report',
    ownerNo: it.iteration_no,
    images: it.images || [],
    canWrite,
    onChanged: () => viewIterationDetail(it.iteration_no),
  });
  $$('[data-stage]').forEach((el) => el.addEventListener('click', () => switchStage(it.iteration_no, el.dataset.stage)));
  const saveProgress = $('#progress-save');
  if (saveProgress) saveProgress.addEventListener('click', () => saveIterationProgress(it.iteration_no));
  const submitReview = $('[data-submit-review]');
  if (submitReview) submitReview.addEventListener('click', () => openSubmitReview(it));
  const reviewBtn = $('[data-review]');
  if (reviewBtn) reviewBtn.addEventListener('click', () => openReview(it));
  const takeBtn = $('[data-take]');
  if (takeBtn) takeBtn.addEventListener('click', () => takeIteration(it));
  const confirmBtn = $('[data-confirm]');
  if (confirmBtn) confirmBtn.addEventListener('click', () => confirmCompletion(it));
  const completeBtn = $('[data-complete]');
  if (completeBtn) completeBtn.addEventListener('click', () => openComplete(it));
  const releaseBtn = $('[data-release]');
  if (releaseBtn) releaseBtn.addEventListener('click', () => releaseIteration(it));
  const abortBtn = $('[data-abort]');
  if (abortBtn) abortBtn.addEventListener('click', () => openAbort(it));
  const copyBtn = $('#copy-release');
  if (copyBtn) copyBtn.addEventListener('click', () => {
    navigator.clipboard.writeText(releaseNote.text || '').then(() => toast('更新说明已复制', 'success')).catch(() => toast('复制失败，请手动选择', 'error'));
  });
  const downloadBtn = $('[data-report-download]');
  if (downloadBtn) downloadBtn.addEventListener('click', () => downloadReport(it.iteration_no));
  const reviseBtn = $('[data-report-revise]');
  if (reviseBtn) reviseBtn.addEventListener('click', () => openReportRevision(it, report));
}

async function downloadReport(iterationNo) {
  try {
    const response = await fetch(`/api/iterations/${encodeURIComponent(iterationNo)}/report/raw`, {
      headers: { Authorization: `Bearer ${state.token}`, 'X-Project-Key': state.projectKey },
    });
    if (!response.ok) throw new Error(`下载失败（HTTP ${response.status}）`);
    const blob = await response.blob();
    const url = URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.href = url;
    link.download = `${iterationNo}-completion-report.md`;
    link.click();
    URL.revokeObjectURL(url);
  } catch (err) { errorToast(err); }
}

function openReportRevision(it, report) {
  openModal({
    title: '追加修订',
    sub: `${it.iteration_no} · 原文保留，本次修订追加为第 ${(report.revisions.length || 0) + 1} 条记录`,
    wide: true,
    body: `<div class="form">
      <div class="form-row"><label>修订人</label><input type="text" value="${esc((state.me && state.me.name) || '')}" disabled></div>
      <div class="form-row"><label>修订后全文（Markdown）<span class="req">*</span></label><textarea id="rev-markdown" style="min-height:320px" class="mono"></textarea></div>
      <div class="form-row"><label>差异说明<span class="req">*</span></label><input type="text" id="rev-note" placeholder="例如：补充测试覆盖与遗留风险"></div>
      <div class="notice">原文不会被覆盖，修订记录保留修订人、时间与差异说明。</div>
    </div>`,
    footer: '<button class="btn ghost" data-close>取消</button><button class="btn primary" id="rev-save">追加修订</button>',
    onMount: (root) => {
      $('#rev-markdown', root).value = report.markdown || '';
      $('#rev-save', root).addEventListener('click', async () => {
        const markdown = $('#rev-markdown', root).value.trim();
        const note = $('#rev-note', root).value.trim();
        if (!markdown) return toast('修订内容不能为空', 'error');
        if (!note) return toast('请填写差异说明', 'error');
        try {
          await api(`/api/iterations/${encodeURIComponent(it.iteration_no)}/report/revisions`, {
            method: 'POST', body: { markdown, diff_note: note },
          });
          closeModal();
          toast('修订已追加，原文保留', 'success');
          await viewIterationDetail(it.iteration_no);
        } catch (err) { errorToast(err); }
      });
    },
  });
}

async function saveIterationProgress(iterationNo) {
  const input = $('#progress-input');
  const text = input.value.trim();
  if (!text) return toast('进展不能为空', 'error');
  try {
    await api(`/api/iterations/${encodeURIComponent(iterationNo)}/progress`, { method: 'POST', body: { text } });
    toast('进展已更新', 'success');
    await viewIterationDetail(iterationNo);
  } catch (err) { errorToast(err); }
}

async function switchStage(iterationNo, stage) {
  try {
    await api(`/api/iterations/${encodeURIComponent(iterationNo)}/stage`, { method: 'POST', body: { stage } });
    toast('阶段已切换', 'success');
    await viewIterationDetail(iterationNo);
  } catch (err) { errorToast(err); }
}

async function removeIterationItem(iterationNo, itemNo) {
  if (!confirm(`确认将 ${itemNo} 移出当前迭代？条目会回到待处理。`)) return;
  try {
    await api(`/api/iterations/${encodeURIComponent(iterationNo)}/items/${encodeURIComponent(itemNo)}/remove`, { method: 'POST', body: {} });
    toast('条目已移出迭代', 'success');
    await viewIterationDetail(iterationNo);
  } catch (err) { errorToast(err); }
}

function openSubmitReview(it) {
  const reviewers = state.members.filter((m) => m.kind === 'human' && (m.roles.includes('reviewer') || m.roles.includes('project_admin')));
  openModal({
    title: '提交评审',
    sub: `${it.iteration_no} · 条目 ${it.counts.total} 条（最小填充 ${it.counts.min_fill}，上限 ${it.counts.limit}）`,
    body: `<div class="form">
      <div class="form-row"><label>评审人<span class="req">*</span></label><select id="sr-reviewer">${reviewers.map((m) => `<option value="${m.member_id}" ${it.reviewer && it.reviewer.member_id === m.member_id ? 'selected' : ''}>${esc(m.name)}（${esc((m.role_labels || []).join(' / '))}）</option>`).join('')}</select></div>
      ${it.counts.can_submit_review ? '<div class="notice success">条目数满足评审条件。</div>' : `<div class="notice error">${it.counts.over_limit ? '超上限，不得提交评审。' : '未达最小填充，不得提交评审。'}</div>`}
    </div>`,
    footer: '<button class="btn ghost" data-close>取消</button><button class="btn primary" id="sr-save">提交评审</button>',
    onMount: (root) => {
      $('#sr-save', root).addEventListener('click', async () => {
        try {
          await api(`/api/iterations/${encodeURIComponent(it.iteration_no)}/submit-review`, {
            method: 'POST', body: { reviewer_member_id: Number($('#sr-reviewer', root).value) },
          });
          closeModal();
          toast('已提交评审', 'success');
          await viewIterationDetail(it.iteration_no);
        } catch (err) { errorToast(err); }
      });
    },
  });
}

function openReview(it) {
  const rejectTypes = (state.meta && state.meta.reject_types) || ['其他'];
  openModal({
    title: '评审迭代',
    sub: `${it.iteration_no} · ${it.counts.total} 条`,
    wide: true,
    body: `<div class="form">
      <div class="form-row"><label>评审结论</label><select id="rv-decision"><option value="APPROVE">通过</option><option value="REJECT">驳回</option></select></div>
      <div class="form-row" id="rv-reject-row" style="display:none"><label>驳回类型<span class="req">*</span></label><select id="rv-reject-type">${rejectTypes.map((t) => `<option value="${esc(t)}">${esc(t)}</option>`).join('')}</select></div>
      <div class="form-row"><label>评审意见<span id="rv-comment-hint" class="hint"></span></label><textarea id="rv-comment" placeholder="通过可简要说明；驳回必须写清可执行的修改方向"></textarea></div>
      <div class="form-error" id="rv-error" style="display:none"></div>
    </div>`,
    footer: '<button class="btn ghost" data-close>取消</button><button class="btn primary" id="rv-save">提交评审结论</button>',
    onMount: (root) => {
      const decision = $('#rv-decision', root);
      decision.addEventListener('change', () => {
        const reject = decision.value === 'REJECT';
        $('#rv-reject-row', root).style.display = reject ? '' : 'none';
        $('#rv-comment-hint', root).textContent = reject ? '（至少 20 字）' : '（可选）';
      });
      $('#rv-save', root).addEventListener('click', async () => {
        const value = decision.value;
        const comment = $('#rv-comment', root).value.trim();
        const errorBox = $('#rv-error', root);
        errorBox.style.display = 'none';
        if (value === 'REJECT' && comment.length < 20) {
          errorBox.textContent = '驳回说明至少 20 字';
          errorBox.style.display = 'block';
          return;
        }
        try {
          await api(`/api/iterations/${encodeURIComponent(it.iteration_no)}/review`, {
            method: 'POST',
            body: { decision: value, comment, reject_type: value === 'REJECT' ? $('#rv-reject-type', root).value : null },
          });
          closeModal();
          toast(value === 'APPROVE' ? '评审已通过' : '已驳回并回到草案', 'success');
          await viewIterationDetail(it.iteration_no);
        } catch (err) { errorToast(err); }
      });
    },
  });
}

async function takeIteration(it) {
  if (!confirm(`确认接取迭代 ${it.iteration_no}？接取后状态进入执行中。`)) return;
  try {
    await api(`/api/iterations/${encodeURIComponent(it.iteration_no)}/take`, { method: 'POST', body: {} });
    toast('已接取迭代', 'success');
    await viewIterationDetail(it.iteration_no);
  } catch (err) { errorToast(err); }
}

function confirmCompletion(it) {
  openModal({
    title: '确认研发完成',
    sub: `${it.iteration_no} · 确认后执行主理才能上报研发完成`,
    body: `<div class="notice">你是执行主理的所属人。确认前请核实本轮条目是否全部完成；未完成的条目应先移出迭代。</div>`,
    footer: '<button class="btn ghost" data-close>取消</button><button class="btn primary" id="cc-save">确认研发完成</button>',
    onMount: (root) => {
      $('#cc-save', root).addEventListener('click', async () => {
        try {
          await api(`/api/iterations/${encodeURIComponent(it.iteration_no)}/confirm-completion`, { method: 'POST', body: {} });
          closeModal();
          toast('已确认，执行主理可上报研发完成', 'success');
          await viewIterationDetail(it.iteration_no);
        } catch (err) { errorToast(err); }
      });
    },
  });
}

function openComplete(it) {
  if (!it.completion.confirmed_by) {
    return toast('还缺少所属人的研发完成确认', 'error');
  }
  openModal({
    title: '上报研发完成',
    sub: '通常由执行 Agent 通过 C4 COMPLETE 完成；此处供自然人执行主理使用',
    wide: true,
    body: `<div class="form">
      <div class="form-row"><label>完成报告（Markdown，固定六节骨架）<span class="req">*</span></label>
        <textarea id="cp-report" class="mono" style="min-height:340px"></textarea>
        <div class="form-help">缺节只提示、不拦截；正文长度不设门槛。报告是内部文档，与下方更新说明分开。</div>
      </div>
      <div class="form-row"><label>更新说明 · 新增（每行一条）</label><textarea id="cp-add"></textarea></div>
      <div class="form-row"><label>更新说明 · 修复（每行一条）</label><textarea id="cp-fix"></textarea></div>
      <div class="form-row"><label>更新说明 · 调整（每行一条）</label><textarea id="cp-adjust"></textarea></div>
      <div class="notice">更新说明会生成纯文本并按新增/修复/调整分组，发布前保持未采用状态。</div>
    </div>`,
    footer: '<button class="btn ghost" data-close>取消</button><button class="btn primary" id="cp-save">上报研发完成</button>',
    onMount: (root) => {
      $('#cp-report', root).value = REPORT_SKELETON;
      $('#cp-save', root).addEventListener('click', async () => {
        const markdown = $('#cp-report', root).value.trim();
        if (!markdown) return toast('请填写完成报告', 'error');
        const lines = (id) => $(id, root).value.split('\n').map((s) => s.trim()).filter(Boolean);
        try {
          const result = await api(`/api/iterations/${encodeURIComponent(it.iteration_no)}/complete`, {
            method: 'POST',
            body: {
              completion_report: { markdown },
              release_note: { add: lines('#cp-add'), fix: lines('#cp-fix'), adjust: lines('#cp-adjust') },
            },
          });
          closeModal();
          const missing = (result.report_meta && result.report_meta.missing_sections) || [];
          toast(missing.length ? `已上报研发完成，缺少小节：${missing.join('、')}` : '已上报研发完成，六节齐全', 'success');
          await viewIterationDetail(it.iteration_no);
        } catch (err) { errorToast(err); }
      });
    },
  });
}

async function releaseIteration(it) {
  if (!confirm(`确认发布迭代 ${it.iteration_no}？发布后迭代闭环，不能修改。`)) return;
  try {
    await api(`/api/iterations/${encodeURIComponent(it.iteration_no)}/release`, { method: 'POST', body: {} });
    toast('迭代已发布', 'success');
    await viewIterationDetail(it.iteration_no);
  } catch (err) { errorToast(err); }
}

function openAbort(it) {
  openModal({
    title: '中止迭代',
    sub: `${it.iteration_no} · 条目将回退到待处理`,
    body: `<div class="form"><div class="form-row"><label>中止原因<span class="req">*</span></label><textarea id="ab-reason" placeholder="说明为什么本轮迭代不继续"></textarea></div><div class="notice warn">中止后迭代闭环并让出唯一名额，已完成的条目不回退。</div></div>`,
    footer: '<button class="btn ghost" data-close>取消</button><button class="btn danger" id="ab-save">确认中止</button>',
    onMount: (root) => {
      $('#ab-save', root).addEventListener('click', async () => {
        const reason = $('#ab-reason', root).value.trim();
        if (!reason) return toast('请填写中止原因', 'error');
        try {
          await api(`/api/iterations/${encodeURIComponent(it.iteration_no)}/abort`, { method: 'POST', body: { reason } });
          closeModal();
          toast('迭代已中止', 'success');
          await viewIterationDetail(it.iteration_no);
        } catch (err) { errorToast(err); }
      });
    },
  });
}

/* ============================== 迭代反馈页 ============================== */

async function viewIterationFeedback(iterationNo) {
  const it = await api(`/api/iterations/${encodeURIComponent(iterationNo)}`);
  setPage('迭代反馈', `${it.iteration_no} · 成员在迭代内直接登记 BUG 或需求变更`);
  const extras = (it.items || []).filter((item) => item.is_extra);
  const open = it.status === 'IN_EXECUTION';
  $('#view').innerHTML = `
    <div class="card">
      <div class="card-head"><div><div class="card-title">${esc(it.iteration_no)} · 迭代内条目登记</div><div class="card-sub">此入口供成员手动填写，不经过 C5；Agent 请使用 C5 迭代条目登记</div></div><a class="btn sm ghost" href="#/iterations/${encodeURIComponent(it.iteration_no)}">返回迭代</a></div>
      <div class="card-body">
        ${open ? `
        <form class="form" id="if-form">
          <div class="form-row three">
            <div class="form-row"><label>类型<span class="req">*</span></label><select id="if-type"><option value="BUG">缺陷</option><option value="REQ">需求</option></select></div>
            <div class="form-row"><label>功能域</label><input type="text" id="if-domain" placeholder="可选"></div>
            <div class="form-row"><label>标签</label><div style="display:flex;gap:12px;padding-top:7px"><label class="check"><input type="checkbox" id="if-important">重要</label><label class="check"><input type="checkbox" id="if-urgent">紧急</label></div></div>
          </div>
          <div class="form-row"><label>标题<span class="req">*</span></label><input type="text" id="if-title"></div>
          <div class="form-row"><label>描述<span class="req">*</span></label><textarea id="if-description" placeholder="现象、影响与期望结果"></textarea></div>
          <div class="form-row"><label>验收口径</label><textarea id="if-acceptance" placeholder="可选，但建议写明可判定的标准"></textarea></div>
          <div class="btn-row"><button class="btn primary" type="submit">登记到当前迭代</button></div>
        </form>` : '<div class="notice warn">迭代不在执行中，不能新增条目。</div>'}
      </div>
    </div>
    <div class="card section-gap">
      <div class="card-head"><div><div class="card-title">迭代内新增</div><div class="card-sub">来源标记为成员提交</div></div></div>
      <div class="table-wrap"><table>
        <thead><tr><th>条目</th><th>类型</th><th>状态</th><th>来源</th><th>加入时间</th><th></th></tr></thead>
        <tbody>${extras.length ? extras.map((item) => `
          <tr>
            <td><div class="cell-title">${esc(item.title)}</div><div class="cell-sub mono">${esc(item.item_no)}</div></td>
            <td>${typeBadge(item)}</td>
            <td>${itemBadge(item)}</td>
            <td>${esc(item.source_label)}</td>
            <td class="nowrap">${fmtTime(item.added_at)}</td>
            <td class="nowrap"><button class="btn sm ghost" data-open-item="${esc(item.item_no)}">详情</button>${open ? `<button class="btn sm ghost" data-remove-item="${esc(item.item_no)}">移出</button>` : ''}</td>
          </tr>`).join('') : `<tr><td colspan="6">${empty('还没有迭代内新增条目', '')}</td></tr>`}</tbody>
      </table></div>
    </div>`;

  $$('[data-open-item]').forEach((el) => el.addEventListener('click', () => openItem(el.dataset.openItem)));
  $$('[data-remove-item]').forEach((el) => el.addEventListener('click', () => removeIterationItem(it.iteration_no, el.dataset.removeItem)));
  const form = $('#if-form');
  if (form) form.addEventListener('submit', async (event) => {
    event.preventDefault();
    const body = {
      type: $('#if-type').value,
      title: $('#if-title').value.trim(),
      description: $('#if-description').value.trim(),
      domain: $('#if-domain').value.trim(),
      acceptance: $('#if-acceptance').value.trim(),
      importance: $('#if-important').checked,
      urgency: $('#if-urgent').checked,
    };
    if (!body.title || !body.description) return toast('标题与描述必填', 'error');
    try {
      const item = await api(`/api/iterations/${encodeURIComponent(it.iteration_no)}/items`, { method: 'POST', body });
      toast(`已登记 ${item.item_no}`, 'success');
      await viewIterationFeedback(it.iteration_no);
    } catch (err) { errorToast(err); }
  });
}

/* ============================== 项目记忆与进度概览 ============================== */

const MEMORY_KIND_CLASS = { constraint: 'red', rule: 'blue', lesson: 'amber', context: 'gray' };
const MEMORY_STATUS_CLASS = { pending: 'amber', active: 'green', superseded: 'gray', rejected: 'red' };
const memoryFilter = { kind: '', status: '' };

async function loadMemoryBadge() {
  if (!state.projectKey) return;
  try {
    const data = await api(`/api/projects/${encodeURIComponent(state.projectKey)}/memories`);
    const el = $('#memory-pending-badge');
    if (!el) return;
    const n = data.pending_count || 0;
    el.textContent = n;
    el.style.display = n ? 'inline-flex' : 'none';
  } catch (err) { /* 徽标失败不阻断页面 */ }
}

function memoryKindBadge(m) {
  return badge(m.kind_label || m.kind, MEMORY_KIND_CLASS[m.kind] || 'gray');
}

function memoryStatusBadge(m) {
  return badge(m.status_label || m.status, MEMORY_STATUS_CLASS[m.status] || 'gray');
}

function memoryAuthor(m) {
  if (!m.author) return '—';
  if (m.author.kind === 'agent') {
    return `${esc(m.author.name)}<div class="cell-sub">Agent · 负责人 ${esc((m.owner && m.owner.name) || '—')}</div>`;
  }
  return esc(m.author.name);
}

function overviewManualHtml(manual) {
  const rows = [
    ['当前重心', manual.focus, manual.focus_by, manual.focus_updated_at],
    ['已知风险', manual.risks, manual.risks_by, manual.risks_updated_at],
    ['下一个里程碑', manual.milestone, manual.milestone_by, manual.milestone_updated_at],
  ];
  return rows.map(([label, value, by, at]) => `
    <div style="padding:10px 0;border-bottom:1px solid var(--line)">
      <div class="hint">${esc(label)}</div>
      <div style="white-space:pre-wrap;margin-top:2px">${value ? esc(value) : '<span class="hint">未填写</span>'}</div>
      ${value ? `<div class="cell-sub">${esc((by && by.name) || '—')} · ${fmtTime(at)}</div>` : ''}
    </div>`).join('');
}

function overviewSnapshotHtml(snapshot) {
  const cur = snapshot.current_iteration;
  const releases = snapshot.recent_releases || [];
  return `
    <dl class="kv">
      <dt>进行中迭代</dt><dd>${cur ? `${esc(cur.iteration_no)} · ${esc(cur.status_label)}${cur.stage_label ? ` · ${esc(cur.stage_label)}` : ''}` : '<span class="hint">无未闭环迭代</span>'}</dd>
      <dt>执行主理</dt><dd>${cur && cur.executor_name ? `${esc(cur.executor_name)}${cur.executor_owner_name ? `<span class="hint">（负责人 ${esc(cur.executor_owner_name)}）</span>` : ''}` : '—'}</dd>
      <dt>池内积压</dt><dd>${snapshot.backlog_count == null ? '—' : `${snapshot.backlog_count} 条待处理`}</dd>
      <dt>未闭环迭代</dt><dd>${snapshot.open_iteration_count == null ? '—' : `${snapshot.open_iteration_count} 个`}</dd>
      <dt>快照时间</dt><dd>${fmtTime(snapshot.generated_at)}</dd>
    </dl>
    <div style="margin-top:12px"><div class="hint" style="margin-bottom:4px">最近三次发布</div>
      ${releases.length ? releases.map((row) => `
        <div style="padding:7px 0;border-top:1px solid var(--line)">
          <div class="cell-title">${esc(row.iteration_no)} <span class="hint">· ${row.item_count} 条 · ${fmtTime(row.released_at)}</span></div>
          <div class="cell-sub" style="white-space:pre-wrap">${esc(row.release_note_summary || '无更新说明')}</div>
        </div>`).join('') : '<div class="hint">还没有发布记录</div>'}
    </div>`;
}

async function viewMemory() {
  setPage('项目记忆', '分条沉淀约束、规则、教训与背景，并随任务一起下发给 Agent');
  const key = encodeURIComponent(state.projectKey);
  const query = [];
  if (memoryFilter.kind) query.push(`kind=${encodeURIComponent(memoryFilter.kind)}`);
  if (memoryFilter.status) query.push(`status=${encodeURIComponent(memoryFilter.status)}`);
  const [data, overview] = await Promise.all([
    api(`/api/projects/${key}/memories${query.length ? `?${query.join('&')}` : ''}`),
    api(`/api/projects/${key}/progress-overview`),
  ]);
  const counts = data.counts || {};
  const manual = overview.manual || {};
  const snapshot = overview.snapshot || {};
  const canWrite = !isArchived() && !roles().includes('observer');
  const canManage = isAdmin();
  const kinds = [['', '全部类型'], ['constraint', '约束'], ['rule', '规则'], ['lesson', '教训'], ['context', '背景']];
  const statuses = [['', '全部状态'], ['pending', '待确认'], ['active', '生效中'], ['superseded', '已被取代'], ['rejected', '已驳回']];

  $('#view').innerHTML = `
    <div class="split">
      <div class="card">
        <div class="card-head">
          <div><div class="card-title">项目进度概览</div><div class="card-sub">自动派生部分随迭代发布刷新；人工字段仅三项</div></div>
          ${canManage ? '<button class="btn sm" id="overview-edit">维护概览</button>' : ''}
        </div>
        <div class="card-body" style="padding-top:6px">
          ${overviewManualHtml(manual)}
        </div>
      </div>
      <div class="card">
        <div class="card-head"><div><div class="card-title">自动派生快照</div><div class="card-sub">随记忆一同下发给 Agent，迭代完成后重新读取</div></div></div>
        <div class="card-body">${overviewSnapshotHtml(snapshot)}</div>
      </div>
    </div>

    <div class="card section-gap">
      <div class="card-head">
        <div><div class="card-title">记忆条目</div><div class="card-sub">共 ${data.total || 0} 条 · 生效 ${counts.active || 0} · 待确认 ${counts.pending || 0} · 已被取代 ${counts.superseded || 0} · 已驳回 ${counts.rejected || 0}</div></div>
        ${canWrite ? '<button class="btn sm primary" id="memory-new">新建记忆</button>' : ''}
      </div>
      <div class="card-body">
        <div class="toolbar" style="margin-bottom:0">
          <div class="filters">
            <select id="memory-kind" style="width:auto">${kinds.map(([value, label]) => `<option value="${value}" ${memoryFilter.kind === value ? 'selected' : ''}>${label}</option>`).join('')}</select>
            <select id="memory-status" style="width:auto">${statuses.map(([value, label]) => `<option value="${value}" ${memoryFilter.status === value ? 'selected' : ''}>${label}</option>`).join('')}</select>
          </div>
          <div class="hint">接取迭代时最多下发 50 条生效记忆，按标签相关度与新旧截断</div>
        </div>
      </div>
      <div class="table-wrap"><table>
        <thead><tr><th>类型</th><th>记忆内容</th><th>来源</th><th>写入者</th><th>状态</th><th>更新时间</th><th></th></tr></thead>
        <tbody>${(data.items || []).length ? data.items.map((m) => `
          <tr>
            <td class="nowrap">${memoryKindBadge(m)}</td>
            <td style="max-width:380px">
              <div class="cell-title" style="font-weight:520">${esc(m.content)}</div>
              <div class="cell-sub">${esc(m.memory_no)}${(m.tags || []).length ? ' · ' + (m.tags || []).map((t) => esc(t)).join(' / ') : ''}</div>
              ${m.superseded_by_no ? `<div class="cell-sub">已被 ${esc(m.superseded_by_no)} 取代</div>` : ''}
              ${m.supersedes_no ? `<div class="cell-sub">取代 ${esc(m.supersedes_no)}</div>` : ''}
              ${m.reject_reason ? `<div class="cell-sub error-text">驳回原因：${esc(m.reject_reason)}</div>` : ''}
            </td>
            <td class="nowrap">${m.source_iteration_no ? `<a href="#/iterations/${encodeURIComponent(m.source_iteration_no)}" class="mono">${esc(m.source_iteration_no)}</a>` : '<span class="hint">—</span>'}${m.source_item_no ? `<div class="cell-sub mono">${esc(m.source_item_no)}</div>` : ''}</td>
            <td>${memoryAuthor(m)}</td>
            <td class="nowrap">${memoryStatusBadge(m)}${m.confirmed_by ? `<div class="cell-sub">${esc(m.confirmed_by.name)}</div>` : ''}</td>
            <td class="nowrap">${fmtTime(m.updated_at)}</td>
            <td class="nowrap">${m.status === 'pending' && canManage ? `<button class="btn sm ghost" data-memory-confirm="${esc(m.memory_no)}">确认</button><button class="btn sm ghost" data-memory-reject="${esc(m.memory_no)}">驳回</button>` : ''}</td>
          </tr>`).join('') : `<tr><td colspan="7">${empty('还没有匹配的记忆', '教训与背景提交即生效；约束与规则需负责人确认。')}</td></tr>`}</tbody>
      </table></div>
    </div>`;

  $('#memory-kind').addEventListener('change', (event) => {
    memoryFilter.kind = event.target.value;
    viewMemory().catch((err) => errorToast(err));
  });
  $('#memory-status').addEventListener('change', (event) => {
    memoryFilter.status = event.target.value;
    viewMemory().catch((err) => errorToast(err));
  });
  const newBtn = $('#memory-new');
  if (newBtn) newBtn.addEventListener('click', () => openMemoryModal());
  const editBtn = $('#overview-edit');
  if (editBtn) editBtn.addEventListener('click', () => openOverviewModal(manual));
  $$('[data-memory-confirm]').forEach((el) => el.addEventListener('click', () => confirmMemory(el.dataset.memoryConfirm)));
  $$('[data-memory-reject]').forEach((el) => el.addEventListener('click', () => openRejectMemory(el.dataset.memoryReject)));
}

function openMemoryModal() {
  openModal({
    title: '新建记忆',
    sub: '教训与背景提交后立即生效；约束与规则进入待确认',
    body: `<form class="form" id="mem-form">
      <div class="form-row two">
        <div class="form-row"><label>类型<span class="req">*</span></label>
          <select id="mem-kind">
            <option value="lesson">教训 lesson</option>
            <option value="context">背景 context</option>
            <option value="constraint">约束 constraint</option>
            <option value="rule">规则 rule</option>
          </select>
        </div>
        <div class="form-row"><label>标签（逗号分隔）</label><input type="text" id="mem-tags" placeholder="例如：登录, 风控"></div>
      </div>
      <div class="form-row"><label>一句话正文<span class="req">*</span></label><textarea id="mem-content" maxlength="500" placeholder="只写一句可执行、可判定的结论"></textarea></div>
      <div class="form-row two">
        <div class="form-row"><label>来源迭代</label><input type="text" class="mono" id="mem-iteration" placeholder="可选，如 ITER-DEMO-0001"></div>
        <div class="form-row"><label>来源条目</label><input type="text" class="mono" id="mem-item" placeholder="可选，如 ITEM-DEMO-0001"></div>
      </div>
      <div class="form-row"><label>取代旧记忆</label><input type="text" class="mono" id="mem-supersedes" placeholder="可选，填写旧记忆编号，旧条目会置为已被取代"></div>
      <div class="notice" id="mem-hint">教训与背景提交后立即生效并随任务下发。</div>
    </form>`,
    footer: '<button class="btn ghost" data-close>取消</button><button class="btn primary" id="mem-save">提交</button>',
    onMount: (root) => {
      $('#mem-kind', root).addEventListener('change', (event) => {
        const auto = ['lesson', 'context'].includes(event.target.value);
        $('#mem-hint', root).className = `notice ${auto ? '' : 'warn'}`;
        $('#mem-hint', root).textContent = auto
          ? '教训与背景提交后立即生效并随任务下发。'
          : '约束与规则提交后进入待确认，由项目负责人确认后生效；确认不影响任何流程。';
      });
      $('#mem-save', root).addEventListener('click', async () => {
        const body = {
          kind: $('#mem-kind', root).value,
          content: $('#mem-content', root).value.trim(),
          tags: $('#mem-tags', root).value.split(',').map((s) => s.trim()).filter(Boolean),
          source_iteration: $('#mem-iteration', root).value.trim() || undefined,
          source_item: $('#mem-item', root).value.trim() || undefined,
          supersedes: $('#mem-supersedes', root).value.trim() || undefined,
        };
        if (!body.content) return toast('请填写一句话正文', 'error');
        try {
          const result = await api(`/api/projects/${encodeURIComponent(state.projectKey)}/memories`, { method: 'POST', body });
          closeModal();
          toast(result.requires_confirmation ? '已提交，等待负责人确认' : '记忆已生效', 'success');
          await loadMemoryBadge();
          await viewMemory();
        } catch (err) { errorToast(err); }
      });
    },
  });
}

async function confirmMemory(memoryNo) {
  try {
    await api(`/api/memories/${encodeURIComponent(memoryNo)}/confirm`, { method: 'POST' });
    toast('记忆已确认生效', 'success');
    await loadMemoryBadge();
    await viewMemory();
  } catch (err) { errorToast(err); }
}

function openRejectMemory(memoryNo) {
  openModal({
    title: '驳回记忆提案',
    sub: `${memoryNo} · 驳回需写明原因`,
    body: `<form class="form" id="mem-reject-form">
      <div class="form-row"><label>驳回原因<span class="req">*</span></label><textarea id="mem-reject-reason" placeholder="例如：与当前策略冲突，暂不纳入"></textarea></div>
    </form>`,
    footer: '<button class="btn ghost" data-close>取消</button><button class="btn danger" id="mem-reject-save">驳回</button>',
    onMount: (root) => {
      $('#mem-reject-save', root).addEventListener('click', async () => {
        const reason = $('#mem-reject-reason', root).value.trim();
        if (!reason) return toast('请填写驳回原因', 'error');
        try {
          await api(`/api/memories/${encodeURIComponent(memoryNo)}/reject`, { method: 'POST', body: { reason } });
          closeModal();
          toast('已驳回', 'success');
          await loadMemoryBadge();
          await viewMemory();
        } catch (err) { errorToast(err); }
      });
    },
  });
}

function openOverviewModal(manual) {
  openModal({
    title: '维护项目进度概览',
    sub: '人工字段仅三项，各自记录维护人与时间',
    body: `<form class="form" id="ov-form">
      <div class="form-row"><label>当前重心</label><textarea id="ov-focus" maxlength="500">${esc(manual.focus || '')}</textarea></div>
      <div class="form-row"><label>已知风险</label><textarea id="ov-risks" maxlength="1000">${esc(manual.risks || '')}</textarea></div>
      <div class="form-row"><label>下一个里程碑</label><textarea id="ov-milestone" maxlength="300">${esc(manual.milestone || '')}</textarea></div>
      <div class="notice">自动派生部分（进行中迭代、最近三次发布、积压与未闭环数量）由系统维护，无需填写。</div>
    </form>`,
    footer: '<button class="btn ghost" data-close>取消</button><button class="btn primary" id="ov-save">保存</button>',
    onMount: (root) => {
      $('#ov-save', root).addEventListener('click', async () => {
        const body = {
          focus: $('#ov-focus', root).value.trim(),
          risks: $('#ov-risks', root).value.trim(),
          milestone: $('#ov-milestone', root).value.trim(),
        };
        try {
          await api(`/api/projects/${encodeURIComponent(state.projectKey)}/progress-overview`, { method: 'PUT', body });
          closeModal();
          toast('进度概览已更新', 'success');
          await viewMemory();
        } catch (err) { errorToast(err); }
      });
    },
  });
}

/* ============================== Agent 接入 ============================== */

let agentGuideTab = 'onboarding';

/* 接入教程按「获取凭证 → 选择方式 → 验证」三步渲染；
   第二步的两种方式来自 Markdown 的并列小节，页面只展开当前选中的一项。 */
function splitOnboardingDoc(markdown) {
  const text = String(markdown || '').replace(/\r\n?/g, '\n');
  const sections = text.split(/\n(?=## )/).slice(1);
  const pick = (keyword) => sections.find((block) => (block.split('\n')[0] || '').includes(keyword));
  const step1 = pick('获取 Agent 凭证');
  const step2 = pick('选择接入方式');
  const step3 = pick('验证接入');
  if (!step1 || !step2 || !step3) return null;
  const parts = step2.split(/\n(?=### )/);
  const cloud = parts.find((block) => (block.split('\n')[0] || '').includes('云端'));
  const local = parts.find((block) => (block.split('\n')[0] || '').includes('本地'));
  if (!cloud || !local) return null;
  return { step1, step2Intro: parts[0], cloud, local, step3 };
}

function renderOnboardingGuide(markdown) {
  const parts = splitOnboardingDoc(markdown);
  if (!parts) return { html: `<div class="md">${renderMarkdown(markdown)}</div>`, bind: null };
  const html = `
    <div class="guide-step md">${renderMarkdown(parts.step1)}</div>
    <div class="guide-step">
      <div class="md">${renderMarkdown(parts.step2Intro)}</div>
      <div class="guide-switch" id="guide-switch" role="tablist" aria-label="选择接入方式">
        <button type="button" class="guide-switch-card active" data-mode="cloud" role="tab" aria-selected="true">
          <span class="guide-switch-name">云端接入 ${badge('推荐', 'green')}</span>
          <span class="guide-switch-desc">服务端直接提供 MCP 端点，客户端只填地址与 token。</span>
        </button>
        <button type="button" class="guide-switch-card" data-mode="local" role="tab" aria-selected="false">
          <span class="guide-switch-name">本地接入 ${badge('可选', 'gray')}</span>
          <span class="guide-switch-desc">适配层跑在 Agent 所在机器，适合离线环境。</span>
        </button>
      </div>
      <div class="md" id="guide-mode-body">${renderMarkdown(parts.cloud)}</div>
    </div>
    <div class="guide-step md">${renderMarkdown(parts.step3)}</div>`;
  const bind = (root) => {
    const cards = $$('#guide-switch .guide-switch-card', root);
    const body = $('#guide-mode-body', root);
    const modeContent = { cloud: parts.cloud, local: parts.local };
    cards.forEach((card) => card.addEventListener('click', () => {
      if (card.classList.contains('active')) return;
      cards.forEach((item) => {
        const active = item === card;
        item.classList.toggle('active', active);
        item.setAttribute('aria-selected', active ? 'true' : 'false');
      });
      body.innerHTML = renderMarkdown(modeContent[card.dataset.mode] || '');
    }));
  };
  return { html, bind };
}

async function viewAgentGuide() {
  setPage('Agent 接入', '接入教程、使用教程与故障排查');
  const data = await api('/api/agent-guide');
  const pages = data.pages || [];
  const local = data.local || {};
  const remote = data.remote || {};
  if (!pages.length) {
    $('#view').innerHTML = `<div class="card"><div class="card-body">${empty('文档缺失', '请检查 docs 目录下的三份 Agent 文档。')}</div></div>`;
    return;
  }
  if (!pages.some((p) => p.id === agentGuideTab)) agentGuideTab = pages[0].id;
  $('#view').innerHTML = `
    <div class="card">
      <div class="card-head">
        <div><div class="card-title">Agent 接入</div><div class="card-sub">统一入口 · 三页各自独立，可单独下载 Markdown · 文档版本 v${esc(data.doc_version || '—')}</div></div>
        <div class="tabs" id="guide-tabs">${pages.map((p) => `<button data-tab="${esc(p.id)}" class="${p.id === agentGuideTab ? 'active' : ''}">${esc(p.title)}</button>`).join('')}</div>
      </div>
      <div class="card-body">
        <div class="guide-head">
          <div><div class="guide-title" id="guide-title"></div><div class="hint" id="guide-sub"></div></div>
          <div class="btn-row" id="guide-actions"></div>
        </div>
        <div id="guide-md"></div>
      </div>
    </div>`;

  const paint = () => {
    const page = pages.find((p) => p.id === agentGuideTab) || pages[0];
    agentGuideTab = page.id;
    $$('#guide-tabs button').forEach((btn) => btn.classList.toggle('active', btn.dataset.tab === page.id));
    $('#guide-title').textContent = page.title;
    $('#guide-sub').textContent = page.subtitle || '';
    $('#guide-actions').innerHTML = `
      ${page.id === 'onboarding' ? `
        <a class="btn sm primary" href="${esc(remote.template_path || data.mcp_template_path)}">下载远程模板</a>
        <a class="btn sm" href="${esc(local.package_path || '')}">下载本地包</a>
        <a class="btn sm" href="${esc(local.server_download_path || '')}">下载 server.py</a>` : ''}
      <button class="btn sm" id="guide-copy">复制 Markdown</button>
      <a class="btn sm" href="${esc(page.download_path)}">下载 .md</a>`;
    if (page.id === 'onboarding') {
      const rendered = renderOnboardingGuide(page.markdown || '');
      $('#guide-md').innerHTML = rendered.html;
      if (rendered.bind) rendered.bind(document);
    } else {
      $('#guide-md').innerHTML = `<div class="md">${renderMarkdown(page.markdown || '')}</div>`;
    }
    $('#guide-copy').addEventListener('click', () => {
      navigator.clipboard.writeText(page.markdown || '')
        .then(() => toast(`${page.title} Markdown 已复制，可直接发给 Agent`, 'success'))
        .catch(() => toast('复制失败', 'error'));
    });
  };

  $$('#guide-tabs button').forEach((btn) => {
    btn.addEventListener('click', () => {
      agentGuideTab = btn.dataset.tab;
      paint();
    });
  });
  paint();
}

function openCreateProject() {
  openModal({
    title: '新建项目',
    sub: '创建后自动生成公开反馈页地址与默认权限设置',
    body: `<form class="form" id="np-form">
      <div class="form-row"><label>项目名称<span class="req">*</span></label><input type="text" id="np-name" maxlength="60" placeholder="例如：客户服务平台 2 期"></div>
      <div class="form-row"><label>项目标识<span class="req">*</span></label><input type="text" class="mono" id="np-key" maxlength="32" placeholder="例如 nova-2026"></div>
      <div class="hint">标识用于公开反馈页地址与接口路径，创建后不可修改；2-32 位小写字母、数字或连字符。</div>
      <div class="notice">默认权限：创建者成为项目管理员；条目上限 16 条、最小填充 5 条；公开反馈页无需登录。</div>
      <div class="form-error" id="np-error" style="display:none"></div>
    </form>`,
    footer: '<button class="btn ghost" data-close>取消</button><button class="btn primary" id="np-save">创建项目</button>',
    onMount: (root) => {
      $('#np-save', root).addEventListener('click', async () => {
        const errorBox = $('#np-error', root);
        errorBox.style.display = 'none';
        const body = { name: $('#np-name', root).value.trim(), project_key: $('#np-key', root).value.trim() };
        if (!body.name || !body.project_key) return toast('项目名称与标识必填', 'error');
        if (!/^[a-z0-9-]{2,32}$/.test(body.project_key)) return toast('项目标识需为 2-32 位小写字母、数字或连字符', 'error');
        try {
          const result = await api('/api/projects', { method: 'POST', body });
          closeModal();
          state.projectKey = result.project.project_key;
          localStorage.setItem('itera.project', state.projectKey);
          location.hash = '#/settings';
          await boot();
          showProjectCreated(result);
        } catch (err) {
          errorBox.textContent = err.message;
          errorBox.style.display = 'block';
        }
      });
    },
  });
}

function showProjectCreated(result) {
  openModal({
    title: '项目已创建',
    sub: `${result.project.name} · ${result.project.project_key}`,
    wide: true,
    body: `<div class="form">
      <div class="form-row"><label>公开反馈页地址</label><div class="copy-box"><pre class="mono" id="np-url">${esc(result.feedback_url)}</pre><button class="btn sm" id="np-copy">复制</button></div></div>
      <div class="notice">下一步：添加成员 → 签发 Agent 凭据 → 提交反馈 → 转正 → 建迭代。</div>
      <div class="hint">默认设置：条目上限 ${result.settings.item_limit} 条、最小填充 ${result.settings.min_fill} 条；创建者已是项目管理员。</div>
    </div>`,
    footer: '<button class="btn ghost" data-close>稍后</button><button class="btn primary" id="np-next">继续添加成员</button>',
    onMount: (root) => {
      $('#np-copy', root).addEventListener('click', () => {
        navigator.clipboard.writeText(result.feedback_url)
          .then(() => toast('反馈地址已复制', 'success'))
          .catch(() => toast('复制失败', 'error'));
      });
      $('#np-next', root).addEventListener('click', () => {
        closeModal();
        openAddHuman();
      });
    },
  });
}

/* ============================== 成员与设置 ============================== */

function openArchivedProject(projectKey) {
  state.projectKey = projectKey;
  localStorage.setItem('itera.project', projectKey);
  state.me = state.memberships.find((m) => m.project_key === projectKey);
  boot();
}

function confirmProjectStatus(kind, projectName) {
  const archive = kind === 'archive';
  const title = `${archive ? '归档' : '恢复'}项目「${projectName}」`;
  const notice = archive
    ? '归档后项目立即转为只读：公开反馈入口关闭（410）、图片签名链接失效、Agent 命令与所有写操作被拒绝。数据库、成员关系与上传文件全部保留，之后可随时恢复。'
    : '恢复后项目重新可写：公开反馈入口与图片链接恢复可用，Agent 命令恢复执行。恢复不会重建或重置任何数据。';
  openModal({
    title,
    sub: '请确认本次操作的影响范围',
    body: `<div class="notice ${archive ? 'warn' : ''}">${esc(notice)}</div>
           <div class="hint" style="margin-top:10px">确认后立即生效。</div>`,
    footer: `<button class="btn" data-cancel="1">取消</button>
             <button class="btn ${archive ? 'danger' : 'primary'}" data-confirm="1">确认${archive ? '归档' : '恢复'}</button>`,
    onMount: (root) => {
      root.querySelector('[data-cancel]').addEventListener('click', closeModal);
      const confirmBtn = root.querySelector('[data-confirm]');
      confirmBtn.addEventListener('click', async () => {
        confirmBtn.disabled = true;
        try {
          await api(`/api/projects/${encodeURIComponent(state.projectKey)}/${archive ? 'archive' : 'restore'}`,
            { method: 'POST' });
          closeModal();
          if (archive) {
            const next = activeMemberships().find((m) => m.project_key !== state.projectKey) || activeMemberships()[0];
            if (next) {
              state.projectKey = next.project_key;
              localStorage.setItem('itera.project', state.projectKey);
            }
            toast('项目已归档', 'success');
          } else {
            toast('项目已恢复', 'success');
          }
          await boot();
        } catch (err) {
          confirmBtn.disabled = false;
          errorToast(err);
        }
      });
    },
  });
}

async function viewSettings() {
  setPage('成员与设置', '项目规模约束、反馈入口、成员与 Agent 凭据');
  const [projects, archivedProjects, members, audit, agentExec] = await Promise.all([
    api('/api/projects'),
    api('/api/projects?archived=1'),
    api(`/api/projects/${encodeURIComponent(state.projectKey)}/members`),
    api(`/api/projects/${encodeURIComponent(state.projectKey)}/audit`),
    api(`/api/projects/${encodeURIComponent(state.projectKey)}/agent-executions`).catch(() => ({ agents: [] })),
  ]);
  const project = [...projects, ...archivedProjects].find((p) => p.project_key === state.projectKey) || projects[0];
  const feedbackUrl = `${location.origin}/f/${encodeURIComponent(state.projectKey)}`;
  const humanMembers = members.filter((m) => m.kind === 'human');
  const agentMembers = members.filter((m) => m.kind === 'agent');
  const admin = isAdmin() && !isArchived();
  const canRestore = isAdmin() && isArchived();

  $('#view').innerHTML = `
    <div class="split">
      <div class="card">
        <div class="card-head"><div><div class="card-title">项目配置</div><div class="card-sub">策略版本 v${project.strategy_version} · 版本只增不改</div></div>
          ${canCreateProject() ? '<button class="btn sm primary" id="settings-new-project">＋ 新建项目</button>' : ''}
        </div>
        <div class="card-body">
          <dl class="kv">
            <dt>项目名称</dt><dd>${esc(project.name)}</dd>
            <dt>项目标识</dt><dd class="mono">${esc(project.project_key)}</dd>
            <dt>条目数上限</dt><dd>${project.item_limit} 条</dd>
            <dt>最小填充</dt><dd>${project.min_fill} 条</dd>
            <dt>反馈入口</dt><dd><div style="display:flex;gap:8px;align-items:center;max-width:100%"><input class="mono" id="feedback-url" readonly value="${esc(feedbackUrl)}" style="flex:1;min-width:0"><button class="btn sm" id="copy-feedback-url">复制</button></div></dd>
          </dl>
          ${admin ? `
          <form class="form section-gap" id="settings-form">
            <div class="form-row two">
              <div class="form-row"><label>条目数上限</label><input type="number" id="st-limit" min="1" value="${project.item_limit}"></div>
              <div class="form-row"><label>最小填充</label><input type="number" id="st-min" min="1" value="${project.min_fill}"></div>
            </div>
            <div class="form-row"><label>反馈签名密钥</label><input type="text" id="st-secret" placeholder="${project.has_feedback_secret ? '已设置，留空保持；输入 - 清除' : '可选，设置后公开入口须带签名'}"></div>
            <div class="form-error" id="st-error" style="display:none"></div>
            <div><button class="btn primary" type="submit">保存配置</button><span class="hint" style="margin-left:8px">保存会生成新的策略版本</span></div>
          </form>` : '<div class="hint section-gap">仅项目管理员可以修改项目配置。</div>'}
        </div>
      </div>
      <div class="card">
        <div class="card-head"><div><div class="card-title">公开反馈入口</div><div class="card-sub">客户无需登录</div></div></div>
        <div class="card-body">
          <div class="notice">把反馈入口链接发给客户，提交后进入问题反馈池。同一标题与描述在 10 分钟内重复提交会合并。</div>
          <div style="margin-top:12px"><a class="btn" href="${esc(feedbackUrl)}" target="_blank">打开反馈页</a></div>
          <div class="hint" style="margin-top:14px">如设置了反馈签名密钥，服务端会校验 <span class="mono">X-Feedback-Signature</span>（HMAC-SHA256）。</div>
        </div>
      </div>
    </div>

    <div class="card section-gap">
      <div class="card-head"><div><div class="card-title">自然人成员</div><div class="card-sub">登录账号按项目授予角色</div></div>
        ${admin ? '<button class="btn sm primary" id="add-human">添加成员</button>' : ''}
      </div>
      <div class="table-wrap"><table>
        <thead><tr><th>姓名</th><th>角色</th><th>账号</th><th>状态</th></tr></thead>
        <tbody>${humanMembers.map((m) => `<tr><td class="cell-title">${esc(m.name)}</td><td>${(m.role_labels || []).map((r) => badge(r, 'gray')).join(' ')}</td><td class="mono">${esc(m.client_id || '—')}</td><td>${m.active ? badge('启用', 'green') : badge('停用', 'gray')}</td></tr>`).join('')}</tbody>
      </table></div>
    </div>

    <div class="card section-gap">
      <div class="card-head"><div><div class="card-title">Agent 成员</div><div class="card-sub">每个 Agent 独立身份与凭证；同一负责人可绑定多个 Agent</div></div>
        <div class="btn-row">
          <a class="btn sm ghost" href="#/agent-guide">接入指南</a>
          ${admin ? '<button class="btn sm primary" id="add-agent">签发 Agent 凭据</button>' : ''}
        </div>
      </div>
      <div class="table-wrap"><table>
        <thead><tr><th>名称</th><th>负责人</th><th>角色</th><th>client_id</th><th>状态</th><th></th></tr></thead>
        <tbody>${agentMembers.length ? agentMembers.map((m) => `<tr>
          <td class="cell-title">${esc(m.name)}</td>
          <td>${esc(m.owner_name || '—')}</td>
          <td>${(m.role_labels || []).map((r) => badge(r, 'gray')).join(' ')}</td>
          <td class="mono">${esc(m.client_id || '')}</td>
          <td>${m.active ? badge('启用', 'green') : badge('停用', 'gray')}</td>
          <td class="nowrap">${admin ? `<button class="btn sm ghost" data-rotate="${m.member_id}">轮换密钥</button><button class="btn sm ghost" data-toggle="${m.member_id}">${m.active ? '停用' : '启用'}</button>` : ''}</td>
        </tr>`).join('') : `<tr><td colspan="6">${empty('还没有 Agent 成员', '签发后把 token 填入 MCP 客户端配置。')}</td></tr>`}</tbody>
      </table></div>
    </div>

    <div class="card section-gap">
      <div class="card-head"><div><div class="card-title">Agent 执行中的迭代</div><div class="card-sub">${agentExec.can_view_all ? '项目管理员可查看全部 Agent' : '仅显示你名下 Agent'} · 执行主理记录到具体 Agent 与所属人</div></div></div>
      <div class="table-wrap"><table>
        <thead><tr><th>Agent</th><th>负责人</th><th>正在执行</th><th>迭代</th></tr></thead>
        <tbody>${(agentExec.agents || []).length ? (agentExec.agents || []).map((entry) => `<tr>
          <td class="cell-title">${esc(entry.agent.name)}</td>
          <td>${esc(entry.agent.owner_name || '—')}</td>
          <td>${entry.executing_count ? badge(String(entry.executing_count), 'blue') : badge('空闲', 'gray')}</td>
          <td>${entry.executions.length ? entry.executions.map((it) => `<a class="mono" href="#/iterations/${encodeURIComponent(it.iteration_no)}">${esc(it.iteration_no)}</a>`).join(' · ') : '<span class="hint">—</span>'}</td>
        </tr>`).join('') : `<tr><td colspan="4">${empty('还没有 Agent', '签发后可在 Agent 成员的「负责人」列看到绑定关系。')}</td></tr>`}</tbody>
      </table></div>
    </div>

    <div class="card section-gap">
      <div class="card-head"><div><div class="card-title">最近审计</div><div class="card-sub">最近 100 条关键动作</div></div></div>
      <div class="table-wrap"><table>
        <thead><tr><th>时间</th><th>操作人</th><th>动作</th><th>对象</th></tr></thead>
        <tbody>${audit.length ? audit.slice(0, 30).map((row) => `<tr><td class="nowrap">${fmtTime(row.created_at)}</td><td>${esc(row.actor_name || '系统')}</td><td class="mono">${esc(row.action)}</td><td class="mono">${esc(row.object_type)} / ${esc(row.object_id)}</td></tr>`).join('') : `<tr><td colspan="4">${empty('暂无审计记录', '')}</td></tr>`}</tbody>
      </table></div>
    </div>

    <div class="card section-gap">
      <div class="card-head"><div><div class="card-title">已归档项目</div><div class="card-sub">只读历史入口；不会出现在项目切换列表</div></div></div>
      <div class="card-body">
        ${archivedProjects.length ? `<div class="table-wrap"><table>
          <thead><tr><th>项目</th><th>标识</th><th></th></tr></thead>
          <tbody>${archivedProjects.map((p) => `<tr><td class="cell-title">${esc(p.name)}</td><td class="mono">${esc(p.project_key)}</td><td class="nowrap"><button class="btn sm ghost" data-open-archived="${esc(p.project_key)}">查看（只读）</button></td></tr>`).join('')}</tbody>
        </table></div>` : '<div class="hint">当前账号没有已归档项目。</div>'}
      </div>
    </div>

    <div class="card section-gap">
      <div class="card-head"><div><div class="card-title">危险操作</div><div class="card-sub">归档保留全部数据与成员关系，仅切换为只读</div></div></div>
      <div class="card-body">
        ${isArchived()
          ? `<div class="notice">项目已归档：公开反馈入口返回 410，图片链接失效，Agent 命令与所有写操作被拒绝。恢复不会重建或重置任何数据。</div>
             ${canRestore ? `<div class="section-gap"><button class="btn primary" id="restore-project">恢复项目</button><span class="hint" style="margin-left:8px">点击后再次确认</span></div>` : '<div class="hint section-gap">仅项目管理员可以恢复项目。</div>'}`
          : `<div class="notice warn">归档后项目变为只读：公开反馈入口关闭（410）、图片链接失效、Agent 命令与写操作被拒绝；数据库、成员关系与上传文件全部保留。</div>
             ${admin ? `<div class="section-gap"><button class="btn danger" id="archive-project">归档项目</button><span class="hint" style="margin-left:8px">点击后再次确认影响</span></div>` : '<div class="hint section-gap">仅项目管理员可以归档项目。</div>'}`}
      </div>
    </div>`;

  $('#copy-feedback-url').addEventListener('click', () => {
    navigator.clipboard.writeText(feedbackUrl).then(() => toast('反馈入口已复制', 'success')).catch(() => toast('复制失败', 'error'));
  });
  const settingsForm = $('#settings-form');
  if (settingsForm) settingsForm.addEventListener('submit', async (event) => {
    event.preventDefault();
    const errorBox = $('#st-error');
    errorBox.style.display = 'none';
    try {
      const secretInput = $('#st-secret').value.trim();
      const body = { item_limit: Number($('#st-limit').value), min_fill: Number($('#st-min').value) };
      if (secretInput === '-') body.feedback_secret = null;
      else if (secretInput) body.feedback_secret = secretInput;
      await api(`/api/projects/${encodeURIComponent(state.projectKey)}/settings`, { method: 'PUT', body });
      toast('项目配置已更新', 'success');
      await viewSettings();
    } catch (err) {
      errorBox.textContent = err.message;
      errorBox.style.display = 'block';
    }
  });
  const addHuman = $('#add-human');
  if (addHuman) addHuman.addEventListener('click', openAddHuman);
  const settingsNewProject = $('#settings-new-project');
  if (settingsNewProject) settingsNewProject.addEventListener('click', openCreateProject);
  const addAgent = $('#add-agent');
  if (addAgent) addAgent.addEventListener('click', openAddAgent);
  $$('[data-rotate]').forEach((el) => el.addEventListener('click', () => rotateAgent(Number(el.dataset.rotate))));
  $$('[data-toggle]').forEach((el) => el.addEventListener('click', () => toggleAgent(Number(el.dataset.toggle))));
  $$('[data-open-archived]').forEach((el) => el.addEventListener('click', () => openArchivedProject(el.dataset.openArchived)));
  const archiveBtn = $('#archive-project');
  if (archiveBtn) archiveBtn.addEventListener('click', () => confirmProjectStatus('archive', project.name));
  const restoreBtn = $('#restore-project');
  if (restoreBtn) restoreBtn.addEventListener('click', () => confirmProjectStatus('restore', project.name));
}

function roleCheckboxes(prefix, selected) {
  const roles = [
    ['project_admin', '项目管理员'], ['requirement_admin', '需求管理员'], ['reviewer', '评审人'],
    ['executor', '执行成员'], ['observer', '观察者'],
  ];
  return roles.map(([key, label]) => `<label class="check"><input type="checkbox" class="${prefix}-role" value="${key}" ${selected.includes(key) ? 'checked' : ''}>${label}</label>`).join('');
}

function openAddHuman() {
  openModal({
    title: '添加自然人成员',
    sub: '若账号已存在，会直接加入当前项目',
    body: `<form class="form" id="ah-form">
      <div class="form-row two">
        <div class="form-row"><label>姓名<span class="req">*</span></label><input type="text" id="ah-name"></div>
        <div class="form-row"><label>登录账号<span class="req">*</span></label><input type="text" id="ah-username"></div>
      </div>
      <div class="form-row"><label>密码<span class="req">*</span></label><input type="password" id="ah-password" placeholder="至少 6 位"></div>
      <div class="form-row"><label>项目角色</label><div style="display:flex;flex-wrap:wrap;gap:10px">${roleCheckboxes('ah', ['executor'])}</div></div>
      <div class="form-error" id="ah-error" style="display:none"></div>
    </form>`,
    footer: '<button class="btn ghost" data-close>取消</button><button class="btn primary" id="ah-save">添加</button>',
    onMount: (root) => {
      $('#ah-save', root).addEventListener('click', async () => {
        const roles = $$('.ah-role:checked', root).map((box) => box.value);
        const body = {
          display_name: $('#ah-name', root).value.trim(),
          username: $('#ah-username', root).value.trim(),
          password: $('#ah-password', root).value,
          roles,
        };
        if (!body.display_name || !body.username || body.password.length < 6) return toast('姓名、账号必填，密码至少 6 位', 'error');
        try {
          await api(`/api/projects/${encodeURIComponent(state.projectKey)}/members/human`, { method: 'POST', body });
          closeModal();
          toast('成员已添加', 'success');
          await loadContext();
          await viewSettings();
        } catch (err) { errorToast(err); }
      });
    },
  });
}

function openAddAgent() {
  const humans = state.members.filter((m) => m.kind === 'human' && m.active);
  openModal({
    title: '签发 Agent 凭据',
    sub: 'Agent 绑定一名自然人负责人，token 只展示一次',
    body: `<form class="form" id="ag-form">
      <div class="form-row two">
        <div class="form-row"><label>Agent 名称<span class="req">*</span></label><input type="text" id="ag-name" placeholder="例如：研发 Agent"></div>
        <div class="form-row"><label>所属负责人<span class="req">*</span></label><select id="ag-owner">${humans.map((m) => `<option value="${m.member_id}">${esc(m.name)}</option>`).join('')}</select></div>
      </div>
      <div class="form-row"><label>项目角色</label><div style="display:flex;flex-wrap:wrap;gap:10px">${roleCheckboxes('ag', ['executor'])}</div></div>
      <div class="notice">C1/C2 需要成员身份；C3/C4/C5/C6 需要执行成员角色；C11 需非观察者；C12 需需求管理员或项目管理员；C9/C10 只读查询对成员开放。Agent 会自动附加 Agent 成员角色。</div>
    </form>`,
    footer: '<button class="btn ghost" data-close>取消</button><button class="btn primary" id="ag-save">签发</button>',
    onMount: (root) => {
      $('#ag-save', root).addEventListener('click', async () => {
        const body = {
          name: $('#ag-name', root).value.trim(),
          owner_member_id: Number($('#ag-owner', root).value),
          roles: $$('.ag-role:checked', root).map((box) => box.value),
        };
        if (!body.name) return toast('Agent 名称必填', 'error');
        try {
          const member = await api(`/api/projects/${encodeURIComponent(state.projectKey)}/members/agent`, { method: 'POST', body });
          closeModal();
          showCredential(member);
          await loadContext();
          await viewSettings();
        } catch (err) { errorToast(err); }
      });
    },
  });
}

function downloadJson(filename, data) {
  const blob = new Blob([JSON.stringify(data, null, 2) + '\n'], { type: 'application/json' });
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function showCredential(member) {
  const remoteText = member.mcp_config_text
    || (member.mcp_config ? JSON.stringify(member.mcp_config, null, 2) + '\n' : '');
  const localText = member.mcp_local_config_text
    || (member.mcp_local_config ? JSON.stringify(member.mcp_local_config, null, 2) + '\n' : '');
  const baseHint = member.public_base_url
    ? `地址来源：${member.public_base_url_source === 'env' ? 'ITERA_PUBLIC_URL' : '当前请求的 scheme + host'} · ${member.public_base_url}`
    : '';
  const copy = (text, message) => navigator.clipboard.writeText(text)
    .then(() => toast(message, 'success')).catch(() => toast('复制失败', 'error'));
  openModal({
    title: member.rotated ? 'Agent 凭据已轮换' : 'Agent 凭据已签发',
    sub: `${member.name || 'Agent'} · ${member.notice || '请立即保存'}`,
    wide: true,
    body: `<div class="form">
      <div class="form-row"><label>client_id</label><input class="mono" readonly value="${esc(member.client_id || '')}"></div>
      <div class="form-row"><label>Agent token（填入 MCP 客户端 ITERA_AGENT_TOKEN）</label><div class="copy-box"><pre class="report" id="cred-text">${esc(member.credential || '')}</pre><button class="btn sm" id="cred-copy">复制</button></div></div>
      ${remoteText ? `<div class="form-row">
        <label>云端接入配置（Streamable HTTP，可直接粘贴到 MCP 客户端）</label>
        <div class="btn-row" style="margin-bottom:6px">
          <button class="btn sm primary" id="mcp-copy">复制配置</button>
          <button class="btn sm" id="cred-mcp">下载 ${esc(member.mcp_config_filename || 'mcp-config.json')}</button>
          <span class="hint">${esc(baseHint)}</span>
        </div>
        <pre class="report" id="mcp-remote-text">${esc(remoteText)}</pre>
      </div>` : ''}
      ${localText ? `<details class="config-details">
        <summary>本地 stdio 形态（次要选项，需自行维护脚本）</summary>
        <div class="btn-row" style="margin:10px 0 6px"><button class="btn sm" id="mcp-local-copy">复制本地配置</button></div>
        <pre class="report" id="mcp-local-text">${esc(localText)}</pre>
        <div class="hint" style="margin-top:6px">使用时把 &lt;ITERA_ROOT&gt; 换成本机适配器目录，command 换成本机 Python 路径。</div>
      </details>` : ''}
      ${member.public_url_warning ? `<div class="notice warn">${esc(member.public_url_warning)}</div>` : ''}
      <div class="notice warn">关闭弹窗后不再展示明文 token 与这份配置；如遗失只能轮换密钥重新生成。</div>
    </div>`,
    footer: '<button class="btn primary" data-close>我已保存</button>',
    onMount: (root) => {
      $('#cred-copy', root).addEventListener('click', () => copy(member.credential || '', 'token 已复制'));
      const mcpCopy = $('#mcp-copy', root);
      if (mcpCopy) mcpCopy.addEventListener('click', () => copy(remoteText, '云端接入配置已复制'));
      const localCopy = $('#mcp-local-copy', root);
      if (localCopy) localCopy.addEventListener('click', () => copy(localText, '本地配置已复制'));
      const mcpBtn = $('#cred-mcp', root);
      if (mcpBtn) mcpBtn.addEventListener('click', () => {
        downloadJson(member.mcp_config_filename || 'mcp-config.json', member.mcp_config);
        toast('专属 MCP 配置已下载，请妥善保存', 'success');
      });
    },
  });
}

async function rotateAgent(memberId) {
  if (!confirm('轮换后旧 token 立即失效，确认继续？')) return;
  try {
    const data = await api(`/api/projects/${encodeURIComponent(state.projectKey)}/members/${memberId}/rotate-secret`, { method: 'POST', body: {} });
    showCredential(Object.assign({ rotated: true }, data));
  } catch (err) { errorToast(err); }
}

async function toggleAgent(memberId) {
  try {
    await api(`/api/projects/${encodeURIComponent(state.projectKey)}/members/${memberId}/toggle`, { method: 'POST', body: {} });
    toast('成员状态已更新', 'success');
    await viewSettings();
  } catch (err) { errorToast(err); }
}

/* ============================== 通知 ============================== */

async function loadNotifications() {
  try {
    const rows = await api('/api/notifications');
    state.unread = rows.filter((row) => !row.read).length;
    const count = $('#notify-count');
    if (count) {
      count.textContent = state.unread;
      count.style.display = state.unread ? '' : 'none';
    }
  } catch (err) { /* 静默 */ }
}

async function openNotifications() {
  try {
    const rows = await api('/api/notifications');
    openModal({
      title: '通知',
      sub: '迭代状态与超时提醒',
      body: `<div class="list">${rows.length ? rows.map((row) => `
        <div class="list-item">
          <div><div class="list-title">${esc(row.message)}</div><div class="list-meta">${fmtTime(row.created_at)}</div></div>
          ${row.read ? '' : badge('未读', 'amber')}
        </div>`).join('') : empty('暂无通知', '')}</div>`,
      footer: '<button class="btn" id="read-all">全部标为已读</button><button class="btn primary" data-close>关闭</button>',
      onMount: (root) => {
        $('#read-all', root).addEventListener('click', async () => {
          try {
            await api('/api/notifications/read', { method: 'POST', body: {} });
            closeModal();
            await loadNotifications();
            toast('已全部标为已读', 'success');
          } catch (err) { errorToast(err); }
        });
      },
    });
  } catch (err) { errorToast(err); }
}

/* ============================== 入口 ============================== */

boot();
