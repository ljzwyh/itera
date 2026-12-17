PRAGMA journal_mode = WAL;

CREATE TABLE IF NOT EXISTS accounts (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  username TEXT NOT NULL UNIQUE,
  password_hash TEXT NOT NULL,
  display_name TEXT NOT NULL,
  system_role TEXT CHECK(system_role IN ('super_admin', 'sub_admin')),
  org_unit_id INTEGER REFERENCES org_units(id),
  active INTEGER NOT NULL DEFAULT 1,
  failed_password_attempts INTEGER NOT NULL DEFAULT 0,
  password_locked_until TEXT,
  created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS org_units (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL,
  parent_id INTEGER REFERENCES org_units(id),
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_org_units_parent ON org_units(parent_id);

CREATE TABLE IF NOT EXISTS system_audit_logs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  actor_account_id INTEGER,
  actor_name TEXT,
  action TEXT NOT NULL,
  object_type TEXT NOT NULL,
  object_id TEXT NOT NULL,
  before_value TEXT,
  after_value TEXT,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_system_audit ON system_audit_logs(created_at);

CREATE TABLE IF NOT EXISTS migration_reports (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  kind TEXT NOT NULL,
  status TEXT NOT NULL,
  summary TEXT NOT NULL,
  created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sessions (
  token TEXT PRIMARY KEY,
  account_id INTEGER NOT NULL REFERENCES accounts(id),
  created_at TEXT NOT NULL,
  expires_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS projects (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  project_key TEXT NOT NULL UNIQUE,
  name TEXT NOT NULL,
  timezone TEXT NOT NULL DEFAULT 'Asia/Shanghai',
  feedback_secret TEXT,
  item_limit INTEGER NOT NULL DEFAULT 16,
  min_fill INTEGER NOT NULL DEFAULT 5,
  strategy_version INTEGER NOT NULL DEFAULT 1,
  status TEXT NOT NULL DEFAULT 'ACTIVE',
  access_mode TEXT NOT NULL DEFAULT 'CLOSED' CHECK(access_mode IN ('OPEN', 'CLOSED')),
  allow_iteration_review_proxy INTEGER NOT NULL DEFAULT 1,
  allow_completion_confirm_proxy INTEGER NOT NULL DEFAULT 1,
  allow_release_proxy INTEGER NOT NULL DEFAULT 1,
  allow_self_review INTEGER NOT NULL DEFAULT 0,
  allow_abort_proxy INTEGER NOT NULL DEFAULT 0,
  allow_agent_feedback_promote INTEGER NOT NULL DEFAULT 0,
  allow_agent_feedback_close INTEGER NOT NULL DEFAULT 0,
  allow_release_version_fix_proxy INTEGER NOT NULL DEFAULT 0,
  allow_public_attachment_upload INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS members (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  project_id INTEGER NOT NULL REFERENCES projects(id),
  kind TEXT NOT NULL CHECK(kind IN ('human', 'agent')),
  name TEXT NOT NULL,
  account_id INTEGER REFERENCES accounts(id),
  owner_member_id INTEGER REFERENCES members(id),
  client_id TEXT UNIQUE,
  secret_hash TEXT,
  secret_encrypted TEXT,
  roles TEXT NOT NULL DEFAULT '[]',
  active INTEGER NOT NULL DEFAULT 1,
  removed_at TEXT,
  deleted_at TEXT,
  joined_at TEXT,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_members_project ON members(project_id);
CREATE INDEX IF NOT EXISTS idx_members_account ON members(account_id);

CREATE TABLE IF NOT EXISTS feedbacks (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  project_id INTEGER NOT NULL REFERENCES projects(id),
  feedback_no TEXT NOT NULL UNIQUE,
  seq INTEGER NOT NULL,
  title TEXT NOT NULL,
  description TEXT NOT NULL,
  screenshots TEXT NOT NULL DEFAULT '[]',
  contact TEXT,
  environment TEXT,
  source TEXT NOT NULL DEFAULT 'PUBLIC',
  submitter_account_id INTEGER REFERENCES accounts(id),
  creator_member_id INTEGER REFERENCES members(id),
  submit_channel TEXT,
  subject_type TEXT,
  subject_owner_member_id INTEGER REFERENCES members(id),
  status TEXT NOT NULL DEFAULT 'RECEIVED',
  close_reason TEXT,
  closed_by INTEGER REFERENCES members(id),
  closed_at TEXT,
  promoted_to TEXT,
  promoted_by INTEGER REFERENCES members(id),
  promoted_at TEXT,
  fingerprint TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_feedbacks_project ON feedbacks(project_id, status);

CREATE TABLE IF NOT EXISTS work_items (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  project_id INTEGER NOT NULL REFERENCES projects(id),
  item_no TEXT NOT NULL UNIQUE,
  seq INTEGER NOT NULL,
  type TEXT NOT NULL CHECK(type IN ('REQ', 'BUG')),
  title TEXT NOT NULL,
  description TEXT NOT NULL,
  domain TEXT NOT NULL DEFAULT '',
  impact TEXT NOT NULL DEFAULT 'SOME',
  severity TEXT NOT NULL DEFAULT 'MEDIUM',
  importance INTEGER NOT NULL DEFAULT 0,
  urgency INTEGER NOT NULL DEFAULT 0,
  acceptance TEXT NOT NULL DEFAULT '',
  prereq_note TEXT,
  agent_summary TEXT,
  status TEXT NOT NULL DEFAULT 'PENDING',
  source TEXT NOT NULL,
  source_feedback TEXT,
  submitter_account_id INTEGER REFERENCES accounts(id),
  merged_feedback TEXT NOT NULL DEFAULT '[]',
  iteration_id INTEGER,
  creator_member_id INTEGER REFERENCES members(id),
  owner_member_id INTEGER REFERENCES members(id),
  submit_channel TEXT,
  subject_type TEXT,
  subject_owner_member_id INTEGER REFERENCES members(id),
  merged_into TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_items_project ON work_items(project_id, status);
CREATE INDEX IF NOT EXISTS idx_items_iteration ON work_items(iteration_id);

CREATE TABLE IF NOT EXISTS images (
  id TEXT PRIMARY KEY,
  project_id INTEGER NOT NULL REFERENCES projects(id),
  owner_type TEXT NOT NULL CHECK(owner_type IN ('feedback', 'work_item', 'iteration', 'report', 'draft')),
  owner_no TEXT NOT NULL,
  kind TEXT NOT NULL DEFAULT 'image' CHECK(kind IN ('image', 'file')),
  original_name TEXT NOT NULL DEFAULT '',
  file_name TEXT NOT NULL,
  thumb_name TEXT NOT NULL DEFAULT '',
  mime TEXT NOT NULL,
  width INTEGER NOT NULL,
  height INTEGER NOT NULL,
  size INTEGER NOT NULL,
  created_by INTEGER REFERENCES members(id),
  created_at TEXT NOT NULL,
  deleted_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_images_owner ON images(project_id, owner_type, owner_no, deleted_at);
CREATE INDEX IF NOT EXISTS idx_images_project ON images(project_id, deleted_at);

CREATE TABLE IF NOT EXISTS evaluations (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  project_id INTEGER NOT NULL REFERENCES projects(id),
  target_type TEXT NOT NULL CHECK(target_type IN ('feedback', 'work_item')),
  target_no TEXT NOT NULL,
  evaluator_member_id INTEGER NOT NULL REFERENCES members(id),
  data TEXT NOT NULL DEFAULT '{}',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  UNIQUE(project_id, target_type, target_no, evaluator_member_id)
);

CREATE TABLE IF NOT EXISTS iterations (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  project_id INTEGER NOT NULL REFERENCES projects(id),
  iteration_no TEXT NOT NULL UNIQUE,
  seq INTEGER NOT NULL,
  revision INTEGER NOT NULL DEFAULT 1,
  status TEXT NOT NULL DEFAULT 'DRAFT',
  creation_path TEXT NOT NULL CHECK(creation_path IN ('AGENT_DRAFT', 'MANUAL')),
  strategy_version INTEGER NOT NULL DEFAULT 1,
  goal_period TEXT,
  draft_notes TEXT NOT NULL DEFAULT '[]',
  reviewer_member_id INTEGER REFERENCES members(id),
  reviewed_by_member_id INTEGER REFERENCES members(id),
  review_conclusion TEXT,
  review_comment TEXT,
  review_reject_type TEXT,
  review_at TEXT,
  review_mode TEXT,
  review_agent_member_id INTEGER REFERENCES members(id),
  review_owner_member_id INTEGER REFERENCES members(id),
  review_confirmation_note TEXT,
  review_scope_changes TEXT,
  executor_member_id INTEGER REFERENCES members(id),
  executor_owner_member_id INTEGER REFERENCES members(id),
  responsible_member_id INTEGER REFERENCES members(id),
  suggested_agent_member_id INTEGER REFERENCES members(id),
  executor_missing_at TEXT,
  executor_missing_reason TEXT,
  started_at TEXT,
  ended_at TEXT,
  stage TEXT,
  progress_text TEXT,
  progress_updated_at TEXT,
  progress_by_member_id INTEGER REFERENCES members(id),
  completion_report TEXT,
  completion_confirmed_by INTEGER REFERENCES members(id),
  completion_confirmed_at TEXT,
  completion_confirm_mode TEXT,
  completion_confirm_agent_member_id INTEGER REFERENCES members(id),
  completion_confirm_owner_member_id INTEGER REFERENCES members(id),
  completion_confirm_note TEXT,
  report_removal_log TEXT,
  report_needs_resubmit INTEGER NOT NULL DEFAULT 0,
  release_note TEXT,
  release_note_generated_by INTEGER REFERENCES members(id),
  release_note_generated_at TEXT,
  release_note_adopted INTEGER NOT NULL DEFAULT 0,
  release_mode TEXT,
  release_agent_member_id INTEGER REFERENCES members(id),
  release_owner_member_id INTEGER REFERENCES members(id),
  release_confirmation_note TEXT,
  released_by INTEGER REFERENCES members(id),
  released_at TEXT,
  release_version TEXT,
  abort_reason TEXT,
  aborted_by INTEGER REFERENCES members(id),
  aborted_at TEXT,
  abort_mode TEXT,
  abort_agent_member_id INTEGER REFERENCES members(id),
  abort_owner_member_id INTEGER REFERENCES members(id),
  abort_confirmation_note TEXT,
  abort_switch_state INTEGER,
  submit_channel TEXT,
  subject_type TEXT,
  subject_owner_member_id INTEGER REFERENCES members(id),
  created_by INTEGER REFERENCES members(id),
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_iterations_project ON iterations(project_id, status);
-- 发布版本号同项目内唯一；仅约束非空值，历史空值允许存在多条。
CREATE UNIQUE INDEX IF NOT EXISTS idx_iterations_release_version
  ON iterations(project_id, release_version)
  WHERE release_version IS NOT NULL AND release_version <> '';

CREATE TABLE IF NOT EXISTS iteration_items (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  iteration_id INTEGER NOT NULL REFERENCES iterations(id),
  item_no TEXT NOT NULL,
  reason_code TEXT,
  position INTEGER NOT NULL DEFAULT 0,
  is_extra INTEGER NOT NULL DEFAULT 0,
  baseline TEXT,
  source_changed INTEGER NOT NULL DEFAULT 0,
  source_change_fields TEXT NOT NULL DEFAULT '[]',
  impl_diff TEXT CHECK(impl_diff IN ('CONSISTENT', 'DIFF')),
  impl_diff_note TEXT,
  impl_diff_at TEXT,
  impl_diff_by_member_id INTEGER REFERENCES members(id),
  submit_channel TEXT,
  subject_type TEXT,
  subject_owner_member_id INTEGER REFERENCES members(id),
  added_at TEXT NOT NULL,
  UNIQUE(iteration_id, item_no)
);

CREATE TABLE IF NOT EXISTS audit_logs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  project_id INTEGER NOT NULL,
  actor_member_id INTEGER,
  actor_account_id INTEGER,
  actor_name TEXT,
  action TEXT NOT NULL,
  object_type TEXT NOT NULL,
  object_id TEXT NOT NULL,
  before_value TEXT,
  after_value TEXT,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_audit_project ON audit_logs(project_id, created_at);

CREATE TABLE IF NOT EXISTS notifications (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  project_id INTEGER NOT NULL,
  member_id INTEGER NOT NULL,
  type TEXT NOT NULL,
  message TEXT NOT NULL,
  object_type TEXT,
  object_id TEXT,
  created_at TEXT NOT NULL,
  read_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_notifications_member ON notifications(member_id, read_at);

CREATE TABLE IF NOT EXISTS idempotency_keys (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  project_id INTEGER NOT NULL,
  actor_member_id INTEGER,
  idem_key TEXT NOT NULL,
  scope TEXT NOT NULL,
  response TEXT NOT NULL,
  created_at TEXT NOT NULL,
  UNIQUE(project_id, scope, idem_key)
);

CREATE TABLE IF NOT EXISTS content_versions (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  project_id INTEGER NOT NULL REFERENCES projects(id),
  target_type TEXT NOT NULL CHECK(target_type IN ('work_item', 'feedback')),
  target_no TEXT NOT NULL,
  version_no INTEGER NOT NULL,
  snapshot TEXT NOT NULL,
  editor_member_id INTEGER REFERENCES members(id),
  note TEXT,
  created_at TEXT NOT NULL,
  UNIQUE(project_id, target_type, target_no, version_no)
);
CREATE INDEX IF NOT EXISTS idx_content_versions ON content_versions(project_id, target_type, target_no, version_no);

CREATE TABLE IF NOT EXISTS strategy_versions (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  project_id INTEGER NOT NULL REFERENCES projects(id),
  version INTEGER NOT NULL,
  item_limit INTEGER NOT NULL,
  min_fill INTEGER NOT NULL,
  changed_by INTEGER REFERENCES members(id),
  created_at TEXT NOT NULL,
  UNIQUE(project_id, version)
);

CREATE TABLE IF NOT EXISTS iteration_report_revisions (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  iteration_id INTEGER NOT NULL REFERENCES iterations(id),
  revision_no INTEGER NOT NULL,
  markdown TEXT NOT NULL,
  editor_member_id INTEGER NOT NULL REFERENCES members(id),
  diff_note TEXT NOT NULL,
  created_at TEXT NOT NULL,
  UNIQUE(iteration_id, revision_no)
);
CREATE INDEX IF NOT EXISTS idx_report_revisions ON iteration_report_revisions(iteration_id, revision_no);

-- 更新说明版本历史：发布采用与已发布订正都保留一条，便于回看正文与操作者。
CREATE TABLE IF NOT EXISTS iteration_release_note_versions (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  project_id INTEGER NOT NULL REFERENCES projects(id),
  iteration_id INTEGER NOT NULL REFERENCES iterations(id),
  version_no INTEGER NOT NULL,
  content TEXT NOT NULL,
  editor_member_id INTEGER REFERENCES members(id),
  editor_owner_member_id INTEGER REFERENCES members(id),
  mode TEXT,
  reason TEXT,
  source TEXT,
  created_at TEXT NOT NULL,
  UNIQUE(iteration_id, version_no)
);
CREATE INDEX IF NOT EXISTS idx_release_note_versions
  ON iteration_release_note_versions(iteration_id, version_no);

-- 迭代目标描述变更历史：每次修改保留一条，便于对比版本。
CREATE TABLE IF NOT EXISTS iteration_goal_versions (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  project_id INTEGER NOT NULL REFERENCES projects(id),
  iteration_id INTEGER NOT NULL REFERENCES iterations(id),
  version_no INTEGER NOT NULL,
  goal_period TEXT,
  editor_member_id INTEGER REFERENCES members(id),
  note TEXT,
  source TEXT,
  created_at TEXT NOT NULL,
  UNIQUE(iteration_id, version_no)
);
CREATE INDEX IF NOT EXISTS idx_goal_versions ON iteration_goal_versions(iteration_id, version_no);

CREATE TABLE IF NOT EXISTS project_memories (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  project_id INTEGER NOT NULL REFERENCES projects(id),
  memory_no TEXT NOT NULL,
  seq INTEGER NOT NULL,
  kind TEXT NOT NULL CHECK(kind IN ('constraint', 'rule', 'lesson', 'context')),
  content TEXT NOT NULL,
  tags TEXT NOT NULL DEFAULT '[]',
  source_iteration_id INTEGER REFERENCES iterations(id),
  source_item_id INTEGER REFERENCES work_items(id),
  author_member_id INTEGER NOT NULL REFERENCES members(id),
  author_owner_member_id INTEGER REFERENCES members(id),
  submit_channel TEXT,
  subject_type TEXT,
  subject_owner_member_id INTEGER REFERENCES members(id),
  status TEXT NOT NULL DEFAULT 'pending'
    CHECK(status IN ('pending', 'active', 'superseded', 'rejected')),
  supersedes_id INTEGER REFERENCES project_memories(id),
  superseded_by_id INTEGER REFERENCES project_memories(id),
  confirmed_by_member_id INTEGER REFERENCES members(id),
  confirmed_at TEXT,
  confirm_mode TEXT,
  confirm_agent_member_id INTEGER REFERENCES members(id),
  confirm_owner_member_id INTEGER REFERENCES members(id),
  confirm_note TEXT,
  reject_reason TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  UNIQUE(project_id, memory_no)
);
CREATE INDEX IF NOT EXISTS idx_memories_project ON project_memories(project_id, status);
CREATE INDEX IF NOT EXISTS idx_memories_kind ON project_memories(project_id, kind);

-- 迭代完成后的共享记忆评估留痕：每个迭代一条最新结论，未评估时无记录（视为 PENDING）。
CREATE TABLE IF NOT EXISTS iteration_memory_reviews (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  project_id INTEGER NOT NULL REFERENCES projects(id),
  iteration_id INTEGER NOT NULL REFERENCES iterations(id),
  decision TEXT NOT NULL CHECK(decision IN ('UPDATED', 'SKIPPED')),
  reason TEXT,
  memory_nos TEXT NOT NULL DEFAULT '[]',
  actor_member_id INTEGER REFERENCES members(id),
  actor_owner_member_id INTEGER REFERENCES members(id),
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  UNIQUE(iteration_id)
);

CREATE TABLE IF NOT EXISTS project_overviews (
  project_id INTEGER PRIMARY KEY REFERENCES projects(id),
  focus TEXT NOT NULL DEFAULT '',
  focus_member_id INTEGER REFERENCES members(id),
  focus_updated_at TEXT,
  risks TEXT NOT NULL DEFAULT '',
  risks_member_id INTEGER REFERENCES members(id),
  risks_updated_at TEXT,
  milestone TEXT NOT NULL DEFAULT '',
  milestone_member_id INTEGER REFERENCES members(id),
  milestone_updated_at TEXT,
  snapshot TEXT NOT NULL DEFAULT '{}',
  snapshot_at TEXT,
  updated_at TEXT NOT NULL
);

-- 成员与 Agent 进出流水：一次「进入 → 退出」记一条，重新加入再退出另记一条。
CREATE TABLE IF NOT EXISTS member_exit_records (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  project_id INTEGER NOT NULL REFERENCES projects(id),
  member_id INTEGER,
  account_id INTEGER,
  account_username TEXT,
  name TEXT NOT NULL,
  roles TEXT NOT NULL DEFAULT '[]',
  agents TEXT NOT NULL DEFAULT '[]',
  iterations TEXT NOT NULL DEFAULT '[]',
  exit_mode TEXT NOT NULL CHECK(exit_mode IN ('REMOVED', 'ACCOUNT_DELETED')),
  joined_at TEXT,
  left_at TEXT NOT NULL,
  operator_account_id INTEGER,
  operator_name TEXT,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_member_exits_project ON member_exit_records(project_id, left_at);
