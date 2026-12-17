'use strict';

/* ============================== 状态与基础工具 ============================== */

const ROLE_LABELS = {
  project_admin: '项目负责人',
  requirement_admin: '需求管理员',
  reviewer: '评审人',
  executor: '执行成员',
  agent_member: 'Agent 成员',
  contributor: '提交者',
};

/* 角色说明：逐条对应后端实际校验（auth.py / routers），面向非技术成员；标注「独有 / 共有 / 受开关约束」。 */
const ROLE_HINTS = {
  project_admin: '项目负责人（角色独有）：分配成员角色、启停成员、查看历史成员、修改项目设置，并统筹迭代与发布；成员派遣与移出、负责人改派需系统管理员操作。签发与管理 Agent 凭据是每位成员的本人能力，并非负责人独有。',
  requirement_admin: '需求管理员：把反馈转正（本人操作）、结案反馈、关闭/合并/重开条目、评估反馈与需求、创建迭代并提交评审；也可提交反馈与需求/BUG。',
  reviewer: '评审人：迭代提交评审后决定通过或驳回（角色独有）；本人可在界面直接评审。Agent 代评审受项目开关「Agent 代评审」约束（需所属自然人明确确认）。也可提交反馈与需求/BUG。',
  executor: '执行成员：接取迭代、推进阶段、提交进度、登记迭代内条目、提交完成报告、确认研发完成；也可提交反馈与需求/BUG（提交需求/BUG 不是提交者专属）。',
  contributor: '提交者：让成员进入功能角色集合的入口，后端没有专属校验；可提交反馈与需求/BUG、编辑自己创建的内容。任意其他功能角色同样可以提交需求/BUG。',
  agent_member: 'Agent 成员：权限取「自身获授角色」与「所属自然人当前角色」的交集；所属人角色失权、Agent 停用或移出项目后即时失效。代评审/代确认/代发布/代中止/代修正版本/自主转正均受项目开关约束，默认关闭或需明确授权。',
};

const ITERATION_CLASS = {
  DRAFT: 'status-draft', PENDING_REVIEW: 'status-pending', APPROVED: 'status-approved',
  IN_EXECUTION: 'status-execution', DEV_DONE: 'status-dev-done', RELEASED: 'status-released',
  ABORTED: 'status-aborted',
};
/* 迭代状态的非颜色线索：色盲或高对比度模式下仍可凭图符与文案区分。 */
const ITERATION_ICON = {
  DRAFT: '○', PENDING_REVIEW: '◔', APPROVED: '◑', IN_EXECUTION: '▶',
  DEV_DONE: '✔', RELEASED: '★', ABORTED: '✕',
};
const ITERATION_LABEL = {
  DRAFT: '草案', PENDING_REVIEW: '待评审', APPROVED: '已通过', IN_EXECUTION: '执行中',
  DEV_DONE: '研发完成', RELEASED: '已发布', ABORTED: '已中止',
};
const FEEDBACK_CLASS = {
  RECEIVED: 'amber', TRIAGING: 'blue', NEED_INFO: 'amber', PROMOTED: 'green', CLOSED: 'gray',
};
const ITEM_CLASS = {
  PENDING: 'status-item-pending', SCHEDULED: 'status-item-scheduled',
  DONE: 'status-item-done', CLOSED: 'status-item-closed',
};
const ITEM_ICON = { PENDING: '○', SCHEDULED: '◔', DONE: '✔', CLOSED: '✕' };
const STAGE_CLASS = { IN_DEV: 'blue', INTEGRATING: 'amber', READY_RELEASE: 'purple' };
const IMPACT_LABELS = { SINGLE: '单个用户', SOME: '部分用户', MOST: '多数用户', ALL: '全部用户' };
const SEVERITY_LABELS = { LOW: '轻微', MEDIUM: '一般', HIGH: '严重', BLOCKER: '阻断' };
const REASON_HINT = {
  SELECTED: '已入选', NOT_SELECTED: '未入选', PENDING_INFO: '信息不足', DEFERRED: '推迟',
  DRAFT_ADDED: '草案追加', SCOPE_ADJUSTED: '评审期间范围调整', PLAN_OUT: '临时加入',
};

const SOURCE_FIELD_LABELS = {
  type: '类型', title: '标题', description: '描述', domain: '功能域', impact: '影响面',
  severity: '严重度', importance: '重要性', urgency: '紧急度', acceptance: '验收口径', prereq_note: '前置说明',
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

const feedbackFilter = { status: '', progress: '', q: '', page: 1, size: 20 };
const DELIVERY_PROGRESS_OPTIONS = [
  ['', '全部'], ['NOT_STARTED', '未开始'], ['IN_PROGRESS', '进行中'],
  ['COMPLETED', '已完成'], ['RELEASED', '已发布'], ['ABORTED', '已中止'],
];
const itemFilter = { status: 'PENDING', type: '', q: '', page: 1, size: 20 };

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

/* 发布版本展示：已发布空值显示「版本号未记录」，未发布显示「——」并按状态补充说明。
   长版本号单行省略，悬停 title 展示完整原文；内容按纯文本转义。 */
function releaseVersionDisplay(it, options = {}) {
  const raw = it && it.release_version != null ? String(it.release_version) : '';
  const version = raw.trim();
  if (version) {
    const text = options.prefix ? `v${version}` : version;
    return `<span class="mono" title="${esc(raw)}" style="display:inline-block;max-width:100%;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;vertical-align:bottom">${esc(text)}</span>`;
  }
  if (it && it.status === 'RELEASED') return '<span class="hint">版本号未记录</span>';
  if (it && it.status === 'ABORTED') return '—— <span class="hint">已中止</span>';
  if (it && it.status === 'DEV_DONE') return '—— <span class="hint">待发布</span>';
  return '——';
}

function badge(text, cls) {
  return `<span class="badge ${cls || 'gray'}">${esc(text)}</span>`;
}

/* 配置项说明：默认收进 info 图标，悬停或键盘聚焦时才显示，避免说明文字常驻把页面拉长。
   标题旁只保留这一处图标，文案里不再叠加提示字符；图标只带自定义气泡，不再加 title 以免重复提示。 */
function infoTip(text, label = '说明') {
  if (!text) return '';
  return `<button type="button" class="cfg-info" aria-label="${esc(label)}：${esc(text)}"><span aria-hidden="true">i</span><span class="cfg-tip" role="tooltip" aria-hidden="true">${esc(text)}</span></button>`;
}

/* 角色徽标：悬停展示该角色的一句话说明，文案与分配角色弹窗一致。 */
function roleBadge(key, label, cls) {
  const hint = ROLE_HINTS[key];
  return `<span class="badge ${cls || 'gray'}"${hint ? ` title="${esc(hint)}"` : ''}>${esc(label)}</span>`;
}

/* ============================== 日志叙述 ============================== */

const AUDIT_OBJECT_LABELS = {
  project: '项目', account: '账号', org_unit: '组织节点', member: '成员',
  iteration: '迭代', work_item: '需求/BUG', feedback: '反馈',
  project_memory: '项目记忆', project_overview: '项目概览', image: '附件',
  migration: '迁移报告', strategy_version: '策略版本', content_version: '内容版本',
};

const AUDIT_STATUS_LABELS = {
  ...ITERATION_LABEL,
  RECEIVED: '待处理', TRIAGING: '处理中', NEED_INFO: '待补充', PROMOTED: '已转正',
  CLOSED: '已关闭', PENDING: '待排期', SCHEDULED: '已排期', DONE: '已完成',
  pending: '待确认', active: '已生效', superseded: '已被替代', rejected: '已驳回',
};

const AUDIT_STAGE_LABELS = { IN_DEV: '开发中', INTEGRATING: '集成中', READY_RELEASE: '待发布' };
const AUDIT_MIGRATION_RESULTS = { COMPLETED: '完成', FAILED: '失败', RUNNING: '进行中' };

const systemLogState = { page: 1, size: 20, start: '', end: '', items: [], total: 0 };
const projectLogState = { page: 1, size: 20, start: '', end: '', items: [], total: 0, projectKey: '' };
const iterationFilter = { status: 'ALL', page: 1, size: 20 };
const iterationItemPage = { value: 1 };
const settingsMemberFilter = { page: 1, size: 20 };
const memberExitFilter = { page: 1, size: 20 };
// 项目配置页的子分页：基础配置 / 公开反馈 / 操作日志 / 危险操作，避免单页过长滚动。
const settingsTabState = { config: 'basic' };
const systemAccountState = { page: 1, size: 20, q: '', role: '', org: null };
const systemProjectState = { page: 1, size: 20 };
const systemMissingState = { page: 1, size: 20 };

function auditActor(row) {
  const name = row.actor_name || '系统管理员（账号不可考）';
  return row.actor_kind === 'agent' && row.actor_owner_name
    ? `${name}（负责人 ${row.actor_owner_name}）` : name;
}

function auditObjectLabel(type) {
  return AUDIT_OBJECT_LABELS[type] || '对象';
}

function auditStatus(value) {
  return AUDIT_STATUS_LABELS[value] || value || '—';
}

function auditRoles(list) {
  return (list || []).map((r) => ROLE_LABELS[r] || r).join('、') || '无角色';
}

function auditCount(value) {
  return Number(value) || 0;
}

function auditSentence(row) {
  const build = AUDIT_SENTENCES[row.action];
  const actor = auditActor(row);
  if (!build) return `${actor} 在${auditObjectLabel(row.object_type)}上执行了一项操作`;
  try {
    return build(row, actor);
  } catch (err) {
    return `${actor} 在${auditObjectLabel(row.object_type)}上执行了一项操作`;
  }
}

const AUDIT_SENTENCES = {
  // ---------- 系统级 ----------
  super_admin_create: (r, a) => `${a} 创建了超级管理员账号「${(r.after || {}).username || r.object_id}」`,
  super_admin_promote: (r, a) => `${a} 把账号「${(r.after || {}).username || r.object_id}」升级为超级管理员`,
  super_admin_sync: (r, a) => `${a} 同步了超级管理员账号「${(r.after || {}).username || r.object_id}」的登录凭据与显示名`,
  super_admin_rename: (r, a) => `${a} 把超级管理员的显示名统一为「${(r.after || {}).display_name || '超管'}」`,
  super_admin_ssh_reset: (r, a) => `${a} 通过服务器命令重置了超级管理员账号「${(r.after || {}).username || r.object_id}」的密码`,
  account_create: (r, a) => {
    const after = r.after || {};
    const role = after.system_role === 'sub_admin' ? '子管理员' : '普通';
    return `${a} 创建了${role}账号「${after.username || r.object_id}」`;
  },
  account_update: (r, a) => {
    const before = r.before || {};
    const after = r.after || {};
    const changes = [];
    if (before.display_name !== after.display_name) {
      changes.push(`显示名由「${before.display_name || '—'}」改为「${after.display_name}」`);
    }
    if ((before.system_role || null) !== (after.system_role || null)) {
      changes.push(`系统角色由「${systemRoleLabel(before.system_role)}」改为「${systemRoleLabel(after.system_role)}」`);
    }
    if ((before.org_unit_id || null) !== (after.org_unit_id || null)) changes.push('调整了所属组织');
    return `${a} 修改了账号「${after.username || r.object_id}」${changes.length ? `：${changes.join('；')}` : '的资料'}`;
  },
  account_password_reset: (r, a) => `${a} 重置了账号「${(r.after || {}).username || `#${r.object_id}`}」的登录密码`,
  account_toggle: (r, a) => {
    const after = r.after || {};
    return `${a} ${after.active ? '启用了' : '停用了'}账号「${after.username || `#${r.object_id}`}」`;
  },
  account_delete: (r, a) => {
    const before = r.before || {};
    const after = r.after || {};
    const parts = [];
    if (auditCount(after.agent_count)) parts.push(`一并删除 ${auditCount(after.agent_count)} 个 Agent`);
    if (auditCount(after.memberships_removed)) parts.push(`退出 ${auditCount(after.memberships_removed)} 个项目`);
    if (auditCount(after.projects_taken_over)) parts.push(`接管 ${auditCount(after.projects_taken_over)} 个项目`);
    return `${a} 彻底删除了账号「${before.display_name || before.username || `#${r.object_id}`}」${parts.length ? `，${parts.join('，')}` : ''}`;
  },
  org_unit_create: (r, a) => `${a} 新建了组织节点「${(r.after || {}).name || r.object_id}」`,
  org_unit_update: (r, a) => {
    const before = r.before || {};
    const after = r.after || {};
    return before.name !== after.name
      ? `${a} 把组织节点「${before.name}」改名为「${after.name}」`
      : `${a} 调整了组织节点「${after.name}」的上级归属`;
  },
  org_unit_delete: (r, a) => `${a} 删除了组织节点「${(r.before || {}).name || r.object_id}」`,
  migration_run: (r, a) => `${a} 重新执行了账号模型迁移，结果：${AUDIT_MIGRATION_RESULTS[(r.after || {}).status] || (r.after || {}).status || '未知'}`,
  project_create: (r, a) => {
    const after = r.after || {};
    return `${a} 创建了项目「${after.name || r.object_id}」（${after.project_key || r.object_id}）`;
  },
  project_delete: (r, a) => {
    const before = r.before || {};
    const rows = before.rows || {};
    const parts = [];
    if (auditCount(rows.feedbacks)) parts.push(`${auditCount(rows.feedbacks)} 条反馈`);
    if (auditCount(rows.work_items)) parts.push(`${auditCount(rows.work_items)} 条需求/BUG`);
    if (auditCount(rows.iterations)) parts.push(`${auditCount(rows.iterations)} 轮迭代`);
    if (auditCount(rows.members)) parts.push(`${auditCount(rows.members)} 名成员`);
    return `${a} 彻底删除了项目「${before.name || r.object_id}」${parts.length ? `，清理 ${parts.join('、')}` : ''}`;
  },
  project_member_dispatch: (r, a) => {
    const after = r.after || {};
    const added = auditCount((after.added_account_ids || []).length);
    const back = auditCount((after.reactivated_account_ids || []).length);
    const parts = [];
    if (added) parts.push(`新增 ${added} 名`);
    if (back) parts.push(`恢复 ${back} 名`);
    return `${a} 向项目「${r.object_id}」派遣了成员${parts.length ? `（${parts.join('，')}）` : ''}`;
  },
  project_member_remove: (r, a) => {
    const before = r.before || {};
    return `${a} 把成员「${before.name || `#${r.object_id}`}」移出项目「${before.project_key || '—'}」`;
  },
  project_owner_change: (r, a) => {
    const after = r.after || {};
    return `${a} 把项目「${r.object_id}」负责人改派为「${after.owner_name || `账号 #${after.owner_account_id}`}」`;
  },
  project_archive: (r, a) => `${a} 归档了项目「${r.object_id}」，项目转为只读`,
  project_restore: (r, a) => `${a} 恢复了项目「${r.object_id}」，项目重新可写`,
  iteration_executor_reassign: (r, a) => {
    const after = r.after || {};
    const project = after.project_key ? `项目「${after.project_key}」的` : '';
    return `${a} 为${project}迭代「${r.object_id}」指派了新的执行主理「${after.executor_name || '—'}」`;
  },
  iteration_abort: (r, a) => {
    const after = r.after || {};
    const who = after.mode === 'AGENT_PROXY'
      ? `代 ${after.owner_name || '所属自然人'} `
      : '';
    return `${a} ${who}中止了迭代「${r.object_id}」${after.reason ? `，原因：${after.reason}` : ''}`;
  },
  iteration_abort_denied: (r, a) => {
    const after = r.after || {};
    return `${a} 尝试代中止迭代「${r.object_id}」被拒绝：${after.message || after.code || '未知原因'}`;
  },

  // ---------- 项目内 ----------
  member_create: (r, a) => `${a} 新增了一名项目成员`,
  member_dispatch: (r, a) => {
    const after = r.after || {};
    const added = auditCount((after.added_account_ids || []).length);
    const back = auditCount((after.reactivated_account_ids || []).length);
    const parts = [];
    if (added) parts.push(`新增 ${added} 名`);
    if (back) parts.push(`恢复 ${back} 名`);
    return `${a} 向项目派遣了成员${parts.length ? `（${parts.join('，')}）` : ''}`;
  },
  member_remove: (r, a) => `${a} 把成员「${(r.before || {}).name || `#${r.object_id}`}」移出项目`,
  member_toggle: (r, a) => {
    const after = r.after || {};
    return `${a} ${after.active ? '启用了' : '停用了'}成员「${after.name || `#${r.object_id}`}」`;
  },
  member_roles_update: (r, a) => {
    const before = r.before || {};
    const after = r.after || {};
    return `${a} 把成员「#${r.object_id}」的角色由「${auditRoles(before.roles)}」调整为「${auditRoles(after.roles)}」`;
  },
  agent_role_update: (r, a) => {
    const before = r.before || {};
    const after = r.after || {};
    return `${a} 把 Agent「#${r.object_id}」的可授予角色由「${auditRoles(before.roles)}」调整为「${auditRoles(after.roles)}」`;
  },
  agent_credential_issue: (r, a) => {
    const after = r.after || {};
    return `${a} 签发了 Agent「${after.name || `#${r.object_id}`}」的接入凭据`;
  },
  agent_credential_rotate: (r, a) => {
    const after = r.after || {};
    return `${a} 轮换了 Agent「#${r.object_id}」的接入凭据${after.client_id ? `（${after.client_id}）` : ''}`;
  },
  project_settings_update: (r, a) => {
    const before = r.before || {};
    const after = r.after || {};
    const fields = { strategy_version: '策略版本', access_mode: '访问模式',
      allow_iteration_review_proxy: 'Agent 代评审', allow_completion_confirm_proxy: 'Agent 代确认',
      allow_release_proxy: 'Agent 代发布', allow_self_review: '创建者自评审',
      allow_abort_proxy: 'Agent 代中止', allow_agent_feedback_promote: 'Agent 自主转正',
      allow_agent_feedback_close: 'Agent 代结案反馈',
      allow_release_version_fix_proxy: 'Agent 代修正发布版本',
      allow_public_attachment_upload: '公开反馈页上传附件' };
    const flags = ['allow_iteration_review_proxy', 'allow_completion_confirm_proxy',
      'allow_release_proxy', 'allow_self_review', 'allow_abort_proxy', 'allow_agent_feedback_promote',
      'allow_agent_feedback_close',
      'allow_release_version_fix_proxy', 'allow_public_attachment_upload'];
    const fmt = (key, value) => flags.includes(key) ? (value ? '允许' : '不允许') : (value ?? '—');
    const changes = Object.keys(fields)
      .filter((key) => (before[key] ?? null) !== (after[key] ?? null))
      .map((key) => `${fields[key]}由「${fmt(key, before[key])}」改为「${fmt(key, after[key])}」`);
    return `${a} 修改了项目设置${changes.length ? `：${changes.join('；')}` : ''}`;
  },
  image_upload: (r, a) => {
    const after = r.after || {};
    return `${a} 为${auditObjectLabel(r.object_type)}「${r.object_id}」上传了附件「${after.original_name || `#${after.image_id}`}」`;
  },
  image_delete: (r, a) => `${a} 删除了${auditObjectLabel(r.object_type)}「${r.object_id}」的附件 #${(r.before || {}).image_id}`,
  memory_propose: (r, a) => {
    const after = r.after || {};
    const pending = after.status === 'pending' ? '，等待确认' : '，已生效';
    return `${a} 提出了一条项目记忆「${r.object_id}」${pending}`;
  },
  memory_supersede: (r, a) => {
    const after = r.after || {};
    return `${a} 更新了项目记忆：旧记忆「${r.object_id}」被新记忆「${after.superseded_by || '—'}」取代`;
  },
  memory_confirm: (r, a) => `${a} 确认了项目记忆「${r.object_id}」生效`,
  memory_reject: (r, a) => `${a} 驳回了项目记忆「${r.object_id}」${(r.after || {}).reason ? `，原因：${(r.after || {}).reason}` : ''}`,
  overview_update: (r, a) => `${a} 更新了项目概览`,
  iteration_create: (r, a) => {
    const items = ((r.after || {}).items || []).length;
    return `${a} 创建了迭代「${r.object_id}」${items ? `，纳入 ${items} 个条目` : ''}`;
  },
  iteration_submit_review: (r, a) => `${a} 把迭代「${r.object_id}」提交评审`,
  iteration_review: (r, a) => {
    const after = r.after || {};
    if (after.status === 'APPROVED') {
      return `${a} 评审通过了迭代「${r.object_id}」${after.comment ? `，意见：${after.comment}` : ''}`;
    }
    return `${a} 驳回了迭代「${r.object_id}」${after.reject_type ? `（类型：${after.reject_type}）` : ''}${after.comment ? `，意见：${after.comment}` : ''}`;
  },
  iteration_take: (r, a) => `${a} 接取了迭代「${r.object_id}」，开始执行`,
  iteration_stage_change: (r, a) => {
    const before = r.before || {};
    const after = r.after || {};
    return `${a} 把迭代「${r.object_id}」的阶段由「${AUDIT_STAGE_LABELS[before.stage] || before.stage || '—'}」推进到「${AUDIT_STAGE_LABELS[after.stage] || after.stage || '—'}」`;
  },
  iteration_progress_update: (r, a) => `${a} 更新了迭代「${r.object_id}」的执行进度`,
  iteration_completion_confirm: (r, a) => `${a} 确认了迭代「${r.object_id}」的研发完成`,
  iteration_report_revise: (r, a) => `${a} 追加了迭代「${r.object_id}」的报告修订`,
  iteration_complete: (r, a) => `${a} 完成迭代「${r.object_id}」的研发`,
  iteration_release: (r, a) => {
    const after = r.after || {};
    return `${a} 发布了迭代「${r.object_id}」，迭代闭环${after.mode === 'AGENT_PROXY' ? '（Agent 代发布）' : ''}`;
  },
  iteration_item_add: (r, a) => {
    const after = r.after || {};
    return `${a} 把${auditObjectLabel(r.object_type)}「${r.object_id}」加入迭代「${after.iteration_no || '—'}」`;
  },
  iteration_item_remove: (r, a) => {
    const before = r.before || {};
    return `${a} 从迭代「${before.iteration_no || '—'}」移除了条目「${r.object_id}」`;
  },
  feedback_create: (r, a) => `${a} 提交了反馈「${r.object_id}」`,
  feedback_status_change: (r, a) => {
    const before = r.before || {};
    const after = r.after || {};
    return `${a} 把反馈「${r.object_id}」的状态由「${auditStatus(before.status)}」调整为「${auditStatus(after.status)}」`;
  },
  feedback_close: (r, a) => `${a} 关闭了反馈「${r.object_id}」${(r.after || {}).reason ? `，原因：${(r.after || {}).reason}` : ''}`,
  feedback_promote: (r, a) => `${a} 把反馈「${r.object_id}」转正为需求/BUG「${(r.after || {}).promoted_to || '—'}」`,
  work_item_create: (r, a) => {
    const after = r.after || {};
    return `${a} 新建了需求/BUG「${r.object_id}」${after.source === 'FEEDBACK' && after.source_feedback ? `（来自反馈「${after.source_feedback}」）` : ''}`;
  },
  work_item_close: (r, a) => `${a} 关闭了需求/BUG「${r.object_id}」${(r.after || {}).reason ? `，原因：${(r.after || {}).reason}` : ''}`,
  work_item_mark_duplicate: (r, a) => `${a} 把需求/BUG「${r.object_id}」合并到「${(r.after || {}).merged_into || '—'}」`,
  evaluation_write: (r, a) => `${a} 为${auditObjectLabel(r.object_type)}「${r.object_id}」写了一条评估`,
  work_item_update: (r, a) => `${a} 修改了需求/BUG「${r.object_id}」的资料`,
  feedback_update: (r, a) => `${a} 修改了反馈「${r.object_id}」的资料`,
  work_item_restore: (r, a) => `${a} 把需求/BUG「${r.object_id}」恢复到历史版本`,
  feedback_restore: (r, a) => `${a} 把反馈「${r.object_id}」恢复到历史版本`,
};

function logQuery(filter) {
  const params = new URLSearchParams({ page: String(filter.page), page_size: String(filter.size) });
  if (filter.start) params.set('start', new Date(`${filter.start}T00:00:00`).toISOString());
  if (filter.end) params.set('end', new Date(`${filter.end}T23:59:59.999`).toISOString());
  return params.toString();
}

function logDateValue(date) {
  const pad = (n) => String(n).padStart(2, '0');
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`;
}

function logFilterOf(scope) {
  return scope === 'system' ? systemLogState : projectLogState;
}

function logCellHtml(row) {
  const raw = (row.before || row.after)
    ? `<details class="log-raw"><summary>原始字段</summary><pre>${esc(JSON.stringify({ before: row.before, after: row.after }, null, 2))}</pre></details>`
    : '';
  return `<div class="log-text">${esc(auditSentence(row))}</div>
    <div class="log-meta">动作码 ${esc(row.action)} · 对象 ${esc(row.object_type)}/${esc(row.object_id)}</div>${raw}`;
}

function logPanelHtml(scope) {
  const filter = logFilterOf(scope);
  const pages = Math.max(1, Math.ceil(filter.total / filter.size));
  const from = filter.total ? (filter.page - 1) * filter.size + 1 : 0;
  const to = Math.min(filter.page * filter.size, filter.total);
  const rows = filter.items.length
    ? filter.items.map((row) => `<tr>
        <td class="nowrap">${fmtTime(row.created_at)}</td>
        <td>${logCellHtml(row)}</td>
      </tr>`).join('')
    : `<tr><td colspan="2">${empty(scope === 'system' ? '暂无系统日志' : '暂无操作记录', '调整日期范围或清空筛选后重试。')}</td></tr>`;
  return `<div class="log-tools">
      <div class="log-dates">
        <label class="log-date">从 <input type="date" id="${scope}-log-start" value="${filter.start}"></label>
        <label class="log-date">到 <input type="date" id="${scope}-log-end" value="${filter.end}"></label>
        <button class="btn sm ghost" data-log-quick="today">今天</button>
        <button class="btn sm ghost" data-log-quick="7">近 7 天</button>
        <button class="btn sm ghost" data-log-quick="30">近 30 天</button>
        <button class="btn sm ghost" data-log-clear="1">清空</button>
      </div>
      <div class="log-pager">
        <span class="hint">第 ${from}-${to} 条 / 共 ${filter.total} 条 · 第 ${filter.page}/${pages} 页</span>
        <button class="btn sm ghost" data-log-page="prev" ${filter.page <= 1 ? 'disabled' : ''}>上一页</button>
        <button class="btn sm ghost" data-log-page="next" ${filter.page >= pages ? 'disabled' : ''}>下一页</button>
      </div>
    </div>
    <div class="table-wrap"><table>
      <thead><tr><th class="nowrap">时间</th><th>操作记录</th></tr></thead>
      <tbody>${rows}</tbody>
    </table></div>`;
}

async function refreshLog(scope) {
  const filter = logFilterOf(scope);
  const path = scope === 'system'
    ? '/api/system/audit'
    : `/api/projects/${encodeURIComponent(state.projectKey)}/audit`;
  const data = await api(`${path}?${logQuery(filter)}`);
  filter.items = data.items;
  filter.total = data.total;
  filter.page = data.page;
  filter.size = data.page_size;
  const panel = scope === 'system' ? $('#system-log-panel') : $('#project-log-panel');
  if (panel) panel.innerHTML = logPanelHtml(scope);
  bindLogControls(scope);
}

function bindLogControls(scope) {
  const filter = logFilterOf(scope);
  const panel = scope === 'system' ? $('#system-log-panel') : $('#project-log-panel');
  if (!panel) return;
  const apply = (patch) => {
    Object.assign(filter, patch);
    if (patch.page === undefined) filter.page = 1;
    refreshLog(scope).catch(errorToast);
  };
  const startEl = $(`#${scope}-log-start`, panel);
  const endEl = $(`#${scope}-log-end`, panel);
  if (startEl) startEl.addEventListener('change', () => apply({ start: startEl.value }));
  if (endEl) endEl.addEventListener('change', () => apply({ end: endEl.value }));
  panel.querySelectorAll('[data-log-quick]').forEach((btn) => btn.addEventListener('click', () => {
    const kind = btn.dataset.logQuick;
    const end = new Date();
    const start = new Date();
    if (kind !== 'today') start.setDate(end.getDate() - (Number(kind) - 1));
    apply({ start: logDateValue(start), end: logDateValue(end) });
  }));
  const clearBtn = panel.querySelector('[data-log-clear]');
  if (clearBtn) clearBtn.addEventListener('click', () => apply({ start: '', end: '' }));
  panel.querySelectorAll('[data-log-page]').forEach((btn) => btn.addEventListener('click', () => {
    apply({ page: filter.page + (btn.dataset.logPage === 'next' ? 1 : -1) });
  }));
}

/* 统一分页控件：各列表共用同一套页码与条数口径（默认 20/页） */
function pagerHtml(prefix, data) {
  const size = data.page_size || 20;
  const page = data.page || 1;
  const total = data.total || 0;
  const pages = data.pages || Math.max(1, Math.ceil(total / size));
  const from = total ? (page - 1) * size + 1 : 0;
  const to = Math.min(page * size, total);
  return `<div class="pager-bar" data-pager="${prefix}">
      <span class="pager-info">第 ${from}-${to} 条 / 共 ${total} 条 · 第 ${page}/${pages} 页</span>
      <span class="pager-actions">
        <button class="btn sm ghost" data-page-go="prev" ${page <= 1 ? 'disabled' : ''}>上一页</button>
        <button class="btn sm ghost" data-page-go="next" ${page >= pages ? 'disabled' : ''}>下一页</button>
      </span>
    </div>`;
}

function bindPager(prefix, data, onChange) {
  const root = $(`[data-pager="${prefix}"]`);
  if (!root) return;
  const pages = data.pages || 1;
  $$('[data-page-go]', root).forEach((btn) => btn.addEventListener('click', () => {
    const next = (data.page || 1) + (btn.dataset.pageGo === 'next' ? 1 : -1);
    if (next < 1 || next > pages) return;
    onChange(next);
  }));
}

/* Markdown 渲染：本地打包 marked + DOMPurify，支持 GFM 表格与代码块。
   链接与图片只允许 http(s)、mailto/tel 与站内相对路径，显式挡掉 javascript: 等非预期协议。 */
const MARKDOWN_ALLOWED_URI = /^(?:(?:https?|mailto|tel):|[^a-z]|[a-z+.-]+(?:[^a-z+.:-]|$))/i;
const SAFE_IMAGE_SRC = /^(?:https?:\/\/|\/(?!\/)|\.{1,2}\/)/i;

function guardImageSources(html) {
  return String(html || '').replace(/<img\b[^>]*>/gi, (tag) => {
    const match = tag.match(/\ssrc\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+))/i);
    const src = (match ? (match[1] ?? match[2] ?? match[3]) : '').trim();
    return SAFE_IMAGE_SRC.test(src) ? tag : '';
  });
}

function renderMarkdown(source) {
  const text = String(source || '').replace(/\r\n?/g, '\n');
  if (!window.marked) return `<pre class="md-code">${esc(text)}</pre>`;
  const raw = window.marked.parse(text, { gfm: true, breaks: false });
  const safe = window.DOMPurify
    ? window.DOMPurify.sanitize(raw, {
      FORBID_TAGS: ['style'],
      FORBID_ATTR: ['style'],
      ALLOWED_URI_REGEXP: MARKDOWN_ALLOWED_URI,
    })
    : raw;
  return guardImageSources(safe)
    .replace(/<table>/g, '<div class="md-table-wrap"><table>')
    .replace(/<\/table>/g, '</table></div>')
    .replace(/<a /g, '<a target="_blank" rel="noopener noreferrer" ');
}

/* 正文内联附件：正文只存稳定占位符 itera://image/<id>（图片）或 itera://file/<id>（文件），
   渲染时换成当前签名链接。附件已删除或不属于当前对象时降级为可见文字，不产生破图。 */
const POOL_IMAGE_PLACEHOLDER = /!\[([^\]\n]*)\]\(itera:\/\/image\/([A-Za-z0-9_-]+)\)/g;
const ATTACH_PLACEHOLDER_ANY = /itera:\/\/(?:image|file)\/([A-Za-z0-9_-]+)/g;
const ATTACH_MAX = 6;
const ATTACH_IMAGE_BYTES = 10 * 1024 * 1024;
const ATTACH_FILE_BYTES = 50 * 1024 * 1024;
const ATTACH_IMAGE_EXT = ['png', 'jpg', 'jpeg', 'webp', 'gif'];
const ATTACH_FILE_EXT = ['pdf', 'doc', 'docx', 'xls', 'xlsx', 'ppt', 'pptx',
  'txt', 'log', 'md', 'csv', 'json', 'zip', 'mp4', 'webm'];
const ATTACH_ACCEPT = ATTACH_IMAGE_EXT.concat(ATTACH_FILE_EXT).map((ext) => `.${ext}`).join(',');

function attachmentExt(name) {
  const text = String(name || '').toLowerCase();
  const dot = text.lastIndexOf('.');
  return dot >= 0 ? text.slice(dot + 1) : '';
}

function attachmentIsImage(attachment) {
  if (!attachment) return false;
  if (typeof attachment.is_image === 'boolean') return attachment.is_image;
  return String(attachment.mime || '').startsWith('image/');
}

function attachmentName(attachment) {
  return (attachment && (attachment.original_name || attachment.filename)) || '附件';
}

function attachmentSizeLabel(size) {
  const bytes = Number(size || 0);
  if (bytes >= 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(1)}MB`;
  return `${Math.max(1, Math.round(bytes / 1024))}KB`;
}

function referencedAttachmentIds(...texts) {
  const ids = new Set();
  texts.forEach((text) => {
    const matches = String(text || '').match(ATTACH_PLACEHOLDER_ANY) || [];
    matches.forEach((token) => {
      const parts = token.split('/');
      if (parts.length) ids.add(parts[parts.length - 1]);
    });
  });
  return ids;
}

function renderPoolMarkdown(source, images, options = {}) {
  const byId = new Map((images || []).map((image) => [String(image.id), image]));
  const text = String(source || '').replace(/\r\n?/g, '\n').replace(
    POOL_IMAGE_PLACEHOLDER,
    (_all, alt, imageId) => {
      const image = byId.get(imageId);
      if (!image) return `\n\n**［附件已删除或不属于本对象：${imageId}］**\n\n`;
      if (!attachmentIsImage(image)) {
        return `\n\n📎 **[${attachmentName(image)}](${imageSrc(image, false)})**\n\n`;
      }
      const src = imageSrc(image, false);
      if (options.interactive) {
        return `<img src="${esc(src)}" alt="${esc(alt || '图片')}" data-md-image="${esc(image.id)}" class="md-inline-image">`;
      }
      return `![${alt || '图片'}](${src})`;
    },
  );
  return renderMarkdown(text);
}

const MARKDOWN_FIELD_HINT = '支持 Markdown；可直接粘贴截图或选择图片/文件，图片会自动插入正文。单条最多 6 个附件（图片与文件合计），图片单张 ≤10MB，文件单个 ≤50MB。';

function bindMarkdownPreview(root, sourceSelector, targetSelector, images) {
  const source = $(sourceSelector, root);
  const target = $(targetSelector, root);
  if (!source || !target) return;
  const update = () => {
    const text = source.value.trim();
    target.innerHTML = text
      ? renderPoolMarkdown(text, images)
      : '<div class="hint">预览区：输入后在此查看渲染效果</div>';
  };
  source.addEventListener('input', update);
  update();
}

/* 编辑器展示值：把 itera:// 占位符换成本次会话可访问的签名链接，便于所见即所得直接显示图片。 */
function attachmentDisplayMarkdown(source, images) {
  const byId = new Map((images || []).map((image) => [String(image.id), image]));
  return String(source || '').replace(
    /itera:\/\/(image|file)\/([A-Za-z0-9_-]+)/g,
    (all, kind, imageId) => {
      const attachment = byId.get(imageId);
      if (!attachment) return all;
      return imageSrc(attachment, false);
    },
  );
}

/* 编辑器保存值：把签名链接换回稳定占位符；非图片链接写成 itera://file/<id>。 */
function attachmentStorageMarkdown(markdown) {
  return String(markdown || '').replace(
    /(!?)\[([^\]\n]*)\]\(([^)\s]*)\/api\/images\/([A-Za-z0-9_-]+)(?:\/thumb)?(?:\?[^)\s]*)?\)/g,
    (all, bang, alt, prefix, imageId) => `${bang}[${alt}](itera://${bang ? 'image' : 'file'}/${imageId})`,
  );
}

function syncMarkdownEditors(root) {
  $$('textarea[data-md-editor]', root || document).forEach((textarea) => {
    if (!textarea._iteraEditor || !textarea.isConnected) return;
    try {
      textarea.value = attachmentStorageMarkdown(textarea._iteraEditor.editor.getMarkdown());
    } catch (err) { /* 编辑器已销毁时保留 textarea 原值 */ }
  });
}

function editorAttachmentIds(root, selector) {
  const textarea = $(selector, root);
  if (!textarea || !textarea._iteraEditor) return [];
  return Array.from(textarea._iteraEditor.uploads.keys());
}

/* 接入 vendored Toast UI Editor：工具栏 + 所见即所得/Markdown 切换 + 粘贴图片自动上传。
   原 textarea 保留为数据源（隐藏），表单提交逻辑继续读取 .value；无编辑器资源时回退纯文本。 */
function mountMarkdownEditor(root, selector, options = {}) {
  const host = root || document;
  const textarea = $(selector, host);
  if (!textarea) return null;
  const images = options.images || [];
  if (!window.toastui || !window.toastui.Editor) {
    textarea.hidden = false;
    if (options.previewSelector) bindMarkdownPreview(host, selector, options.previewSelector, images);
    return null;
  }
  const uploads = new Map();
  const container = document.createElement('div');
  container.className = 'md-editor';
  textarea.parentNode.insertBefore(container, textarea);
  textarea.hidden = true;
  const meta = document.createElement('div');
  meta.className = 'md-editor-meta';
  const attachmentList = document.createElement('div');
  attachmentList.className = 'md-attach-list';
  const fileInput = document.createElement('input');
  fileInput.type = 'file';
  fileInput.multiple = true;
  fileInput.hidden = true;
  fileInput.accept = ATTACH_ACCEPT;
  textarea.parentNode.insertBefore(meta, textarea);
  textarea.parentNode.insertBefore(attachmentList, textarea);
  textarea.parentNode.insertBefore(fileInput, textarea);

  const updateMeta = () => {
    const chars = textarea.value.length;
    const total = images.length + uploads.size;
    meta.innerHTML = `<span class="${chars > 20000 ? 'over-limit' : ''}">${chars} / 20000 字符</span>
      <span class="${total >= ATTACH_MAX ? 'over-limit' : ''}">附件 ${total} / ${ATTACH_MAX}</span>`;
    if (options.onChange) options.onChange(textarea.value);
  };

  const renderAttachments = () => {
    const rows = Array.from(uploads.values()).map((attachment) => `
      <span class="md-attach-chip" data-chip="${esc(attachment.id)}">
        ${attachment.is_image ? '图片' : '文件'} · ${esc(attachmentName(attachment))}
        <button type="button" data-chip-remove="${esc(attachment.id)}" title="移除">×</button>
      </span>`).join('');
    attachmentList.innerHTML = rows;
    $$('[data-chip-remove]', attachmentList).forEach((button) => {
      button.addEventListener('click', async () => {
        const imageId = button.dataset.chipRemove;
        try {
          await api(`/api/images/${encodeURIComponent(imageId)}`, { method: 'DELETE' });
        } catch (err) { errorToast(err); return; }
        uploads.delete(imageId);
        renderAttachments();
        updateMeta();
      });
    });
  };

  const readBase64 = (file) => new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result || ''));
    reader.onerror = () => reject(new Error('读取文件失败'));
    reader.readAsDataURL(file);
  });

  const uploadOne = async (file) => {
    const ext = attachmentExt(file.name);
    const looksImage = ATTACH_IMAGE_EXT.includes(ext) || String(file.type || '').startsWith('image/');
    if (!ATTACH_IMAGE_EXT.includes(ext) && !ATTACH_FILE_EXT.includes(ext)) {
      throw new Error(`「${file.name}」类型不支持，仅允许图片、PDF、Office 文档、文本/日志、zip 与录屏`);
    }
    if (looksImage && file.size > ATTACH_IMAGE_BYTES) throw new Error(`「${file.name}」超过 10MB`);
    if (!looksImage && file.size > ATTACH_FILE_BYTES) throw new Error(`「${file.name}」超过 50MB`);
    if (images.length + uploads.size >= ATTACH_MAX) throw new Error(`单条最多 ${ATTACH_MAX} 个附件`);
    const content = await readBase64(file);
    const data = await api(`/api/projects/${encodeURIComponent(state.projectKey)}/images`, {
      method: 'POST',
      body: { owner_type: 'draft', filename: file.name, content_base64: content },
    });
    uploads.set(data.id, data);
    renderAttachments();
    updateMeta();
    return data;
  };

  const editor = new window.toastui.Editor({
    el: container,
    height: options.height || '260px',
    initialEditType: 'wysiwyg',
    previewStyle: 'tab',
    usageStatistics: false,
    initialValue: attachmentDisplayMarkdown(textarea.value, images),
    toolbarItems: [
      ['heading', 'bold', 'italic', 'strike'],
      ['hr', 'quote'],
      ['ul', 'ol', 'task'],
      ['table', 'link'],
      ['code', 'codeblock'],
      ['image', { name: 'attachFile', tooltip: '上传文件', command: 'attachFile' }],
    ],
    hooks: {
      addImageBlobHook: async (blob, callback) => {
        try {
          const name = blob.name || `pasted-${Date.now()}.png`;
          const data = await uploadOne(new File([blob], name, { type: blob.type || 'image/png' }));
          callback(data.signed_url, data.original_name || name);
        } catch (err) { errorToast(err); }
      },
    },
  });
  editor.addCommand('attachFile', () => fileInput.click());
  fileInput.addEventListener('change', async () => {
    const files = Array.from(fileInput.files || []);
    fileInput.value = '';
    for (const file of files) {
      try { await uploadOne(file); } catch (err) { errorToast(err); }
    }
  });
  editor.on('change', () => {
    textarea.value = attachmentStorageMarkdown(editor.getMarkdown());
    updateMeta();
  });
  textarea._iteraEditor = { editor, uploads };
  renderAttachments();
  updateMeta();
  return textarea._iteraEditor;
}

const REPORT_SKELETON = [
  '# 迭代概述', '', '一句话说明本轮目标、结果与关键结论。', '',
  '# 范围与条目清单', '', '- 计划内条目与临时加入条目', '',
  '# 产品设计', '', '关键交互、范围边界与取舍。', '',
  '# 技术实现', '', '方案、改动点、数据与接口变化。', '',
  '# 测试与验收', '', '验证方式、覆盖范围与结果。', '',
  '# 遗留与风险', '', '未完成事项、已知风险与后续建议。',
].join('\n');

function iterationBadge(it) {
  const icon = ITERATION_ICON[it.status] || '';
  return badge(`${icon ? icon + ' ' : ''}${it.status_label || it.status}`, ITERATION_CLASS[it.status] || 'gray');
}

/* 迭代目标描述：列表固定单行，超出时显示「…详情」，点击弹出完整原文。 */
function bindGoalDetails(rows) {
  const byNo = new Map((rows || []).map((row) => [row.iteration_no, row]));
  $$('.goal-more').forEach((btn) => {
    if (btn.dataset.goalBound) return;
    btn.dataset.goalBound = '1';
    const text = btn.closest('.goal-cell')?.querySelector('.goal-text');
    if (text && text.scrollWidth > text.clientWidth + 1) btn.hidden = false;
    btn.addEventListener('click', (event) => {
      event.stopPropagation();
      const row = byNo.get(btn.dataset.goalDetail) || {};
      openModal({
        title: '目标描述',
        sub: btn.dataset.goalDetail,
        body: `<div class="md goal-full" style="white-space:pre-wrap">${esc(row.goal_period || '（空）')}</div>`,
        footer: '<button class="btn ghost" data-close>关闭</button>',
      });
    });
  });
}

function executorCell(row) {
  if (!row.executor) return '—';
  if (row.executor.kind === 'agent') {
    return `<div class="cell-title">${esc(row.executor.name)}</div><div class="cell-sub">负责人 ${esc(row.executor.owner_name || (row.executor_owner && row.executor_owner.name) || '—')}</div>`;
  }
  return esc(row.executor.name);
}

function completionConfirmTitle(cc) {
  if (!cc || !cc.confirmed_by) return '尚未确认';
  if (cc.is_agent_proxy) {
    const agent = (cc.confirmed_agent && cc.confirmed_agent.name) || (cc.confirmed_by && cc.confirmed_by.name) || 'Agent';
    const owner = (cc.confirmed_owner && cc.confirmed_owner.name) || '所属人';
    return `Agent 代确认（${agent} → ${owner}）`;
  }
  return cc.confirmed_by.name;
}

function feedbackBadge(fb) {
  return badge(fb.status_label || fb.status, FEEDBACK_CLASS[fb.status] || 'gray');
}

function feedbackCombinedBadge(fb) {
  const statusText = fb.status_label || fb.status;
  const extra = fb.downstream && fb.downstream.total > 0 ? fb.downstream.compact_summary : '';
  return badge(extra ? `${statusText} · ${extra}` : statusText, FEEDBACK_CLASS[fb.status] || 'gray');
}

function itemBadge(item) {
  const icon = ITEM_ICON[item.status] || '';
  return badge(`${icon ? icon + ' ' : ''}${item.status_label || item.status}`, ITEM_CLASS[item.status] || 'gray');
}

function stageBadge(it) {
  if (!it.stage) {
    // 已闭环迭代（已发布/已中止）的开发阶段已终结，不再展示阶段占位，避免与状态徽标重复。
    if (['RELEASED', 'ABORTED'].includes(it.status)) return '';
    return '<span class="hint">—</span>';
  }
  return badge(it.stage_label || it.stage, STAGE_CLASS[it.stage] || 'gray');
}

function typeBadge(item) {
  return badge(item.type_label || item.type, item.type === 'BUG' ? 'red' : 'blue');
}

function implDiffBadge(item) {
  if (item.impl_diff === 'DIFF') return badge('差异', 'amber');
  if (item.impl_diff === 'CONSISTENT') return badge('一致', 'green');
  return badge('未填写', 'gray');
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

function isReadOnly() {
  const list = roles();
  return !list.some((r) => ['project_admin', 'requirement_admin', 'reviewer', 'executor', 'contributor'].includes(r));
}

function canPromote() {
  const list = roles();
  return !isReadOnly() && (list.includes('project_admin') || list.includes('requirement_admin'));
}

function isSystemAdmin() {
  return Boolean(state.account && state.account.system_role);
}

function isSuperAdmin() {
  return Boolean(state.account && state.account.system_role === 'super_admin');
}

function systemRoleLabel(role) {
  return role === 'super_admin' ? '超级管理员' : role === 'sub_admin' ? '子管理员' : '普通账号';
}

function isArchived() {
  return Boolean(state.me && state.me.status === 'ARCHIVED');
}

function activeMemberships() {
  return state.memberships.filter((m) => m.status !== 'ARCHIVED');
}

function canCreateProject() {
  return isSystemAdmin();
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

// 全站统一复制入口：安全上下文且 Clipboard API 可用时写剪贴板，否则选中目标文本让用户手动复制。
// 返回 true 表示已写入剪贴板，false 表示已降级；两条路径都会给出明确提示，不允许点击无反应。
function copyText(text, label, target = null) {
  const value = text == null ? '' : String(text);
  const manual = () => {
    let holder = target;
    let temp = null;
    if (!holder) {
      temp = document.createElement('textarea');
      temp.value = value;
      temp.setAttribute('readonly', 'readonly');
      temp.style.position = 'fixed';
      temp.style.top = '-1000px';
      document.body.appendChild(temp);
      holder = temp;
    }
    try {
      if (typeof holder.select === 'function') {
        holder.focus();
        holder.select();
      } else {
        const selection = window.getSelection();
        selection.removeAllRanges();
        const range = document.createRange();
        range.selectNodeContents(holder);
        selection.addRange(range);
      }
      document.execCommand('copy');
    } catch (err) {
      // 选中或复制失败时仍要提示，避免出现「点了没反应」。
    }
    // 临时节点保留一段时间，用户仍可对已选中的内容按 Ctrl+C。
    if (temp) setTimeout(() => temp.remove(), 60000);
    toast(`已选中${label}，请按 Ctrl+C 手动复制`);
    return false;
  };
  const canUseClipboard = Boolean(window.isSecureContext && navigator.clipboard && navigator.clipboard.writeText);
  if (!canUseClipboard) return Promise.resolve(manual());
  return navigator.clipboard.writeText(value).then(() => {
    toast(`${label}已复制`, 'success');
    return true;
  }).catch(() => manual());
}

async function api(path, options = {}) {
  const { method = 'GET', body = null } = options;
  const headers = {};
  if (state.token) headers.Authorization = `Bearer ${state.token}`;
  if (state.projectKey) headers['X-Project-Key'] = state.projectKey;
  headers['X-Itera-Client'] = 'web';
  if (body !== null) headers['Content-Type'] = 'application/json';
  let response;
  try {
    response = await fetch(path, {
      method,
      headers,
      body: body === null ? undefined : JSON.stringify(body),
      cache: 'no-store',
    });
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

let modalReturnFocus = null;

/* 列表与详情请求序号：写入后重新拉取时，丢弃更早发出的旧响应，避免旧数据覆盖新数据。 */
let poolListRequestSeq = 0;
let detailRequestSeq = 0;

/* 销毁编辑器实例，避免关闭/替换弹窗后旧实例继续持有旧值并触发 change。 */
function destroyMarkdownEditors(root) {
  $$('textarea[data-md-editor]', root || document).forEach((textarea) => {
    const handle = textarea._iteraEditor;
    if (!handle) return;
    try { handle.editor.destroy(); } catch (err) { /* 实例已销毁时忽略 */ }
    delete textarea._iteraEditor;
  });
}

function closeModal() {
  detailRequestSeq += 1;
  destroyMarkdownEditors($('#modal-root'));
  $('#modal-root').innerHTML = '';
  const target = modalReturnFocus;
  modalReturnFocus = null;
  if (target && typeof target.focus === 'function' && document.contains(target)) target.focus();
}

function openModal({ title, sub = '', body = '', footer = '', wide = false, onMount = null }) {
  modalReturnFocus = document.activeElement;
  const root = $('#modal-root');
  destroyMarkdownEditors(root);
  root.innerHTML = `
    <div class="modal-overlay">
      <div class="modal ${wide ? 'wide' : ''}" role="dialog" aria-modal="true">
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
  // Esc 关闭：全局只绑定一次，有弹窗时生效；关闭后焦点回到触发元素。
  if (!document.body.dataset.modalEscBound) {
    document.body.dataset.modalEscBound = '1';
    document.addEventListener('keydown', (event) => {
      if (event.key === 'Escape' && $('#modal-root') && $('#modal-root').innerHTML.trim()) closeModal();
    });
  }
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
            <span>同一项目同时只有一个执行中迭代</span>
            <span>Agent 通过十三条命令与 MCP 工具接入</span>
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
    if (!state.memberships.some((m) => m.project_key === state.projectKey)) {
      state.projectKey = state.memberships.length ? state.memberships[0].project_key : '';
      if (state.projectKey) localStorage.setItem('itera.project', state.projectKey);
      else localStorage.removeItem('itera.project');
    }
    state.me = state.projectKey ? state.memberships.find((m) => m.project_key === state.projectKey) : null;
    renderShell();
    if (state.projectKey) {
      await loadContext();
      await loadMemoryBadge();
    }
    await route();
    if (state.projectKey) loadNotifications();
  } catch (err) {
    if (state.token) errorToast(err);
  }
}

function renderShell() {
  const hasProject = Boolean(state.projectKey && state.me);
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
  const projectSwitch = state.memberships.length
    ? `<div class="project-switch">
          <label>当前项目</label>
          <select id="project-select">${options}</select>
          ${state.memberships.some((m) => m.status === 'ARCHIVED') ? `<label class="check" style="margin-top:6px"><input type="checkbox" id="show-archived" ${state.showArchived ? 'checked' : ''}>显示已归档</label>` : ''}
          ${canCreateProject() ? '<button class="btn sm ghost" id="new-project-btn" style="width:100%;margin-top:6px">＋ 新建项目</button>' : ''}
        </div>`
    : `<div class="project-switch"><label>当前项目</label><div class="hint">该账号尚未加入项目，可在系统管理中指派项目负责人或派遣参与成员。</div></div>`;
  const projectNav = hasProject
    ? `<a href="#/dashboard" data-nav="dashboard"><span class="nav-icon">◧</span>项目看板</a>
       <a href="#/feedback" data-nav="feedback"><span class="nav-icon">✎</span>问题反馈池</a>
       <a href="#/items" data-nav="items"><span class="nav-icon">▤</span>需求/BUG 池</a>
       <a href="#/iterations" data-nav="iterations"><span class="nav-icon">◫</span>迭代管理</a>
       <a href="#/memory" data-nav="memory"><span class="nav-icon">◇</span>项目记忆<span class="badge amber" id="memory-pending-badge" style="display:none;margin-left:auto">0</span></a>
       <a href="#/manual/usage" data-nav="manual"><span class="nav-icon">⌁</span>操作手册</a>
       <a href="#/members" data-nav="members"><span class="nav-icon">◉</span>成员管理</a>
       <a href="#/settings" data-nav="settings"><span class="nav-icon">⚙</span>项目配置</a>`
    : '';
  const systemNav = isSystemAdmin()
    ? `<a href="#/system" data-nav="system"><span class="nav-icon">⚑</span>系统管理</a>`
    : '';
  const openNav = `<a href="#/open" data-nav="open"><span class="nav-icon">◎</span>公共反馈项目</a>`;
  const roleText = hasProject
    ? (state.me.role_labels || []).join(' / ')
    : isSystemAdmin() ? systemRoleLabel(state.account.system_role) : '未加入项目';

  $('#root').innerHTML = `
    <div class="app">
      <aside class="sidebar">
        <div class="brand">
          <div class="brand-mark">it</div>
          <div><div class="brand-name">itera</div><div class="brand-sub">智能迭代系统</div></div>
        </div>
        ${projectSwitch}
        <nav class="nav" id="nav">
          ${openNav}
          ${projectNav}
          ${systemNav}
        </nav>
        <div class="sidebar-foot">
          <div class="who">
            <div class="avatar">${esc(initials(state.account && state.account.display_name))}</div>
            <div style="min-width:0">
              <div class="who-name">${esc((state.account && state.account.display_name) || '')}</div>
              <div class="who-role">${esc(roleText)}</div>
            </div>
          </div>
          <button class="btn sm ghost logout" id="logout-btn">退出登录</button>
        </div>
      </aside>
      <main class="main">
        <header class="topbar">
          <div><div class="page-title" id="page-title">${hasProject ? '项目看板' : isSystemAdmin() ? '系统管理' : '公共反馈项目'}</div><div class="page-sub" id="page-sub"></div></div>
          <div class="topbar-actions">
            ${hasProject ? '<button class="btn sm" id="notify-btn">通知 <span id="notify-count" class="badge gray" style="display:none">0</span></button>' : ''}
            <div class="user-menu" id="user-menu">
              <button class="btn sm" id="user-menu-btn" aria-haspopup="true" aria-expanded="false">
                ${esc((state.account && (state.account.display_name || state.account.username)) || '账号')} ▾
              </button>
              <div class="user-menu-panel" id="user-menu-panel" hidden>
                <div class="user-menu-meta">${esc((state.account && state.account.username) || '')}</div>
                <button class="btn sm ghost user-menu-item" id="change-password-btn">修改密码</button>
                <button class="btn sm ghost user-menu-item" id="menu-logout-btn">退出登录</button>
              </div>
            </div>
          </div>
        </header>
        ${hasProject && isArchived() ? `<div class="notice" style="margin:12px 16px 0;display:flex;gap:12px;align-items:center;justify-content:space-between"><span>该项目已归档，页面为只读。可在「项目配置」中恢复，或切换到其他项目。</span>${isSystemAdmin() ? '<a class="btn sm" href="#/system/projects">去系统管理恢复</a>' : ''}</div>` : ''}
        <div class="content" id="view"></div>
      </main>
    </div>`;

  $('#project-select')?.addEventListener('change', async (event) => {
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
  $('#notify-btn')?.addEventListener('click', openNotifications);
  const userMenuBtn = $('#user-menu-btn');
  const userMenuPanel = $('#user-menu-panel');
  if (userMenuBtn && userMenuPanel) {
    userMenuBtn.addEventListener('click', (event) => {
      event.stopPropagation();
      const open = userMenuPanel.hidden;
      userMenuPanel.hidden = !open;
      userMenuBtn.setAttribute('aria-expanded', String(open));
    });
    if (!document.body.dataset.userMenuBound) {
      document.body.dataset.userMenuBound = '1';
      document.addEventListener('click', (event) => {
        const panel = document.getElementById('user-menu-panel');
        const button = document.getElementById('user-menu-btn');
        if (panel && !panel.hidden && !event.target.closest('#user-menu')) {
          panel.hidden = true;
          button?.setAttribute('aria-expanded', 'false');
        }
      });
      // Esc 收起：与点击外部、再次点击用户名保持同一套可见性与 aria-expanded 状态。
      document.addEventListener('keydown', (event) => {
        if (event.key !== 'Escape') return;
        const panel = document.getElementById('user-menu-panel');
        const button = document.getElementById('user-menu-btn');
        if (panel && !panel.hidden) {
          panel.hidden = true;
          button?.setAttribute('aria-expanded', 'false');
          button?.focus();
        }
      });
    }
  }
  $('#change-password-btn')?.addEventListener('click', () => {
    if (userMenuPanel) userMenuPanel.hidden = true;
    openChangePassword();
  });
  $('#menu-logout-btn')?.addEventListener('click', async () => {
    try { await api('/api/auth/logout', { method: 'POST' }); } catch (err) { /* 忽略 */ }
    clearSession();
    renderLogin();
  });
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

/* 统一的「内容区卡片外、左上方」子 tab（WI-itera-0089 基准）：
   渲染 + 键盘切换（方向键/Home/End/Enter/Space）+ hash 停留；点击或键盘切换写入 hash，由路由重渲染局部内容。 */
function subtabsHtml(items, active, { ariaLabel = '子页面', id = 'subtabs' } = {}) {
  return `<div class="subtabs" id="${id}" role="tablist" aria-label="${esc(ariaLabel)}">${
    items.map((it) => `<button type="button" role="tab" data-subtab="${esc(it.key)}" `
      + `aria-selected="${it.key === active ? 'true' : 'false'}" `
      + `tabindex="${it.key === active ? 0 : -1}" class="${it.key === active ? 'active' : ''}">`
      + `${esc(it.label)}</button>`).join('')
  }</div>`;
}

function bindSubtabs(base, items, active, { id = 'subtabs' } = {}) {
  const list = document.getElementById(id);
  if (!list) return;
  const buttons = $$('button[data-subtab]', list);
  const go = (key) => { if (key && key !== active) location.hash = `#/${base}/${key}`; };
  buttons.forEach((btn) => {
    btn.addEventListener('click', () => go(btn.dataset.subtab));
    btn.addEventListener('keydown', (event) => {
      const index = buttons.indexOf(btn);
      let next = null;
      if (event.key === 'ArrowRight' || event.key === 'ArrowDown') next = buttons[(index + 1) % buttons.length];
      else if (event.key === 'ArrowLeft' || event.key === 'ArrowUp') next = buttons[(index - 1 + buttons.length) % buttons.length];
      else if (event.key === 'Home') next = buttons[0];
      else if (event.key === 'End') next = buttons[buttons.length - 1];
      else if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); go(btn.dataset.subtab); return; }
      if (next) { event.preventDefault(); next.focus(); go(next.dataset.subtab); }
    });
  });
}

/* 校验 hash 子 tab：未知值回退到默认，并用 replace 改写地址，避免产生多余的历史记录。 */
function ensureSubtab(base, requested, allowed, fallback) {
  if (requested && !allowed.includes(requested)) {
    location.replace(`#/${base}/${fallback}`);
    return false;
  }
  return true;
}

/* ============================== 路由 ============================== */

async function route() {
  if (!state.token) return renderLogin();
  if (!$('#view')) {
    renderShell();
    if (state.projectKey) await loadContext();
  }
  // 旧地址与旧锚点重定向：使用手册 → 操作手册（默认使用教程 tab）；命令清单独立页 → 操作手册命令清单 tab。
  const hashText = decodeURIComponent(location.hash || '');
  if (hashText === '#/agent-guide' || hashText.startsWith('#/agent-guide/')) {
    location.replace('#/manual/usage');
    return;
  }
  if (hashText === '#/commands' || hashText.startsWith('#/commands/')) {
    const anchor = hashText.replace(/^#\/commands\/?/, '');
    location.replace(`#/manual/commands${anchor ? `/${encodeURIComponent(anchor)}` : ''}`);
    return;
  }
  const commandHints = ['命令清单', '凭据边界', 'c14', 'c15', 'c16', 'c17', 'c18', 'c19', 'c20',
    '编号规则', '查询类要点', '提交与修改要点', '提交评审', '代评审', '完成报告', '项目介绍'];
  const commandHint = commandHints.find((hint) => hashText.toLowerCase().includes(hint.toLowerCase()));
  if (commandHint && !hashText.startsWith('#/manual')) {
    const target = hashText.replace(/^#\/?/, '');
    location.replace(target === '命令清单' ? '#/manual/commands' : `#/manual/commands/${encodeURIComponent(target)}`);
    return;
  }
  const raw = (location.hash || '#/dashboard').replace(/^#\/?/, '');
  const parts = raw.split('/').filter(Boolean);
  const page = parts[0] || (state.projectKey ? 'dashboard' : isSystemAdmin() ? 'system' : 'open');
  $$('#nav a').forEach((link) => link.classList.toggle('active', link.dataset.nav === page));
  const view = $('#view');
  view.innerHTML = '<div class="empty">加载中…</div>';
  try {
    if (page === 'system') return await viewSystem(parts[1] || 'accounts');
    if (page === 'open') return await viewOpenProjects();
    if (!state.projectKey) {
      location.hash = isSystemAdmin() ? '#/system' : '#/open';
      return;
    }
    if (page === 'dashboard') await viewDashboard();
    else if (page === 'feedback') await viewFeedback();
    else if (page === 'items') await viewItems();
    else if (page === 'iterations' && parts[1] && parts[2] === 'feedback') await viewIterationFeedback(parts[1]);
    else if (page === 'iterations' && parts[1]) {
      if (iterationItemPage.forNo !== parts[1]) { iterationItemPage.value = 1; iterationItemPage.forNo = parts[1]; }
      await viewIterationDetail(parts[1], parts[2] || 'overview');
    }
    else if (page === 'iterations') await viewIterations();
    else if (page === 'memory') await viewMemory(parts[1] || 'entries');
    else if (page === 'manual') await viewManual(parts[1] || 'usage', decodeURIComponent(parts[2] || ''));
    else if (page === 'members') await viewSettings('members', parts[1] || 'natural');
    else if (page === 'settings') await viewSettings('config');
    else { view.innerHTML = empty('页面不存在', '请从左侧导航进入。'); }
  } catch (err) {
    view.innerHTML = `<div class="notice error">加载失败：${esc(err.message)}</div>`;
  }
}

window.addEventListener('hashchange', route);

/*
 * 写操作统一刷新入口（唯一入口，所有写操作都必须走这里）。
 * - detail：写入后重新打开/替换当前详情弹窗，先刷新详情，避免关闭重开造成闪烁；
 * - context：影响成员/角色/项目上下文的写入；
 * - to：需要跳转的目标地址。
 * 当前页是反馈池或需求/BUG 池时，直接原地重新拉取列表，保留筛选、分页与滚动位置，
 * 不再整页替换成「加载中…」；其他页面走 route() 重新渲染。
 */
let writeRefreshSeq = 0;

function currentPoolListView() {
  const raw = (location.hash || '').replace(/^#\/?/, '');
  const page = raw.split('/').filter(Boolean)[0] || 'dashboard';
  if (page === 'feedback') return viewFeedback;
  if (page === 'items') return viewItems;
  return null;
}

async function refreshCurrentView() {
  const listView = currentPoolListView();
  if (!listView) {
    await route();
    return;
  }
  const scrollY = window.scrollY;
  try {
    await listView();
  } catch (err) {
    await route();
    return;
  }
  const top = Math.min(scrollY, document.documentElement.scrollHeight);
  window.scrollTo(0, top);
  requestAnimationFrame(() => window.scrollTo(0, top));
}

async function afterWrite(options = {}) {
  const { context = false, to = null, detail = null } = options;
  const seq = ++writeRefreshSeq;
  closeModal();
  if (detail) {
    try { await detail(); } catch (err) { /* 详情刷新失败时由列表与路由兜底 */ }
  }
  if (context) {
    if (state.token) {
      try {
        const me = await api('/api/auth/me');
        state.account = me.account;
        state.memberships = me.memberships || [];
        if (!state.memberships.some((m) => m.project_key === state.projectKey)) {
          state.projectKey = state.memberships.length ? state.memberships[0].project_key : '';
          if (state.projectKey) localStorage.setItem('itera.project', state.projectKey);
          else localStorage.removeItem('itera.project');
        }
        state.me = state.projectKey
          ? state.memberships.find((m) => m.project_key === state.projectKey) || null
          : null;
      } catch (err) { /* 会话异常交由 route 处理 */ }
    }
    if (state.projectKey && state.me) {
      try { await loadContext(); } catch (err) { /* route 会展示加载错误 */ }
    }
    renderShell();
    if (state.projectKey) loadMemoryBadge();
  }
  if (to && to !== location.hash) {
    location.hash = to;
    return;
  }
  // 后一次写入优先：更早的刷新流程不再覆盖新结果。
  if (seq !== writeRefreshSeq) return;
  await refreshCurrentView();
  if (state.projectKey) loadNotifications();
}

/* 回到页面时补拉一次池子列表：覆盖 Agent、其他标签页或后台写入后页面没有主动通知的情况。 */
let lastReturnRefreshAt = 0;
function refreshPoolOnReturn() {
  if (!state.token || document.hidden || !currentPoolListView()) return;
  if (($('#modal-root') || {}).innerHTML && $('#modal-root').innerHTML.trim()) return;
  const active = document.activeElement;
  if (active && (active.tagName === 'INPUT' || active.tagName === 'TEXTAREA' || active.isContentEditable)) return;
  const now = Date.now();
  if (now - lastReturnRefreshAt < 5000) return;
  lastReturnRefreshAt = now;
  refreshCurrentView().catch(() => {});
}
window.addEventListener('focus', refreshPoolOnReturn);
document.addEventListener('visibilitychange', () => { if (!document.hidden) refreshPoolOnReturn(); });

/* ============================== 迭代看板 ============================== */

async function viewDashboard() {
  setPage('项目看板', '当前项目的池子健康度与迭代进展');
  const data = await api(`/api/projects/${encodeURIComponent(state.projectKey)}/overview`);
  const it = data.current_iteration;
  const fc = data.feedback_counts || {};
  const ic = data.item_counts || {};
  const pendingFeedback = (fc.RECEIVED || 0) + (fc.TRIAGING || 0) + (fc.NEED_INFO || 0);
  const pendingItems = ic.PENDING || 0;

  const iterationCard = it ? `
    <div class="card">
      ${(it.availability || []).length ? `<div class="card-body" style="padding-bottom:0">
        <div class="notice warn" style="border-left:4px solid var(--warn,#b45309);font-size:13px">
          <strong>执行主理不可用（不改变迭代状态）</strong>：${esc((it.availability || []).map((w) => `${w.name}：${w.reason}`).join('；'))}。是否拦截写操作取决于责任主理或实际执行者是否仍有执行角色；项目负责人可在迭代详情里更换主理、重置或中止。
        </div>
      </div>` : ''}
      <div class="it-hero">
        <div class="it-hero-head">
          <div class="it-hero-main">
            <div class="hint">当前活跃迭代</div>
            <h2 style="margin-top:3px">${esc(it.iteration_no)}</h2>
            <div class="sub">${esc(it.goal_period || '未设置阶段目标')} · 策略版本 v${it.strategy_version} · 第 ${it.revision} 版</div>
            <div class="item-badges" style="margin-top:10px">${iterationBadge(it)} ${stageBadge(it)} ${it.executor ? badge(`执行：${it.executor.name}`, 'gray') : badge('尚未接取', 'gray')}${(it.availability || []).length ? ' ' + badge('执行主理不可用（仅提示）', 'amber') : ''}</div>
          </div>
          <div class="it-hero-stats">
            <div class="count-strip">
              <div><div class="n">${it.counts.total}</div><div class="l">条目</div></div>
              <div><div class="n">${it.counts.extra}</div><div class="l">临时加入</div></div>
            </div>
            <a class="btn primary" href="#/iterations/${encodeURIComponent(it.iteration_no)}">查看迭代</a>
          </div>
        </div>
      </div>
      <div class="card-body it-progress">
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
        <div class="empty-title">当前没有活跃迭代</div>
        <div style="margin-bottom:14px">可以从需求/BUG 池挑选条目，人工创建；也可以由 Agent 通过 C2 命令创建草案。</div>
        <div class="btn-row" style="justify-content:center">
          ${hasRole('executor', 'requirement_admin') ? '<button class="btn primary" id="dash-create-iteration">创建迭代</button>' : ''}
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
      <div class="card-head"><div><div class="card-title">最近迭代</div><div class="card-sub">同一项目同时只允许一个执行中迭代</div></div><a class="btn sm ghost" href="#/iterations">全部</a></div>
      <div class="table-wrap"><table>
        <thead><tr><th>迭代</th><th>状态</th><th>条目</th><th>执行主理</th><th>创建时间</th></tr></thead>
        <tbody>${(data.recent_iterations || []).length ? data.recent_iterations.map((row) => `
          <tr class="clickable" data-iteration="${esc(row.iteration_no)}">
            <td><div class="cell-title">${esc(row.iteration_no)}</div>
          <div class="cell-sub goal-cell"><span class="goal-text" title="${esc(row.goal_period || '')}">${esc(row.goal_period || '未设置目标描述')}</span><button type="button" class="goal-more" data-goal-detail="${esc(row.iteration_no)}" hidden>…详情</button></div>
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
  bindGoalDetails(data.recent_iterations || []);
  const createBtn = $('#dash-create-iteration');
  if (createBtn) createBtn.addEventListener('click', openCreateIteration);
  $('#dash-new-feedback').addEventListener('click', openCreateFeedback);
}

/* ============================== 问题反馈池 ============================== */

async function viewFeedback() {
  setPage('问题反馈池', '客户提交的问题先在这里评估与补齐信息，再转正为需求/BUG');
  const params = new URLSearchParams({ page: String(feedbackFilter.page), page_size: String(feedbackFilter.size) });
  if (feedbackFilter.status) params.set('status', feedbackFilter.status);
  if (feedbackFilter.progress) params.set('progress', feedbackFilter.progress);
  if (feedbackFilter.q) params.set('q', feedbackFilter.q);
  const seq = ++poolListRequestSeq;
  const data = await api(`/api/projects/${encodeURIComponent(state.projectKey)}/feedback?${params.toString()}`);
  if (seq !== poolListRequestSeq || !$('#view')) return;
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
    <div class="toolbar" style="margin-top:8px">
      <div class="filters">
        <span class="hint" style="align-self:center">交付进度</span>
        <div class="tabs" id="fb-progress">${DELIVERY_PROGRESS_OPTIONS.map(([key, label]) => `<button data-progress="${key}" class="${feedbackFilter.progress === key ? 'active' : ''}">${esc(label)}</button>`).join('')}</div>
      </div>
    </div>
    <div class="card">
      <div class="table-wrap"><table>
        <thead><tr><th>反馈编号</th><th>标题</th><th>状态</th><th>来源</th><th>下游进度</th><th>联系人</th><th>提交时间</th></tr></thead>
        <tbody>${(data.items || []).length ? data.items.map((fb) => `
          <tr class="clickable" data-feedback="${esc(fb.feedback_no)}">
            <td class="mono nowrap">${esc(fb.feedback_no)}</td>
            <td><div class="cell-title">${esc(fb.title)}</div><div class="cell-sub">${esc((fb.description || '').slice(0, 48))}</div></td>
            <td>${feedbackBadge(fb)}</td>
            <td class="nowrap">${esc(fb.source_label)}</td>
            <td><div class="cell-sub">${esc((fb.downstream && fb.downstream.summary) || '暂无关联条目')}</div></td>
            <td class="nowrap">${esc(fb.contact || '—')}</td>
            <td class="nowrap">${fmtTime(fb.created_at)}</td>
          </tr>`).join('') : `<tr><td colspan="7">${empty('没有符合条件的反馈', '调整筛选条件或从公开入口提交新反馈。')}</td></tr>`}</tbody>
      </table></div>
      ${pagerHtml('feedback', data)}
    </div>`;

  bindPager('feedback', data, (page) => {
    feedbackFilter.page = page;
    viewFeedback().catch(errorToast);
  });
  $$('#fb-tabs button').forEach((button) => button.addEventListener('click', () => {
    feedbackFilter.status = button.dataset.status;
    feedbackFilter.page = 1;
    viewFeedback().catch(errorToast);
  }));
  $$('#fb-progress button').forEach((button) => button.addEventListener('click', () => {
    feedbackFilter.progress = button.dataset.progress;
    feedbackFilter.page = 1;
    viewFeedback().catch(errorToast);
  }));
  let timer = null;
  $('#fb-search').addEventListener('input', (event) => {
    clearTimeout(timer);
    timer = setTimeout(() => { feedbackFilter.q = event.target.value.trim(); feedbackFilter.page = 1; viewFeedback().catch(errorToast); }, 260);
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
  const thumbs = list.map((image, index) => {
    if (!attachmentIsImage(image)) {
      return `<div class="image-thumb file-thumb">
        <a class="file-thumb-link" href="${esc(imageSrc(image, false))}" target="_blank" rel="noopener" title="${esc(attachmentName(image))}">
          <span class="file-ext">${esc((attachmentExt(attachmentName(image)) || 'FILE').toUpperCase().slice(0, 4))}</span>
          <span class="file-thumb-name">${esc(attachmentName(image))}</span>
        </a>
        ${canWrite ? `<button type="button" class="image-del" data-image-delete="${esc(image.id)}" title="删除">×</button>` : ''}
      </div>`;
    }
    return `
    <div class="image-thumb">
      <button type="button" class="image-open" data-image-index="${index}" title="${esc(`${image.width}×${image.height} · ${Math.round((image.size || 0) / 1024)}KB · ID ${image.id}`)}">
        <img src="${esc(imageSrc(image, true))}" alt="图片 ${index + 1}" loading="lazy">
      </button>
      ${canWrite ? `<button type="button" class="image-del" data-image-delete="${esc(image.id)}" title="删除">×</button>` : ''}
    </div>`;
  }).join('');
  const add = canWrite
    ? `<label class="image-add"><input type="file" accept="image/png,image/jpeg,image/webp,image/gif" multiple hidden data-image-input>＋ 添加图片</label>`
    : '';
  return `<div class="image-gallery">${thumbs}${add}</div>
    <div class="hint" style="margin-top:6px">最多 ${MAX_IMAGE_FILES} 个附件（图片与文件合计），单张图片不超过 10MB；点击缩略图查看原图。</div>`;
}

function openLightbox(images, startIndex, options = {}) {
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
    <div class="lightbox-caption"></div>
    ${options.canDelete ? '<button type="button" class="lightbox-delete">删除附件</button>' : ''}`;
  document.body.appendChild(overlay);
  const img = overlay.querySelector('img');
  const caption = overlay.querySelector('.lightbox-caption');
  const render = () => {
    const image = list[current];
    img.src = imageSrc(image, false);
    caption.textContent = `${current + 1} / ${list.length} · ${attachmentName(image)} · ${attachmentSizeLabel(image.size)}`;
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
  const deleteBtn = overlay.querySelector('.lightbox-delete');
  if (deleteBtn) deleteBtn.addEventListener('click', async () => {
    const image = list[current];
    if (!confirm(`确认删除附件「${attachmentName(image)}」？正文中的引用会降级为文字提示。`)) return;
    try {
      await api(`/api/images/${encodeURIComponent(image.id)}`, { method: 'DELETE' });
      close();
      toast('附件已删除', 'success');
      if (options.onDelete) options.onDelete(image);
    } catch (err) { errorToast(err); }
  });
  document.addEventListener('keydown', onKey);
  render();
}

function mountImageGallery(root, { ownerType, ownerNo, images, canWrite, onChanged }) {
  const list = images || [];
  $$('[data-image-index]', root).forEach((button) => {
    button.addEventListener('click', () => openLightbox(list, Number(button.dataset.imageIndex),
      { canDelete: canWrite, onDelete: onChanged }));
  });
  $$('[data-image-delete]', root).forEach((button) => {
    button.addEventListener('click', async () => {
      if (!confirm('确认删除这个附件？')) return;
      try {
        await api(`/api/images/${encodeURIComponent(button.dataset.imageDelete)}`, { method: 'DELETE' });
        toast('附件已删除', 'success');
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

/* 详情页「历史附件」：正文未引用的图片与所有非图片文件，只读展示但保留删除能力。 */
function attachmentHistoryHtml(images, texts, canWrite) {
  const list = images || [];
  const referenced = referencedAttachmentIds(...(Array.isArray(texts) ? texts : [texts]));
  const rest = list.filter((image) => !referenced.has(String(image.id)));
  if (!rest.length) return '';
  const items = rest.map((image) => {
    const name = esc(attachmentName(image));
    const isImage = attachmentIsImage(image);
    const open = isImage
      ? `<button type="button" class="attach-thumb" data-history-open="${esc(image.id)}" title="查看原图">
           <img src="${esc(imageSrc(image, true))}" alt="${name}" loading="lazy"></button>`
      : `<span class="attach-ext">${esc((attachmentExt(attachmentName(image)) || 'FILE').toUpperCase().slice(0, 4))}</span>`;
    const nameHtml = isImage
      ? `<div class="attach-name">${name}</div>`
      : `<a class="attach-name" href="${esc(imageSrc(image, false))}" target="_blank" rel="noopener">${name}</a>`;
    return `<div class="attach-item">${open}
      <div class="attach-main">${nameHtml}
        <div class="attach-sub">${isImage ? '图片' : '文件'} · ${attachmentSizeLabel(image.size)}${isImage ? ` · ${image.width}×${image.height}` : ''}</div>
      </div>
      ${canWrite ? `<button type="button" class="btn sm ghost" data-history-delete="${esc(image.id)}">删除</button>` : ''}
    </div>`;
  }).join('');
  return `<div class="attach-history">
    <div class="card-title" style="font-size:13px;margin-bottom:6px">历史附件</div>
    <div class="hint" style="margin-bottom:8px">正文未引用的历史附件在此只读展示；正文中的图片请直接在正文查看与删除。</div>
    <div class="attach-list">${items}</div>
  </div>`;
}

function bindAttachmentHistory(root, { images, canWrite, onChanged }) {
  const list = images || [];
  const referenced = new Set();
  $$('img[data-md-image]', root).forEach((img) => referenced.add(img.dataset.mdImage));
  $$('[data-history-open]', root).forEach((button) => {
    button.addEventListener('click', () => {
      const imageId = button.dataset.historyOpen;
      const ordered = list.filter((image) => attachmentIsImage(image));
      const index = Math.max(0, ordered.findIndex((image) => String(image.id) === imageId));
      openLightbox(ordered, index, { canDelete: canWrite, onDelete: onChanged });
    });
  });
  $$('[data-history-delete]', root).forEach((button) => {
    button.addEventListener('click', async () => {
      const image = list.find((item) => String(item.id) === button.dataset.historyDelete);
      if (!confirm(`确认删除附件「${attachmentName(image)}」？`)) return;
      try {
        await api(`/api/images/${encodeURIComponent(button.dataset.historyDelete)}`, { method: 'DELETE' });
        toast('附件已删除', 'success');
        if (onChanged) onChanged();
      } catch (err) { errorToast(err); }
    });
  });
}

function bindInlineAttachments(root, { images, canWrite, onChanged }) {
  const list = images || [];
  $$('img[data-md-image]', root).forEach((img) => {
    img.classList.add('md-inline-image');
    img.title = '点击查看原图';
    img.addEventListener('click', () => {
      const imageId = img.dataset.mdImage;
      const ordered = list.filter((image) => attachmentIsImage(image));
      const index = Math.max(0, ordered.findIndex((image) => String(image.id) === imageId));
      openLightbox(ordered, index, { canDelete: canWrite, onDelete: onChanged });
    });
  });
}

function downstreamTimelineHtml(nodes) {
  if (!nodes || !nodes.length) return '';
  return `<div class="timeline">${nodes.map((n) => `
    <div class="tl-item ${n.state === 'DONE' ? 'green' : n.state === 'ABORTED' ? 'red' : ''}">
      <span class="tl-dot"></span>
      <div class="tl-body">
        <div class="tl-title">${esc(n.label)}${n.state_text ? ` <span class="hint">${esc(n.state_text)}</span>` : ''}</div>
        <div class="hint">${n.at ? fmtTime(n.at) : '—'}</div>
        ${n.link_type === 'item' && n.link_id ? `<button type="button" class="btn sm ghost" data-progress-item="${esc(n.link_id)}">查看条目</button>` : ''}
        ${n.link_type === 'iteration' && n.link_id ? `<a class="btn sm ghost" href="#/iterations/${encodeURIComponent(n.link_id)}">查看迭代</a>` : ''}
      </div>
    </div>`).join('')}</div>`;
}

function downstreamHtml(fb) {
  const d = fb.downstream || { total: 0, summary: '暂无关联条目', items: [], timeline: null };
  const items = d.items || [];
  if (!items.length) {
    return `<div style="margin-top:18px"><div class="card-title" style="font-size:13px;margin-bottom:6px">下游闭环进度</div>
      <div class="hint" style="margin-bottom:8px">${esc(d.summary || '暂无关联条目')}</div>
      ${downstreamTimelineHtml(d.timeline)}</div>`;
  }
  const blocks = items.map((item) => `
    <div class="list-item" style="padding:10px 0;display:block">
      <div class="list-title">${esc(item.item_no)} · ${esc(item.title)}</div>
      <div class="list-meta">${esc(item.chain_text)}</div>
      ${downstreamTimelineHtml(item.timeline)}
    </div>`).join('');
  return `<div style="margin-top:18px"><div class="card-title" style="font-size:13px;margin-bottom:6px">下游闭环进度</div>
    <div class="hint" style="margin-bottom:8px">${esc(d.summary)}</div>
    <div class="list">${blocks}</div></div>`;
}

async function openFeedback(feedbackNo) {
  try {
    const seq = ++detailRequestSeq;
    const fb = await api(`/api/feedback/${encodeURIComponent(feedbackNo)}`);
    if (seq !== detailRequestSeq) return;
    const terminal = ['PROMOTED', 'CLOSED'].includes(fb.status);
    const canWrite = !isArchived() && !isReadOnly();
    const internal = fb.can_view_internal !== false;
    const actions = [];
    if (!terminal && canWrite) {
      actions.push('<button class="btn" data-eval>写入评估</button>');
      if (fb.can_edit) actions.push('<button class="btn" data-edit-feedback>编辑内容</button>');
      if (['RECEIVED', 'NEED_INFO'].includes(fb.status)) actions.push('<button class="btn" data-triaging>开始评估</button>');
      if (fb.status === 'TRIAGING') actions.push('<button class="btn" data-needinfo>标记待补充</button>');
      if (['RECEIVED', 'TRIAGING', 'NEED_INFO'].includes(fb.status) && canPromote()) {
        actions.push('<button class="btn primary" data-promote>转正为需求/BUG</button>');
      }
      actions.push('<button class="btn danger" data-close-feedback>结案</button>');
    }
    openModal({
      title: fb.title,
      sub: `${fb.feedback_no} · ${fb.source_label} · ${fmtTime(fb.created_at)}`,
      wide: true,
      body: `
        <div class="item-badges" style="margin-bottom:14px">${feedbackCombinedBadge(fb)} ${fb.promoted_to ? badge(`转正条目：${fb.promoted_to}`, 'green') : ''} ${fb.close_reason ? badge(`结案：${fb.close_reason}`, 'gray') : ''}</div>
        <dl class="kv">
          <dt>问题描述</dt><dd><div class="md">${renderPoolMarkdown(fb.description, fb.images, { interactive: canWrite })}</div></dd>
          ${internal ? `<dt>联系人</dt><dd>${esc(fb.contact || '—')}</dd>
          <dt>环境信息</dt><dd>${esc(fb.environment || '—')}</dd>` : ''}
          <dt>转正条目</dt><dd>${fb.promoted_to ? `<a href="#/items">${esc(fb.promoted_to)}</a>` : '—'}</dd>
          ${internal ? `<dt>结案原因</dt><dd>${esc(fb.close_reason || '—')}</dd>
          <dt>提交通道 / 主体</dt><dd>${esc(fb.submit_channel_label || '历史数据（通道未知）')} / ${esc(fb.subject_type_label || '历史数据（通道未知）')}${fb.subject_owner ? ` <span class="hint">所属自然人：${esc(fb.subject_owner.name)}</span>` : ''}</dd>` : ''}
        </dl>
        <div style="margin-top:18px">${attachmentHistoryHtml(fb.images, [fb.description], canWrite)}</div>
        ${downstreamHtml(fb)}
        ${internal ? `<div style="margin-top:18px"><div class="card-title" style="font-size:13px;margin-bottom:4px">评估记录</div>${evaluationHtml(fb.evaluations)}</div>` : ''}`,
      footer: `<div class="left btn-row">${actions.join('')}<button class="btn" data-versions>版本历史</button></div><button class="btn ghost" data-close>关闭</button>`,
      onMount: (root) => {
        const evalBtn = $('[data-eval]', root);
        if (evalBtn) evalBtn.addEventListener('click', () => openEvaluationForm('feedback', fb.feedback_no, () => openFeedback(fb.feedback_no)));
        $('[data-versions]', root).addEventListener('click',
          () => openVersions('feedback', fb.feedback_no, fb.title, fb.can_edit, () => openFeedback(fb.feedback_no)));
        const editFeedback = $('[data-edit-feedback]', root);
        if (editFeedback) editFeedback.addEventListener('click', () => openEditFeedback(fb));
        const triaging = $('[data-triaging]', root);
        if (triaging) triaging.addEventListener('click', () => changeFeedbackStatus(fb.feedback_no, 'TRIAGING'));
        const needInfo = $('[data-needinfo]', root);
        if (needInfo) needInfo.addEventListener('click', () => changeFeedbackStatus(fb.feedback_no, 'NEED_INFO'));
        const promote = $('[data-promote]', root);
        if (promote) promote.addEventListener('click', () => openPromoteForm(fb));
        const closeBtn = $('[data-close-feedback]', root);
        if (closeBtn) closeBtn.addEventListener('click', () => openCloseFeedback(fb));
        $$('[data-progress-item]', root).forEach((el) => el.addEventListener('click', () => openItem(el.dataset.progressItem)));
        bindInlineAttachments(root, {
          images: fb.images || [],
          canWrite,
          onChanged: () => afterWrite({ detail: () => openFeedback(fb.feedback_no) }),
        });
        bindAttachmentHistory(root, {
          images: fb.images || [],
          canWrite,
          onChanged: () => afterWrite({ detail: () => openFeedback(fb.feedback_no) }),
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
    await afterWrite();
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
          await afterWrite();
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
          await afterWrite();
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
          await afterWrite();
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
        <div class="form-row"><label>标题<span class="req">*</span></label><input type="text" id="cf-title" maxlength="200"></div>
        <div class="form-row"><label>描述<span class="req">*</span></label><textarea id="cf-description" maxlength="20000" data-md-editor></textarea><div class="hint">${MARKDOWN_FIELD_HINT}</div></div>
        <div class="form-row two">
          <div class="form-row"><label>联系人</label><input type="text" id="cf-contact" placeholder="可选"></div>
          <div class="form-row"><label>环境信息</label><input type="text" id="cf-environment" placeholder="可选"></div>
        </div>
        <div class="form-error" id="cf-error" style="display:none"></div>
      </form>`,
    footer: '<button class="btn ghost" data-close>取消</button><button class="btn primary" id="cf-save">保存</button>',
    onMount: (root) => {
      mountMarkdownEditor(root, '#cf-description', { images: [], height: '260px' });
      $('#cf-save', root).addEventListener('click', async () => {
        syncMarkdownEditors(root);
        const title = $('#cf-title', root).value.trim();
        const description = $('#cf-description', root).value.trim();
        if (!title || !description) return toast('标题与描述必填', 'error');
        try {
          await api(`/api/projects/${encodeURIComponent(state.projectKey)}/feedback`, {
            method: 'POST',
            body: { title, description, contact: $('#cf-contact', root).value.trim(),
              environment: $('#cf-environment', root).value.trim(),
              attachment_ids: editorAttachmentIds(root, '#cf-description') },
          });
          closeModal();
          toast('反馈已录入', 'success');
          await afterWrite();
        } catch (err) { errorToast(err); }
      });
    },
  });
}

/* ============================== 需求 / BUG 池 ============================== */

async function viewItems() {
  setPage('需求/BUG 池', '评估、编辑并维护准备进入迭代的条目');
  const params = new URLSearchParams({ page: String(itemFilter.page), page_size: String(itemFilter.size) });
  if (itemFilter.status) params.set('status', itemFilter.status);
  if (itemFilter.type) params.set('type', itemFilter.type);
  if (itemFilter.q) params.set('q', itemFilter.q);
  const seq = ++poolListRequestSeq;
  const data = await api(`/api/projects/${encodeURIComponent(state.projectKey)}/work-items?${params.toString()}`);
  if (seq !== poolListRequestSeq || !$('#view')) return;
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
        ${!isReadOnly() && !isArchived() ? '<button class="btn primary" id="item-new">录入条目</button>' : ''}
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
      ${pagerHtml('items', data)}
    </div>`;

  bindPager('items', data, (page) => {
    itemFilter.page = page;
    viewItems().catch(errorToast);
  });
  $$('#item-tabs button').forEach((button) => button.addEventListener('click', () => {
    itemFilter.status = button.dataset.status;
    itemFilter.page = 1;
    viewItems().catch(errorToast);
  }));
  $('#item-type').addEventListener('change', (event) => { itemFilter.type = event.target.value; itemFilter.page = 1; viewItems().catch(errorToast); });
  let timer = null;
  $('#item-search').addEventListener('input', (event) => {
    clearTimeout(timer);
    timer = setTimeout(() => { itemFilter.q = event.target.value.trim(); itemFilter.page = 1; viewItems().catch(errorToast); }, 260);
  });
  const newBtn = $('#item-new');
  if (newBtn) newBtn.addEventListener('click', openCreateItem);
  $$('[data-item]').forEach((el) => el.addEventListener('click', () => openItem(el.dataset.item)));
}

async function openItem(itemNo) {
  try {
    const seq = ++detailRequestSeq;
    const item = await api(`/api/work-items/${encodeURIComponent(itemNo)}`);
    if (seq !== detailRequestSeq) return;
    const locked = Boolean(item.locked) || ['DONE', 'CLOSED'].includes(item.status);
    const editable = Boolean(item.can_edit) && !locked;
    const canWrite = !isArchived() && !isReadOnly();
    const canMerge = !locked && (editable || (item.iteration_no && item.owner && item.owner.member_id === state.me.member_id));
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
        ${locked ? `<div class="notice" style="margin-bottom:12px">条目已${item.status === 'DONE' ? '完成' : '关闭'}，正文、评估与版本回退均已锁定；确需更正请补充说明或新建条目。</div>` : ''}
        <dl class="kv">
          <dt>描述</dt><dd><div class="md">${renderPoolMarkdown(item.description, item.images, { interactive: canWrite })}</div></dd>
          <dt>功能域</dt><dd>${esc(item.domain || '—')}</dd>
          <dt>影响面 / 严重度</dt><dd>${esc(IMPACT_LABELS[item.impact] || item.impact || '—')} / ${esc(SEVERITY_LABELS[item.severity] || item.severity || '—')}</dd>
          <dt>验收口径</dt><dd><div class="md">${renderPoolMarkdown(item.acceptance || '—', item.images, { interactive: canWrite })}</div></dd>
          <dt>前置说明</dt><dd>${esc(item.prereq_note || '—')}</dd>
          <dt>来源反馈</dt><dd>${item.source_feedback ? esc(item.source_feedback) : '—'}</dd>
          <dt>所属迭代</dt><dd>${item.iteration_no ? `<a href="#/iterations/${encodeURIComponent(item.iteration_no)}">${esc(item.iteration_no)}</a>` : '—'}</dd>
          <dt>创建 / 负责人</dt><dd>${esc((item.creator && item.creator.name) || '—')} / ${esc((item.owner && item.owner.name) || '—')}</dd>
          <dt>提交通道 / 主体</dt><dd>${esc(item.submit_channel_label || '历史数据（通道未知）')} / ${esc(item.subject_type_label || '历史数据（通道未知）')}${item.subject_owner ? ` <span class="hint">所属自然人：${esc(item.subject_owner.name)}</span>` : ''}</dd>
        </dl>
        <div style="margin-top:18px">${attachmentHistoryHtml(item.images, [item.description, item.acceptance], canWrite)}</div>
        <div style="margin-top:18px"><div class="card-title" style="font-size:13px;margin-bottom:4px">评估记录</div>${evaluationHtml(item.evaluations)}</div>`,
      footer: `<div class="left btn-row">
        <button class="btn" data-versions>版本历史</button>
        ${canWrite && !locked ? '<button class="btn" data-eval>写入评估</button>' : ''}
        ${editable ? '<button class="btn" data-edit>编辑字段</button>' : ''}
        ${canMerge ? '<button class="btn" data-merge>标记重复</button>' : ''}
        ${editable && !['CLOSED', 'DONE'].includes(item.status) ? '<button class="btn danger" data-close-item>关闭条目</button>' : ''}
        ${canWrite && item.status === 'CLOSED' && !item.merged_into && hasRole('requirement_admin') ? '<button class="btn" data-reopen-item>重开条目</button>' : ''}
      </div><button class="btn ghost" data-close>关闭</button>`,
      onMount: (root) => {
        const reopenBtn = $('[data-reopen-item]', root);
        if (reopenBtn) reopenBtn.addEventListener('click', async () => {
          if (!confirm('确认重开该条目？重开后状态回到待处理，并写入审计。')) return;
          try {
            await api(`/api/work-items/${encodeURIComponent(item.item_no)}/reopen`, { method: 'POST' });
            closeModal();
            toast('条目已重开', 'success');
            await afterWrite();
          } catch (err) { errorToast(err); }
        });
        const evalBtn = $('[data-eval]', root);
        if (evalBtn) evalBtn.addEventListener('click', () => openEvaluationForm('work_item', item.item_no, () => openItem(item.item_no)));
        $('[data-versions]', root).addEventListener('click',
          () => openVersions('work-items', item.item_no, item.title, editable, () => openItem(item.item_no)));
        const editBtn = $('[data-edit]', root);
        if (editBtn) editBtn.addEventListener('click', () => openEditItem(item));
        const mergeBtn = $('[data-merge]', root);
        if (mergeBtn) mergeBtn.addEventListener('click', () => openMergeItem(item));
        const closeBtn = $('[data-close-item]', root);
        if (closeBtn) closeBtn.addEventListener('click', () => closeWorkItem(item.item_no));
        bindInlineAttachments(root, {
          images: item.images || [],
          canWrite,
          onChanged: () => afterWrite({ detail: () => openItem(item.item_no) }),
        });
        bindAttachmentHistory(root, {
          images: item.images || [],
          canWrite,
          onChanged: () => afterWrite({ detail: () => openItem(item.item_no) }),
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
        <div class="form-row"><label>标题</label><input type="text" id="ei-title" value="${esc(item.title)}" maxlength="200"></div>
        <div class="form-row"><label>描述</label><textarea id="ei-description" maxlength="20000" data-md-editor>${esc(item.description)}</textarea><div class="hint">${MARKDOWN_FIELD_HINT}</div></div>
        <div class="form-row three">
          <div class="form-row"><label>影响面</label><select id="ei-impact">${Object.entries(IMPACT_LABELS).map(([k, v]) => `<option value="${k}" ${item.impact === k ? 'selected' : ''}>${v}</option>`).join('')}</select></div>
          <div class="form-row"><label>严重度</label><select id="ei-severity">${Object.entries(SEVERITY_LABELS).map(([k, v]) => `<option value="${k}" ${item.severity === k ? 'selected' : ''}>${v}</option>`).join('')}</select></div>
          <div class="form-row"><label>标签</label><div style="display:flex;gap:12px;padding-top:7px"><label class="check"><input type="checkbox" id="ei-important" ${item.importance ? 'checked' : ''}>重要</label><label class="check"><input type="checkbox" id="ei-urgent" ${item.urgency ? 'checked' : ''}>紧急</label></div></div>
        </div>
        <div class="form-row"><label>验收口径</label><textarea id="ei-acceptance" maxlength="20000" data-md-editor>${esc(item.acceptance)}</textarea><div class="hint">${MARKDOWN_FIELD_HINT}</div></div>
        <div class="form-row"><label>前置说明</label><input type="text" id="ei-prereq" value="${esc(item.prereq_note || '')}"></div>
      </form>`,
    footer: '<button class="btn ghost" data-close>取消</button><button class="btn primary" id="ei-save">保存</button>',
    onMount: (root) => {
      mountMarkdownEditor(root, '#ei-description', { images: item.images || [], height: '220px' });
      mountMarkdownEditor(root, '#ei-acceptance', { images: item.images || [], height: '180px' });
      $('#ei-save', root).addEventListener('click', async () => {
        syncMarkdownEditors(root);
        try {
          const data = await api(`/api/work-items/${encodeURIComponent(item.item_no)}`, {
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
              attachment_ids: [...new Set([
                ...editorAttachmentIds(root, '#ei-description'),
                ...editorAttachmentIds(root, '#ei-acceptance'),
              ])],
            },
          });
          toast(`条目已更新，生成 v${data.version_no}`, 'success');
          await afterWrite({ detail: () => openItem(item.item_no) });
        } catch (err) { errorToast(err); }
      });
    },
  });
}

function openEditFeedback(fb) {
  openModal({
    title: '编辑反馈内容',
    sub: fb.feedback_no,
    wide: true,
    body: `<form class="form" id="fb-edit-form">
      <div class="form-row"><label>标题</label><input type="text" id="ef-title" value="${esc(fb.title)}" maxlength="200"></div>
      <div class="form-row"><label>问题描述</label><textarea id="ef-description" maxlength="20000" data-md-editor>${esc(fb.description)}</textarea><div class="hint">${MARKDOWN_FIELD_HINT}</div></div>
      <div class="form-row two">
        <div class="form-row"><label>联系人</label><input type="text" id="ef-contact" value="${esc(fb.contact || '')}"></div>
        <div class="form-row"><label>环境信息</label><input type="text" id="ef-environment" value="${esc(fb.environment || '')}"></div>
      </div>
      <div class="hint">每次保存都会生成版本，历史可在「版本历史」中查看与回退。</div>
    </form>`,
    footer: '<button class="btn ghost" data-close>取消</button><button class="btn primary" id="ef-save">保存</button>',
    onMount: (root) => {
      mountMarkdownEditor(root, '#ef-description', { images: fb.images || [], height: '260px' });
      $('#ef-save', root).addEventListener('click', async () => {
        syncMarkdownEditors(root);
        try {
          const data = await api(`/api/feedback/${encodeURIComponent(fb.feedback_no)}`, {
            method: 'PATCH',
            body: {
              title: $('#ef-title', root).value.trim(),
              description: $('#ef-description', root).value.trim(),
              contact: $('#ef-contact', root).value.trim(),
              environment: $('#ef-environment', root).value.trim(),
              attachment_ids: editorAttachmentIds(root, '#ef-description'),
            },
          });
          toast(`反馈已更新，生成 v${data.version_no}`, 'success');
          await afterWrite({ detail: () => openFeedback(fb.feedback_no) });
        } catch (err) { errorToast(err); }
      });
    },
  });
}

const SNAPSHOT_FIELD_LABELS = {
  title: '标题', description: '描述', type: '类型', domain: '功能域', impact: '影响面',
  severity: '严重度', acceptance: '验收口径', prereq_note: '前置说明',
  importance: '重要', urgency: '紧急', contact: '联系人', environment: '环境信息',
};
const SNAPSHOT_FIELD_ORDER = [
  'title', 'type', 'description', 'domain', 'impact', 'severity', 'acceptance',
  'prereq_note', 'importance', 'urgency', 'contact', 'environment',
];

function snapshotValueHtml(value) {
  if (value === null || value === undefined || value === '') return '<span class="hint">—</span>';
  if (typeof value === 'boolean') return value ? '是' : '否';
  if (Array.isArray(value)) {
    return value.length
      ? value.map((item) => `<div>· ${snapshotValueHtml(item)}</div>`).join('')
      : '<span class="hint">—</span>';
  }
  if (typeof value === 'object') {
    const entries = Object.entries(value);
    return entries.length
      ? entries.map(([key, item]) => `<div>${esc(SNAPSHOT_FIELD_LABELS[key] || key)}：${snapshotValueHtml(item)}</div>`).join('')
      : '<span class="hint">—</span>';
  }
  return esc(String(value));
}

function snapshotFieldsHtml(snapshot) {
  if (!snapshot || typeof snapshot !== 'object' || Array.isArray(snapshot)) {
    return `<div class="snapshot-box">${snapshotValueHtml(snapshot)}</div>`;
  }
  const keys = Object.keys(snapshot);
  const ordered = [
    ...SNAPSHOT_FIELD_ORDER.filter((key) => keys.includes(key)),
    ...keys.filter((key) => !SNAPSHOT_FIELD_ORDER.includes(key)),
  ];
  if (!ordered.length) return '<div class="hint">该版本没有可展示的字段。</div>';
  const display = (key, value) => {
    if (key === 'type') return esc({ REQ: '需求', BUG: '缺陷' }[value] || value);
    if (key === 'impact') return esc(IMPACT_LABELS[value] || value);
    if (key === 'severity') return esc(SEVERITY_LABELS[value] || value);
    return snapshotValueHtml(value);
  };
  return `<dl class="kv snapshot-box">${ordered.map((key) =>
    `<dt>${esc(SNAPSHOT_FIELD_LABELS[key] || key)}</dt><dd>${display(key, snapshot[key])}</dd>`).join('')}</dl>`;
}

async function openVersions(resource, targetNo, title, canEdit, refresh) {
  let versions;
  try {
    versions = await api(`/api/${resource}/${encodeURIComponent(targetNo)}/versions`);
  } catch (err) { return errorToast(err); }
  const latest = versions.length ? versions[versions.length - 1].version_no : 0;
  const rows = versions.slice().reverse().map((v) => {
    const editor = v.editor
      ? (v.editor.kind === 'agent'
        ? `${v.editor.name}（负责人 ${v.editor_owner ? v.editor_owner.name : '—'}）`
        : v.editor.name)
      : '系统';
    return `<div class="list-item" style="align-items:flex-start;padding:10px 0">
      <div style="min-width:0">
        <div class="list-title">v${v.version_no}${v.version_no === 1 ? '（初始版本）' : ''}${v.version_no === latest ? ' · 当前' : ''}</div>
        <div class="list-meta">${fmtTime(v.created_at)} · ${esc(editor)}${v.note ? ` · ${esc(v.note)}` : ''}</div>
        <details style="margin-top:6px"><summary class="hint">查看快照</summary>${snapshotFieldsHtml(v.snapshot)}</details>
      </div>
      ${canEdit && v.version_no !== latest ? `<button class="btn sm" data-restore="${v.version_no}">回退到此版本</button>` : ''}
    </div>`;
  }).join('');
  openModal({
    title: `版本历史 · ${title}`,
    sub: `${targetNo} · 保留初始版本与最近 5 次修改`,
    wide: true,
    body: rows ? `<div class="list">${rows}</div>` : empty('暂无版本记录', '首次修改后会自动补录初始版本。'),
    footer: '<button class="btn ghost" data-close>关闭</button>',
    onMount: (root) => {
      $$('[data-restore]', root).forEach((el) => el.addEventListener('click', async () => {
        const versionNo = Number(el.dataset.restore);
        if (!confirm(`确认回退到 v${versionNo}？回退本身会生成一个新版本。`)) return;
        try {
          const data = await api(`/api/${resource}/${encodeURIComponent(targetNo)}/versions/${versionNo}/restore`,
            { method: 'POST' });
          closeModal();
          toast(`已回退，生成 v${data.version_no}`, 'success');
          await afterWrite();
          if (refresh) await refresh();
        } catch (err) { errorToast(err); }
      }));
    },
  });
}

function openOpenFeedback(projectKey, projectName) {
  openModal({
    title: `提交反馈 · ${projectName}`,
    sub: '无需成为项目成员；提交人会记录为你的登录账号',
    wide: true,
    body: `<form class="form" id="of-form">
      <div class="form-row"><label>标题<span class="req">*</span></label><input type="text" id="of-title" maxlength="200"></div>
      <div class="form-row"><label>问题描述<span class="req">*</span></label><textarea id="of-description" maxlength="20000" data-md-editor placeholder="发生了什么、在哪个页面、期望结果"></textarea><div class="hint">${MARKDOWN_FIELD_HINT}</div></div>
      <div class="form-row two">
        <div class="form-row"><label>联系人</label><input type="text" id="of-contact" placeholder="可选"></div>
        <div class="form-row"><label>环境信息</label><input type="text" id="of-environment" placeholder="可选，例如：Chrome / Windows 11"></div>
      </div>
      <div class="form-error" id="of-error" style="display:none"></div>
    </form>`,
    footer: '<button class="btn ghost" data-close>取消</button><button class="btn primary" id="of-save">提交反馈</button>',
    onMount: (root) => {
      mountMarkdownEditor(root, '#of-description', { images: [], height: '240px' });
      $('#of-save', root).addEventListener('click', async () => {
        syncMarkdownEditors(root);
        const errorBox = $('#of-error', root);
        errorBox.style.display = 'none';
        const body = {
          title: $('#of-title', root).value.trim(),
          description: $('#of-description', root).value.trim(),
          contact: $('#of-contact', root).value.trim(),
          environment: $('#of-environment', root).value.trim(),
          attachment_ids: editorAttachmentIds(root, '#of-description'),
        };
        if (!body.title || !body.description) return toast('标题与描述必填', 'error');
        try {
          const fb = await api(`/api/projects/${encodeURIComponent(projectKey)}/feedback`, { method: 'POST', body });
          closeModal();
          toast(`已提交 ${fb.feedback_no}`, 'success');
          await afterWrite();
        } catch (err) {
          errorBox.textContent = err.message;
          errorBox.style.display = 'block';
        }
      });
    },
  });
}

async function viewOpenProjects() {
  setPage('公共反馈项目', '这些项目开放了提交入口：任意已登录账号都可提交反馈');
  const projects = await api('/api/projects/open');
  $('#view').innerHTML = `
    <div class="card">
      <div class="card-head"><div><div class="card-title">开放提交的项目</div><div class="card-sub">提交后会记录你的账号；提交不自动获得项目内查看与管理权限</div></div></div>
      <div class="card-body">${projects.length ? `<div class="table-wrap"><table>
        <thead><tr><th>项目</th><th>标识</th><th>成员关系</th><th></th></tr></thead>
        <tbody>${projects.map((p) => `<tr>
          <td class="cell-title">${esc(p.name)}</td>
          <td class="mono">${esc(p.project_key)}</td>
          <td>${p.is_member ? badge('已加入', 'green') : badge('非成员', 'gray')}</td>
          <td class="nowrap">
            <button class="btn sm" data-open-feedback="${esc(p.project_key)}">提交反馈</button>
          </td>
        </tr>`).join('')}</tbody>
      </table></div>` : empty('暂无开放项目', '项目在「成员与设置」中改为开放后，会出现在这里。')}</div>
    </div>`;
  $$('[data-open-feedback]').forEach((el) => el.addEventListener('click', () => {
    const project = projects.find((p) => p.project_key === el.dataset.openFeedback);
    if (project) openOpenFeedback(project.project_key, project.name);
  }));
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
          <div class="form-row"><label>功能域</label><input type="text" id="ci-domain"></div>
        </div>
        <div class="form-row"><label>标题<span class="req">*</span></label><input type="text" id="ci-title" maxlength="200"></div>
        <div class="form-row"><label>描述<span class="req">*</span></label><textarea id="ci-description" maxlength="20000" data-md-editor></textarea><div class="hint">${MARKDOWN_FIELD_HINT}</div></div>
        <div class="form-row three">
          <div class="form-row"><label>影响面</label><select id="ci-impact"><option value="SOME">部分用户</option><option value="MOST">多数用户</option><option value="ALL">全部用户</option><option value="SINGLE">单个用户</option></select></div>
          <div class="form-row"><label>严重度</label><select id="ci-severity"><option value="MEDIUM">一般</option><option value="HIGH">严重</option><option value="BLOCKER">阻断</option><option value="LOW">轻微</option></select></div>
          <div class="form-row"><label>标签</label><div style="display:flex;gap:12px;padding-top:7px"><label class="check"><input type="checkbox" id="ci-important">重要</label><label class="check"><input type="checkbox" id="ci-urgent">紧急</label></div></div>
        </div>
        <div class="form-row"><label>验收口径</label><textarea id="ci-acceptance" maxlength="20000" data-md-editor></textarea><div class="hint">${MARKDOWN_FIELD_HINT}</div></div>
        <div class="form-row"><label>前置说明</label><input type="text" id="ci-prereq"></div>
      </form>`,
    footer: '<button class="btn ghost" data-close>取消</button><button class="btn primary" id="ci-save">保存</button>',
    onMount: (root) => {
      mountMarkdownEditor(root, '#ci-description', { images: [], height: '220px' });
      mountMarkdownEditor(root, '#ci-acceptance', { images: [], height: '180px' });
      $('#ci-save', root).addEventListener('click', async () => {
        syncMarkdownEditors(root);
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
          attachment_ids: [...new Set([
            ...editorAttachmentIds(root, '#ci-description'),
            ...editorAttachmentIds(root, '#ci-acceptance'),
          ])],
        };
        if (!body.title || !body.description) return toast('标题与描述必填', 'error');
        try {
          const item = await api(`/api/projects/${encodeURIComponent(state.projectKey)}/work-items`, { method: 'POST', body });
          closeModal();
          toast(`已创建 ${item.item_no}`, 'success');
          await afterWrite();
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
          await afterWrite();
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
    await afterWrite();
  } catch (err) { errorToast(err); }
}

/* ============================== 迭代列表与创建 ============================== */

async function viewIterations() {
  setPage('迭代管理', '按状态分 tab 展示；每个 tab 内按实际研发时间倒序，编号仅作标识');
  const active = iterationFilter.status || 'ALL';
  const statusQuery = active === 'ALL' ? '' : `&status=${encodeURIComponent(active)}`;
  const data = await api(`/api/projects/${encodeURIComponent(state.projectKey)}/iterations?page=${iterationFilter.page}&page_size=${iterationFilter.size}${statusQuery}`);
  const rows = data.items || [];
  const tabs = data.tabs || [];
  const tabLabel = (code) => {
    const hit = tabs.find((t) => t.status === code);
    return (hit && hit.label) || ITERATION_LABEL[code] || code;
  };
  const closeTime = (row) => {
    if (row.status === 'ABORTED') {
      return row.aborted_at
        ? `<span class="error-text">中止 ${fmtTime(row.aborted_at)}</span>`
        : '<span class="hint">中止时间未记录</span>';
    }
    if (!(row.release && row.release.released_at)) return '<span class="hint">未发布</span>';
    return fmtTime(row.release.released_at);
  };
  const table = (list) => `<div class="table-wrap"><table>
    <thead><tr><th>迭代</th><th>状态</th><th>条目</th><th>执行主理</th><th>评审人</th><th>研发完成</th><th>发布版本</th><th>发布 / 中止</th></tr></thead>
    <tbody>${list.length ? list.map((row) => `
      <tr class="clickable" data-iteration="${esc(row.iteration_no)}">
        <td><div class="cell-title">${esc(row.iteration_no)}</div>
          <div class="cell-sub goal-cell"><span class="goal-text" title="${esc(row.goal_period || '')}">${esc(row.goal_period || '未设置目标描述')}</span><button type="button" class="goal-more" data-goal-detail="${esc(row.iteration_no)}" hidden>…详情</button></div>
          ${['DEV_DONE', 'RELEASED'].includes(row.status) ? `<div class="cell-sub">${row.has_report ? badge('已附报告', 'green') : badge('未附报告', 'gray')}</div>` : ''}</td>
        <td>${iterationBadge(row)}${row.status === 'APPROVED' ? (row.takeable ? ` <span title="已评审通过，可接取执行">${badge('可接取', 'green')}</span>` : (hasRole('executor') ? ` ${badge('等待执行名额', 'amber')}` : '')) : ''}${(row.availability || []).length ? `<div style="margin-top:6px" title="${esc(row.availability.map((w) => `${w.name}：${w.reason}`).join('；'))}">${badge('执行主理不可用（仅提示）', 'amber')}</div>` : ''}</td>
        <td>${row.counts.total}</td>
        <td>${executorCell(row)}</td>
        <td>${(() => { const rb = (row.review && row.review.reviewed_by) || row.reviewer; return rb ? `${esc(rb.name)}${row.review && row.review.at ? `<div class="cell-sub">${fmtTime(row.review.at)}</div>` : ''}` : '—'; })()}</td>
        <td class="nowrap">${row.dev_completed_at ? fmtTime(row.dev_completed_at) : '<span class="hint">未完成</span>'}</td>
        <td class="nowrap">${releaseVersionDisplay(row)}</td>
        <td class="nowrap">${closeTime(row)}</td>
      </tr>`).join('') : `<tr><td colspan="8">${empty(`${tabLabel(active)} tab 暂无迭代`, '可切换其他状态 tab 查看')}</td></tr>`}</tbody>
  </table></div>`;

  $('#view').innerHTML = `
    <div class="toolbar">
      <div class="filters"><span class="hint">共 ${data.total || 0} 个迭代 · 当前 tab：${esc(tabLabel(active))} · 同一时间只有一个执行中迭代</span></div>
      <div class="filters">
        ${hasRole('executor', 'requirement_admin') ? '<button class="btn primary" id="it-new">创建迭代</button>' : ''}
      </div>
    </div>
    <div class="tabs" id="it-tabs">
      ${tabs.map((t) => `<button data-status="${esc(t.status)}" class="${t.status === active ? 'active' : ''}">${esc(t.label)} <span class="hint">${t.count}</span></button>`).join('')}
    </div>
    <div class="card section-gap">
      ${table(rows)}
      ${pagerHtml('iterations', data)}
    </div>`;

  $$('#it-tabs button').forEach((btn) => btn.addEventListener('click', () => {
    iterationFilter.status = btn.dataset.status;
    iterationFilter.page = 1;
    viewIterations().catch(errorToast);
  }));

  bindPager('iterations', data, (page) => {
    iterationFilter.page = page;
    viewIterations().catch(errorToast);
  });

  $$('[data-iteration]').forEach((el) => el.addEventListener('click', () => { location.hash = `#/iterations/${el.dataset.iteration}`; }));
  bindGoalDetails(rows);
  const newBtn = $('#it-new');
  if (newBtn) newBtn.addEventListener('click', openCreateIteration);
}

async function openCreateIteration() {
  try {
    const pool = await api(`/api/projects/${encodeURIComponent(state.projectKey)}/work-items?status=PENDING&page_size=100`);
    const items = pool.items || [];
    openModal({
      title: '创建迭代',
      sub: '人工创建至少 1 条',
      wide: true,
      body: `
        <div class="form">
          <div class="form-row"><label>阶段目标</label><input type="text" id="ni-goal" placeholder="例如：第 24 周（11-16 ~ 11-29）登录与导出稳定性"></div>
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
            ${(pool.total || 0) > items.length ? `<div class="notice warn" style="margin-top:8px">池内待处理 ${pool.total} 条，此处只列出最近 ${items.length} 条；可先在需求池用搜索缩小范围。</div>` : ''}
          </div>
          <div class="notice">创建后仍为草案，条目状态保持待处理；可同时存在多个草案、待评审或已通过迭代。提交评审后由具备评审权限的成员评审，评审通过后才置为已排期；同一时间只能有一个执行中迭代。</div>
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
            const iteration = await api(`/api/projects/${encodeURIComponent(state.projectKey)}/iterations`, { method: 'POST', body });
            toast(`已创建 ${iteration.iteration_no}`, 'success');
            await afterWrite({ to: `#/iterations/${iteration.iteration_no}` });
          } catch (err) { errorToast(err); }
        });
      },
    });
  } catch (err) { errorToast(err); }
}

/* ============================== 迭代详情 ============================== */

const ITERATION_TABS = [
  { key: 'overview', label: '迭代概览' },
  { key: 'items', label: '迭代条目' },
  { key: 'report', label: '完成报告' },
  { key: 'memory', label: '共享记忆评估' },
  { key: 'release-note', label: '更新说明' },
  { key: 'goal', label: '目标描述变更' },
];

async function viewIterationDetail(iterationNo, tab = 'overview') {
  const allowedTabs = ITERATION_TABS.map((item) => item.key);
  const tabBase = `iterations/${encodeURIComponent(iterationNo)}`;
  if (!ensureSubtab(tabBase, tab, allowedTabs, 'overview')) return;
  const activeTab = allowedTabs.includes(tab) ? tab : 'overview';
  const it = await api(`/api/iterations/${encodeURIComponent(iterationNo)}?item_page=${iterationItemPage.value}&item_page_size=20`);
  const report = await api(`/api/iterations/${encodeURIComponent(iterationNo)}/report`);
  // 迭代说明只在「迭代概览」tab 内展示，页面顶部（标题下方副标题）不再重复显示（WI-0086）。
  setPage(it.iteration_no, `策略版本 v${it.strategy_version}`);
  const actions = it.available_actions || [];
  // 执行主理不可用只强提示，不隐藏任何处置入口；是否拦截写操作由角色校验按真实角色决定。
  const availability = it.availability || [];
  const missingBanner = availability.length ? `
    <div class="notice warn" data-ittab="overview" style="border-left:4px solid var(--warn,#b45309);padding:14px 16px;font-size:13.5px">
      <strong style="font-size:14.5px">执行主理不可用（不改变迭代状态）</strong>
      ${availability.map((w) => `<div style="margin-top:4px">${esc(w.name)}：${esc(w.reason)}${w.since ? ` · ${fmtTime(w.since)}` : ''}</div>`).join('')}
      <div style="margin-top:4px">迭代状态与内容保持不变。若责任主理或实际执行者已失去执行角色，切换阶段、写进展、提交报告、确认研发完成、迭代内加/移出条目会被拒绝（EXECUTOR_ROLE_REQUIRED）；发布、中止、更换主理、重置、报告修订与评审不受影响。项目负责人可随时使用「更换主理」「重置迭代」「中止迭代」应急处置。</div>
    </div>` : '';
  const isIterationCreator = Boolean(it.created_by && it.created_by.member_id === state.me.member_id);
  const removableStage = ['DRAFT', 'PENDING_REVIEW', 'APPROVED', 'IN_EXECUTION'].includes(it.status);
  // 已提交完成报告或进入验收阶段也允许人工移出：只做软提示、不强制重交；终态迭代仍不可移出。
  const canRemove = removableStage
    && (hasRole('requirement_admin') || (isIterationCreator && ['DRAFT', 'PENDING_REVIEW'].includes(it.status)));

  const renderItemRow = (item) => `
    <tr>
      <td><div class="cell-title">${esc(item.title)}</div><div class="cell-sub mono">${esc(item.item_no)} · ${esc(item.domain || '未定功能域')}</div></td>
      <td>${typeBadge(item)}</td>
      <td class="nowrap">${badge(item.priority, item.quadrant === 'Q1' ? 'red' : 'gray')} <span class="hint">${esc(item.quadrant)}</span></td>
      <td>${itemBadge(item)}</td>
      <td class="nowrap">${item.is_extra ? badge('临时加入', 'purple') : badge('计划内', 'gray')}</td>
      <td class="nowrap">${implDiffBadge(item)}${item.impl_diff === 'DIFF' && item.impl_diff_note ? `<div class="cell-sub" style="max-width:220px;white-space:normal">${esc(item.impl_diff_note)}</div>` : ''}${item.source_changed ? `<div class="cell-sub" style="color:var(--warn,#b45309)">源头修改：${esc((item.source_change_fields || []).join('、'))}</div>` : ''}</td>
      <td class="nowrap">${esc(item.source_label)}<div class="cell-sub">${esc(item.submit_channel_label || '历史数据（通道未知）')}</div></td>
      <td class="nowrap">${fmtTime(item.added_at)}</td>
      <td class="nowrap">
        <button class="btn sm ghost" data-open-item="${esc(item.item_no)}">详情</button>
        ${canRemove && item.status !== 'DONE' ? `<button class="btn sm ghost" data-remove-item="${esc(item.item_no)}">移出</button>` : ''}
      </td>
    </tr>`;

  const actionButtons = [];
  const reportMissingSections = (report && report.missing_sections) || [];
  const diffMissing = (it.report_meta && it.report_meta.diff_missing) || [];
  const reportStale = Boolean(it.report_meta && it.report_meta.stale);
  const confirmBlockReason = !report.has_report
    ? '执行主理尚未提交完成报告'
    : reportMissingSections.length
      ? `完成报告缺少小节：${reportMissingSections.join('、')}`
      : diffMissing.length
        ? `还有 ${diffMissing.length} 条未选择实现差异`
        : reportStale
          ? (it.report_meta.stale_reason || '报告提交后条目有变化，需重新提交')
          : '';
  const confirmBlocked = actions.includes('CONFIRM_COMPLETION') && Boolean(confirmBlockReason);
  const confirmBlockedHint = !confirmBlocked ? '' : `<div class="hint">${esc(confirmBlockReason)}</div>`;
  if (true) {
    if (actions.includes('SUBMIT_REVIEW')) actionButtons.push('<button class="btn primary" data-submit-review>提交评审</button>');
    if (actions.includes('REVIEW')) actionButtons.push('<button class="btn primary" data-review>评审</button>');
    if (actions.includes('TAKE')) actionButtons.push('<button class="btn primary" data-take>接取执行</button>');
    if (actions.includes('SUBMIT_REPORT')) actionButtons.push('<button class="btn" data-submit-report>提交完成报告</button>');
    if (actions.includes('CONFIRM_COMPLETION')) {
      actionButtons.push(`<button class="btn primary" data-confirm ${confirmBlocked ? 'disabled' : ''} title="${confirmBlocked ? esc(confirmBlockReason) : '确认后迭代进入待发布'}">确认研发完成</button>`);
    } else if (it.status === 'IN_EXECUTION' && it.completion && it.completion.confirmed_at) {
      actionButtons.push(badge(`已确认 · ${fmtTime(it.completion.confirmed_at)}`, 'green'));
    }
    if (actions.includes('RELEASE')) actionButtons.push('<button class="btn primary" data-release>发布迭代</button>');
    if (actions.includes('FIX_RELEASE_VERSION')) actionButtons.push('<button class="btn" data-fix-release-version>修正发布版本</button>');
    if (actions.includes('EDIT_GOAL')) actionButtons.push('<button class="btn" data-edit-goal>修改目标</button>');
    if (actions.includes('REASSIGN')) actionButtons.push('<button class="btn" data-reassign>更换主理</button>');
    if (actions.includes('RESET')) actionButtons.push('<button class="btn danger" data-reset>重置迭代</button>');
    if (actions.includes('ABORT')) actionButtons.push('<button class="btn danger" data-abort>中止迭代</button>');
    if (actions.includes('ADD_ITEM')) actionButtons.push(`<a class="btn" href="#/iterations/${encodeURIComponent(it.iteration_no)}/feedback">迭代反馈页</a>`);
  }
  // 条目级动作归属「迭代条目」区域，不放在迭代级操作区
  const itemActions = [];
  if (actions.includes('ADD_ITEMS')) itemActions.push(`<button class="btn sm" data-add-items>${it.status === 'IN_EXECUTION' ? '加入池内条目' : '添加条目'}</button>`);
  if (it.status === 'IN_EXECUTION' && !isReadOnly()) itemActions.push(`<a class="btn sm" href="#/iterations/${encodeURIComponent(it.iteration_no)}/feedback">成员登记条目</a>`);

  const releaseNote = it.release_note && it.release_note.content;
  // 订正更新说明入口归属「更新说明」子 tab，显示条件仍沿用后端下发的 REVISE_RELEASE_NOTE 动作。
  const canReviseReleaseNote = actions.includes('REVISE_RELEASE_NOTE');
  const reviseReleaseNoteBtn = canReviseReleaseNote ? '<button class="btn sm" data-revise-release-note>订正更新说明</button>' : '';
  const canReviseReport = actions.includes('REVISE_REPORT');
  const canWrite = !isArchived() && !isReadOnly();
  const memReview = it.memory_review || { status: 'PENDING', status_label: '待评估', last_review: null, pending_count: 0 };
  const memReviewClass = memReview.status === 'UPDATED' ? 'green' : memReview.status === 'SKIPPED' ? 'gray' : 'amber';
  const showMemReview = ['DEV_DONE', 'RELEASED'].includes(it.status) || !!memReview.last_review;
  const memReviewHtml = !showMemReview
    ? `<div class="card section-gap" data-ittab="memory"><div class="card-body">${empty('暂无共享记忆评估', '迭代进入研发完成后提交完成报告时会记录记忆评估结论。')}</div></div>`
    : `<div class="card section-gap" data-ittab="memory">
      <div class="card-head">
        <div><div class="card-title">共享记忆评估</div><div class="card-sub">迭代收尾时评估是否需要更新项目记忆；不更新也要留下原因</div></div>
        ${badge(memReview.status_label || '待评估', memReviewClass)}
      </div>
      <div class="card-body">
        ${memReview.last_review ? `
          <div class="hint">结论：${esc(memReview.last_review.decision_label || memReview.last_review.decision)} · ${fmtTime(memReview.last_review.at)} · ${esc((memReview.last_review.actor && memReview.last_review.actor.name) || '—')}${memReview.last_review.actor_owner ? `（所属人 ${esc(memReview.last_review.actor_owner.name)}）` : ''}</div>
          ${memReview.last_review.reason ? `<div class="hint" style="margin-top:4px;white-space:pre-wrap">说明：${esc(memReview.last_review.reason)}</div>` : ''}
          ${(memReview.last_review.memory_nos || []).length ? `<div class="hint" style="margin-top:6px">本轮记忆：${memReview.last_review.memory_nos.map((no) => `<span class="mono">${esc(no)}</span>`).join('、')}</div>` : ''}
        ` : `<div class="hint">本轮尚未记录记忆评估。提交完成报告时须一并给出评估结论：有更新列出记忆编号，无更新写明原因。</div>`}
        <div class="hint" style="margin-top:8px">当前项目还有 ${memReview.pending_count || 0} 条待确认记忆 · <a href="#/memory">去项目记忆页查看</a></div>
      </div>
    </div>`;

  const timeline = [];
  timeline.push({ label: '创建', at: it.created_at, by: it.created_by && it.created_by.name });
  if (it.review && it.review.at) {
    timeline.push({
      label: it.review.conclusion === 'REJECTED' ? '评审驳回' : '评审通过',
      at: it.review.at,
      by: ((it.review.reviewed_by || it.reviewer) || {}).name,
      note: it.review.mode === 'AGENT_PROXY' ? 'Agent 代评审' : '',
    });
  }
  if (it.started_at) {
    timeline.push({
      label: '接取执行',
      at: it.started_at,
      by: it.executor && it.executor.name,
      note: it.executor && it.executor.kind === 'agent'
        ? `Agent · 负责人 ${it.executor.owner_name || (it.executor_owner && it.executor_owner.name) || '—'}`
        : '',
    });
  }
  if (it.completion && it.completion.confirmed_at) {
    const legacy = !!it.legacy_completion_flow;
    timeline.push({
      label: '研发完成确认',
      at: legacy ? (it.ended_at || it.completion.confirmed_at) : it.completion.confirmed_at,
      by: ((it.completion.confirmed_by || it.completion.confirmed_owner) || {}).name
        || (it.executor && it.executor.name),
      note: legacy
        ? '旧流程 · 两次记录合并展示'
        : (it.completion.is_agent_proxy ? 'Agent 代确认' : ''),
    });
  }
  if (it.release && it.release.released_at) {
    const releaseBits = [];
    if (it.release.version) releaseBits.push(`版本 ${it.release.version}`);
    if (it.release.is_agent_proxy) {
      releaseBits.push(`Agent 代发布${it.release.owner ? ` · 负责人 ${it.release.owner.name}` : ''}`);
    }
    timeline.push({
      label: '发布',
      at: it.release.released_at,
      by: it.release.released_by && it.release.released_by.name,
      note: releaseBits.join(' · '),
      tone: 'green',
    });
  } else if (it.status === 'RELEASED') {
    timeline.push({ label: '发布', at: null, by: null, note: '已发布，时间未记录', tone: 'green' });
  }
  (it.release_version_history || []).forEach((change) => {
    const who = change.is_agent_proxy
      ? `Agent ${(change.agent && change.agent.name) || '—'} 代 ${(change.owner && change.owner.name) || '项目负责人'}`
      : ((change.operator && change.operator.name) || '—');
    timeline.push({
      label: '发布版本修正',
      at: change.at,
      by: who,
      note: `原值 ${change.old_version || '空'} → 新值 ${change.new_version || '—'}${change.reason ? ` · 原因：${change.reason}` : ''}`,
      tone: 'amber',
    });
  });
  if (it.abort && it.abort.aborted_at) {
    const aborter = it.abort.is_agent_proxy
      ? `Agent 代 ${(it.abort.owner && it.abort.owner.name) || '所属自然人'} 中止`
      : (it.abort.aborted_by && it.abort.aborted_by.name);
    timeline.push({
      label: '中止',
      at: it.abort.aborted_at,
      by: aborter,
      note: it.abort.reason || '',
      tone: 'red',
    });
  }
  const timelineHtml = `<div class="card section-gap" data-ittab="overview">
      <div class="card-head"><div><div class="card-title">时间线</div><div class="card-sub">创建、评审、执行、完成与发布的实际操作人与时间</div></div></div>
      <div class="card-body"><div class="timeline">
        ${timeline.map((t) => `<div class="tl-item ${t.tone || ''}"><div class="tl-dot"></div><div class="tl-body">
          <div class="tl-title">${esc(t.label)}${t.note ? ` <span class="hint">${esc(t.note)}</span>` : ''}</div>
          <div class="hint">${t.by ? `${esc(t.by)} · ` : ''}${t.at ? fmtTime(t.at) : '时间未记录'}</div>
        </div></div>`).join('')}
      </div></div>
    </div>`;

  const goalHistory = it.goal_history || [];
  const goalHistoryHtml = goalHistory.length > 1 ? `<div class="card section-gap" data-ittab="goal">
      <div class="card-head"><div><div class="card-title">目标描述变更</div><div class="card-sub">共 ${goalHistory.length} 个版本；追加或移出条目后可在此对照历史目标</div></div></div>
      <div class="table-wrap"><table>
        <thead><tr><th>版本</th><th>目标描述</th><th>操作人</th><th>时间</th></tr></thead>
        <tbody>${goalHistory.map((v) => `<tr>
          <td class="mono nowrap">v${v.version_no}</td>
          <td style="white-space:pre-wrap">${esc(v.goal_period || '')}</td>
          <td>${esc((v.editor && v.editor.name) || '—')}</td>
          <td class="nowrap">${fmtTime(v.created_at)}</td>
        </tr>`).join('')}</tbody>
      </table></div>
    </div>` : `<div class="card section-gap" data-ittab="goal"><div class="card-body">${empty('暂无目标描述变更', '目标描述只有一个版本；追加或移出条目后会自动记录历史。')}</div></div>`;

  $('#view').innerHTML = `
    ${subtabsHtml(ITERATION_TABS, activeTab, { ariaLabel: '迭代详情子页面' })}
    ${missingBanner}
    <div class="card" data-ittab="overview">
      <div class="it-hero">
        <div class="it-hero-head">
          <div class="it-hero-main">
            <div class="item-badges" style="margin-bottom:8px">${iterationBadge(it)} ${stageBadge(it)} ${it.creation_path === 'MANUAL' ? badge('人工创建', 'gray') : badge('Agent C2 草案', 'blue')}</div>
            <h2>${esc(it.iteration_no)}</h2>
            <div class="sub">${esc(it.goal_period || '未设置阶段目标')} · 第 ${it.revision} 版 · 策略版本 v${it.strategy_version}</div>
          </div>
          <div class="it-hero-stats">
            <div class="count-strip">
              <div><div class="n">${it.counts.total}</div><div class="l">条目</div></div>
              <div><div class="n">${it.counts.planned}</div><div class="l">计划内</div></div>
              <div><div class="n">${it.counts.extra}</div><div class="l">临时加入</div></div>
            </div>
          </div>
        </div>
        <div class="it-hero-meta">
          <span>创建人：${esc((it.created_by && it.created_by.name) || '—')} · ${fmtTime(it.created_at)}</span>
          <span>提交通道：${esc(it.submit_channel_label || '历史数据（通道未知）')}</span>
          <span>主体类型：${esc(it.subject_type_label || '历史数据（通道未知）')}</span>
          ${it.subject_owner ? `<span>所属自然人：${esc(it.subject_owner.name)}</span>` : ''}
        </div>
        <div class="it-hero-actions">
          <div class="btn-row">${actionButtons.join('')}</div>
          ${confirmBlockedHint}
        </div>
      </div>
      ${it.status === 'IN_EXECUTION' && !isReadOnly() ? `<div class="card-body it-progress">
        <div class="grid cols-2">
          <div>
            <div class="hint" style="margin-bottom:5px">一句话进展（由执行主理维护，覆盖上一句）</div>
            <div class="progress-form">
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

    <div class="grid cols-4 section-gap" data-ittab="overview">
      <div class="card"><div class="card-body">
        <div class="stat-label">评审</div>
        <div style="margin-top:6px">${it.review.conclusion === 'APPROVED' ? badge('已通过', 'green') : it.review.conclusion === 'REJECTED' ? badge('已驳回', 'red') : it.status === 'PENDING_REVIEW' ? badge('待评审', 'amber') : badge('尚未评审', 'gray')}</div>
        <div class="hint" style="margin-top:8px">评审人：${esc(((it.review.reviewed_by || it.reviewer) && (it.review.reviewed_by || it.reviewer).name) || '尚未评审')}</div>
        ${it.review.at ? `<div class="hint">${fmtTime(it.review.at)}</div>` : ''}
        ${it.review.mode === 'AGENT_PROXY' ? `<div class="hint" style="margin-top:4px">Agent 代评审：${esc((it.review.agent && it.review.agent.name) || 'Agent')} → ${esc((it.review.owner && it.review.owner.name) || '所属人')}</div>${it.review.confirmation_note ? `<div class="hint">确认表述：${esc(it.review.confirmation_note)}</div>` : ''}` : ''}
        ${it.review.self_review ? `<div style="margin-top:4px">${badge('创建人本人评审', 'purple')}</div>` : ''}
        ${(it.review.scope_changes || []).length ? `<div class="hint" style="margin-top:6px;color:var(--warn,#b45309)">评审期间范围变更</div>${it.review.scope_changes.map((c) => `<div class="hint">${esc(c.by_name || '')} · ${fmtTime(c.at)} · 新增 ${(c.added || []).map((n) => esc(n)).join('、')}（当时共 ${c.total_after} 条）</div>`).join('')}` : ''}
        ${it.review.comment ? `<div class="hint" style="margin-top:6px;white-space:pre-wrap">${esc(it.review.comment)}</div>` : ''}
        ${it.review.reject_type ? `<div class="hint">驳回类型：${esc(it.review.reject_type)}</div>` : ''}
      </div></div>
      <div class="card"><div class="card-body">
        <div class="stat-label">执行</div>
        <div style="margin-top:6px;font-weight:600">责任主理：${esc((it.responsible && it.responsible.name) || '未指定')}</div>
        <div class="hint" style="margin-top:4px">实际执行：${esc((it.executor && it.executor.name) || '尚未接取')}${it.executor && it.executor.kind === 'agent' ? `（Agent · 负责人 ${esc(it.executor.owner_name || (it.executor_owner && it.executor_owner.name) || '—')}）` : it.executor ? '（自然人）' : ''}</div>
        <div class="hint" style="margin-top:4px">建议 Agent：${esc((it.suggested_agent && it.suggested_agent.name) || '无（不强制）')}</div>
        <div class="hint" style="margin-top:8px">开始：${fmtTime(it.started_at)}</div>
        <div class="hint">结束：${fmtTime(it.ended_at)}</div>
        <div class="hint">研发完成：${it.dev_completed_at ? fmtTime(it.dev_completed_at) : '—'}</div>
        <div class="hint">发布：${it.release && it.release.released_at ? `${fmtTime(it.release.released_at)}${it.release_version ? ` · ${esc(it.release_version)}` : ''}` : '—'}</div>
        ${it.status === 'ABORTED' ? `<div class="error-text" style="margin-top:4px">中止：${it.aborted_at ? fmtTime(it.aborted_at) : '时间未记录'}</div>` : ''}
      </div></div>
      <div class="card"><div class="card-body">
        <div class="stat-label">研发完成确认</div>
        <div style="margin-top:6px;font-weight:600">${esc(completionConfirmTitle(it.completion))}</div>
        <div class="hint">${it.completion.confirmed_at ? fmtTime(it.completion.confirmed_at) : '责任主理确认后即进入待发布'}</div>
        ${it.completion.confirm_note ? `<div class="hint" style="margin-top:4px">确认表述：${esc(it.completion.confirm_note)}</div>` : ''}
        ${it.abort.reason ? `<div class="error-text" style="margin-top:8px">中止：${esc(it.abort.reason)}</div>` : ''}
      </div></div>
      <div class="card"><div class="card-body">
        <div class="stat-label">发布版本</div>
        <div style="margin-top:6px;font-weight:600;min-width:0">${releaseVersionDisplay(it)}</div>
        <div class="hint" style="margin-top:8px">${it.status === 'RELEASED'
          ? (String(it.release_version || '').trim() ? `发布于 ${fmtTime(it.release && it.release.released_at)}` : '已发布但版本号未记录，可由项目负责人修正补录')
          : it.status === 'DEV_DONE' ? '研发完成，待发布'
            : it.status === 'ABORTED' ? '迭代已中止' : '发布后登记，同项目内唯一'}</div>
        ${(it.release_version_history || []).length ? `<div class="hint">已修正 ${it.release_version_history.length} 次，详见时间线</div>` : ''}
      </div></div>
    </div>

    ${timelineHtml}

    ${goalHistoryHtml}

    ${(it.draft_notes && it.draft_notes.length) ? `<div class="card section-gap" data-ittab="overview">
      <div class="card-head"><div><div class="card-title">草案未入选说明</div><div class="card-sub">Agent C2 组草案时给出的理由</div></div></div>
      <div class="table-wrap"><table><thead><tr><th>条目</th><th>原因</th><th>说明</th></tr></thead>
        <tbody>${it.draft_notes.map((note) => `<tr><td><div class="cell-title">${esc(note.title || note.item_no)}</div><div class="cell-sub mono">${esc(note.item_no)}</div></td><td>${badge(note.reason_label || REASON_HINT[note.reason_code] || note.reason_code, 'gray')}</td><td>${esc(note.reason || '')}</td></tr>`).join('')}</tbody>
      </table></div>
    </div>` : ''}

    <div class="card section-gap" data-ittab="items">
      <div class="card-head"><div><div class="card-title">迭代条目</div><div class="card-sub">共 ${it.counts.total} 条 · 计划内 ${it.counts.planned} 条 · 临时加入 ${it.counts.extra} 条</div></div>
        ${itemActions.length ? `<div class="btn-row">${itemActions.join('')}</div>` : ''}
      </div>
      <div class="table-wrap"><table>
        <thead><tr><th>条目</th><th>类型</th><th>象限</th><th>状态</th><th>计划属性</th><th>实现差异</th><th>来源</th><th>加入时间</th><th></th></tr></thead>
        <tbody>${(it.items || []).length ? it.items.map(renderItemRow).join('') : `<tr><td colspan="9">${empty('迭代还没有条目', '')}</td></tr>`}</tbody>
      </table></div>
      ${(it.items_meta && it.items_meta.total > it.items_meta.page_size) ? pagerHtml('iteration-items', it.items_meta) : ''}
    </div>

    <div class="card section-gap" data-ittab="report">
      <div class="card-head">
        <div><div class="card-title">完成报告</div><div class="card-sub">Markdown 内部文档 · 草稿可覆盖，确认时定稿并保留原文</div></div>
        <div class="btn-row">
          ${report.has_report ? '<button class="btn sm" data-report-download>下载原文</button>' : ''}
          ${report.has_report && canReviseReport ? '<button class="btn sm" data-report-revise>追加修订</button>' : ''}
        </div>
      </div>
      <div class="card-body">
        ${report.has_report ? `
          ${report.draft ? '<div class="notice">草稿 · 责任主理确认前可重复提交，确认时定稿并进入待发布</div>' : ''}
          ${report.missing_sections.length
            ? `<div class="notice warn">缺少小节：${esc(report.missing_sections.join('、'))} · 确认前须补齐</div>`
            : '<div class="notice">六节骨架齐全</div>'}
          ${report.stale ? `<div class="notice warn">${esc(report.stale_reason || '报告提交后条目有变化')} · 请重新提交完成报告后再确认</div>` : ''}
          ${!report.stale && it.report_meta && it.report_meta.scope_removal_warning
            ? `<div class="notice warn">报告提交后条目有变动（${esc((it.report_meta.scope_removals || []).map((r) => `移出 ${r.item_no}`).join('、'))}），报告可能已过期；重新提交完成报告后此提示自动消除。</div>`
            : ''}
          ${(report.diff_missing && report.diff_missing.length) ? `<div class="notice warn">还有 ${report.diff_missing.length} 条未选择实现差异：${esc(report.diff_missing.join('、'))}</div>` : ''}
          ${report.items_diff_summary ? `<div class="hint" style="margin:10px 0">实现差异：共 ${report.items_diff_summary.total} 条 · 一致 ${report.items_diff_summary.consistent} · 差异 ${report.items_diff_summary.difference} · 未填写 ${report.items_diff_summary.pending}${report.items_diff_summary.source_changed ? ` · 源头修改 ${report.items_diff_summary.source_changed}` : ''}</div>` : ''}
          <div class="hint" style="margin:10px 0">提交人：${esc((report.submitted_by && report.submitted_by.name) || '—')} · ${fmtTime(report.submitted_at)} · ${report.chars} 字${report.revisions.length ? ` · 已追加修订 ${report.revisions.length} 次` : ''}</div>
          <div class="md">${renderMarkdown(report.markdown)}</div>
          ${report.revisions.length ? `<details style="margin-top:14px">
            <summary class="hint">修订记录（${report.revisions.length}）</summary>
            ${report.revisions.map((rev) => `<div style="padding:8px 0;border-top:1px solid var(--line)">
              <div class="cell-sub">第 ${rev.revision_no} 次 · ${esc((rev.editor && rev.editor.name) || '—')} · ${fmtTime(rev.created_at)} · ${rev.chars} 字</div>
              <div style="margin-top:2px">${esc(rev.diff_note)}</div>
            </div>`).join('')}
          </details>` : ''}
        ` : '<div class="empty"><div class="empty-title">尚未提交完成报告</div><div>由执行主理通过「提交完成报告」或 C3 SUBMIT_REPORT 提交草稿，责任主理确认时生效。</div></div>'}
      </div>
    </div>

    ${memReviewHtml}

    <div class="card section-gap" data-ittab="report">
      <div class="card-head">
        <div><div class="card-title">图片附件</div><div class="card-sub">完成报告可引用这里的图片地址；随报告草稿上传的图片也归入此处</div></div>
      </div>
      <div class="card-body">${imageGalleryHtml(it.images, canWrite)}</div>
    </div>

    ${releaseNote ? `<div class="card section-gap" data-ittab="release-note">
      <div class="card-head"><div><div class="card-title">更新说明（外部短文案）</div><div class="card-sub">由 ${esc((it.release_note.generated_by && it.release_note.generated_by.name) || '—')} 于 ${fmtTime(it.release_note.generated_at)} 生成${it.release_note.adopted ? ' · 已随发布采用' : ' · 尚未发布'} · 当前 v${it.release_note.version_no || 0}</div></div>
        <div class="btn-row">${reviseReleaseNoteBtn}<button class="btn sm" id="copy-release">复制更新说明</button></div>
      </div>
      <div class="card-body">
        <div class="md">${renderMarkdown(releaseNote.text || '')}</div>
        ${((it.release_note.history || []).length > 1) ? `<details style="margin-top:14px">
          <summary class="hint">版本历史（${it.release_note.history.length}）</summary>
          ${it.release_note.history.map((ver) => `<div style="padding:8px 0;border-top:1px solid var(--line)">
            <div class="cell-sub">v${ver.version_no} · ${ver.source === 'RELEASE' ? '发布采用' : '订正'} · ${esc((ver.editor && ver.editor.name) || '—')}${ver.is_agent_proxy && ver.editor_owner ? `（Agent 代 ${esc(ver.editor_owner.name)}）` : ''} · ${fmtTime(ver.at)}</div>
            ${ver.reason ? `<div style="margin-top:2px">原因：${esc(ver.reason)}</div>` : ''}
            <div class="md" style="margin-top:4px">${renderMarkdown((ver.content && ver.content.text) || '')}</div>
          </div>`).join('')}
        </details>` : ''}
      </div>
    </div>` : `<div class="card section-gap" data-ittab="release-note">
      <div class="card-head"><div><div class="card-title">更新说明</div></div>
        ${reviseReleaseNoteBtn ? `<div class="btn-row">${reviseReleaseNoteBtn}</div>` : ''}
      </div>
      <div class="card-body">${empty('暂无更新说明', '研发完成并生成更新说明后显示；发布时采用当前版本。')}</div>
    </div>`}
  `;

  // 六个子 tab 仅切换内容区显隐，不整页刷新；hash 由 bindSubtabs 维持，刷新与前进后退保持当前 tab。
  $$('[data-ittab]').forEach((el) => {
    if (el.dataset.ittab !== activeTab) el.style.display = 'none';
  });
  bindSubtabs(tabBase, ITERATION_TABS, activeTab);

  $$('[data-open-item]').forEach((el) => el.addEventListener('click', () => openItem(el.dataset.openItem)));
  bindPager('iteration-items', it.items_meta || {}, (page) => {
    iterationItemPage.value = page;
    viewIterationDetail(it.iteration_no, activeTab).catch(errorToast);
  });
  $$('[data-remove-item]').forEach((el) => el.addEventListener('click', () => removeIterationItem(it.iteration_no, el.dataset.removeItem, Boolean(it.has_report))));
  mountImageGallery($('#view'), {
    ownerType: 'report',
    ownerNo: it.iteration_no,
    images: it.images || [],
    canWrite,
    onChanged: () => viewIterationDetail(it.iteration_no, 'report'),
  });
  $$('[data-stage]').forEach((el) => el.addEventListener('click', () => switchStage(it.iteration_no, el.dataset.stage)));
  const saveProgress = $('#progress-save');
  if (saveProgress) saveProgress.addEventListener('click', () => saveIterationProgress(it.iteration_no));
  const submitReview = $('[data-submit-review]');
  if (submitReview) submitReview.addEventListener('click', () => openSubmitReview(it));
  const addItemsBtn = $('[data-add-items]');
  if (addItemsBtn) addItemsBtn.addEventListener('click', () => openAddItems(it));
  const editGoalBtn = $('[data-edit-goal]');
  if (editGoalBtn) editGoalBtn.addEventListener('click', () => openEditGoal(it));
  const reviewBtn = $('[data-review]');
  if (reviewBtn) reviewBtn.addEventListener('click', () => openReview(it));
  const takeBtn = $('[data-take]');
  if (takeBtn) takeBtn.addEventListener('click', () => takeIteration(it));
  const confirmBtn = $('[data-confirm]');
  if (confirmBtn) confirmBtn.addEventListener('click', () => confirmCompletion(it));
  const submitReportBtn = $('[data-submit-report]');
  if (submitReportBtn) submitReportBtn.addEventListener('click', () => openSubmitReport(it, report));
  const releaseBtn = $('[data-release]');
  if (releaseBtn) releaseBtn.addEventListener('click', () => releaseIteration(it));
  const fixVersionBtn = $('[data-fix-release-version]');
  if (fixVersionBtn) fixVersionBtn.addEventListener('click', () => openFixReleaseVersion(it));
  const reviseNoteBtn = $('[data-revise-release-note]');
  if (reviseNoteBtn) reviseNoteBtn.addEventListener('click', () => openReviseReleaseNote(it));
  const abortBtn = $('[data-abort]');
  if (abortBtn) abortBtn.addEventListener('click', () => openAbort(it));
  const reassignBtn = $('[data-reassign]');
  if (reassignBtn) reassignBtn.addEventListener('click', () => openReassign(it));
  const resetBtn = $('[data-reset]');
  if (resetBtn) resetBtn.addEventListener('click', () => openReset(it));
  const copyBtn = $('#copy-release');
  if (copyBtn) copyBtn.addEventListener('click', () => copyText(releaseNote.text || '', '更新说明'));
  const downloadBtn = $('[data-report-download]');
  if (downloadBtn) downloadBtn.addEventListener('click', () => downloadReport(it.iteration_no));
  const reviseBtn = $('[data-report-revise]');
  if (reviseBtn) reviseBtn.addEventListener('click', () => openReportRevision(it, report));
  bindMissingExecutorActions($('#view'));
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
          await afterWrite();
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
    await afterWrite();
  } catch (err) { errorToast(err); }
}

async function switchStage(iterationNo, stage) {
  try {
    await api(`/api/iterations/${encodeURIComponent(iterationNo)}/stage`, { method: 'POST', body: { stage } });
    toast('阶段已切换', 'success');
    await afterWrite();
  } catch (err) { errorToast(err); }
}

async function removeIterationItem(iterationNo, itemNo, hasReport) {
  const tail = hasReport
    ? '本轮已提交完成报告：移出后报告可能已过期，建议重新提交完成报告后再确认研发完成。'
    : '';
  const reason = prompt(`确认将 ${itemNo} 移出当前迭代？条目会回到待处理，可填写原因（执行中迭代会记录范围变更并通知执行主理）。${tail}`, '');
  if (reason === null) return;
  try {
    await api(`/api/iterations/${encodeURIComponent(iterationNo)}/items/${encodeURIComponent(itemNo)}/remove`, { method: 'POST', body: { reason: reason || null } });
    toast('条目已移出迭代', 'success');
    await afterWrite();
  } catch (err) { errorToast(err); }
}

function openSubmitReview(it) {
  openModal({
    title: '提交评审',
    sub: `${it.iteration_no} · 条目 ${it.counts.total} 条`,
    body: `<div class="form">
      <div class="notice">提交后将由具备评审权限的成员评审，无需指定评审人。评审通过后条目置为已排期，驳回则回到草案。</div>
    </div>`,
    footer: '<button class="btn ghost" data-close>取消</button><button class="btn primary" id="sr-save">提交评审</button>',
    onMount: (root) => {
      $('#sr-save', root).addEventListener('click', async () => {
        try {
          await api(`/api/iterations/${encodeURIComponent(it.iteration_no)}/submit-review`, {
            method: 'POST', body: {},
          });
          closeModal();
          toast('已提交评审', 'success');
          await afterWrite();
        } catch (err) { errorToast(err); }
      });
    },
  });
}

function openAddItems(it) {
  const items = it.unassigned_pool || [];
  const inExecution = it.status === 'IN_EXECUTION';
  openModal({
    title: inExecution ? '加入池内条目' : '添加条目',
    sub: inExecution
      ? `${it.iteration_no} · 研发完成确认前可加入池内待处理条目；加入后需重新提交完成报告`
      : `${it.iteration_no} · 草案或待评审阶段可追加池内待处理条目`,
    wide: true,
    body: `<div class="form">
      <div class="form-row"><label>选择条目 <span id="ai-count" class="hint">已选 0 条</span></label>
        <div style="max-height:330px;overflow:auto;border:1px solid var(--line);border-radius:10px">
          ${items.length ? items.map((item) => `
            <label class="check" style="padding:9px 12px;border-bottom:1px solid var(--line);align-items:flex-start;cursor:pointer">
              <input type="checkbox" class="ai-item" value="${esc(item.item_no)}" style="margin-top:3px">
              <span style="flex:1;min-width:0">
                <span style="display:flex;gap:6px;align-items:center;flex-wrap:wrap">${typeBadge(item)} ${badge(`${item.quadrant} · ${item.priority}`, item.quadrant === 'Q1' ? 'red' : 'gray')} <strong style="font-weight:600">${esc(item.title)}</strong></span>
                <span class="hint" style="display:block">${esc(item.item_no)} · ${esc(item.domain || '未定功能域')}</span>
              </span>
            </label>`).join('') : '<div class="empty">池内没有待处理条目</div>'}
        </div>
        ${(it.unassigned_pool_total || 0) > items.length ? `<div class="notice warn" style="margin-top:8px">池内待处理 ${it.unassigned_pool_total} 条，此处只列出最近 ${items.length} 条；请先在需求池用搜索或状态筛选定位。</div>` : ''}
      </div>
      <div class="notice">${inExecution
        ? '执行中加入的条目记为「临时加入」，用于复盘插队情况；已提交的完成报告会变为过期状态，需重新提交报告草稿后才能确认完成。'
        : '只能追加池内待处理且不属于其他迭代的条目；草案阶段添加不改变状态，待评审阶段添加会记录范围变更痕迹供评审对照。'}</div>
    </div>`,
    footer: `<button class="btn ghost" data-close>取消</button><button class="btn primary" id="ai-save">${inExecution ? '加入本轮' : '添加条目'}</button>`,
    onMount: (root) => {
      const updateCount = () => {
        $('#ai-count', root).textContent = `已选 ${$$('.ai-item:checked', root).length} 条`;
      };
      $$('.ai-item', root).forEach((box) => box.addEventListener('change', updateCount));
      $('#ai-save', root).addEventListener('click', async () => {
        const itemNos = $$('.ai-item:checked', root).map((box) => box.value);
        if (!itemNos.length) return toast('至少选择 1 条条目', 'error');
        try {
          await api(`/api/iterations/${encodeURIComponent(it.iteration_no)}/items/add`, {
            method: 'POST', body: { item_nos: itemNos },
          });
          closeModal();
          toast(inExecution ? '条目已加入本轮，请重新提交完成报告' : '条目已添加', 'success');
          await afterWrite();
        } catch (err) { errorToast(err); }
      });
    },
  });
}

function openEditGoal(it) {
  const history = it.goal_history || [];
  const historyHtml = history.length > 1 ? `<div class="notice" style="margin-top:10px">
      <div class="hint" style="margin-bottom:4px">历史版本（最近在下）</div>
      ${history.map((v) => `<div class="hint" style="white-space:pre-wrap">v${v.version_no} · ${esc((v.editor && v.editor.name) || '—')} · ${fmtTime(v.created_at)}：${esc(v.goal_period || '（空）')}</div>`).join('')}
    </div>` : '';
  openModal({
    title: '修改迭代目标描述',
    sub: `${it.iteration_no} · 当前 ${it.status_label}`,
    wide: true,
    body: `<div class="form">
      <div class="form-row"><label>目标描述<span class="req">*</span></label>
        <textarea id="eg-goal" maxlength="1000" style="min-height:120px" placeholder="说明本轮目标与范围，例如：补齐反馈转正闭环，范围含 REQ-…、BUG-…">${esc(it.goal_period || '')}</textarea>
      </div>
      <div class="hint">草案与待评审阶段可由迭代创建者、项目负责人、需求管理员修改；已通过、执行中（含已完成报告草稿但尚未确认研发完成）仅项目负责人、需求管理员可改，并会通知执行主理；确认研发完成、已发布或已中止后锁定。</div>
      ${historyHtml}
      <div class="form-error" id="eg-error" style="display:none"></div>
    </div>`,
    footer: '<button class="btn ghost" data-close>取消</button><button class="btn primary" id="eg-save">保存目标</button>',
    onMount: (root) => {
      $('#eg-save', root).addEventListener('click', async () => {
        const goal = $('#eg-goal', root).value.trim();
        const errorBox = $('#eg-error', root);
        errorBox.style.display = 'none';
        if (!goal) {
          errorBox.textContent = '目标描述不能为空';
          errorBox.style.display = 'block';
          return;
        }
        try {
          await api(`/api/iterations/${encodeURIComponent(it.iteration_no)}/goal`, {
            method: 'POST', body: { goal_period: goal },
          });
          closeModal();
          toast('目标描述已更新，并已保留历史版本', 'success');
          await afterWrite();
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
          await afterWrite();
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
    await afterWrite();
  } catch (err) { errorToast(err); }
}

function confirmCompletion(it) {
  const meta = it.report_meta || {};
  const missing = meta.missing_sections || [];
  const diffMissing = meta.diff_missing || [];
  const blockReason = !meta.has_report
    ? '执行主理尚未提交完成报告，暂不能确认。'
    : missing.length
      ? `完成报告缺少小节：${missing.join('、')}，补齐后才能确认。`
      : diffMissing.length
        ? `还有 ${diffMissing.length} 条未选择实现差异：${diffMissing.join('、')}，请执行主理重新提交完成报告。`
        : meta.stale
          ? `${meta.stale_reason || '报告提交后条目有变化'}，请执行主理重新提交完成报告后再确认。`
          : '';
  const blocked = Boolean(blockReason);
  const scopeWarning = (!blocked && meta.scope_removal_warning)
    ? `报告提交后条目有变动（${(meta.scope_removals || []).map((r) => `移出 ${r.item_no}`).join('、')}），报告可能已过期，建议重新提交完成报告后再确认。`
    : '';
  openModal({
    title: '确认研发完成',
    sub: `${it.iteration_no} · 确认后迭代进入待发布，这是全流程唯一一次状态变更`,
    body: `<div class="form">
      <div class="notice ${blocked || scopeWarning ? 'warn' : ''}">${blocked ? esc(blockReason) : scopeWarning ? esc(scopeWarning) : '完成报告已提交、六节齐全且逐条实现差异已登记，请核实本轮条目是否全部完成。'}</div>
      <div class="form-row"><label>完成报告</label>
        <div>${meta.has_report
          ? `${meta.draft ? badge('草稿', 'amber') : badge('已定稿', 'green')} <span class="hint">${meta.chars || 0} 字 · 缺节：${missing.length ? esc(missing.join('、')) : '无'}</span>`
          : '<span class="hint">尚未提交</span>'}</div>
        <div class="hint">报告正文与修订记录可在页面「完成报告」卡片查看与下载。</div>
      </div>
      <div class="form-row"><label>实现差异</label>
        <div class="hint">${meta.diff_summary
          ? `共 ${meta.diff_summary.total} 条 · 一致 ${meta.diff_summary.consistent} · 差异 ${meta.diff_summary.difference} · 未填写 ${meta.diff_summary.pending}${meta.diff_summary.source_changed ? ` · 源头修改 ${meta.diff_summary.source_changed}` : ''}`
          : '尚未登记'}</div>
      </div>
      <div class="notice">确认将同时定稿报告、写入更新说明，并把本轮条目置为完成。</div>
    </div>`,
    footer: `<button class="btn ghost" data-close>取消</button><button class="btn primary" id="cc-save" ${blocked ? 'disabled' : ''}>确认研发完成</button>`,
    onMount: (root) => {
      $('#cc-save', root).addEventListener('click', async () => {
        try {
          await api(`/api/iterations/${encodeURIComponent(it.iteration_no)}/confirm-completion`, { method: 'POST', body: {} });
          closeModal();
          toast('已确认研发完成，迭代进入待发布', 'success');
          await afterWrite();
        } catch (err) { errorToast(err); }
      });
    },
  });
}

function openSubmitReport(it, report) {
  report = report || {};
  const raw = it.completion && it.completion.report;
  const existing = typeof raw === 'string' ? { markdown: raw } : (raw || {});
  const note = existing.release_note_draft || (it.release_note && it.release_note.content) || {};
  const lines = (value) => (Array.isArray(value) ? value.join('\n') : '');
  const diffItems = report.items || [];
  const diffRows = diffItems.map((item) => {
    const current = item.diff || '';
    const sourceFields = (item.source_change_fields || []).map((field) => SOURCE_FIELD_LABELS[field] || field);
    return `<div class="diff-item" data-diff-item="${esc(item.item_no)}">
      <div class="diff-item-head">
        <span class="diff-item-title">${esc(item.title)}</span>
        <span class="mono hint">${esc(item.item_no)}</span>
        ${item.is_extra ? badge('临时加入', 'purple') : ''}
        ${item.source_changed ? badge(`源头修改：${sourceFields.join('、')}`, 'amber') : ''}
      </div>
      <div class="diff-item-controls">
        <select class="diff-select">
          <option value=""${current === '' ? ' selected' : ''} disabled>请选择</option>
          <option value="CONSISTENT"${current === 'CONSISTENT' ? ' selected' : ''}>一致</option>
          <option value="DIFF"${current === 'DIFF' ? ' selected' : ''}>差异</option>
        </select>
        <input class="diff-note" type="text" maxlength="1000" value="${esc(item.note || '')}"
          placeholder="选择差异时必填：最终实际实现方案与需求的差异原因"
          style="display:${current === 'DIFF' ? '' : 'none'}">
      </div>
    </div>`;
  }).join('');
  openModal({
    title: '提交完成报告',
    sub: `${it.iteration_no} · 草稿不改状态，确认由责任主理完成`,
    wide: true,
    body: `<div class="form">
      <div class="form-row"><label>完成报告（Markdown，固定六节骨架）<span class="req">*</span></label>
        <textarea id="cp-report" class="mono" style="min-height:340px"></textarea>
        <div class="form-help">确认前须六节齐全，缺节会导致责任主理无法确认。报告是内部文档，与下方更新说明分开。</div>
      </div>
      <div class="form-row"><label>实现差异（逐条）<span class="req">*</span><span class="hint">共 ${diffItems.length} 条</span></label>
        <div class="diff-list">${diffRows || '<div class="empty">迭代还没有条目</div>'}</div>
        <div class="form-help">「一致」表示按需求落地；需求方修改原文后按新内容实现也算一致。「差异」须写明最终实际实现方案与需求的差异原因，便于溯源比对。</div>
      </div>
      <div class="form-row"><label>更新说明 · 新增（每行一条）</label><textarea id="cp-add"></textarea></div>
      <div class="form-row"><label>更新说明 · 修复（每行一条）</label><textarea id="cp-fix"></textarea></div>
      <div class="form-row"><label>更新说明 · 调整（每行一条）</label><textarea id="cp-adjust"></textarea></div>
      <div class="form-row"><label>记忆评估（必填）<span class="req">*</span></label>
        <select id="cp-mem-decision">
          <option value="" selected disabled>请选择</option>
          <option value="UPDATED">UPDATED · 本轮新增或更新了记忆</option>
          <option value="SKIPPED">SKIPPED · 本轮无需更新记忆</option>
        </select>
        <input id="cp-mem-nos" type="text" placeholder="UPDATED 时必填：本轮新增/更新的记忆编号，逗号分隔" style="display:none">
        <textarea id="cp-mem-reason" rows="2" placeholder="SKIPPED 时必填：本轮为何没有产生新记忆" style="display:none"></textarea>
        <div class="form-help">记忆评估是提交完成报告的必要环节：UPDATED 须列出本轮记忆编号；SKIPPED 须写明无需更新的理由。缺少评估会被拒绝，报告不会保存。</div>
      </div>
      <div class="notice">保存后仅生成草稿，迭代状态不变；责任主理确认时报告定稿、更新说明一并生效。重复提交会覆盖上一版草稿；新增条目后须重新提交本报告。</div>
    </div>`,
    footer: '<button class="btn ghost" data-close>取消</button><button class="btn primary" id="cp-save">保存报告草稿</button>',
    onMount: (root) => {
      $('#cp-report', root).value = existing.markdown || REPORT_SKELETON;
      $('#cp-add', root).value = lines(note.add);
      $('#cp-fix', root).value = lines(note.fix);
      $('#cp-adjust', root).value = lines(note.adjust);
      const memDecision = $('#cp-mem-decision', root);
      const memNos = $('#cp-mem-nos', root);
      const memReason = $('#cp-mem-reason', root);
      memDecision.addEventListener('change', () => {
        memNos.style.display = memDecision.value === 'UPDATED' ? '' : 'none';
        memReason.style.display = memDecision.value === 'SKIPPED' ? '' : 'none';
      });
      $$('.diff-item', root).forEach((row) => {
        const select = $('.diff-select', row);
        const noteInput = $('.diff-note', row);
        select.addEventListener('change', () => {
          noteInput.style.display = select.value === 'DIFF' ? '' : 'none';
        });
      });
      $('#cp-save', root).addEventListener('click', async () => {
        const markdown = $('#cp-report', root).value.trim();
        if (!markdown) return toast('请填写完成报告', 'error');
        const itemsDiff = $$('.diff-item', root).map((row) => ({
          item_no: row.dataset.diffItem,
          diff: $('.diff-select', row).value,
          note: $('.diff-note', row).value.trim(),
        }));
        const missingSelect = itemsDiff.find((item) => !item.diff);
        if (missingSelect) return toast(`请为条目 ${missingSelect.item_no} 选择实现差异`, 'error');
        const missingNote = itemsDiff.find((item) => item.diff === 'DIFF' && !item.note);
        if (missingNote) return toast(`条目 ${missingNote.item_no} 选择差异须填写差异说明`, 'error');
        const splitLines = (id) => $(id, root).value.split('\n').map((s) => s.trim()).filter(Boolean);
        const noteAdd = splitLines('#cp-add');
        const noteFix = splitLines('#cp-fix');
        const noteAdjust = splitLines('#cp-adjust');
        if (!noteAdd.length && !noteFix.length && !noteAdjust.length) {
          return toast('更新说明不能为空：请在新增/修复/调整中至少填写一条', 'error');
        }
        const decision = memDecision.value;
        if (!decision) return toast('请填写记忆评估结论', 'error');
        const reviewMemoryNos = memNos.value.split(/[,，\s]+/).map((s) => s.trim()).filter(Boolean);
        const reviewReason = memReason.value.trim();
        if (decision === 'UPDATED' && !reviewMemoryNos.length) return toast('选择 UPDATED 须填写本轮记忆编号', 'error');
        if (decision === 'SKIPPED' && !reviewReason) return toast('选择 SKIPPED 须填写无需更新的理由', 'error');
        try {
          const result = await api(`/api/iterations/${encodeURIComponent(it.iteration_no)}/submit-report`, {
            method: 'POST',
            body: {
              completion_report: { markdown },
              items_diff: itemsDiff,
              memory_review: {
                decision,
                memory_nos: reviewMemoryNos,
                reason: reviewReason,
              },
              release_note: {
                add: noteAdd, fix: noteFix, adjust: noteAdjust,
              },
            },
          });
          closeModal();
          const missing = (result.report_meta && result.report_meta.missing_sections) || [];
          toast(missing.length ? `草稿已保存，仍缺少小节：${missing.join('、')}` : '草稿已保存，等待责任主理确认', 'success');
          await afterWrite();
        } catch (err) { errorToast(err); }
      });
    },
  });
}

async function releaseIteration(it) {
  const note = (it.release_note && it.release_note.content) || {};
  const noteVersion = (it.release_note && it.release_note.version_no) || 0;
  const lines = (values) => (values || []).join('\n');
  openModal({
    title: '发布迭代',
    sub: `${it.iteration_no} · 确认更新说明后发布，发布后迭代闭环`,
    wide: true,
    body: `<div class="form">
      <div class="form-row"><label>发布版本号<span class="req">*</span></label>
        <input type="text" id="rel-version" placeholder="例如 1.13.1 或 2026.12.08" autocomplete="off">
      </div>
      <div class="hint">版本号只作为记录字段，不限制格式（仅裁剪首尾空白、非空、不超过 100 字符）；同一项目内不可重复；发布后普通编辑不可修改，确需修正或补录历史空值，由项目负责人在详情使用「修正发布版本」。</div>
      <div class="form-row"><label>更新说明 · 新增（每行一条）</label><textarea id="rel-add">${esc(lines(note.add))}</textarea></div>
      <div class="form-row"><label>更新说明 · 修复（每行一条）</label><textarea id="rel-fix">${esc(lines(note.fix))}</textarea></div>
      <div class="form-row"><label>更新说明 · 调整（每行一条）</label><textarea id="rel-adjust">${esc(lines(note.adjust))}</textarea></div>
      <div class="notice">以上为当前更新说明（v${noteVersion}），可直接修改；发布后以这里确认的内容为正式更新说明，新增/修复/调整至少填写一条。</div>
    </div>`,
    footer: '<button class="btn ghost" data-close>取消</button><button class="btn primary" id="rel-save">确认发布</button>',
    onMount: (root) => {
      const input = $('#rel-version', root);
      input.focus();
      const splitLines = (selector) => $(selector, root).value.split('\n').map((s) => s.trim()).filter(Boolean);
      $('#rel-save', root).addEventListener('click', async () => {
        const version = input.value.trim();
        if (!version) return toast('请填写发布版本号', 'error');
        if (version.length > 100) return toast('发布版本号不能超过 100 字符', 'error');
        const relNote = { add: splitLines('#rel-add'), fix: splitLines('#rel-fix'), adjust: splitLines('#rel-adjust') };
        if (!relNote.add.length && !relNote.fix.length && !relNote.adjust.length) {
          return toast('更新说明不能为空：请在新增/修复/调整中至少填写一条', 'error');
        }
        try {
          await api(`/api/iterations/${encodeURIComponent(it.iteration_no)}/release`, {
            method: 'POST',
            body: { release_version: version, release_note: relNote, expected_version_no: noteVersion },
          });
          closeModal();
          toast(`迭代已发布（版本 ${version}）`, 'success');
          await afterWrite();
        } catch (err) { errorToast(err); }
      });
    },
  });
}

function openFixReleaseVersion(it) {
  const current = String(it.release_version || '').trim();
  openModal({
    title: '修正发布版本号',
    sub: `${it.iteration_no} · 仅项目负责人可修正；版本号校验同发布（非空、上限 100 字符、同项目唯一）`,
    body: `<div class="form">
      <div class="form-row"><label>当前版本号</label><input type="text" value="${esc(current || '（版本号未记录）')}" disabled></div>
      <div class="form-row"><label>新版本号<span class="req">*</span></label>
        <input type="text" id="rv-version" placeholder="例如 1.13.1 或 2026.12.08" autocomplete="off">
      </div>
      <div class="form-row"><label>修正原因<span class="req">*</span></label>
        <textarea id="rv-reason" placeholder="说明为什么需要修正或补录发布版本号"></textarea>
      </div>
      <div class="notice">仅修正发布版本号，不改变发布时间与原发布记录；原值、新值、操作者、时间、授权方式与原因全部留痕，并追加到迭代时间线。</div>
    </div>`,
    footer: '<button class="btn ghost" data-close>取消</button><button class="btn primary" id="rv-save">确认修正</button>',
    onMount: (root) => {
      $('#rv-save', root).addEventListener('click', async () => {
        const version = $('#rv-version', root).value.trim();
        const reason = $('#rv-reason', root).value.trim();
        if (!version) return toast('请填写新版本号', 'error');
        if (version.length > 100) return toast('发布版本号不能超过 100 字符', 'error');
        if (!reason) return toast('请填写修正原因', 'error');
        try {
          await api(`/api/iterations/${encodeURIComponent(it.iteration_no)}/release-version`, {
            method: 'POST', body: { release_version: version, reason },
          });
          closeModal();
          toast(`发布版本号已修正为 ${version}`, 'success');
          await afterWrite();
        } catch (err) { errorToast(err); }
      });
    },
  });
}

function openReviseReleaseNote(it) {
  const note = (it.release_note && it.release_note.content) || {};
  const versionNo = (it.release_note && it.release_note.version_no) || 0;
  const lines = (values) => (values || []).join('\n');
  openModal({
    title: '订正更新说明',
    sub: `${it.iteration_no} · 已发布迭代可直接订正，不重置、不重新发布`,
    wide: true,
    body: `<div class="form">
      <div class="form-row"><label>当前版本</label><input type="text" value="v${versionNo}" disabled></div>
      <div class="form-row"><label>更新说明 · 新增（每行一条）</label><textarea id="rn-add">${esc(lines(note.add))}</textarea></div>
      <div class="form-row"><label>更新说明 · 修复（每行一条）</label><textarea id="rn-fix">${esc(lines(note.fix))}</textarea></div>
      <div class="form-row"><label>更新说明 · 调整（每行一条）</label><textarea id="rn-adjust">${esc(lines(note.adjust))}</textarea></div>
      <div class="form-row"><label>订正原因<span class="req">*</span></label>
        <textarea id="rn-reason" placeholder="说明为什么需要订正更新说明"></textarea>
      </div>
      <div class="notice">订正后生成新版本并标记为已采用，旧版本保留在版本历史；新增/修复/调整至少填写一条。</div>
    </div>`,
    footer: '<button class="btn ghost" data-close>取消</button><button class="btn primary" id="rn-save">确认订正</button>',
    onMount: (root) => {
      const splitLines = (selector) => $(selector, root).value.split('\n').map((s) => s.trim()).filter(Boolean);
      $('#rn-save', root).addEventListener('click', async () => {
        const reason = $('#rn-reason', root).value.trim();
        const relNote = { add: splitLines('#rn-add'), fix: splitLines('#rn-fix'), adjust: splitLines('#rn-adjust') };
        if (!relNote.add.length && !relNote.fix.length && !relNote.adjust.length) {
          return toast('更新说明不能为空：请在新增/修复/调整中至少填写一条', 'error');
        }
        if (!reason) return toast('请填写订正原因', 'error');
        try {
          await api(`/api/iterations/${encodeURIComponent(it.iteration_no)}/release-note`, {
            method: 'POST',
            body: { release_note: relNote, reason, expected_version_no: versionNo },
          });
          closeModal();
          toast('更新说明已订正', 'success');
          await afterWrite();
        } catch (err) { errorToast(err); }
      });
    },
  });
}

function openAbort(it) {
  openModal({
    title: '中止迭代',
    sub: `${it.iteration_no} · 条目将回退到待处理`,
    body: `<div class="form"><div class="form-row"><label>中止原因<span class="req">*</span></label><textarea id="ab-reason" placeholder="说明为什么本轮迭代不继续"></textarea></div><div class="notice warn">中止后迭代闭环并让出执行名额，已完成的条目不回退。</div></div>`,
    footer: '<button class="btn ghost" data-close>取消</button><button class="btn danger" id="ab-save">确认中止</button>',
    onMount: (root) => {
      $('#ab-save', root).addEventListener('click', async () => {
        const reason = $('#ab-reason', root).value.trim();
        if (!reason) return toast('请填写中止原因', 'error');
        try {
          await api(`/api/iterations/${encodeURIComponent(it.iteration_no)}/abort`, { method: 'POST', body: { reason } });
          closeModal();
          toast('迭代已中止', 'success');
          await afterWrite();
        } catch (err) { errorToast(err); }
      });
    },
  });
}

async function openReassign(it) {
  let members = [];
  try {
    members = await api(`/api/projects/${encodeURIComponent(state.projectKey)}/members`);
  } catch (err) { return errorToast(err); }
  const humans = members.filter((m) => m.kind === 'human' && m.active && (m.roles || []).includes('executor'));
  const agents = members.filter((m) => m.kind === 'agent' && m.active);
  if (!humans.length) return toast('没有可担任责任主理的自然人（需持有执行角色）', 'error');
  const executorOptions = (humanId) => {
    const self = humans.find((m) => m.member_id === humanId);
    const owned = agents.filter((a) => a.owner_member_id === humanId);
    return [self, ...owned].filter(Boolean)
      .map((m) => `<option value="${m.member_id}">${esc(m.name)}${m.kind === 'agent' ? '（Agent）' : '（本人）'}</option>`).join('');
  };
  openModal({
    title: '更换执行主理',
    sub: `${it.iteration_no} · 保留状态、阶段、进展、条目与完成资料`,
    body: `<form class="form" id="ra-form">
      <div class="form-row"><label>新责任主理（自然人）<span class="req">*</span></label>
        <select id="ra-responsible">${humans.map((m) => `<option value="${m.member_id}">${esc(m.name)}</option>`).join('')}</select></div>
      <div class="form-row"><label>实际执行者</label><select id="ra-executor">${executorOptions(humans[0].member_id)}</select>
        <div class="hint">只能是责任主理本人或其名下 Agent。</div></div>
      <div class="form-row"><label>备注（可选）</label><input type="text" id="ra-reason" placeholder="原因仅作备注，不影响状态"></div>
      <div class="form-error" id="ra-error" style="display:none"></div>
    </form>`,
    footer: '<button class="btn ghost" data-close>取消</button><button class="btn primary" id="ra-save">确认更换</button>',
    onMount: (root) => {
      $('#ra-responsible', root).addEventListener('change', (event) => {
        $('#ra-executor', root).innerHTML = executorOptions(Number(event.target.value));
      });
      $('#ra-save', root).addEventListener('click', async () => {
        const errorBox = $('#ra-error', root);
        errorBox.style.display = 'none';
        try {
          await api(`/api/iterations/${encodeURIComponent(it.iteration_no)}/reassign`, {
            method: 'POST',
            body: {
              responsible_member_id: Number($('#ra-responsible', root).value),
              executor_member_id: Number($('#ra-executor', root).value),
              reason: $('#ra-reason', root).value.trim(),
            },
          });
          closeModal();
          toast('执行主理已更换', 'success');
          await afterWrite();
        } catch (err) {
          errorBox.textContent = err.message;
          errorBox.style.display = 'block';
        }
      });
    },
  });
}

function openReset(it) {
  openModal({
    title: '重置迭代',
    sub: `${it.iteration_no} · 回到已通过待执行`,
    body: `<div class="form"><div class="form-row"><label>备注（可选）</label><input type="text" id="rs-reason" placeholder="原因仅作备注"></div>
      <div class="notice warn">重置会清空责任主理、实际执行者、阶段、进展与完成资料（含报告与更新说明），条目统一回到已排期并仍归属本迭代；已发布或已中止的迭代不可重置。</div></div>`,
    footer: '<button class="btn ghost" data-close>取消</button><button class="btn danger" id="rs-save">确认重置</button>',
    onMount: (root) => {
      $('#rs-save', root).addEventListener('click', async () => {
        try {
          await api(`/api/iterations/${encodeURIComponent(it.iteration_no)}/reset`, {
            method: 'POST', body: { reason: $('#rs-reason', root).value.trim() },
          });
          closeModal();
          toast('迭代已重置为待执行', 'success');
          await afterWrite();
        } catch (err) { errorToast(err); }
      });
    },
  });
}

/* ============================== 迭代反馈页 ============================== */

async function viewIterationFeedback(iterationNo) {
  const it = await api(`/api/iterations/${encodeURIComponent(iterationNo)}`);
  setPage('迭代反馈', `${it.iteration_no} · 成员在迭代内登记 BUG 或需求变更`);
  const extras = (it.items || []).filter((item) => item.is_extra);
  const pool = it.unassigned_pool || [];
  const openBase = it.status === 'IN_EXECUTION' && !(it.completion && it.completion.confirmed_at);
  const open = openBase && !isReadOnly();
  $('#view').innerHTML = `
    <div class="card">
      <div class="card-head"><div><div class="card-title">${esc(it.iteration_no)} · 迭代条目登记</div><div class="card-sub">池内创建后加入本轮；池中已有条目可直接加入，避免重复登记</div></div><a class="btn sm ghost" href="#/iterations/${encodeURIComponent(it.iteration_no)}">返回迭代</a></div>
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
          <div class="btn-row"><button class="btn primary" type="submit">创建并加入本轮</button></div>
        </form>` : `<div class="notice warn">${isReadOnly() ? '项目成员无功能角色，仅可查看，不能登记条目；反馈仍可提交。' : (it.availability || []).length ? '执行主理当前不可用（不改变迭代状态）；失去执行角色时新增条目会被拒绝，如需新增请先更换主理或恢复成员。' : '迭代不在执行中或已完成研发确认，不能新增条目。'}</div>`}
      </div>
    </div>
    ${open && pool.length ? `<div class="card section-gap">
      <div class="card-head"><div><div class="card-title">从池内加入已有条目</div><div class="card-sub">只列出待处理且不属于其他迭代的条目；加入后记为临时加入</div></div></div>
      <div class="card-body">
        <div style="max-height:300px;overflow:auto;border:1px solid var(--line);border-radius:10px">
          ${pool.map((item) => `<label class="check" style="padding:9px 12px;border-bottom:1px solid var(--line);align-items:flex-start;cursor:pointer">
            <input type="checkbox" class="if-pool-item" value="${esc(item.item_no)}" style="margin-top:3px">
            <span style="flex:1;min-width:0">
              <span style="display:flex;gap:6px;align-items:center;flex-wrap:wrap">${typeBadge(item)} ${badge(`${item.quadrant} · ${item.priority}`, item.quadrant === 'Q1' ? 'red' : 'gray')} <strong style="font-weight:600">${esc(item.title)}</strong></span>
              <span class="hint" style="display:block">${esc(item.item_no)} · ${esc(item.domain || '未定功能域')}</span>
            </span>
          </label>`).join('')}
        </div>
        <div class="btn-row" style="margin-top:10px"><button class="btn primary" id="if-pool-join">加入本轮</button></div>
      </div>
    </div>` : ''}
    <div class="card section-gap">
      <div class="card-head"><div><div class="card-title">临时加入</div><div class="card-sub">执行中加入的条目，用于复盘插队情况</div></div></div>
      <div class="table-wrap"><table>
        <thead><tr><th>条目</th><th>类型</th><th>状态</th><th>实现差异</th><th>来源</th><th>加入时间</th><th></th></tr></thead>
        <tbody>${extras.length ? extras.map((item) => `
          <tr>
            <td><div class="cell-title">${esc(item.title)}</div><div class="cell-sub mono">${esc(item.item_no)}</div></td>
            <td>${typeBadge(item)}</td>
            <td>${itemBadge(item)}</td>
            <td>${implDiffBadge(item)}</td>
            <td>${esc(item.source_label)}</td>
            <td class="nowrap">${fmtTime(item.added_at)}</td>
            <td class="nowrap"><button class="btn sm ghost" data-open-item="${esc(item.item_no)}">详情</button>${open ? `<button class="btn sm ghost" data-remove-item="${esc(item.item_no)}">移出</button>` : ''}</td>
          </tr>`).join('') : `<tr><td colspan="7">${empty('还没有临时加入条目', '')}</td></tr>`}</tbody>
      </table></div>
    </div>`;

  $$('[data-open-item]').forEach((el) => el.addEventListener('click', () => openItem(el.dataset.openItem)));
  $$('[data-remove-item]').forEach((el) => el.addEventListener('click', () => removeIterationItem(it.iteration_no, el.dataset.removeItem, Boolean(it.has_report))));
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
      toast(`已创建 ${item.item_no} 并加入本轮，请重新提交完成报告`, 'success');
      await afterWrite();
    } catch (err) { errorToast(err); }
  });
  const poolJoin = $('#if-pool-join');
  if (poolJoin) poolJoin.addEventListener('click', async () => {
    const itemNos = $$('.if-pool-item:checked').map((box) => box.value);
    if (!itemNos.length) return toast('至少选择 1 条条目', 'error');
    try {
      await api(`/api/iterations/${encodeURIComponent(it.iteration_no)}/items/add`, {
        method: 'POST', body: { item_nos: itemNos },
      });
      toast('已加入本轮，请重新提交完成报告', 'success');
      await afterWrite();
    } catch (err) { errorToast(err); }
  });
}

/* ============================== 项目记忆与进度概览 ============================== */

const MEMORY_KIND_CLASS = { constraint: 'red', rule: 'blue', lesson: 'amber', context: 'gray' };
const MEMORY_STATUS_CLASS = { pending: 'amber', active: 'green', superseded: 'gray', rejected: 'red' };
const memoryFilter = { kind: '', status: '', page: 1, size: 20 };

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
    ${cur && (cur.availability || []).length ? `<div class="notice warn" style="border-left:4px solid var(--warn,#b45309);margin-bottom:12px">
      <strong>执行主理不可用（仅提示）</strong>：${esc((cur.availability || []).map((w) => `${w.name}：${w.reason}`).join('；'))}。可在迭代详情中更换主理、重置或中止。
    </div>` : ''}
    <dl class="kv">
      <dt>进行中迭代</dt><dd>${cur ? `${esc(cur.iteration_no)} · ${esc(cur.status_label)}${cur.stage_label ? ` · ${esc(cur.stage_label)}` : ''}` : '<span class="hint">无活跃迭代</span>'}</dd>
      <dt>执行主理</dt><dd>${cur && cur.executor_name ? `${esc(cur.executor_name)}${cur.executor_owner_name ? `<span class="hint">（负责人 ${esc(cur.executor_owner_name)}）</span>` : ''}` : '—'}</dd>
      <dt>池内积压</dt><dd>${snapshot.backlog_count == null ? '—' : `${snapshot.backlog_count} 条待处理`}</dd>
      <dt>活跃迭代</dt><dd>${snapshot.open_iteration_count == null ? '—' : `${snapshot.open_iteration_count} 个`}</dd>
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

const MEMORY_TABS = [
  { key: 'entries', label: '记忆条目' },
  { key: 'overview', label: '项目概览' },
  { key: 'intro', label: '项目介绍' },
];

/* 项目记忆：记忆条目 / 项目概览 / 项目介绍 三个子 tab（0090）。
   按 tab 按需取数：仅进入项目概览才请求 progress-overview（会重算并写快照），
   记忆筛选与翻页只重取记忆列表，不再触发概览重算。归档项目下所有写入口隐藏（0091/0092）。 */
async function viewMemory(tab = 'entries') {
  const allowed = MEMORY_TABS.map((item) => item.key);
  if (!ensureSubtab('memory', tab, allowed, 'entries')) return;
  const active = allowed.includes(tab) ? tab : 'entries';
  setPage('项目记忆', '记忆条目、项目概览与项目介绍分区查看');
  const key = encodeURIComponent(state.projectKey);
  const query = [`page=${memoryFilter.page}`, `page_size=${memoryFilter.size}`];
  if (memoryFilter.kind) query.push(`kind=${encodeURIComponent(memoryFilter.kind)}`);
  if (memoryFilter.status) query.push(`status=${encodeURIComponent(memoryFilter.status)}`);
  const data = active === 'entries' ? await api(`/api/projects/${key}/memories?${query.join('&')}`) : null;
  const overview = active === 'overview' ? await api(`/api/projects/${key}/progress-overview`) : null;
  const intro = active === 'intro' ? await api(`/api/projects/${key}/intro`) : null;
  const counts = (data && data.counts) || {};
  const manual = (overview && overview.manual) || {};
  const snapshot = (overview && overview.snapshot) || {};
  const memoryCounts = (overview && (overview.memory_counts || snapshot.memory_counts)) || {};
  const canWrite = !isArchived() && !isReadOnly();
  // 归档项目下所有写入口（含「维护概览」）隐藏，与后端 PROJECT_ARCHIVED 拒绝口径一致。
  const canManage = !isArchived() && !isReadOnly() && isAdmin();
  const canEditIntro = !isArchived() && !isReadOnly() && hasRole('requirement_admin');
  // 待确认记忆可由项目负责人或提案 Agent 的所属自然人本人确认；归档项目下不可确认。
  const canConfirmMemory = (m) => !isArchived() && m.status === 'pending'
    && (canManage || Boolean(m.owner && state.me && m.owner.member_id === state.me.member_id));
  const kinds = [['', '全部类型'], ['constraint', '约束'], ['rule', '规则'], ['lesson', '教训'], ['context', '背景']];
  const statuses = [['', '全部状态'], ['pending', '待确认'], ['active', '生效中'], ['superseded', '已被取代'], ['rejected', '已驳回']];
  const readOnlyNotice = isArchived()
    ? '<div class="notice section-gap">项目已归档：项目记忆为只读，新建、确认/驳回、维护概览与编辑介绍均已关闭。</div>'
    : '';

  let body = '';
  if (active === 'entries') {
    body = `
    <div class="card">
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
          <div class="hint">项目介绍当前版与历史版本不计入此列表与计数；接取迭代时最多下发 50 条生效记忆</div>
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
            <td>${memoryAuthor(m)}<div class="cell-sub">${esc(m.submit_channel_label || '历史数据（通道未知）')} · ${esc(m.subject_type_label || '历史数据（通道未知）')}${m.subject_owner ? ` · ${esc(m.subject_owner.name)}` : ''}</div></td>
            <td class="nowrap">${memoryStatusBadge(m)}${m.confirmed_by ? `<div class="cell-sub">${esc(m.confirmed_by.name)}${m.is_agent_proxy ? '（Agent 代确认）' : ''}</div>` : ''}${m.is_agent_proxy && m.confirm_note ? `<div class="cell-sub">确认表述：${esc(m.confirm_note)}</div>` : ''}</td>
            <td class="nowrap">${fmtTime(m.updated_at)}</td>
            <td class="nowrap">${canConfirmMemory(m) ? `<button class="btn sm ghost" data-memory-confirm="${esc(m.memory_no)}">确认</button><button class="btn sm ghost" data-memory-reject="${esc(m.memory_no)}">驳回</button>` : ''}</td>
          </tr>`).join('') : `<tr><td colspan="7">${empty('还没有匹配的记忆', '教训与背景提交即生效；约束与规则需负责人确认。')}</td></tr>`}</tbody>
      </table></div>
      ${pagerHtml('memories', data)}
    </div>`;
  } else if (active === 'overview') {
    body = `
    <div class="split">
      <div class="card">
        <div class="card-head">
          <div><div class="card-title">项目进度概览</div><div class="card-sub">自动派生部分随迭代发布刷新；人工字段仅三项</div></div>
          <div class="btn-row">
            <button class="btn sm ghost" id="overview-refresh">刷新快照</button>
            ${canManage ? '<button class="btn sm" id="overview-edit">维护概览</button>' : ''}
          </div>
        </div>
        <div class="card-body" style="padding-top:6px">
          ${overviewManualHtml(manual)}
        </div>
      </div>
      <div class="card">
        <div class="card-head"><div><div class="card-title">自动派生快照</div><div class="card-sub">随记忆一同下发给 Agent，进入本 tab 或手动刷新时重新读取</div></div></div>
        <div class="card-body">
          ${overviewSnapshotHtml(snapshot)}
          <div class="cell-sub" style="margin-top:10px;border-top:1px solid var(--line);padding-top:8px">
            记忆计数（已排除项目介绍当前版与全部历史版本）：生效 ${memoryCounts.active || 0} · 待确认 ${memoryCounts.pending || 0} · 已被取代 ${memoryCounts.superseded || 0} · 已驳回 ${memoryCounts.rejected || 0}
          </div>
        </div>
      </div>
    </div>`;
  } else {
    body = `
    <div class="card">
      <div class="card-head">
        <div><div class="card-title">项目介绍</div><div class="card-sub">覆盖项目背景、用途与主要功能、技术栈、关键约定与边界；新 Agent 可通过 C6 GET_INTRO 获取</div></div>
        ${canEditIntro ? '<button class="btn sm" id="intro-edit">编辑介绍</button>' : ''}
      </div>
      <div class="card-body">
        ${intro.intro
          ? `<div style="white-space:pre-wrap;line-height:1.7">${esc(intro.intro.content)}</div>
             <div class="cell-sub" style="margin-top:6px">最近更新：${esc((intro.intro.author && intro.intro.author.name) || '—')} · ${fmtTime(intro.intro.updated_at)}${(intro.history || []).length > 1 ? ` · 历史 ${intro.history.length} 个版本` : ''}</div>`
          : empty('尚未填写项目介绍', '负责人或需求管理员可补充，新 Agent 接入时会优先读取。')}
        ${(intro.history || []).length > 1 ? `<details class="config-details" style="margin-top:8px"><summary>查看历史版本（${intro.history.length}）</summary>
          ${intro.history.map((v) => `<div style="padding:8px 0;border-top:1px solid var(--line)"><div class="cell-sub">${esc(v.memory_no)} · ${esc(v.status_label)} · ${fmtTime(v.updated_at)}</div><div style="white-space:pre-wrap">${esc(v.content)}</div></div>`).join('')}
        </details>` : ''}
      </div>
    </div>`;
  }

  $('#view').innerHTML = `${subtabsHtml(MEMORY_TABS, active, { ariaLabel: '项目记忆子页面' })}${readOnlyNotice}${body}`;
  bindSubtabs('memory', MEMORY_TABS, active);

  if (active === 'entries') {
    bindPager('memories', data, (page) => {
      memoryFilter.page = page;
      viewMemory('entries').catch((err) => errorToast(err));
    });
    $('#memory-kind').addEventListener('change', (event) => {
      memoryFilter.kind = event.target.value;
      memoryFilter.page = 1;
      viewMemory('entries').catch((err) => errorToast(err));
    });
    $('#memory-status').addEventListener('change', (event) => {
      memoryFilter.status = event.target.value;
      memoryFilter.page = 1;
      viewMemory('entries').catch((err) => errorToast(err));
    });
    const newBtn = $('#memory-new');
    if (newBtn) newBtn.addEventListener('click', () => openMemoryModal());
    $$('[data-memory-confirm]').forEach((el) => el.addEventListener('click', () => confirmMemory(el.dataset.memoryConfirm)));
    $$('[data-memory-reject]').forEach((el) => el.addEventListener('click', () => openRejectMemory(el.dataset.memoryReject)));
  } else if (active === 'overview') {
    const refreshBtn = $('#overview-refresh');
    if (refreshBtn) refreshBtn.addEventListener('click', () => viewMemory('overview').catch((err) => errorToast(err)));
    const editBtn = $('#overview-edit');
    if (editBtn) editBtn.addEventListener('click', () => openOverviewModal(manual));
  } else {
    const introBtn = $('#intro-edit');
    if (introBtn) introBtn.addEventListener('click', () => openIntroModal(intro.intro));
  }
}

function openIntroModal(current) {
  openModal({
    title: '编辑项目介绍',
    sub: '建议覆盖项目背景、用途与主要功能、技术栈、关键约定与边界；保存后保留历史版本',
    wide: true,
    body: `<div class="form">
      <div class="form-row"><label>项目介绍<span class="req">*</span></label>
        <textarea id="intro-text" class="mono" style="min-height:260px" maxlength="4000" placeholder="项目背景：…&#10;用途与主要功能：…&#10;技术栈：…&#10;关键约定与边界：…">${esc((current && current.content) || '')}</textarea>
        <div class="form-help">最多 4000 字；变更写入审计并保留历史版本，新 Agent 接入时通过 C6 GET_INTRO 读取。</div>
      </div>
      <div class="form-row"><label>变更说明（可选）</label><input id="intro-note" type="text" placeholder="例如：补充技术栈与边界约定"></div>
      <div class="form-error" id="intro-error" style="display:none"></div>
    </div>`,
    footer: '<button class="btn ghost" data-close>取消</button><button class="btn primary" id="intro-save">保存介绍</button>',
    onMount: (root) => {
      $('#intro-save', root).addEventListener('click', async () => {
        const content = $('#intro-text', root).value.trim();
        const note = $('#intro-note', root).value.trim();
        const errorBox = $('#intro-error', root);
        errorBox.style.display = 'none';
        if (!content) return toast('项目介绍正文不能为空', 'error');
        try {
          await api(`/api/projects/${encodeURIComponent(state.projectKey)}/intro`, {
            method: 'PUT', body: { content, note },
          });
          closeModal();
          toast('项目介绍已保存，并保留历史版本', 'success');
          await afterWrite();
        } catch (err) {
          errorBox.textContent = err.message;
          errorBox.style.display = 'block';
        }
      });
    },
  });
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
          await afterWrite();
          await loadMemoryBadge();
        } catch (err) { errorToast(err); }
      });
    },
  });
}

async function confirmMemory(memoryNo) {
  try {
    await api(`/api/memories/${encodeURIComponent(memoryNo)}/confirm`, { method: 'POST' });
    toast('记忆已确认生效', 'success');
    await afterWrite();
    await loadMemoryBadge();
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
          await afterWrite();
          await loadMemoryBadge();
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
      <div class="notice">自动派生部分（进行中迭代、最近三次发布、积压与活跃迭代数量）由系统维护，无需填写。</div>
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
          await afterWrite();
        } catch (err) { errorToast(err); }
      });
    },
  });
}

/* ============================== Agent 接入 ============================== */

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

const MANUAL_TABS = [
  { key: 'onboarding', label: '接入教程' },
  { key: 'usage', label: '使用教程' },
  { key: 'commands', label: '命令清单' },
  { key: 'troubleshooting', label: '故障排除' },
];

/* 操作手册：接入教程 → 使用教程 → 命令清单 → 故障排除 四个子 tab（0083）。
   接入教程为独立 tab、内容完整可访问，不折叠进使用教程；命令清单固定在使用教程与故障排除之间。
   共用 0089 的左上角子 tab 样式与交互；旧 #/commands 与旧锚点由路由重定向到命令清单 tab。 */
async function viewManual(tab = 'usage', anchor = '') {
  const allowed = MANUAL_TABS.map((item) => item.key);
  if (!ensureSubtab('manual', tab, allowed, 'usage')) return;
  const active = allowed.includes(tab) ? tab : 'usage';
  const data = await api('/api/agent-guide');
  const pages = data.pages || [];
  const local = data.local || {};
  const remote = data.remote || {};
  const usagePage = pages.find((page) => page.id === 'usage');
  const onboardingPage = pages.find((page) => page.id === 'onboarding');
  const troublePage = pages.find((page) => page.id === 'troubleshooting');
  const commandsPage = data.commands;
  const current = active === 'onboarding'
    ? onboardingPage
    : active === 'usage' ? usagePage : active === 'commands' ? commandsPage : troublePage;
  const pageTitle = active === 'troubleshooting' ? '故障排除' : (current && current.title) || '';
  setPage('操作手册', '接入教程、使用教程、命令清单与故障排除');
  if (!current || !String(current.markdown || '').trim()) {
    $('#view').innerHTML = `${subtabsHtml(MANUAL_TABS, active, { ariaLabel: '操作手册子页面' })}
      <div class="card"><div class="card-body">${empty('文档缺失', '请检查 docs 目录下的 Agent 文档。')}</div></div>`;
    bindSubtabs('manual', MANUAL_TABS, active);
    return;
  }
  const subtitle = active === 'commands'
    ? `只读 · C1–C20 命令速查 · 文档版本 v${esc(data.doc_version || '—')}`
    : `${esc(current.subtitle || '')} · 文档版本 v${esc(data.doc_version || '—')}`;
  // 接入教程作为独立 tab：保留下载入口与分步引导，不复用使用教程的折叠块。
  const onboardingDownloads = active === 'onboarding'
    ? `<div class="btn-row" style="margin-bottom:14px">
         <a class="btn sm primary" href="${esc(remote.template_path || data.mcp_template_path)}">下载远程模板</a>
         <a class="btn sm" href="${esc(local.package_path || '')}">下载本地包</a>
         <a class="btn sm" href="${esc(local.server_download_path || '')}">下载 server.py</a>
       </div>` : '';
  const bodyHtml = active === 'onboarding' ? '<div id="manual-onboarding"></div>' : '<div class="md" id="manual-md"></div>';
  $('#view').innerHTML = `
    ${subtabsHtml(MANUAL_TABS, active, { ariaLabel: '操作手册子页面' })}
    <div class="card">
      <div class="card-head">
        <div><div class="card-title">${esc(pageTitle)}</div><div class="card-sub">${subtitle}</div></div>
        <div class="btn-row">
          <button class="btn sm" id="manual-copy">复制 Markdown</button>
          <a class="btn sm" href="${esc(current.download_path)}">下载 .md</a>
        </div>
      </div>
      <div class="card-body">
        ${onboardingDownloads}
        ${bodyHtml}
      </div>
    </div>`;
  bindSubtabs('manual', MANUAL_TABS, active);
  if (active === 'onboarding') {
    const holder = $('#manual-onboarding');
    const rendered = renderOnboardingGuide(current.markdown || '');
    holder.innerHTML = rendered.html;
    if (rendered.bind) rendered.bind(document);
  } else {
    const body = $('#manual-md');
    body.innerHTML = renderMarkdown(current.markdown);
    const headings = $$('h1, h2, h3', body);
    if (active === 'commands') {
      headings.forEach((heading) => {
        const text = heading.textContent.trim();
        heading.id = `cmd-${text}`;
        if (!/^H[23]$/.test(heading.tagName)) return;
        // 空章节：标题后到下一个标题之间没有任何内容时，显示「暂无命令」而不是空表格/孤立标题。
        let node = heading.nextElementSibling;
        let hasContent = false;
        while (node && !/^H[123]$/.test(node.tagName)) {
          if (node.textContent.trim() || node.querySelector('table, li, code')) hasContent = true;
          node = node.nextElementSibling;
        }
        if (!hasContent) {
          const hint = document.createElement('p');
          hint.className = 'hint';
          hint.textContent = '暂无命令';
          heading.after(hint);
        }
      });
    }
    if (active === 'commands' && anchor) {
      const normalize = (value) => String(value || '').replace(/[（）()、，,。;；#/\s]/g, '').toLowerCase();
      const target = normalize(anchor);
      const hit = headings.find((heading) => {
        const text = normalize(heading.textContent);
        return text && (text.includes(target) || target.includes(text));
      });
      if (hit) hit.scrollIntoView({ block: 'start' });
    }
  }
  $('#manual-copy').addEventListener('click', () => {
    copyText(current.markdown || '', `${pageTitle} Markdown`);
  });
}

async function openCreateProject() {
  let accounts = [];
  try {
    accounts = (await api('/api/system/accounts')).filter((a) => a.active);
  } catch (err) { return errorToast(err); }
  const ownerOptions = accounts.map((a) => `<option value="${a.account_id}">${esc(a.display_name)}（${esc(a.username)}）</option>`).join('');
  const participantOptions = accounts.map((a) => `<label class="check" style="display:flex;margin:4px 0"><input type="checkbox" class="np-part" value="${a.account_id}">${esc(a.display_name)}<span class="hint mono" style="margin-left:6px">${esc(a.username)}</span></label>`).join('');
  openModal({
    title: '新建项目',
    sub: '由系统管理员创建并指定项目负责人；参与成员先派遣，不带角色',
    wide: true,
    body: `<form class="form" id="np-form">
      <div class="form-row two">
        <div class="form-row"><label>项目名称<span class="req">*</span></label><input type="text" id="np-name" maxlength="60" placeholder="例如：客户服务平台 2 期"></div>
        <div class="form-row"><label>项目标识<span class="req">*</span></label><input type="text" class="mono" id="np-key" maxlength="32" placeholder="例如 nova-2026"></div>
      </div>
      <div class="hint">标识用于公开反馈页地址与接口路径，创建后不可修改；2-32 位小写字母、数字或连字符。</div>
      <div class="form-row"><label>项目负责人<span class="req">*</span></label><select id="np-owner">${ownerOptions || '<option value="">请先在系统管理中创建账号</option>'}</select>
        <div class="hint">负责人拥有本项目最大管理权，但不能添加/移出成员、不能归档项目。</div>
      </div>
      <div class="form-row"><label>参与成员（可不选）</label><div style="max-height:150px;overflow:auto;border:1px solid var(--line);border-radius:8px;padding:8px">${participantOptions || '<div class="hint">暂无账号</div>'}</div>
        <div class="hint">派遣时不分配角色；成员的项目角色由负责人后续分配。</div>
      </div>
      <div class="hint">新建项目默认允许 Agent 代评审与代确认，可在项目设置中关闭。</div>
      <div class="form-error" id="np-error" style="display:none"></div>
    </form>`,
    footer: '<button class="btn ghost" data-close>取消</button><button class="btn primary" id="np-save">创建项目</button>',
    onMount: (root) => {
      $('#np-save', root).addEventListener('click', async () => {
        const errorBox = $('#np-error', root);
        errorBox.style.display = 'none';
        const body = {
          name: $('#np-name', root).value.trim(),
          project_key: $('#np-key', root).value.trim(),
          owner_account_id: Number($('#np-owner', root).value) || null,
          participant_account_ids: $$('.np-part:checked', root).map((box) => Number(box.value)),
        };
        if (!body.name || !body.project_key) return toast('项目名称与标识必填', 'error');
        if (!/^[a-z0-9-]{2,32}$/.test(body.project_key)) return toast('项目标识需为 2-32 位小写字母、数字或连字符', 'error');
        if (!body.owner_account_id) return toast('请选择项目负责人', 'error');
        try {
          const result = await api('/api/system/projects', { method: 'POST', body });
          toast('项目已创建', 'success');
          await afterWrite({ context: true, to: '#/system/projects' });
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
      <div class="form-row"><label>项目负责人</label><div>${esc(result.owner.name)}</div></div>
      <div class="form-row"><label>公开反馈页地址</label><div class="copy-box"><pre class="mono" id="np-url">${esc(result.feedback_url)}</pre><button class="btn sm" id="np-copy">复制</button></div></div>
      <div class="notice">下一步：负责人分配成员角色 → 成员提交反馈/需求 → 建迭代。系统管理员不参与项目内角色与内容。</div>
      <div class="hint">默认设置：项目默认封闭，仅成员可提交。</div>
    </div>`,
    footer: '<button class="btn ghost" data-close>关闭</button><button class="btn primary" id="np-next">查看项目</button>',
    onMount: (root) => {
      $('#np-copy', root).addEventListener('click', () => {
        copyText(result.feedback_url, '反馈地址', $('#np-url', root));
      });
      $('#np-next', root).addEventListener('click', () => {
        closeModal();
        location.hash = '#/system/projects';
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
    sub: '仅系统管理员可归档或恢复项目；请确认本次操作的影响范围',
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
          await api(`/api/system/projects/${encodeURIComponent(state.projectKey)}/${archive ? 'archive' : 'restore'}`,
            { method: 'POST', body: {} });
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
          await afterWrite({ context: true });
        } catch (err) {
          confirmBtn.disabled = false;
          errorToast(err);
        }
      });
    },
  });
}

async function viewSettings(section = 'config', memberTab = 'natural') {
  setPage(section === 'members' ? '成员管理' : '项目配置',
    section === 'members' ? '自然人成员、Agent 成员与进出历史' : '基础配置、公开反馈、操作日志与危险操作分区查看');
  if (projectLogState.projectKey !== state.projectKey) {
    Object.assign(projectLogState, { page: 1, start: '', end: '', projectKey: state.projectKey });
    settingsMemberFilter.page = 1;
    memberExitFilter.page = 1;
  }
  const admin = isAdmin() && !isArchived();
  const memberTabs = [{ key: 'natural', label: '自然人成员' }, { key: 'agent', label: 'Agent 成员' }];
  if (admin) memberTabs.push({ key: 'history', label: '历史成员' });
  const allowedMemberTabs = memberTabs.map((item) => item.key);
  // 历史成员 tab 仅项目负责人可见；未知或无权 hash 回退到有权限的 tab。
  if (section === 'members' && memberTab && !allowedMemberTabs.includes(memberTab)) {
    location.replace('#/members/natural');
    return;
  }
  const activeMemberTab = allowedMemberTabs.includes(memberTab) ? memberTab : 'natural';
  const isMembersPage = section === 'members';
  const memberKind = activeMemberTab === 'agent' ? 'agent' : 'human';
  // 按 tab 只取所需数据：历史成员 tab 不请求成员列表；无权限时也不请求历史成员接口；
  // Agent 执行中的迭代仅在 Agent 成员 tab 请求；自然人 / Agent 两个 tab 各取各的类型。
  if (isMembersPage && settingsMemberFilter.kind !== memberKind) {
    settingsMemberFilter.kind = memberKind;
    settingsMemberFilter.page = 1;
  }
  const emptyPage = { items: [], total: 0, page: 1, page_size: 20, pages: 1 };
  const [projects, archivedProjects, memberData, audit, agentExec, memberExitData] = await Promise.all([
    api('/api/projects'),
    api('/api/projects?archived=1'),
    (!isMembersPage || activeMemberTab !== 'history')
      ? api(`/api/projects/${encodeURIComponent(state.projectKey)}/members?kind=${memberKind}&page=${settingsMemberFilter.page}&page_size=${settingsMemberFilter.size}`)
      : Promise.resolve(emptyPage),
    api(`/api/projects/${encodeURIComponent(state.projectKey)}/audit?${logQuery(projectLogState)}`),
    (isMembersPage && activeMemberTab === 'agent')
      ? api(`/api/projects/${encodeURIComponent(state.projectKey)}/agent-executions`).catch(() => ({ agents: [] }))
      : Promise.resolve({ agents: [] }),
    (isMembersPage && activeMemberTab === 'history' && admin)
      ? api(`/api/projects/${encodeURIComponent(state.projectKey)}/member-exits?page=${memberExitFilter.page}&page_size=${memberExitFilter.size}`)
        .catch(() => emptyPage)
      : Promise.resolve(emptyPage),
  ]);
  projectLogState.items = audit.items;
  projectLogState.total = audit.total;
  projectLogState.page = audit.page;
  projectLogState.size = audit.page_size;
  const project = [...projects, ...archivedProjects].find((p) => p.project_key === state.projectKey) || projects[0];
  const feedbackUrl = `${location.origin}/f/${encodeURIComponent(state.projectKey)}`;
  const members = memberData.items || [];
  // 分页取到的成员并入全量花名册，保证行内按钮按 member_id 查找仍然有效。
  const memberIndex = new Map(state.members.map((m) => [m.member_id, m]));
  members.forEach((m) => memberIndex.set(m.member_id, m));
  state.members = Array.from(memberIndex.values());
  const memberExits = memberExitData.items || [];
  const humanMembers = members.filter((m) => m.kind === 'human');
  const agentMembers = members.filter((m) => m.kind === 'agent');
  const functionalRoles = ['project_admin', 'requirement_admin', 'reviewer', 'executor', 'contributor'];
  const noRoleMembers = humanMembers.filter((m) => m.active && !(m.roles || []).some((r) => functionalRoles.includes(r)));
  const canArchive = isSystemAdmin() && !isArchived();
  const canRestore = isSystemAdmin() && isArchived();
  const settingsTabs = [
    ['basic', '基础配置'], ['feedback', '公开反馈'], ['logs', '操作日志'], ['danger', '危险操作'],
  ];
  const activeSettingsTab = settingsTabs.some(([key]) => key === settingsTabState.config)
    ? settingsTabState.config : 'basic';
  // 项目配置的布尔开关：控件窄、说明交给 info 图标（悬停/聚焦显示），栅格内一项一行。
  const settingToggles = [
    ['st-review-proxy', 'Agent 代评审', project.allow_iteration_review_proxy,
      '开启后，评审人所属自然人在会话中明确确认，Agent 可代提交评审结论；当评审需要完全独立、或团队要求评审必须本人操作时关闭。'],
    ['st-confirm-proxy', 'Agent 代确认', project.allow_completion_confirm_proxy,
      '开启后，责任主理所属自然人在会话中明确确认，Agent 可代确认研发完成；当验收必须本人逐项确认、或合规要求本人留痕时关闭。'],
    ['st-release-proxy', 'Agent 代发布', project.allow_release_proxy,
      '开启后，项目负责人在会话中明确确认可以发布，其 Agent 可代发布研发完成的迭代；当发布必须由负责人本人点击时关闭。'],
    ['st-abort-proxy', 'Agent 代中止', project.allow_abort_proxy,
      '默认关闭。开启后，项目负责人在会话中明确授权，其 Agent 可代为中止非终态迭代；中止须填写原因并记录完整审计。当应急处置必须由负责人本人操作时保持关闭。'],
    ['st-self-review', '创建者自评审', project.allow_self_review,
      '开启后，创建迭代的人可以评审通过自己创建的迭代，评审记录会标注为创建人本人评审；适合一人公司/个人开发者。团队需要独立评审把关时关闭。'],
    ['st-agent-promote', 'Agent 自主转正', project.allow_agent_feedback_promote,
      '默认关闭。开启后，具备转正权限的 Agent 可在 C1 评估后直接通过 C16 把反馈转为需求/BUG，并记录 Agent 与其所属自然人；关闭时仍由自然人在页面转正。'],
    ['st-agent-close', 'Agent 代结案反馈', project.allow_agent_feedback_close,
      '默认关闭。开启后，具备结案权限的 Agent 可在所属自然人在会话中明确确认后，通过 C17 按指定原因结案反馈（含「非问题」），并记录 Agent、所属自然人与确认原话；关闭时仍由自然人在页面结案。'],
    ['st-release-version-fix-proxy', 'Agent 代修正发布版本', project.allow_release_version_fix_proxy,
      '默认关闭。开启后，项目负责人在会话中明确确认，其 Agent 可代修正/补录已发布迭代的发布版本号；修正须填写原因并记录原值、新值、操作者与授权方式。'],
    ['st-public-upload', '公开反馈页上传附件', project.allow_public_attachment_upload,
      '默认关闭。开启后，公开反馈页允许匿名访客粘贴或上传图片与文件；仍受 6 个附件、图片 10MB、文件 50MB 与类型白名单限制，暂存附件按 TTL 清理。若反馈入口面向完全公开的互联网，请评估滥用与存储风险后再开启。'],
  ];

  $('#view').innerHTML = `
    ${section === 'members' ? subtabsHtml(memberTabs, activeMemberTab, { ariaLabel: '成员管理子页面' }) : ''}
    <div class="tabs" id="settings-tabs" data-sec="config" style="margin-bottom:14px">
      ${settingsTabs.map(([key, label]) => `<button type="button" data-settings-tab="${key}" class="${key === activeSettingsTab ? 'active' : ''}">${label}</button>`).join('')}
    </div>
    <div class="card" data-sec="config" data-settings-sec="basic">
      <div class="card-head"><div><div class="card-title">项目配置</div><div class="card-sub">策略版本 v${project.strategy_version} · 版本只增不改</div></div>
        ${canCreateProject() ? '<button class="btn sm primary" id="settings-new-project">＋ 新建项目</button>' : ''}
      </div>
      <div class="card-body">
        <dl class="kv kv-grid">
          <div><dt>项目名称</dt><dd>${esc(project.name)}</dd></div>
          <div><dt>项目标识</dt><dd class="mono">${esc(project.project_key)}</dd></div>
          <div><dt>访问模式</dt><dd>${project.access_mode === 'OPEN' ? badge('开放提交', 'green') : badge('仅成员', 'gray')}${infoTip(project.access_mode === 'OPEN' ? '任意已登录账号可提交反馈' : '仅项目成员可提交', '访问模式说明')}</dd></div>
          <div><dt>Agent 代评审</dt><dd>${project.allow_iteration_review_proxy ? badge('允许', 'green') : badge('不允许', 'gray')}${infoTip('评审人所属自然人明确确认后，Agent 可代提交评审结论', 'Agent 代评审说明')}</dd></div>
          <div><dt>Agent 代确认</dt><dd>${project.allow_completion_confirm_proxy ? badge('允许', 'green') : badge('不允许', 'gray')}${infoTip('责任主理所属自然人明确确认后，Agent 可代确认研发完成', 'Agent 代确认说明')}</dd></div>
          <div><dt>Agent 代发布</dt><dd>${project.allow_release_proxy ? badge('允许', 'green') : badge('不允许', 'gray')}${infoTip('项目负责人明确确认后，其 Agent 可代发布研发完成的迭代', 'Agent 代发布说明')}</dd></div>
          <div><dt>Agent 代中止</dt><dd>${project.allow_abort_proxy ? badge('允许', 'green') : badge('不允许', 'gray')}${infoTip('默认关闭；开启后项目负责人明确授权，其 Agent 可代中止非终态迭代', 'Agent 代中止说明')}</dd></div>
          <div><dt>Agent 自主转正</dt><dd>${project.allow_agent_feedback_promote ? badge('允许', 'green') : badge('不允许', 'gray')}${infoTip('默认关闭；开启后具备转正权限的 Agent 可把反馈转为需求/BUG', 'Agent 自主转正说明')}</dd></div>
          <div><dt>Agent 代结案反馈</dt><dd>${project.allow_agent_feedback_close ? badge('允许', 'green') : badge('不允许', 'gray')}${infoTip('默认关闭；开启后具备结案权限的 Agent 在所属自然人明确确认后可结案反馈', 'Agent 代结案反馈说明')}</dd></div>
          <div><dt>Agent 代修正发布版本</dt><dd>${project.allow_release_version_fix_proxy ? badge('允许', 'green') : badge('不允许', 'gray')}${infoTip('默认关闭；开启后项目负责人明确确认，其 Agent 可代修正已发布迭代的发布版本号', 'Agent 代修正发布版本说明')}</dd></div>
          <div><dt>公开反馈页上传附件</dt><dd>${project.allow_public_attachment_upload ? badge('允许', 'green') : badge('不允许', 'gray')}${infoTip('默认关闭；开启后匿名访客可在公开反馈页粘贴/上传附件，仍受类型、大小与数量限制', '公开反馈页上传附件说明')}</dd></div>
          <div><dt>创建者自评审</dt><dd>${project.allow_self_review ? badge('允许', 'green') : badge('不允许', 'gray')}${infoTip('开启后创建迭代的人可以评审通过自己创建的迭代，评审记录会标注为创建人本人评审', '创建者自评审说明')}</dd></div>
        </dl>
        ${admin ? `
        <form class="form cfg-grid section-gap" id="settings-form">
          <div class="cfg-item">
            <div class="cfg-label"><label for="st-access">访问模式</label>${infoTip('开放提交：任意已登录账号可提交反馈；仅成员：仅项目成员可提交。开放只放宽提交入口，不影响项目内查看与其他权限；公开反馈页不受此设置影响。', '访问模式说明')}</div>
            <select id="st-access" class="cfg-select">
              <option value="CLOSED" ${project.access_mode !== 'OPEN' ? 'selected' : ''}>仅成员</option>
              <option value="OPEN" ${project.access_mode === 'OPEN' ? 'selected' : ''}>开放提交</option>
            </select>
          </div>
          ${settingToggles.map(([id, label, on, tip]) => `<div class="cfg-item">
            <div class="cfg-label"><label for="${id}">${label}</label>${infoTip(tip, `${label}说明`)}</div>
            <select id="${id}" class="cfg-select">
              <option value="1" ${on ? 'selected' : ''}>允许</option>
              <option value="0" ${on ? '' : 'selected'}>不允许</option>
            </select>
          </div>`).join('')}
          <div class="cfg-actions">
            <div class="form-error" id="st-error" style="display:none"></div>
            <div class="cfg-actions-row"><button class="btn primary" type="submit">保存配置</button><span class="hint">保存会生成新的策略版本</span></div>
          </div>
        </form>` : '<div class="hint section-gap">仅项目负责人可以修改项目配置。</div>'}
      </div>
    </div>
    <div class="card section-gap" data-sec="config" data-settings-sec="feedback">
      <div class="card-head"><div><div class="card-title">公开反馈入口</div><div class="card-sub">客户无需登录</div></div></div>
      <div class="card-body">
        <div class="notice">把反馈入口链接发给客户，提交后进入问题反馈池。同一标题与描述在 10 分钟内重复提交会合并。</div>
        <div style="display:flex;gap:8px;align-items:center;margin-top:12px">
          <input class="mono" id="feedback-url" readonly value="${esc(feedbackUrl)}" style="flex:1;min-width:0">
          <button class="btn sm" id="copy-feedback-url">复制</button>
          <a class="btn sm" href="${esc(feedbackUrl)}" target="_blank">打开反馈页</a>
        </div>
        ${admin ? `
        <form class="form section-gap" id="feedback-secret-form">
          <div class="form-row"><label>反馈签名密钥</label><input type="text" id="st-secret" placeholder="${project.has_feedback_secret ? '已设置，留空保持；输入 - 清除' : '可选，设置后公开入口须带签名'}"></div>
          <div class="form-error" id="st-secret-error" style="display:none"></div>
          <div><button class="btn" type="submit">保存密钥</button><span class="hint" style="margin-left:8px">保存会生成新的策略版本</span></div>
        </form>` : ''}
        <div class="hint" style="margin-top:14px">如设置了反馈签名密钥，服务端会校验 <span class="mono">X-Feedback-Signature</span>（HMAC-SHA256）。</div>
      </div>
    </div>

    ${noRoleMembers.length ? `<div class="card section-gap" data-sec="members" data-memsec="natural">
      <div class="card-body">
        <div class="notice warn">有 ${noRoleMembers.length} 名成员还没有功能角色，无法提交需求/BUG；反馈仍可提交。${noRoleMembers.length ? `<div class="hint" style="margin-top:6px">${noRoleMembers.map((m) => esc(m.name)).join('、')}</div>` : ''}</div>
        ${admin ? '<div class="btn-row" style="margin-top:10px"><button class="btn primary" id="bulk-assign-contributor">批量分配「提交者」</button></div>' : ''}
      </div>
    </div>` : ''}

    <div class="card section-gap" data-sec="members" data-memsec="natural">
      <div class="card-head"><div><div class="card-title">自然人成员</div><div class="card-sub">成员由系统管理员派遣；项目角色由负责人分配</div></div>
        <div class="hint">${isSystemAdmin() ? '可在系统管理 → 项目管理中派遣或移出成员' : '如需增删成员，请联系系统管理员'}</div>
      </div>
      <div class="table-wrap"><table>
        <thead><tr><th>姓名</th><th>角色</th><th>登录账号</th><th>状态</th><th></th></tr></thead>
        <tbody>${humanMembers.length ? humanMembers.map((m) => {
          const isLead = (m.roles || []).includes('project_admin');
          const isSelf = Boolean(state.account && m.account_id === state.account.account_id);
          const canAssign = admin;
          const canToggle = admin && !isLead && !isSelf;
          const canRemove = isSystemAdmin() && !isLead && !isArchived();
          return `<tr>
            <td class="cell-title">${esc(m.name)}${isSelf ? ' <span class="hint">（我）</span>' : ''}</td>
            <td>${(m.roles || []).length ? (m.roles || []).map((r, i) => roleBadge(
              r,
              r === 'project_admin' ? '项目负责人' : ((m.role_labels || [])[i] || ROLE_LABELS[r] || r),
              r === 'project_admin' ? 'blue' : 'gray'
            )).join(' ') : badge('无角色（只读）', 'gray')}</td>
            <td class="mono">${esc(m.account_username || '—')}</td>
            <td>${m.active ? badge('启用', 'green') : badge('停用', 'gray')}</td>
            <td class="nowrap">
              ${canAssign ? `<button class="btn sm ghost" data-member-roles="${m.member_id}">分配角色</button>` : ''}
              ${canToggle ? `<button class="btn sm ghost" data-member-toggle="${m.member_id}">${m.active ? '停用' : '启用'}</button>` : ''}
              ${canRemove ? `<button class="btn sm ghost" data-member-remove="${m.member_id}">移出项目</button>` : ''}
            </td>
          </tr>`;
        }).join('') : `<tr><td colspan="5">${empty('还没有自然人成员', '由系统管理员在项目管理中派遣账号。')}</td></tr>`}</tbody>
      </table></div>
      ${activeMemberTab === 'natural' ? pagerHtml('settings-members', memberData) : ''}
    </div>

    <div class="card section-gap" data-sec="members" data-memsec="agent">
      <div class="card-head"><div><div class="card-title">Agent 成员</div><div class="card-sub">每个 Agent 独立身份与凭证；由所属自然人自行签发与管理</div></div>
        <div class="btn-row">
          <a class="btn sm ghost" href="#/manual/usage">操作手册</a>
          ${agentSelfManage() ? '<button class="btn sm primary" id="add-agent">签发 Agent 凭据</button>' : ''}
        </div>
      </div>
      <div class="table-wrap"><table>
        <thead><tr><th>名称</th><th>负责人</th><th>角色</th><th>client_id</th><th>状态</th><th></th></tr></thead>
        <tbody>${agentMembers.length ? agentMembers.map((m) => `<tr>
          <td class="cell-title">${esc(m.name)}</td>
          <td>${esc(m.owner_name || '—')}</td>
          <td>${(m.roles || []).map((r, i) => roleBadge(r, (m.role_labels || [])[i] || ROLE_LABELS[r] || r, 'gray')).join(' ')}</td>
          <td class="mono">${esc(m.client_id || '')}</td>
          <td>${m.active ? badge('启用', 'green') : badge('停用', 'gray')}</td>
          <td class="nowrap">${m.owner_member_id && state.me && m.owner_member_id === state.me.member_id && !isArchived() ? `<button class="btn sm ghost" data-credential="${m.member_id}">查看凭据</button><button class="btn sm ghost" data-rotate="${m.member_id}">轮换密钥</button><button class="btn sm ghost" data-toggle="${m.member_id}">${m.active ? '停用' : '启用'}</button><button class="btn sm ghost" data-agent-grant="${m.member_id}">授权</button>` : '<span class="hint">仅所属自然人可管理</span>'}</td>
        </tr>`).join('') : `<tr><td colspan="6">${empty('还没有 Agent 成员', '签发后把 token 填入 MCP 客户端配置。')}</td></tr>`}</tbody>
      </table></div>
      ${activeMemberTab === 'agent' ? pagerHtml('settings-members', memberData) : ''}
    </div>

    <div class="card section-gap" data-sec="members" data-memsec="agent">
      <div class="card-head"><div><div class="card-title">Agent 执行中的迭代</div><div class="card-sub">${agentExec.can_view_all ? '项目负责人可查看全部 Agent' : '仅显示你名下 Agent'} · 执行主理记录到具体 Agent 与所属人</div></div></div>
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

    ${admin ? `<div class="card section-gap" data-sec="members" data-memsec="history">
      <div class="card-head"><div><div class="card-title">历史成员</div><div class="card-sub">一次「进入 → 退出」记一条；重新加入后再退出另记一条，停用不算退出</div></div></div>
      <div class="table-wrap"><table>
        <thead><tr><th>姓名</th><th>角色</th><th>名下 Agent</th><th>受影响迭代</th><th>进入</th><th>退出</th><th>方式 / 操作人</th></tr></thead>
        <tbody>${(memberExits || []).length ? memberExits.map((row) => `<tr>
          <td class="cell-title">${esc(row.name)}${row.account_username ? ` <span class="hint">${esc(row.account_username)}</span>` : ''}</td>
          <td>${(row.role_labels || []).map((label, i) => roleBadge(row.roles[i], label, 'gray')).join(' ') || '<span class="hint">—</span>'}</td>
          <td>${(row.agents || []).map((a) => `${esc(a.name)}（${(a.effective_roles || []).map((r) => ROLE_LABELS[r] || r).join('、') || '无角色'}）`).join('；') || '<span class="hint">—</span>'}</td>
          <td>${(row.iterations || []).map((it) => `${esc(it.iteration_no)}${it.responsible ? `（主理：${esc(it.responsible)}）` : ''}${it.executor ? `（执行：${esc(it.executor)}）` : ''}`).join('；') || '<span class="hint">—</span>'}</td>
          <td class="mono">${fmtTime(row.joined_at)}</td>
          <td class="mono">${fmtTime(row.left_at)}</td>
          <td>${badge(row.exit_mode_label, row.exit_mode === 'ACCOUNT_DELETED' ? 'amber' : 'gray')}<span class="hint" style="margin-left:6px">${esc(row.operator_name || '—')}</span></td>
        </tr>`).join('') : `<tr><td colspan="7">${empty('还没有成员退出记录', '成员被移出项目或账号被删除后会出现在这里。')}</td></tr>`}</tbody>
      </table></div>
      ${pagerHtml('member-exits', memberExitData)}
    </div>` : ''}

    <div class="card section-gap" data-sec="config" data-settings-sec="logs">
      <div class="card-head"><div><div class="card-title">操作日志</div><div class="card-sub">按时间倒序展示项目内关键动作，可筛选与翻页</div></div></div>
      <div class="card-body" id="project-log-panel">${logPanelHtml('project')}</div>
    </div>

    <div class="card section-gap" data-sec="config" data-settings-sec="danger">
      <div class="card-head"><div><div class="card-title">已归档项目</div><div class="card-sub">只读历史入口；不会出现在项目切换列表</div></div></div>
      <div class="card-body">
        ${archivedProjects.length ? `<div class="table-wrap"><table>
          <thead><tr><th>项目</th><th>标识</th><th></th></tr></thead>
          <tbody>${archivedProjects.map((p) => `<tr><td class="cell-title">${esc(p.name)}</td><td class="mono">${esc(p.project_key)}</td><td class="nowrap"><button class="btn sm ghost" data-open-archived="${esc(p.project_key)}">查看（只读）</button></td></tr>`).join('')}</tbody>
        </table></div>` : '<div class="hint">当前账号没有已归档项目。</div>'}
      </div>
    </div>

    <div class="card section-gap" data-sec="config" data-settings-sec="danger">
      <div class="card-head"><div><div class="card-title">危险操作</div><div class="card-sub">归档保留全部数据与成员关系，仅切换为只读</div></div></div>
      <div class="card-body">
        ${isArchived()
          ? `<div class="notice">项目已归档：公开反馈入口返回 410，图片链接失效，Agent 命令与所有写操作被拒绝。恢复不会重建或重置任何数据。</div>
             ${canRestore ? `<div class="section-gap"><button class="btn primary" id="restore-project">恢复项目</button><span class="hint" style="margin-left:8px">点击后再次确认</span></div>` : '<div class="hint section-gap">仅系统管理员可以恢复项目。</div>'}`
          : `<div class="notice warn">归档后项目变为只读：公开反馈入口关闭（410）、图片链接失效、Agent 命令与写操作被拒绝；数据库、成员关系与上传文件全部保留。</div>
             ${canArchive ? `<div class="section-gap"><button class="btn danger" id="archive-project">归档项目</button><span class="hint" style="margin-left:8px">点击后再次确认影响</span></div>` : '<div class="hint section-gap">项目负责人不能归档项目，需由系统管理员操作。</div>'}`}
      </div>
    </div>`;

  $$('[data-sec]').forEach((el) => {
    if (el.dataset.sec !== section) el.style.display = 'none';
  });
  if (section === 'members') {
    $$('[data-memsec]').forEach((el) => {
      if (el.dataset.memsec !== activeMemberTab) el.style.display = 'none';
    });
    bindSubtabs('members', memberTabs, activeMemberTab);
  }
  if (section === 'config') {
    const showSettingsTab = (tab) => $$('[data-settings-sec]').forEach((el) => {
      el.style.display = el.dataset.settingsSec === tab ? '' : 'none';
    });
    showSettingsTab(activeSettingsTab);
    $$('#settings-tabs button').forEach((btn) => btn.addEventListener('click', () => {
      settingsTabState.config = btn.dataset.settingsTab;
      $$('#settings-tabs button').forEach((b) => b.classList.toggle('active', b === btn));
      showSettingsTab(btn.dataset.settingsTab);
    }));
  }
  bindLogControls('project');
  bindPager('settings-members', memberData, (page) => {
    settingsMemberFilter.page = page;
    viewSettings(section, activeMemberTab).catch(errorToast);
  });
  bindPager('member-exits', memberExitData, (page) => {
    memberExitFilter.page = page;
    viewSettings(section, activeMemberTab).catch(errorToast);
  });
  $('#copy-feedback-url').addEventListener('click', () => {
    copyText(feedbackUrl, '反馈入口', $('#feedback-url'));
  });
  const settingsForm = $('#settings-form');
  if (settingsForm) settingsForm.addEventListener('submit', async (event) => {
    event.preventDefault();
    const errorBox = $('#st-error');
    errorBox.style.display = 'none';
    try {
      const body = {
        access_mode: $('#st-access').value,
        allow_iteration_review_proxy: $('#st-review-proxy').value === '1',
        allow_completion_confirm_proxy: $('#st-confirm-proxy').value === '1',
        allow_release_proxy: $('#st-release-proxy').value === '1',
        allow_self_review: $('#st-self-review').value === '1',
        allow_abort_proxy: $('#st-abort-proxy').value === '1',
        allow_agent_feedback_promote: $('#st-agent-promote').value === '1',
        allow_agent_feedback_close: $('#st-agent-close').value === '1',
        allow_release_version_fix_proxy: $('#st-release-version-fix-proxy').value === '1',
        allow_public_attachment_upload: $('#st-public-upload').value === '1',
      };
      await api(`/api/projects/${encodeURIComponent(state.projectKey)}/settings`, { method: 'PUT', body });
      toast('项目配置已更新', 'success');
      await afterWrite({ context: true });
    } catch (err) {
      errorBox.textContent = err.message;
      errorBox.style.display = 'block';
    }
  });
  const feedbackSecretForm = $('#feedback-secret-form');
  if (feedbackSecretForm) feedbackSecretForm.addEventListener('submit', async (event) => {
    event.preventDefault();
    const errorBox = $('#st-secret-error');
    errorBox.style.display = 'none';
    const secretInput = $('#st-secret').value.trim();
    if (!secretInput) {
      errorBox.textContent = '请输入密钥；输入 - 表示清除已设置的密钥';
      errorBox.style.display = 'block';
      return;
    }
    try {
      const body = { feedback_secret: secretInput === '-' ? null : secretInput };
      await api(`/api/projects/${encodeURIComponent(state.projectKey)}/settings`, { method: 'PUT', body });
      toast('反馈签名密钥已更新', 'success');
      await afterWrite({ context: true });
    } catch (err) {
      errorBox.textContent = err.message;
      errorBox.style.display = 'block';
    }
  });
  const settingsNewProject = $('#settings-new-project');
  if (settingsNewProject) settingsNewProject.addEventListener('click', openCreateProject);
  $$('[data-member-roles]').forEach((el) => el.addEventListener('click', () => {
    const member = state.members.find((m) => m.member_id === Number(el.dataset.memberRoles));
    if (member) openMemberRolesModal(member);
  }));
  const bulkAssign = $('#bulk-assign-contributor');
  if (bulkAssign) bulkAssign.addEventListener('click', async () => {
    if (!noRoleMembers.length) return;
    if (!confirm(`确认把 ${noRoleMembers.length} 名无功能角色成员一次性分配为「提交者」？`)) return;
    try {
      for (const member of noRoleMembers) {
        const nextRoles = Array.from(new Set([...(member.roles || []), 'contributor']));
        await api(`/api/projects/${encodeURIComponent(state.projectKey)}/members/${member.member_id}/roles`,
          { method: 'PUT', body: { roles: nextRoles } });
      }
      toast(`已为 ${noRoleMembers.length} 名成员分配「提交者」`, 'success');
      await afterWrite({ context: true });
    } catch (err) { errorToast(err); }
  });
  $$('[data-member-toggle]').forEach((el) => el.addEventListener('click', async () => {
    const member = state.members.find((m) => m.member_id === Number(el.dataset.memberToggle));
    if (!member) return;
    if (!confirm(`确认${member.active ? '停用' : '启用'}成员「${member.name}」？停用后该账号立即失去本项目访问权限，但仍保留在成员列表中。`)) return;
    try {
      await api(`/api/projects/${encodeURIComponent(state.projectKey)}/members/${member.member_id}/toggle`,
        { method: 'POST', body: {} });
      toast('成员状态已更新', 'success');
      await afterWrite({ context: true });
    } catch (err) { errorToast(err); }
  }));
  $$('[data-member-remove]').forEach((el) => el.addEventListener('click', async () => {
    const member = state.members.find((m) => m.member_id === Number(el.dataset.memberRemove));
    if (!member) return;
    const isSelfRemove = Boolean(member.account_id && state.account && member.account_id === state.account.account_id);
    const promptText = isSelfRemove
      ? '确认把自己移出该项目？移出后你将立即失去该项目访问权限，需要系统管理员重新派遣才能回来；历史记录保留。'
      : `确认把「${member.name}」移出项目？移出后其项目角色清空、不再出现在成员列表，可随时重新派遣；历史记录保留。`;
    if (!confirm(promptText)) return;
    try {
      await api(`/api/system/projects/${encodeURIComponent(state.projectKey)}/members/${member.member_id}`,
        { method: 'DELETE' });
      if (isSelfRemove) {
        toast('你已退出该项目', 'success');
        await boot();
        return;
      }
      toast('成员已移出项目', 'success');
      await afterWrite({ context: true });
    } catch (err) { errorToast(err); }
  }));
  const addAgent = $('#add-agent');
  if (addAgent) addAgent.addEventListener('click', openAddAgent);
  $$('[data-rotate]').forEach((el) => el.addEventListener('click', () => rotateAgent(Number(el.dataset.rotate))));
  $$('[data-credential]').forEach((el) => el.addEventListener('click', () => viewAgentCredential(Number(el.dataset.credential))));
  $$('[data-toggle]').forEach((el) => el.addEventListener('click', () => toggleAgent(Number(el.dataset.toggle))));
  $$('[data-agent-grant]').forEach((el) => el.addEventListener('click', () => {
    const member = state.members.find((m) => m.member_id === Number(el.dataset.agentGrant));
    if (member) openAgentGrantModal(member);
  }));
  $$('[data-open-archived]').forEach((el) => el.addEventListener('click', () => openArchivedProject(el.dataset.openArchived)));
  const archiveBtn = $('#archive-project');
  if (archiveBtn) archiveBtn.addEventListener('click', () => confirmProjectStatus('archive', project.name));
  const restoreBtn = $('#restore-project');
  if (restoreBtn) restoreBtn.addEventListener('click', () => confirmProjectStatus('restore', project.name));
}

function roleOption(prefix, key, label, selected) {
  const hint = ROLE_HINTS[key] || '';
  return `<label class="check role-option"><input type="checkbox" class="${prefix}-role" value="${key}" ${selected.includes(key) ? 'checked' : ''}>
    <span class="role-option-text"><span class="role-option-name">${esc(label)}</span>${hint ? `<span class="role-option-hint">${esc(hint)}</span>` : ''}</span></label>`;
}

function roleCheckboxes(prefix, selected) {
  const roles = [
    ['requirement_admin', '需求管理员'], ['reviewer', '评审人'],
    ['executor', '执行成员'], ['contributor', '提交者'],
  ];
  return roles.map(([key, label]) => roleOption(prefix, key, label, selected)).join('');
}

function agentSelfManage() {
  return Boolean(state.me) && !isArchived() && !isReadOnly();
}

function openMemberRolesModal(member) {
  const selected = (member.roles || []).filter((r) => r !== 'agent_member');
  openModal({
    title: `分配角色 · ${member.name}`,
    sub: '项目角色由负责人分配；负责人身份需在系统管理中改派',
    body: `<form class="form" id="mr-form">
      <div class="form-row"><label>登录账号</label><div class="mono">${esc(member.account_username || '—')}</div></div>
      ${(member.roles || []).includes('project_admin') ? `<div class="notice"><strong>项目负责人</strong>（身份固定）：${esc(ROLE_HINTS.project_admin)}</div>` : ''}
      <div class="form-row"><label>项目角色</label><div class="role-option-list">${roleCheckboxes('mr', selected)}</div>
        <div class="hint">不勾选任何功能角色即为只读：仅可查看，不能提交需求/BUG；反馈仍可提交。任意功能角色（含执行成员、评审人、需求管理员）都可提交需求/BUG；「提交者」只是进入功能角色集合的入口，无专属校验。</div></div>
      <div class="form-error" id="mr-error" style="display:none"></div>
    </form>`,
    footer: '<button class="btn ghost" data-close>取消</button><button class="btn primary" id="mr-save">保存角色</button>',
    onMount: (root) => {
      $('#mr-save', root).addEventListener('click', async () => {
        const errorBox = $('#mr-error', root);
        errorBox.style.display = 'none';
        const body = { roles: $$('.mr-role:checked', root).map((box) => box.value) };
        try {
          await api(`/api/projects/${encodeURIComponent(state.projectKey)}/members/${member.member_id}/roles`,
            { method: 'PUT', body });
          closeModal();
          toast('成员角色已更新', 'success');
          await afterWrite({ context: true });
        } catch (err) {
          errorBox.textContent = err.message;
          errorBox.style.display = 'block';
        }
      });
    },
  });
}

function openAgentGrantModal(member) {
  const owned = roles().filter((r) => r !== 'agent_member');
  const selected = (member.roles || []).filter((r) => owned.includes(r));
  const boxes = owned.length
    ? owned.map((r) => roleOption('agr', r, ROLE_LABELS[r] || r, selected)).join('')
    : '<div class="hint">你当前没有可授予的项目角色。</div>';
  openModal({
    title: `Agent 授权 · ${member.name}`,
    sub: '只能授予自己在当前项目拥有的角色；系统级管理员身份不可授予',
    body: `<div class="notice">Agent 的实际权限 = 已授予角色与你当前角色的交集。你失去某角色、被移出项目或被停用后，Agent 对应能力立即失效。</div>
      <div class="form-row" style="margin-top:12px"><label>可授予的项目角色</label><div class="role-option-list">${boxes}</div></div>
      <div class="form-error" id="agr-error" style="display:none"></div>`,
    footer: '<button class="btn ghost" data-close>取消</button><button class="btn primary" id="agr-save">保存授权</button>',
    onMount: (root) => {
      $('#agr-save', root).addEventListener('click', async () => {
        const errorBox = $('#agr-error', root);
        errorBox.style.display = 'none';
        const body = { roles: $$('.agr-role:checked', root).map((box) => box.value) };
        try {
          await api(`/api/projects/${encodeURIComponent(state.projectKey)}/members/${member.member_id}/agent-roles`,
            { method: 'PUT', body });
          closeModal();
          toast('Agent 授权已更新', 'success');
          await afterWrite({ context: true });
        } catch (err) {
          errorBox.textContent = err.message;
          errorBox.style.display = 'block';
        }
      });
    },
  });
}

function openAddAgent() {
  const owned = roles().filter((r) => r !== 'agent_member');
  openModal({
    title: '签发 Agent 凭据',
    sub: `Agent 归属于你本人（${esc(state.me.name)}），签发后可随时在操作栏点「查看凭据」再次查看`,
    body: `<form class="form" id="ag-form">
      <div class="form-row"><label>Agent 名称<span class="req">*</span></label><input type="text" id="ag-name" placeholder="例如：研发 Agent"></div>
      <div class="form-row"><label>项目角色</label><div class="role-option-list">${
        owned.length
          ? owned.map((r) => roleOption('ag', r, ROLE_LABELS[r] || r, r === 'executor' ? ['executor'] : [])).join('')
          : '<div class="hint">你当前没有可授予的项目角色。</div>'
      }</div><div class="hint">只能授予你自己当前拥有的角色；Agent 的实际权限 = 已授予角色与你当前角色的交集。</div></div>
      <div class="notice">C1 池评估需成员身份（Agent + 非只读）；C2/C3/C4/C5 需要执行成员或负责人角色；C10 有效成员 Agent 即可（不检查功能角色）；C11 需 Agent 与所属自然人均具备功能角色（含提交者）；C12 需功能角色且只能改自己创建的内容；C13 查询本人未读通知。负责人可把 project_admin 授予名下 Agent，但仍受角色交集约束；重置迭代、换执行主理、项目设置、成员角色分配、启停成员、历史成员查看等负责人专属管理动作一律要求自然人本人操作。</div>
    </form>`,
    footer: '<button class="btn ghost" data-close>取消</button><button class="btn primary" id="ag-save">签发</button>',
    onMount: (root) => {
      $('#ag-save', root).addEventListener('click', async () => {
        const body = {
          name: $('#ag-name', root).value.trim(),
          owner_member_id: state.me.member_id,
          roles: $$('.ag-role:checked', root).map((box) => box.value),
        };
        if (!body.name) return toast('Agent 名称必填', 'error');
        try {
          const member = await api(`/api/projects/${encodeURIComponent(state.projectKey)}/members/agent`, { method: 'POST', body });
          await afterWrite({ context: true });
          showCredential(member);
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
  openModal({
    title: member.viewed ? 'Agent 凭据' : (member.rotated ? 'Agent 凭据已轮换' : 'Agent 凭据已签发'),
    sub: `${member.name || 'Agent'} · ${member.notice || '凭据可随时在操作栏点「查看凭据」再次查看'}`,
    wide: true,
    body: `<div class="form">
      <div class="form-row"><label>client_id</label><input class="mono" id="cred-client-id" readonly value="${esc(member.client_id || '')}"></div>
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
      <div class="notice">凭据与接入配置可随时在「Agent 成员」操作栏点「查看凭据」再次查看与复制；轮换密钥后旧 token 立即失效。</div>
    </div>`,
    footer: '<button class="btn primary" data-close>关闭</button>',
    onMount: (root) => {
      $('#cred-copy', root).addEventListener('click', () => copyText(member.credential || '', 'token', $('#cred-text', root)));
      const mcpCopy = $('#mcp-copy', root);
      if (mcpCopy) mcpCopy.addEventListener('click', () => copyText(remoteText, '云端接入配置', $('#mcp-remote-text', root)));
      const localCopy = $('#mcp-local-copy', root);
      if (localCopy) localCopy.addEventListener('click', () => copyText(localText, '本地配置', $('#mcp-local-text', root)));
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

async function viewAgentCredential(memberId) {
  try {
    const data = await api(`/api/projects/${encodeURIComponent(state.projectKey)}/members/${memberId}/credential`);
    showCredential(Object.assign({ viewed: true }, data));
  } catch (err) { errorToast(err); }
}

async function toggleAgent(memberId) {
  try {
    await api(`/api/projects/${encodeURIComponent(state.projectKey)}/members/${memberId}/toggle`, { method: 'POST', body: {} });
    toast('成员状态已更新', 'success');
    await afterWrite({ context: true });
  } catch (err) { errorToast(err); }
}

/* ============================== 系统管理 ============================== */

function orgTree(orgs) {
  const byParent = new Map();
  orgs.forEach((o) => {
    const key = o.parent_id || 0;
    if (!byParent.has(key)) byParent.set(key, []);
    byParent.get(key).push(o);
  });
  const out = [];
  const walk = (parentId, depth) => {
    (byParent.get(parentId) || []).forEach((o) => {
      out.push({ ...o, depth });
      walk(o.org_unit_id, depth + 1);
    });
  };
  walk(0, 0);
  return out;
}

function orgOptionsHtml(orgs, selected, excludeId = null) {
  const rows = orgTree(orgs).filter((o) => o.org_unit_id !== excludeId);
  return `<option value="">未分配</option>` + rows.map((o) =>
    `<option value="${o.org_unit_id}" ${o.org_unit_id === selected ? 'selected' : ''}>${'　'.repeat(o.depth)}${esc(o.name)}</option>`
  ).join('');
}

function systemAccountActions(a) {
  const isSelf = state.account && state.account.id === a.account_id;
  if (a.system_role === 'super_admin') {
    // 超管账号受保护：仅本人可以修改自己的密码。
    return isSelf
      ? `<button class="btn sm ghost" data-acc-pwd="${a.account_id}">修改密码</button>`
      : '<span class="hint">超管账号受保护</span>';
  }
  // 子管理员不能重置密码或启停同级子管理员，这两项仅超管可执行。
  const peerSubBlocked = a.system_role === 'sub_admin' && !isSuperAdmin();
  let out = `<button class="btn sm ghost" data-acc-edit="${a.account_id}">编辑</button>`;
  if (!isSelf && !peerSubBlocked) {
    out += `<button class="btn sm ghost" data-acc-pwd="${a.account_id}">重置密码</button>`;
    out += `<button class="btn sm ghost" data-acc-toggle="${a.account_id}">${a.active ? '停用' : '启用'}</button>`;
  }
  if (isSuperAdmin() && !isSelf) {
    out += a.system_role === 'sub_admin'
      ? `<button class="btn sm ghost" data-acc-role="${a.account_id}" data-next-role="">取消子管理员</button>`
      : `<button class="btn sm ghost" data-acc-role="${a.account_id}" data-next-role="sub_admin">设为子管理员</button>`;
    out += `<button class="btn sm danger" data-acc-delete="${a.account_id}">删除</button>`;
  }
  return out;
}

function systemAccountRows(accounts, filter) {
  const term = (filter.q || '').trim().toLowerCase();
  const rows = accounts.filter((a) => {
    if (filter.role === 'normal') {
      if (a.system_role) return false;
    } else if (filter.role && a.system_role !== filter.role) return false;
    if (filter.org && a.org_unit_id !== filter.org) return false;
    if (term && !(`${a.username} ${a.display_name}`.toLowerCase().includes(term))) return false;
    return true;
  });
  if (!rows.length) return `<tr><td colspan="7">${empty('没有匹配的账号', '调整筛选条件或新建账号。')}</td></tr>`;
  return rows.map((a) => `<tr>
    <td class="cell-title">${esc(a.display_name)}</td>
    <td class="mono">${esc(a.username)}</td>
    <td>${badge(a.system_role_label, a.system_role === 'super_admin' ? 'purple' : a.system_role === 'sub_admin' ? 'blue' : 'gray')}</td>
    <td>${esc(a.org_unit_name || '—')}</td>
    <td>${a.memberships.length ? a.memberships.map((m) => `${esc(m.project_name)}<span class="hint">（${(m.roles || []).map((r) => `<span${ROLE_HINTS[r] ? ` title="${esc(ROLE_HINTS[r])}"` : ''}>${esc(ROLE_LABELS[r] || r)}</span>`).join(' / ') || '无角色（只读）'}${m.active ? '' : ' · 已停用'}）</span>`).join('<br>') : '<span class="hint">—</span>'}</td>
    <td>${a.active ? badge('启用', 'green') : badge('停用', 'gray')}</td>
    <td class="nowrap">${systemAccountActions(a)}</td>
  </tr>`).join('');
}

function systemAccountsHtml(data, orgs) {
  const rows = (data && data.items) || [];
  return `
    <div class="toolbar" style="display:flex;gap:8px;flex-wrap:wrap;margin-bottom:12px">
      <input type="text" id="sys-acc-q" placeholder="搜索姓名或账号" value="${esc(systemAccountState.q || '')}" style="max-width:220px">
      <select id="sys-acc-role" style="max-width:160px">
        <option value="">全部系统角色</option>
        <option value="super_admin" ${systemAccountState.role === 'super_admin' ? 'selected' : ''}>超级管理员</option>
        <option value="sub_admin" ${systemAccountState.role === 'sub_admin' ? 'selected' : ''}>子管理员</option>
        <option value="normal" ${systemAccountState.role === 'normal' ? 'selected' : ''}>普通账号</option>
      </select>
      <select id="sys-acc-org" style="max-width:180px">${orgOptionsHtml(orgs, systemAccountState.org)}</select>
      <button class="btn sm primary" id="sys-acc-new">＋ 新建账号</button>
      <span class="hint" style="align-self:center">${isSuperAdmin()
        ? '删除账号、分配或取消子管理员身份仅超管可操作；账号编辑、重置密码、启停与项目管理子管理员同样可用。'
        : '账号编辑与项目管理可用；不能删除账号、不能分配或取消子管理员身份，也不能重置密码或启停其他子管理员。'}</span>
    </div>
    <div class="table-wrap"><table>
      <thead><tr><th>姓名</th><th>账号</th><th>系统角色</th><th>组织</th><th>项目与角色</th><th>状态</th><th>操作</th></tr></thead>
      <tbody id="sys-acc-body">${systemAccountRows(rows, {})}</tbody>
    </table></div>
    <div id="sys-acc-pager">${pagerHtml('system-accounts', data || {})}</div>`;
}

function systemOrgHtml(orgs) {
  const rows = orgTree(orgs);
  return `
    <form class="form" id="sys-org-form" style="display:flex;gap:8px;flex-wrap:wrap;align-items:flex-end;margin-bottom:14px">
      <div class="form-row" style="min-width:200px"><label>组织名称</label><input type="text" id="sys-org-name" maxlength="40" placeholder="例如：研发中心"></div>
      <div class="form-row" style="min-width:180px"><label>上级组织</label><select id="sys-org-parent">${orgOptionsHtml(orgs, null)}</select></div>
      <button class="btn primary" type="submit">新建组织</button>
    </form>
    <div class="table-wrap"><table>
      <thead><tr><th>组织</th><th>上级</th><th>账号数</th><th>操作</th></tr></thead>
      <tbody>${rows.length ? rows.map((o) => `<tr>
        <td class="cell-title">${'　'.repeat(o.depth)}${esc(o.name)}</td>
        <td>${esc((orgs.find((x) => x.org_unit_id === o.parent_id) || {}).name || '—')}</td>
        <td>${o.account_count}</td>
        <td><button class="btn sm ghost" data-org-edit="${o.org_unit_id}">重命名 / 调整层级</button> <button class="btn sm ghost" data-org-del="${o.org_unit_id}">删除</button></td>
      </tr>`).join('') : `<tr><td colspan="4">${empty('还没有组织节点', '可先创建组织，再把账号归属到组织。')}</td></tr>`}</tbody>
    </table></div>`;
}

function systemMigrationHtml(report) {
  const rerun = '<button class="btn sm primary" id="sys-mig-run">重新运行迁移</button>';
  if (!report) return `<div class="notice warn">尚未运行存量账号迁移。</div><div style="margin-top:12px">${rerun}</div>`;
  const s = report.summary || {};
  const leads = s.leads || [];
  const exceptions = s.exceptions || [];
  return `
    <div class="split">
      <div class="card"><div class="card-body"><dl class="kv">
        <dt>迁移状态</dt><dd>${badge(report.status === 'COMPLETED' ? '已完成' : '需人工处理', report.status === 'COMPLETED' ? 'green' : 'amber')}</dd>
        <dt>执行时间</dt><dd>${fmtTime(report.created_at)}</dd>
        <dt>账号总数</dt><dd>${s.accounts_total ?? '—'}</dd>
        <dt>项目总数</dt><dd>${s.projects_total ?? '—'}</dd>
        <dt>降级成员</dt><dd>${s.demoted_total ?? 0} 人</dd>
      </dl><div style="margin-top:12px">${rerun}</div></div></div>
      <div class="card"><div class="card-body">
        <div class="card-title" style="margin-bottom:8px">需人工处理的例外</div>
        ${exceptions.length ? exceptions.map((e) => `<div class="notice warn" style="margin-bottom:8px">${esc(e.project_name)}（${esc(e.project_key)}）：${esc(e.message)}</div>`).join('') : '<div class="hint">无例外。</div>'}
      </div></div>
    </div>
    <div class="card section-gap"><div class="card-head"><div><div class="card-title">项目负责人分配结果</div><div class="card-sub">每个项目保留一名负责人；被移除项目负责人角色的成员列在下方</div></div></div>
      <div class="table-wrap"><table>
        <thead><tr><th>项目</th><th>项目负责人</th><th>状态</th><th>被降级的原管理员</th></tr></thead>
        <tbody>${leads.length ? leads.map((l) => `<tr>
          <td class="cell-title">${esc(l.project_name)}<div class="hint mono">${esc(l.project_key)}</div></td>
          <td>${esc(l.lead_name)}</td>
          <td>${l.lead_active ? badge('可用', 'green') : badge('停用', 'amber')}</td>
          <td>${l.demoted.length ? l.demoted.map((d) => `${esc(d.name)}<span class="hint">（剩余角色：${esc((d.roles_after || []).map((r) => ROLE_LABELS[r] || r).join(' / ') || '无')}）</span>`).join('<br>') : '<span class="hint">—</span>'}</td>
        </tr>`).join('') : `<tr><td colspan="4">${empty('暂无项目', '')}</td></tr>`}</tbody>
      </table></div>
    </div>`;
}

function systemAuditHtml() {
  return `<div id="system-log-panel">${logPanelHtml('system')}</div>`;
}

function systemMissingExecutorHtml(missingData) {
  const rows = (missingData && missingData.items) || [];
  return `<div class="card section-gap" style="${rows.length ? 'border:1px solid var(--red)' : ''}">
    <div class="card-head"><div>
      <div class="card-title" ${rows.length ? 'style="color:var(--red)"' : ''}>执行主理已缺失${missingData && missingData.total ? `（${missingData.total}）` : ''}</div>
      <div class="card-sub">账号删除导致执行主理 Agent 被一并删除；迭代状态不变，仍占用项目唯一执行名额。此处仅做提示、不额外拦截写操作；若责任主理或实际执行者已失去执行角色，切换阶段、写进展、提交报告、确认研发完成、迭代内加/移出条目会被角色校验拒绝（EXECUTOR_ROLE_REQUIRED）。</div>
    </div></div>
    <div class="table-wrap"><table>
      <thead><tr><th>迭代</th><th>项目</th><th>状态</th><th>原执行主理</th><th>缺失时间</th><th>原因</th><th></th></tr></thead>
      <tbody>${rows.length ? rows.map((r) => `<tr>
        <td class="cell-title mono">${esc(r.iteration_no)}</td>
        <td>${esc(r.project_name || r.project_key)}<div class="cell-sub mono">${esc(r.project_key)}</div></td>
        <td>${badge(ITERATION_LABEL[r.status] || r.status, ITERATION_CLASS[r.status] || 'gray')}</td>
        <td>${esc(r.executor_name || '（已删除）')}</td>
        <td class="nowrap">${fmtTime(r.missing_at)}</td>
        <td class="hint">${esc(r.missing_reason || '')}</td>
        <td class="nowrap">
          <button class="btn sm primary" data-mi-reassign="${esc(r.iteration_no)}" data-mi-project="${esc(r.project_key)}">指派新主理</button>
          <button class="btn sm danger" data-mi-abort="${esc(r.iteration_no)}" data-mi-project="${esc(r.project_key)}">中止迭代</button>
        </td>
      </tr>`).join('') : `<tr><td colspan="7" style="text-align:center;padding:12px">${badge('当前没有执行主理缺失的迭代', 'green')}</td></tr>`}</tbody>
    </table></div>
    ${missingData && missingData.total > (missingData.page_size || 20) ? pagerHtml('system-missing', missingData) : ''}
  </div>`;
}

function systemProjectsHtml(projectData, missingData) {
  const projects = (projectData && projectData.items) || [];
  return `${systemMissingExecutorHtml(missingData)}
  <div class="toolbar" style="padding:0 0 12px">
    <div class="hint">系统管理员负责项目新增/归档恢复、指派负责人与派遣/移出成员；账号删除与项目彻底删除仅超级管理员可操作。</div>
    <button class="btn primary" id="sys-proj-new">＋ 新建项目</button>
  </div>
  <div class="table-wrap"><table>
    <thead><tr><th>项目</th><th>负责人</th><th>访问模式</th><th>成员</th><th>状态</th><th></th></tr></thead>
    <tbody>${projects.length ? projects.map((p) => `<tr>
      <td><div class="cell-title">${esc(p.name)}</div><div class="cell-sub mono">${esc(p.project_key)}</div></td>
      <td>${esc(p.owner_name || '—')}</td>
      <td>${p.access_mode === 'OPEN' ? badge('开放提交', 'green') : badge('仅成员', 'gray')}</td>
      <td class="nowrap">自然人 ${p.human_members} · Agent ${p.agent_members}</td>
      <td>${p.status === 'ARCHIVED' ? badge('已归档', 'gray') : badge('进行中', 'green')}</td>
      <td class="nowrap">
        <button class="btn sm ghost" data-proj-members="${esc(p.project_key)}">成员</button>
        <button class="btn sm ghost" data-proj-owner="${esc(p.project_key)}">改派负责人</button>
        <button class="btn sm ghost" data-proj-status="${esc(p.project_key)}">${p.status === 'ARCHIVED' ? '恢复' : '归档'}</button>
        ${(p.status === 'ARCHIVED' && isSuperAdmin()) ? `<button class="btn sm danger" data-proj-delete="${esc(p.project_key)}">彻底删除</button>` : ''}
      </td>
    </tr>`).join('') : `<tr><td colspan="6">${empty('还没有项目', '新建项目时必须指定项目负责人。')}</td></tr>`}</tbody>
  </table></div>
  <div>${pagerHtml('system-projects', projectData || {})}</div>`;
}

async function openSystemProjectMembers(projectKey) {
  let data;
  let accounts;
  try {
    data = await api(`/api/system/projects/${encodeURIComponent(projectKey)}/members`);
    accounts = await api('/api/system/accounts');
  } catch (err) { return errorToast(err); }
  const members = data.members || [];
  const memberAccountIds = new Set(members.filter((m) => m.active).map((m) => m.account_id));
  const candidates = (accounts || []).filter((a) => a.active && !memberAccountIds.has(a.account_id));
  const candidateOptions = candidates.map((a) => `<label class="check" style="display:flex;margin:4px 0"><input type="checkbox" class="sp-account" value="${a.account_id}">${esc(a.display_name)}<span class="hint mono" style="margin-left:6px">${esc(a.username)}</span></label>`).join('');
  openModal({
    title: `项目成员 · ${data.project.name}`,
    sub: '派遣不分配角色；角色与启停由项目负责人处理',
    wide: true,
    body: `<div class="table-wrap"><table>
      <thead><tr><th>姓名</th><th>登录账号</th><th>角色</th><th>状态</th><th></th></tr></thead>
      <tbody>${members.length ? members.map((m) => `<tr>
        <td class="cell-title">${esc(m.name)}</td>
        <td class="mono">${esc(m.account_username || '—')}</td>
        <td>${(m.role_labels || []).map((r) => badge(r, 'gray')).join(' ') || badge('无角色（只读）', 'gray')}</td>
        <td>${m.active ? badge('启用', 'green') : badge('停用', 'gray')}</td>
        <td class="nowrap">${!(m.roles || []).includes('project_admin') ? `<button class="btn sm ghost" data-sp-remove="${m.member_id}">移出</button>` : ''}</td>
      </tr>`).join('') : `<tr><td colspan="5">${empty('还没有成员', '在下方选择账号派遣。')}</td></tr>`}</tbody>
    </table></div>
    ${isSystemAdmin() ? `<div class="form section-gap">
      <div class="form-row"><label>派遣账号</label>
        <div style="max-height:150px;overflow:auto;border:1px solid var(--line);border-radius:8px;padding:8px">${candidateOptions || '<div class="hint">没有可派遣的账号</div>'}</div>
      </div>
      <div class="form-error" id="sp-error" style="display:none"></div>
    </div>` : '<div class="notice" style="margin-top:12px">派遣与移出成员由系统管理员负责，项目负责人负责本项目内的角色分配与停用/启用。</div>'}`,
    footer: isSystemAdmin()
      ? '<button class="btn ghost" data-close>关闭</button><button class="btn primary" id="sp-dispatch">派遣所选账号</button>'
      : '<button class="btn ghost" data-close>关闭</button>',
    onMount: (root) => {
      const dispatchBtn = $('#sp-dispatch', root);
      if (dispatchBtn) dispatchBtn.addEventListener('click', async () => {
        const ids = $$('.sp-account:checked', root).map((box) => Number(box.value));
        if (!ids.length) return toast('请选择要派遣的账号', 'error');
        try {
          await api(`/api/system/projects/${encodeURIComponent(projectKey)}/members/dispatch`,
            { method: 'POST', body: { account_ids: ids } });
          toast('成员已派遣', 'success');
          await afterWrite({ context: true });
          await openSystemProjectMembers(projectKey);
        } catch (err) { errorToast(err); }
      });
      $$('[data-sp-remove]', root).forEach((el) => el.addEventListener('click', async () => {
        const member = members.find((m) => m.member_id === Number(el.dataset.spRemove));
        const isSelfRemove = Boolean(member && member.account_id && state.account
          && member.account_id === state.account.account_id);
        const promptText = isSelfRemove
          ? '确认把自己移出该项目？移出后你将立即失去该项目访问权限，需要系统管理员重新派遣才能回来；历史记录保留。'
          : '确认把该成员移出项目？移出后其项目角色清空、不再出现在成员列表，可随时重新派遣。';
        if (!confirm(promptText)) return;
        try {
          await api(`/api/system/projects/${encodeURIComponent(projectKey)}/members/${el.dataset.spRemove}`,
            { method: 'DELETE' });
          if (isSelfRemove) {
            toast('你已退出该项目', 'success');
            closeModal();
            await boot();
            return;
          }
          toast('成员已移出', 'success');
          await afterWrite({ context: true });
          await openSystemProjectMembers(projectKey);
        } catch (err) { errorToast(err); }
      }));
    },
  });
}

function bindMissingExecutorActions(root = document) {
  $$('[data-mi-reassign]', root).forEach((el) => el.addEventListener('click',
    () => openReassignExecutor(el.dataset.miProject, el.dataset.miReassign)));
  $$('[data-mi-abort]', root).forEach((el) => el.addEventListener('click',
    () => openAbortMissingIteration(el.dataset.miProject, el.dataset.miAbort)));
}

async function openReassignExecutor(projectKey, iterationNo) {
  let candidates;
  try {
    candidates = await api(`/api/system/projects/${encodeURIComponent(projectKey)}/executor-candidates`);
  } catch (err) { return errorToast(err); }
  const options = (candidates || []).map((m) =>
    `<option value="${m.member_id}">${esc(m.name)}${m.owner_name ? `（负责人 ${esc(m.owner_name)}）` : ''}</option>`).join('');
  openModal({
    title: `指派新执行主理 · ${iterationNo}`,
    sub: '只能选择本项目内启用且具备执行权限的 Agent',
    body: `<form class="form" id="mi-reassign-form">
      <div class="form-row"><label>新执行主理<span class="req">*</span></label>
        <select id="mi-agent">${options || '<option value="">本项目没有可用的执行 Agent</option>'}</select></div>
      <div class="notice">指派后迭代恢复原状态，执行主理缺失标记立即清除；如角色校验已拦截写操作，也会随之恢复。</div>
    </form>`,
    footer: `<button class="btn ghost" data-close>取消</button><button class="btn primary" id="mi-reassign-save"${(candidates || []).length ? '' : ' disabled'}>确认指派</button>`,
    onMount: (root) => {
      $('#mi-reassign-save', root).addEventListener('click', async () => {
        const memberId = Number($('#mi-agent', root).value);
        if (!memberId) return toast('请选择新的执行主理', 'error');
        const btn = $('#mi-reassign-save', root);
        btn.disabled = true;
        try {
          await api('/api/system/iterations/reassign-executor', {
            method: 'POST', body: { project_key: projectKey, iteration_no: iterationNo, member_id: memberId },
          });
          closeModal();
          toast('已指派新的执行主理', 'success');
          await afterWrite();
        } catch (err) {
          btn.disabled = false;
          errorToast(err);
        }
      });
    },
  });
}

function openAbortMissingIteration(projectKey, iterationNo) {
  openModal({
    title: `中止迭代 · ${iterationNo}`,
    sub: '执行主理已缺失，中止后释放本项目执行名额；该操作不可撤销',
    body: `<form class="form" id="mi-abort-form">
      <div class="form-row"><label>中止原因<span class="req">*</span></label>
        <textarea id="mi-abort-reason" placeholder="例如：原执行主理账号已删除，本轮需求转下轮重排"></textarea></div>
      <div class="notice warn">中止后迭代进入已中止状态，未完成条目回到待处理池；审计会记录本次操作与原因。</div>
    </form>`,
    footer: '<button class="btn ghost" data-close>取消</button><button class="btn danger" id="mi-abort-save">确认中止</button>',
    onMount: (root) => {
      $('#mi-abort-save', root).addEventListener('click', async () => {
        const reason = $('#mi-abort-reason', root).value.trim();
        if (!reason) return toast('请填写中止原因', 'error');
        const btn = $('#mi-abort-save', root);
        btn.disabled = true;
        try {
          await api('/api/system/iterations/abort', {
            method: 'POST', body: { project_key: projectKey, iteration_no: iterationNo, reason },
          });
          closeModal();
          toast('迭代已中止', 'success');
          await afterWrite();
        } catch (err) {
          btn.disabled = false;
          errorToast(err);
        }
      });
    },
  });
}

async function openSystemChangeOwner(projectKey) {
  let accounts;
  try {
    accounts = await api('/api/system/accounts');
  } catch (err) { return errorToast(err); }
  const options = (accounts || []).filter((a) => a.active)
    .map((a) => `<option value="${a.account_id}">${esc(a.display_name)}（${esc(a.username)}）</option>`).join('');
  openModal({
    title: '改派项目负责人',
    sub: '原负责人会降为普通成员并保留其他角色',
    body: `<form class="form" id="so-owner-form">
      <div class="form-row"><label>新负责人<span class="req">*</span></label><select id="so-owner">${options}</select></div>
      <div class="notice">每个项目只能有一名可用负责人；负责人身份不能由负责人自行转移。</div>
    </form>`,
    footer: '<button class="btn ghost" data-close>取消</button><button class="btn primary" id="so-owner-save">确认改派</button>',
    onMount: (root) => {
      $('#so-owner-save', root).addEventListener('click', async () => {
        const accountId = Number($('#so-owner', root).value);
        if (!accountId) return toast('请选择新的项目负责人', 'error');
        try {
          await api(`/api/system/projects/${encodeURIComponent(projectKey)}/owner`,
            { method: 'PUT', body: { account_id: accountId } });
          closeModal();
          toast('项目负责人已改派', 'success');
          await afterWrite({ context: true });
        } catch (err) { errorToast(err); }
      });
    },
  });
}

async function viewSystem(tab = 'accounts') {
  if (!isSystemAdmin()) {
    setPage('系统管理', '系统级权限只管人事与项目分配，不参与项目内角色与内容');
    $('#view').innerHTML = empty('无权访问', '系统管理仅对超级管理员与子管理员开放。');
    return;
  }
  const [audit] = await Promise.all([
    api(`/api/system/audit?${logQuery(systemLogState)}`),
  ]);
  systemLogState.items = audit.items;
  systemLogState.total = audit.total;
  systemLogState.page = audit.page;
  systemLogState.size = audit.page_size;
  const accountParams = new URLSearchParams({
    page: String(systemAccountState.page), page_size: String(systemAccountState.size),
  });
  if (systemAccountState.q) accountParams.set('q', systemAccountState.q);
  if (systemAccountState.role) accountParams.set('role', systemAccountState.role);
  if (systemAccountState.org) accountParams.set('org_unit_id', String(systemAccountState.org));
  const [accountData, orgs, migration, projectData, missingData] = await Promise.all([
    api(`/api/system/accounts?${accountParams.toString()}`),
    api('/api/system/org-units'),
    api('/api/system/migrations/account-model'),
    api(`/api/system/projects?page=${systemProjectState.page}&page_size=${systemProjectState.size}`),
    api(`/api/system/executor-missing?page=${systemMissingState.page}&page_size=${systemMissingState.size}`),
  ]);
  state.systemAccounts = accountData.items || [];
  state.systemOrgs = orgs;
  state.systemProjects = projectData.items || [];
  const projects = projectData.items || [];
  const tabs = [['accounts', '账号管理'], ['projects', '项目管理'], ['org', '组织架构'], ['migration', '迁移报告'], ['audit', '系统日志']];
  if (tab && !tabs.some(([key]) => key === tab)) {
    location.replace('#/system/accounts');
    return;
  }
  const activeTab = tabs.some(([key]) => key === tab) ? tab : 'accounts';
  setPage(activeTab === 'audit' ? '系统日志' : '系统管理',
    activeTab === 'audit' ? '系统级操作记录，按时间倒序展示，可筛选与翻页' : '系统级权限只管人事与项目分配，不参与项目内角色与内容');
  const body = activeTab === 'org' ? systemOrgHtml(orgs)
    : activeTab === 'migration' ? systemMigrationHtml(migration)
      : activeTab === 'audit' ? systemAuditHtml()
        : activeTab === 'projects' ? systemProjectsHtml(projectData, missingData)
          : systemAccountsHtml(accountData, orgs);

  const tabItems = tabs.map(([key, label]) => ({ key, label }));
  $('#view').innerHTML = `
    ${subtabsHtml(tabItems, activeTab, { ariaLabel: '系统管理子页面' })}
    <div class="card">
      <div class="card-head">
        <div><div class="card-title">系统管理</div><div class="card-sub">${isSuperAdmin() ? '超级管理员' : '子管理员'} · 账号全局唯一，可加入多个项目</div></div>
      </div>
      <div class="card-body">${body}</div>
    </div>`;
  bindSubtabs('system', tabItems, activeTab);
  if (activeTab === 'audit') bindLogControls('system');

  if (activeTab === 'accounts') {
    let accountPageData = accountData;
    const paint = () => {
      $('#sys-acc-body').innerHTML = systemAccountRows(accountPageData.items || [], {});
      const holder = $('#sys-acc-pager');
      if (holder) holder.innerHTML = pagerHtml('system-accounts', accountPageData);
      bindPager('system-accounts', accountPageData, (page) => {
        systemAccountState.page = page;
        refresh();
      });
      bindAccountActions();
    };
    const refresh = async () => {
      const params = new URLSearchParams({
        page: String(systemAccountState.page), page_size: String(systemAccountState.size),
      });
      if (systemAccountState.q) params.set('q', systemAccountState.q);
      if (systemAccountState.role) params.set('role', systemAccountState.role);
      if (systemAccountState.org) params.set('org_unit_id', String(systemAccountState.org));
      try {
        accountPageData = await api(`/api/system/accounts?${params.toString()}`);
        state.systemAccounts = accountPageData.items || [];
        paint();
      } catch (err) { errorToast(err); }
    };
    const apply = (patch) => { Object.assign(systemAccountState, patch, { page: 1 }); refresh(); };
    let accountTimer = null;
    $('#sys-acc-q').addEventListener('input', (event) => {
      clearTimeout(accountTimer);
      accountTimer = setTimeout(() => apply({ q: event.target.value.trim() }), 260);
    });
    $('#sys-acc-role').addEventListener('change', (event) => apply({ role: event.target.value }));
    $('#sys-acc-org').addEventListener('change', (event) => apply({ org: Number(event.target.value) || null }));
    $('#sys-acc-new').addEventListener('click', () => openSystemAccountModal(orgs));
    paint();
  } else if (activeTab === 'projects') {
    $('#sys-proj-new').addEventListener('click', openCreateProject);
    bindMissingExecutorActions($('#view'));
    bindPager('system-projects', projectData, (page) => {
      systemProjectState.page = page;
      viewSystem('projects').catch(errorToast);
    });
    bindPager('system-missing', missingData, (page) => {
      systemMissingState.page = page;
      viewSystem('projects').catch(errorToast);
    });
    $$('[data-proj-members]').forEach((el) => el.addEventListener('click',
      () => openSystemProjectMembers(el.dataset.projMembers)));
    $$('[data-proj-owner]').forEach((el) => el.addEventListener('click',
      () => openSystemChangeOwner(el.dataset.projOwner)));
    $$('[data-proj-delete]').forEach((el) => el.addEventListener('click', () => {
      const project = projects.find((p) => p.project_key === el.dataset.projDelete);
      if (!project) return;
      if (!confirm(`彻底删除项目「${project.name}」？将清除项目内的反馈、需求/BUG、迭代、审计、图片与成员关系，且不可恢复。`)) return;
      if (!confirm(`二次确认：项目「${project.name}」（${project.project_key}）的数据删除后无法找回，确定继续？`)) return;
      api(`/api/system/projects/${encodeURIComponent(project.project_key)}`, { method: 'DELETE' })
        .then(async () => {
          toast('项目已彻底删除', 'success');
          await afterWrite({ context: true });
        })
        .catch(errorToast);
    }));
    $$('[data-proj-status]').forEach((el) => el.addEventListener('click', () => {
      const project = projects.find((p) => p.project_key === el.dataset.projStatus);
      if (!project) return;
      const archive = project.status !== 'ARCHIVED';
      if (!confirm(`确认${archive ? '归档' : '恢复'}项目「${project.name}」？${archive ? '归档后项目立即转为只读。' : '恢复后项目重新可写。'}`)) return;
      api(`/api/system/projects/${encodeURIComponent(project.project_key)}/${archive ? 'archive' : 'restore'}`,
        { method: 'POST', body: {} })
        .then(async () => {
          toast(`项目已${archive ? '归档' : '恢复'}`, 'success');
          await afterWrite({ context: true });
        })
        .catch(errorToast);
    }));
  } else if (activeTab === 'org') {
    $('#sys-org-form').addEventListener('submit', async (event) => {
      event.preventDefault();
      const name = $('#sys-org-name').value.trim();
      if (!name) return toast('组织名称必填', 'error');
      try {
        await api('/api/system/org-units', {
          method: 'POST',
          body: { name, parent_id: Number($('#sys-org-parent').value) || null },
        });
        toast('组织已创建', 'success');
        await afterWrite();
      } catch (err) { errorToast(err); }
    });
    $$('[data-org-edit]').forEach((el) => el.addEventListener('click', () => {
      const org = orgs.find((o) => o.org_unit_id === Number(el.dataset.orgEdit));
      if (org) openSystemOrgModal(org, orgs);
    }));
    $$('[data-org-del]').forEach((el) => el.addEventListener('click', async () => {
      const org = orgs.find((o) => o.org_unit_id === Number(el.dataset.orgDel));
      if (!org) return;
      if (!confirm(`确认删除组织「${org.name}」？组织下不能有子节点或账号。`)) return;
      try {
        await api(`/api/system/org-units/${org.org_unit_id}`, { method: 'DELETE' });
        toast('组织已删除', 'success');
        await afterWrite();
      } catch (err) { errorToast(err); }
    }));
  } else if (activeTab === 'migration') {
    $('#sys-mig-run').addEventListener('click', async () => {
      if (!confirm('重新运行存量账号迁移？迁移是幂等的：每个项目只会保留一名项目负责人。')) return;
      try {
        await api('/api/system/migrations/account-model/run', { method: 'POST', body: {} });
        toast('迁移已完成', 'success');
        await afterWrite();
      } catch (err) { errorToast(err); }
    });
  }
}

function bindAccountActions() {
  $$('[data-acc-edit]').forEach((el) => el.addEventListener('click', () => {
    const account = state.systemAccounts.find((a) => a.account_id === Number(el.dataset.accEdit));
    if (account) openSystemAccountModal(state.systemOrgs, account);
  }));
  $$('[data-acc-pwd]').forEach((el) => el.addEventListener('click', () => openResetPasswordModal(Number(el.dataset.accPwd))));
  $$('[data-acc-toggle]').forEach((el) => el.addEventListener('click', async () => {
    const account = state.systemAccounts.find((a) => a.account_id === Number(el.dataset.accToggle));
    if (!account) return;
    if (!confirm(`确认${account.active ? '停用' : '启用'}账号「${account.display_name}」？`)) return;
    try {
      await api(`/api/system/accounts/${account.account_id}/toggle`, { method: 'POST', body: {} });
      toast('账号状态已更新', 'success');
      await afterWrite();
    } catch (err) { errorToast(err); }
  }));
  $$('[data-acc-role]').forEach((el) => el.addEventListener('click', async () => {
    const account = state.systemAccounts.find((a) => a.account_id === Number(el.dataset.accRole));
    if (!account) return;
    const next = el.dataset.nextRole || null;
    if (!confirm(next ? `确认把「${account.display_name}」设为子管理员？` : `确认取消「${account.display_name}」的子管理员身份？`)) return;
    try {
      await api(`/api/system/accounts/${account.account_id}`, { method: 'PUT', body: { system_role: next } });
      toast('系统角色已更新', 'success');
      await afterWrite();
    } catch (err) { errorToast(err); }
  }));
  $$('[data-acc-delete]').forEach((el) => el.addEventListener('click',
    () => openDeleteAccount(Number(el.dataset.accDelete))));
}

async function openDeleteAccount(accountId) {
  let impact;
  try {
    impact = await api(`/api/system/accounts/${accountId}/deletion-impact`);
  } catch (err) { return errorToast(err); }
  const agents = impact.agents || [];
  const leadProjects = impact.lead_projects || [];
  const memberships = impact.memberships || [];
  const running = impact.agent_active_iterations || [];
  openModal({
    title: `删除账号 · ${impact.account.display_name}`,
    sub: '账号将从系统中彻底删除，不可恢复；历史数据保留但不再关联到该账号',
    wide: true,
    body: `<div class="notice error" style="border-left:4px solid var(--red)">
        <strong>此操作不可恢复。</strong>账号的登录凭据、会话与成员关联将立即失效；历史反馈、需求/BUG、迭代、审计记录不会被清空，仍会显示为「原名称（已删除）」。
      </div>
      <dl class="kv" style="margin-top:14px">
        <dt>账号</dt><dd>${esc(impact.account.display_name)}<span class="hint mono" style="margin-left:6px">${esc(impact.account.username)}</span></dd>
        <dt>所属项目</dt><dd>${memberships.length ? esc(memberships.map((m) => m.project_name).join('、')) : '—'}</dd>
        <dt>名下 Agent</dt><dd>${agents.length ? esc(agents.map((a) => a.name).join('、')) + `<span class="hint">（共 ${agents.length} 个，将一并删除，不转交）</span>` : '无'}</dd>
        <dt>需超管接管</dt><dd>${leadProjects.length ? esc(leadProjects.map((p) => p.project_name).join('、')) + '<span class="hint">（负责人转为超管）</span>' : '无'}</dd>
      </dl>
      ${running.length ? `<div class="notice warn" style="margin-top:12px">
        <strong>${running.length} 个迭代正在由该账号的 Agent 执行</strong>，删除后会被标记为「执行主理已缺失」，在指派新主理或中止前仍占用项目执行名额：
        <ul style="margin:6px 0 0 18px">${running.map((it) => `<li class="mono">${esc(it.iteration_no)}<span class="hint" style="margin-left:6px">${esc(it.project_key)}</span></li>`).join('')}</ul>
      </div>` : ''}`,
    footer: '<button class="btn ghost" data-close>取消</button><button class="btn danger" id="acc-delete-confirm">我已了解，彻底删除</button>',
    onMount: (root) => {
      $('#acc-delete-confirm', root).addEventListener('click', async () => {
        if (!confirm(`再次确认：彻底删除账号「${impact.account.display_name}」及其名下 ${agents.length} 个 Agent？此操作不可恢复。`)) return;
        const btn = $('#acc-delete-confirm', root);
        btn.disabled = true;
        try {
          const result = await api(`/api/system/accounts/${accountId}`, { method: 'DELETE' });
          closeModal();
          const notes = [`已删除账号，移除 ${result.memberships_removed} 个成员关系`];
          if (result.agent_count) notes.push(`删除 Agent ${result.agent_count} 个`);
          if (result.projects_taken_over.length) notes.push(`接管项目 ${result.projects_taken_over.length} 个`);
          if (result.executor_missing_iterations.length) notes.push(`标记执行主理缺失 ${result.executor_missing_iterations.length} 个迭代`);
          toast(notes.join('，'), 'success');
          await afterWrite({ context: true });
        } catch (err) {
          btn.disabled = false;
          errorToast(err);
        }
      });
    },
  });
}

function openSystemAccountModal(orgs, account = null) {
  const editing = Boolean(account);
  const roleField = isSuperAdmin() && (!editing || account.system_role !== 'super_admin')
    ? `<div class="form-row"><label>系统角色</label><select id="sa-role">
        <option value="">普通账号</option>
        <option value="sub_admin" ${editing && account.system_role === 'sub_admin' ? 'selected' : ''}>子管理员</option>
      </select><div class="hint">系统内只有一个超级管理员；子管理员只能由超管分配。</div></div>`
    : '';
  openModal({
    title: editing ? '编辑账号' : '新建账号',
    sub: editing ? account.username : '账号全局唯一，可加入多个项目',
    body: `<form class="form" id="sa-form">
      <div class="form-row two">
        <div class="form-row"><label>姓名<span class="req">*</span></label><input type="text" id="sa-name" value="${esc(editing ? account.display_name : '')}"></div>
        <div class="form-row"><label>登录账号<span class="req">*</span></label><input type="text" class="mono" id="sa-username" ${editing ? 'disabled' : ''} value="${esc(editing ? account.username : '')}"></div>
      </div>
      ${editing ? '' : '<div class="form-row"><label>初始密码<span class="req">*</span></label><input type="password" id="sa-password" placeholder="至少 6 位"></div>'}
      <div class="form-row"><label>所属组织</label><select id="sa-org">${orgOptionsHtml(orgs, editing ? account.org_unit_id : null)}</select></div>
      ${roleField}
      <div class="form-error" id="sa-error" style="display:none"></div>
    </form>`,
    footer: `<button class="btn ghost" data-close>取消</button><button class="btn primary" id="sa-save">${editing ? '保存' : '创建'}</button>`,
    onMount: (root) => {
      $('#sa-save', root).addEventListener('click', async () => {
        const errorBox = $('#sa-error', root);
        errorBox.style.display = 'none';
        const body = {
          display_name: $('#sa-name', root).value.trim(),
          org_unit_id: Number($('#sa-org', root).value) || null,
        };
        const roleEl = $('#sa-role', root);
        if (roleEl) body.system_role = roleEl.value || null;
        if (!editing) {
          body.username = $('#sa-username', root).value.trim();
          body.password = $('#sa-password', root).value;
          if (!body.username || body.password.length < 6) return toast('账号必填，密码至少 6 位', 'error');
        }
        try {
          if (editing) await api(`/api/system/accounts/${account.account_id}`, { method: 'PUT', body });
          else await api('/api/system/accounts', { method: 'POST', body });
          closeModal();
          toast(editing ? '账号已更新' : '账号已创建', 'success');
          await afterWrite();
        } catch (err) {
          errorBox.textContent = err.message;
          errorBox.style.display = 'block';
        }
      });
    },
  });
}

function openChangePassword() {
  openModal({
    title: '修改密码',
    sub: '修改本人登录密码；成功后保留当前会话，其他设备上的会话全部失效',
    body: `<form class="form" id="cp-form">
      <div class="form-row"><label>原密码<span class="req">*</span></label><input type="password" id="cp-old" autocomplete="current-password"></div>
      <div class="form-row"><label>新密码<span class="req">*</span></label><input type="password" id="cp-new" placeholder="至少 6 位，且不能与原密码相同" autocomplete="new-password"></div>
      <div class="form-row"><label>确认新密码<span class="req">*</span></label><input type="password" id="cp-confirm" autocomplete="new-password"></div>
      <div class="hint">连续输错原密码 5 次将锁定 15 分钟。超级管理员可在「系统管理 → 账号」重置他人密码。</div>
      <div class="form-error" id="cp-error" style="display:none"></div>
    </form>`,
    footer: '<button class="btn ghost" data-close>取消</button><button class="btn primary" id="cp-save">保存新密码</button>',
    onMount: (root) => {
      $('#cp-save', root).addEventListener('click', async () => {
        const oldPassword = $('#cp-old', root).value;
        const newPassword = $('#cp-new', root).value;
        const confirmPassword = $('#cp-confirm', root).value;
        const errorBox = $('#cp-error', root);
        errorBox.style.display = 'none';
        const fail = (message) => { errorBox.textContent = message; errorBox.style.display = 'block'; };
        if (!oldPassword) return fail('请输入原密码');
        if (newPassword.length < 6) return fail('新密码至少 6 位');
        if (newPassword === oldPassword) return fail('新密码不能与原密码相同');
        if (newPassword !== confirmPassword) return fail('两次输入的新密码不一致');
        try {
          await api('/api/auth/change-password', {
            method: 'POST',
            body: { old_password: oldPassword, new_password: newPassword },
          });
          closeModal();
          toast('密码已修改，其他设备上的会话已失效', 'success');
        } catch (err) { fail(err.message); }
      });
    },
  });
}

function openResetPasswordModal(accountId) {
  // 修改本人密码统一走自助入口（校验原密码）；只有重置他人密码才走系统管理员重置。
  if (state.account && state.account.id === accountId) return openChangePassword();
  openModal({
    title: '重置密码',
    sub: '重置后该账号的现有会话立即失效',
    body: `<form class="form" id="rp-form">
      <div class="form-row"><label>新密码<span class="req">*</span></label><input type="password" id="rp-password" placeholder="至少 6 位"></div>
      <div class="hint">超级管理员重置他人密码无需原密码，操作会写入账号级系统审计。</div>
      <div class="form-error" id="rp-error" style="display:none"></div>
    </form>`,
    footer: '<button class="btn ghost" data-close>取消</button><button class="btn primary" id="rp-save">重置密码</button>',
    onMount: (root) => {
      $('#rp-save', root).addEventListener('click', async () => {
        const password = $('#rp-password', root).value;
        if (password.length < 6) return toast('密码至少 6 位', 'error');
        try {
          await api(`/api/system/accounts/${accountId}/reset-password`, { method: 'POST', body: { password } });
          closeModal();
          toast('密码已重置', 'success');
        } catch (err) { errorToast(err); }
      });
    },
  });
}

function openSystemOrgModal(org, orgs) {
  openModal({
    title: '编辑组织',
    sub: '可重命名或调整上级组织',
    body: `<form class="form" id="so-form">
      <div class="form-row"><label>组织名称<span class="req">*</span></label><input type="text" id="so-name" maxlength="40" value="${esc(org.name)}"></div>
      <div class="form-row"><label>上级组织</label><select id="so-parent">${orgOptionsHtml(orgs, org.parent_id, org.org_unit_id)}</select></div>
      <div class="form-error" id="so-error" style="display:none"></div>
    </form>`,
    footer: '<button class="btn ghost" data-close>取消</button><button class="btn primary" id="so-save">保存</button>',
    onMount: (root) => {
      $('#so-save', root).addEventListener('click', async () => {
        const name = $('#so-name', root).value.trim();
        if (!name) return toast('组织名称必填', 'error');
        try {
          await api(`/api/system/org-units/${org.org_unit_id}`, {
            method: 'PUT',
            body: { name, parent_id: Number($('#so-parent', root).value) || null },
          });
          closeModal();
          toast('组织已更新', 'success');
          await afterWrite();
        } catch (err) { errorToast(err); }
      });
    },
  });
}

/* ============================== 通知 ============================== */

async function loadNotifications() {
  try {
    const data = await api('/api/notifications?limit=20');
    state.unread = data.unread_count || 0;
    const count = $('#notify-count');
    if (count) {
      count.textContent = state.unread;
      count.style.display = state.unread ? '' : 'none';
    }
  } catch (err) { /* 静默 */ }
}

function notifyRowsHtml(rows) {
  return rows.length ? rows.map((row) => `
    <div class="list-item" data-notify-row="${row.id}">
      <div><div class="list-title">${esc(row.message)}</div><div class="list-meta">${fmtTime(row.created_at)}</div></div>
      <div class="nowrap">${row.read ? badge('已读', 'gray') : badge('未读', 'amber')}<button class="btn sm ghost" data-notify-del="${row.id}">删除</button></div>
    </div>`).join('') : empty('暂无通知', '');
}

async function openNotifications() {
  let rows = [];
  let unread = 0;
  let nextBefore = null;
  let hasMore = false;
  try {
    const sync = async (before) => {
      const query = before ? `?limit=20&before_id=${before}` : '?limit=20';
      const data = await api(`/api/notifications${query}`);
      rows = before ? rows.concat(data.items) : data.items;
      unread = data.unread_count || 0;
      nextBefore = data.next_before_id;
      hasMore = Boolean(data.has_more);
    };
    await sync(null);
    openModal({
      title: '通知',
      sub: unread ? `还有 ${unread} 条未读` : '暂无未读通知',
      body: `<div class="list" id="notify-list">${notifyRowsHtml(rows)}</div>`,
      footer: `<button class="btn ghost" id="notify-more" ${hasMore ? '' : 'style="display:none"'}>加载更多</button>
               <button class="btn ghost" id="notify-clear-read">清空已读</button>
               <button class="btn" id="read-all">全部标为已读</button>
               <button class="btn primary" data-close>关闭</button>`,
      onMount: (root) => {
        const fresh = async () => {
          rows = [];
          await sync(null);
          $('#notify-list', root).innerHTML = notifyRowsHtml(rows);
          $('#notify-more', root).style.display = hasMore ? '' : 'none';
        };
        $('#notify-list', root).addEventListener('click', async (event) => {
          const id = event.target.dataset.notifyDel;
          if (!id) return;
          try {
            await api(`/api/notifications/${encodeURIComponent(id)}`, { method: 'DELETE' });
            toast('通知已删除', 'success');
            await fresh();
            await loadNotifications();
          } catch (err) { errorToast(err); }
        });
        const moreBtn = $('#notify-more', root);
        if (moreBtn) moreBtn.addEventListener('click', async () => {
          if (!nextBefore) return;
          try {
            await sync(nextBefore);
            $('#notify-list', root).innerHTML = notifyRowsHtml(rows);
            moreBtn.style.display = hasMore ? '' : 'none';
          } catch (err) { errorToast(err); }
        });
        $('#notify-clear-read', root).addEventListener('click', async () => {
          try {
            const result = await api('/api/notifications/clear-read', { method: 'POST', body: {} });
            toast(`已清空 ${result.deleted_count || 0} 条已读通知`, 'success');
            await fresh();
            await loadNotifications();
          } catch (err) { errorToast(err); }
        });
        $('#read-all', root).addEventListener('click', async () => {
          try {
            await api('/api/notifications/read', { method: 'POST', body: {} });
            toast('已全部标为已读', 'success');
            await fresh();
            await loadNotifications();
          } catch (err) { errorToast(err); }
        });
      },
    });
  } catch (err) { errorToast(err); }
}

/* ============================== 入口 ============================== */

/* 版本号以后端健康检查为准，避免前后端版本不一致。 */
async function loadAppVersion() {
  const el = document.getElementById('app-version');
  try {
    const res = await fetch('/api/health');
    const payload = await res.json();
    const version = payload && payload.data && payload.data.version;
    if (el && version) el.textContent = `v${version}`;
  } catch (err) {
    if (el) el.textContent = '';
  }
}

loadAppVersion();
boot();
