"""SQLite 连接与初始化。单文件存储，零额外中间件。"""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path

from .config import DB_PATH, UPLOAD_DIR
from .common import dump_json, utcnow

SCHEMA_PATH = Path(__file__).with_name("schema.sql")


def connect() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=15, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 15000")
    return conn


def init_db() -> None:
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    conn = connect()
    try:
        conn.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))
        _migrate(conn)
        conn.commit()
    finally:
        conn.close()


def _migrate(conn: sqlite3.Connection) -> None:
    account_columns = {row["name"] for row in conn.execute("PRAGMA table_info(accounts)")}
    if "system_role" not in account_columns:
        conn.execute("ALTER TABLE accounts ADD COLUMN system_role TEXT")
    if "org_unit_id" not in account_columns:
        conn.execute("ALTER TABLE accounts ADD COLUMN org_unit_id INTEGER REFERENCES org_units(id)")
    if "active" not in account_columns:
        conn.execute("ALTER TABLE accounts ADD COLUMN active INTEGER NOT NULL DEFAULT 1")
    # 自助改密失败计数与锁定截止时间（BUG-itera-0010）：连续失败 5 次锁定 15 分钟。
    if "failed_password_attempts" not in account_columns:
        conn.execute("ALTER TABLE accounts ADD COLUMN failed_password_attempts INTEGER NOT NULL DEFAULT 0")
    if "password_locked_until" not in account_columns:
        conn.execute("ALTER TABLE accounts ADD COLUMN password_locked_until TEXT")
    # 系统内有且只有一个超管：部分唯一索引挡住第二个超管。
    conn.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_accounts_single_super_admin "
        "ON accounts(system_role) WHERE system_role = 'super_admin'"
    )

    member_columns = {row["name"] for row in conn.execute("PRAGMA table_info(members)")}
    # 凭据可回读：签发/轮换时另存密文，历史记录只有哈希时需轮换后才能再次查看。
    if "secret_encrypted" not in member_columns:
        conn.execute("ALTER TABLE members ADD COLUMN secret_encrypted TEXT")
    # 移出项目与停用是两种状态：移出后置为已移除并从成员列表隐藏，停用仍保留在列表中。
    if "removed_at" not in member_columns:
        conn.execute("ALTER TABLE members ADD COLUMN removed_at TEXT")
    # 账号被彻底删除后，成员记录保留为历史墓碑，deleted_at 用于展示「原名称（已删除）」。
    if "deleted_at" not in member_columns:
        conn.execute("ALTER TABLE members ADD COLUMN deleted_at TEXT")
    # 本次加入时间：重新派遣时刷新，历史流水据此区分多次「进入 → 退出」。
    if "joined_at" not in member_columns:
        conn.execute("ALTER TABLE members ADD COLUMN joined_at TEXT")
        conn.execute("UPDATE members SET joined_at = created_at")

    system_audit_columns = {row["name"] for row in conn.execute("PRAGMA table_info(system_audit_logs)")}
    # 审计操作人保存写入时的显示名快照，账号删除后仍能显示「原名称（已删除）」。
    if "actor_name" not in system_audit_columns:
        conn.execute("ALTER TABLE system_audit_logs ADD COLUMN actor_name TEXT")

    # 项目审计也保存操作人快照：系统管理员在项目内执行动作时没有项目成员身份，
    # 用 actor_account_id / actor_name 记录其系统账号，避免项目日志只显示「系统」。
    audit_columns = {row["name"] for row in conn.execute("PRAGMA table_info(audit_logs)")}
    if "actor_account_id" not in audit_columns:
        conn.execute("ALTER TABLE audit_logs ADD COLUMN actor_account_id INTEGER")
    if "actor_name" not in audit_columns:
        conn.execute("ALTER TABLE audit_logs ADD COLUMN actor_name TEXT")
    _backfill_audit_actors(conn)

    project_columns = {row["name"] for row in conn.execute("PRAGMA table_info(projects)")}
    if "access_mode" not in project_columns:
        conn.execute("ALTER TABLE projects ADD COLUMN access_mode TEXT NOT NULL DEFAULT 'CLOSED'")
    # 项目级开关：默认允许 Agent 代评审与代确认，关闭后只允许自然人本人操作。
    if "allow_iteration_review_proxy" not in project_columns:
        conn.execute("ALTER TABLE projects ADD COLUMN allow_iteration_review_proxy INTEGER NOT NULL DEFAULT 1")
    if "allow_completion_confirm_proxy" not in project_columns:
        conn.execute("ALTER TABLE projects ADD COLUMN allow_completion_confirm_proxy INTEGER NOT NULL DEFAULT 1")
    # 代发布与代确认同口径：默认允许项目负责人所属 Agent 在其明确确认后发布会话。
    if "allow_release_proxy" not in project_columns:
        conn.execute("ALTER TABLE projects ADD COLUMN allow_release_proxy INTEGER NOT NULL DEFAULT 1")
    # 默认禁止创建者自评审；开启后允许创建人把自己指定为评审人。
    if "allow_self_review" not in project_columns:
        conn.execute("ALTER TABLE projects ADD COLUMN allow_self_review INTEGER NOT NULL DEFAULT 0")
    # Agent 代中止默认关闭：仅项目负责人开启后，其所属 Agent 才能按代权限中止非终态迭代。
    if "allow_abort_proxy" not in project_columns:
        conn.execute("ALTER TABLE projects ADD COLUMN allow_abort_proxy INTEGER NOT NULL DEFAULT 0")
    # Agent 自主转正默认关闭（REQ-itera-0062）：开启后具备转正权限的 Agent 才能把反馈转为需求/BUG。
    if "allow_agent_feedback_promote" not in project_columns:
        conn.execute("ALTER TABLE projects ADD COLUMN allow_agent_feedback_promote INTEGER NOT NULL DEFAULT 0")
    # Agent 代结案反馈默认关闭：开启后具备结案权限的 Agent 才可代所属自然人结案反馈。
    if "allow_agent_feedback_close" not in project_columns:
        conn.execute("ALTER TABLE projects ADD COLUMN allow_agent_feedback_close INTEGER NOT NULL DEFAULT 0")
    # Agent 代修正发布版本号默认关闭（REQ-itera-0076）：仅项目负责人所属 Agent 可代操作。
    if "allow_release_version_fix_proxy" not in project_columns:
        conn.execute(
            "ALTER TABLE projects ADD COLUMN allow_release_version_fix_proxy INTEGER NOT NULL DEFAULT 0"
        )
    # 公开反馈页附件上传默认关闭：负责人可在项目设置中开启，后端匿名上传接口按此真实校验。
    if "allow_public_attachment_upload" not in project_columns:
        conn.execute(
            "ALTER TABLE projects ADD COLUMN allow_public_attachment_upload INTEGER NOT NULL DEFAULT 0"
        )
    feedback_columns = {row["name"] for row in conn.execute("PRAGMA table_info(feedbacks)")}
    if "submitter_account_id" not in feedback_columns:
        conn.execute("ALTER TABLE feedbacks ADD COLUMN submitter_account_id INTEGER REFERENCES accounts(id)")
    if "creator_member_id" not in feedback_columns:
        conn.execute("ALTER TABLE feedbacks ADD COLUMN creator_member_id INTEGER REFERENCES members(id)")
    for column in ("submit_channel", "subject_type"):
        if column not in feedback_columns:
            conn.execute(f"ALTER TABLE feedbacks ADD COLUMN {column} TEXT")
    if "subject_owner_member_id" not in feedback_columns:
        conn.execute("ALTER TABLE feedbacks ADD COLUMN subject_owner_member_id INTEGER REFERENCES members(id)")
    item_columns = {row["name"] for row in conn.execute("PRAGMA table_info(work_items)")}
    if "submitter_account_id" not in item_columns:
        conn.execute("ALTER TABLE work_items ADD COLUMN submitter_account_id INTEGER REFERENCES accounts(id)")
    for column in ("submit_channel", "subject_type"):
        if column not in item_columns:
            conn.execute(f"ALTER TABLE work_items ADD COLUMN {column} TEXT")
    if "subject_owner_member_id" not in item_columns:
        conn.execute("ALTER TABLE work_items ADD COLUMN subject_owner_member_id INTEGER REFERENCES members(id)")

    iteration_item_columns = {row["name"] for row in conn.execute("PRAGMA table_info(iteration_items)")}
    for column in ("submit_channel", "subject_type"):
        if column not in iteration_item_columns:
            conn.execute(f"ALTER TABLE iteration_items ADD COLUMN {column} TEXT")
    if "subject_owner_member_id" not in iteration_item_columns:
        conn.execute(
            "ALTER TABLE iteration_items ADD COLUMN subject_owner_member_id INTEGER REFERENCES members(id)"
        )
    # 实施差异：加入迭代时保存需求原样快照，提交完成报告时逐条登记「一致 / 差异」。
    if "baseline" not in iteration_item_columns:
        conn.execute("ALTER TABLE iteration_items ADD COLUMN baseline TEXT")
    if "source_changed" not in iteration_item_columns:
        conn.execute("ALTER TABLE iteration_items ADD COLUMN source_changed INTEGER NOT NULL DEFAULT 0")
    if "source_change_fields" not in iteration_item_columns:
        conn.execute("ALTER TABLE iteration_items ADD COLUMN source_change_fields TEXT NOT NULL DEFAULT '[]'")
    if "impl_diff" not in iteration_item_columns:
        conn.execute("ALTER TABLE iteration_items ADD COLUMN impl_diff TEXT")
    if "impl_diff_note" not in iteration_item_columns:
        conn.execute("ALTER TABLE iteration_items ADD COLUMN impl_diff_note TEXT")
    if "impl_diff_at" not in iteration_item_columns:
        conn.execute("ALTER TABLE iteration_items ADD COLUMN impl_diff_at TEXT")
    if "impl_diff_by_member_id" not in iteration_item_columns:
        conn.execute(
            "ALTER TABLE iteration_items ADD COLUMN impl_diff_by_member_id INTEGER REFERENCES members(id)"
        )

    iteration_columns = {row["name"] for row in conn.execute("PRAGMA table_info(iterations)")}
    if "strategy_version" not in iteration_columns:
        conn.execute("ALTER TABLE iterations ADD COLUMN strategy_version INTEGER NOT NULL DEFAULT 1")
    if "completion_confirm_mode" not in iteration_columns:
        conn.execute("ALTER TABLE iterations ADD COLUMN completion_confirm_mode TEXT")
    if "completion_confirm_agent_member_id" not in iteration_columns:
        conn.execute("ALTER TABLE iterations ADD COLUMN completion_confirm_agent_member_id INTEGER REFERENCES members(id)")
    if "completion_confirm_owner_member_id" not in iteration_columns:
        conn.execute("ALTER TABLE iterations ADD COLUMN completion_confirm_owner_member_id INTEGER REFERENCES members(id)")
    if "completion_confirm_note" not in iteration_columns:
        conn.execute("ALTER TABLE iterations ADD COLUMN completion_confirm_note TEXT")
    # 发布留痕：区分负责人本人发布与 Agent 代发布，并记录 Agent、所属自然人与确认表述。
    if "release_mode" not in iteration_columns:
        conn.execute("ALTER TABLE iterations ADD COLUMN release_mode TEXT")
    if "release_agent_member_id" not in iteration_columns:
        conn.execute("ALTER TABLE iterations ADD COLUMN release_agent_member_id INTEGER REFERENCES members(id)")
    if "release_owner_member_id" not in iteration_columns:
        conn.execute("ALTER TABLE iterations ADD COLUMN release_owner_member_id INTEGER REFERENCES members(id)")
    if "release_confirmation_note" not in iteration_columns:
        conn.execute("ALTER TABLE iterations ADD COLUMN release_confirmation_note TEXT")
    # 发布版本号：随发布记录保存，同一项目内唯一，发布后不可修改。
    if "release_version" not in iteration_columns:
        conn.execute("ALTER TABLE iterations ADD COLUMN release_version TEXT")
    # 发布版本号同项目内唯一，只约束非空值；存在历史重复数据时先不建索引，由业务校验兜底。
    has_duplicate_version = conn.execute(
        "SELECT 1 FROM iterations WHERE release_version IS NOT NULL AND release_version <> '' "
        "GROUP BY project_id, release_version HAVING COUNT(*) > 1 LIMIT 1"
    ).fetchone()
    if not has_duplicate_version:
        conn.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_iterations_release_version "
            "ON iterations(project_id, release_version) "
            "WHERE release_version IS NOT NULL AND release_version <> ''"
        )
    # 评审留痕：区分本人评审与 Agent 代评审，并记录 Agent、所属自然人与确认表述。
    if "review_mode" not in iteration_columns:
        conn.execute("ALTER TABLE iterations ADD COLUMN review_mode TEXT")
    if "review_agent_member_id" not in iteration_columns:
        conn.execute("ALTER TABLE iterations ADD COLUMN review_agent_member_id INTEGER REFERENCES members(id)")
    if "review_owner_member_id" not in iteration_columns:
        conn.execute("ALTER TABLE iterations ADD COLUMN review_owner_member_id INTEGER REFERENCES members(id)")
    if "review_confirmation_note" not in iteration_columns:
        conn.execute("ALTER TABLE iterations ADD COLUMN review_confirmation_note TEXT")
    # 中止留痕：区分人工中止与 Agent 代中止，并记录 Agent、所属自然人、授权凭据与开关状态。
    if "abort_mode" not in iteration_columns:
        conn.execute("ALTER TABLE iterations ADD COLUMN abort_mode TEXT")
    if "abort_agent_member_id" not in iteration_columns:
        conn.execute("ALTER TABLE iterations ADD COLUMN abort_agent_member_id INTEGER REFERENCES members(id)")
    if "abort_owner_member_id" not in iteration_columns:
        conn.execute("ALTER TABLE iterations ADD COLUMN abort_owner_member_id INTEGER REFERENCES members(id)")
    if "abort_confirmation_note" not in iteration_columns:
        conn.execute("ALTER TABLE iterations ADD COLUMN abort_confirmation_note TEXT")
    if "abort_switch_state" not in iteration_columns:
        conn.execute("ALTER TABLE iterations ADD COLUMN abort_switch_state INTEGER")
    # 待评审期间范围变更痕迹：记录评审提交后追加的条目，供评审时对照。
    if "review_scope_changes" not in iteration_columns:
        conn.execute("ALTER TABLE iterations ADD COLUMN review_scope_changes TEXT")
    # 实际评审人：不再指定评审人后，记录真正执行评审的自然人（Agent 代评审记所属自然人）。
    if "reviewed_by_member_id" not in iteration_columns:
        conn.execute("ALTER TABLE iterations ADD COLUMN reviewed_by_member_id INTEGER REFERENCES members(id)")
    # 执行主理（Agent）随账号被删除后，迭代保留原状态但标记为「执行主理已缺失」。
    if "executor_missing_at" not in iteration_columns:
        conn.execute("ALTER TABLE iterations ADD COLUMN executor_missing_at TEXT")
    if "executor_missing_reason" not in iteration_columns:
        conn.execute("ALTER TABLE iterations ADD COLUMN executor_missing_reason TEXT")
    # 执行主理模型：责任主理是自然人，实际执行者可以是本人或名下 Agent，建议 Agent 可为空。
    responsible_added = "responsible_member_id" not in iteration_columns
    if responsible_added:
        conn.execute("ALTER TABLE iterations ADD COLUMN responsible_member_id INTEGER REFERENCES members(id)")
    if "suggested_agent_member_id" not in iteration_columns:
        conn.execute("ALTER TABLE iterations ADD COLUMN suggested_agent_member_id INTEGER REFERENCES members(id)")
    # 提交通道、主体类型与 Agent 所属自然人：服务端按鉴权结果判定，历史数据留空表示通道未知。
    if "submit_channel" not in iteration_columns:
        conn.execute("ALTER TABLE iterations ADD COLUMN submit_channel TEXT")
    if "subject_type" not in iteration_columns:
        conn.execute("ALTER TABLE iterations ADD COLUMN subject_type TEXT")
    if "subject_owner_member_id" not in iteration_columns:
        conn.execute("ALTER TABLE iterations ADD COLUMN subject_owner_member_id INTEGER REFERENCES members(id)")
    # 完成报告提交后移出条目的留痕：人工移出只做软提示，Agent 通道移出会把 needs_resubmit 置 1 强制重交。
    if "report_removal_log" not in iteration_columns:
        conn.execute("ALTER TABLE iterations ADD COLUMN report_removal_log TEXT")
    if "report_needs_resubmit" not in iteration_columns:
        conn.execute("ALTER TABLE iterations ADD COLUMN report_needs_resubmit INTEGER NOT NULL DEFAULT 0")
    if responsible_added:
        _backfill_iteration_responsible(conn)
    # 发布动作会同步终结开发阶段；历史已发布迭代遗留的 READY_RELEASE 在此回填清理，避免仍显示“待发布”。
    conn.execute("UPDATE iterations SET stage = NULL WHERE status = 'RELEASED' AND stage IS NOT NULL")
    project_columns = {row["name"] for row in conn.execute("PRAGMA table_info(projects)")}
    if "strategy_version" not in project_columns:
        conn.execute("ALTER TABLE projects ADD COLUMN strategy_version INTEGER NOT NULL DEFAULT 1")
    if "status" not in project_columns:
        conn.execute("ALTER TABLE projects ADD COLUMN status TEXT NOT NULL DEFAULT 'ACTIVE'")

    # 记忆确认留痕：区分负责人本人确认与 Agent 代所属自然人确认，并记录 Agent、自然人与原话。
    memory_columns = {row["name"] for row in conn.execute("PRAGMA table_info(project_memories)")}
    if "confirm_mode" not in memory_columns:
        conn.execute("ALTER TABLE project_memories ADD COLUMN confirm_mode TEXT")
    if "confirm_agent_member_id" not in memory_columns:
        conn.execute("ALTER TABLE project_memories ADD COLUMN confirm_agent_member_id INTEGER REFERENCES members(id)")
    if "confirm_owner_member_id" not in memory_columns:
        conn.execute("ALTER TABLE project_memories ADD COLUMN confirm_owner_member_id INTEGER REFERENCES members(id)")
    if "confirm_note" not in memory_columns:
        conn.execute("ALTER TABLE project_memories ADD COLUMN confirm_note TEXT")
    for column in ("submit_channel", "subject_type"):
        if column not in memory_columns:
            conn.execute(f"ALTER TABLE project_memories ADD COLUMN {column} TEXT")
    if "subject_owner_member_id" not in memory_columns:
        conn.execute(
            "ALTER TABLE project_memories ADD COLUMN subject_owner_member_id INTEGER REFERENCES members(id)"
        )

    # 附件暂存归属：C20 上传先落 owner_type='draft'，提交时再挂到反馈/条目。
    # SQLite 不支持修改 CHECK 约束，只能在旧库上重建 images 表并保留数据。
    _migrate_image_owner_types(conn)
    _migrate_attachment_columns(conn)

    # 编号规则切换（REQ-itera-0063）：存量编号不重编，仅记录一次规则切换点供审计回溯。
    # 该记录只写一次，重复启动不会重复写入，因此迁移幂等、无需回滚数据。
    if not conn.execute(
        "SELECT 1 FROM migration_reports WHERE kind = 'work_item_numbering' LIMIT 1"
    ).fetchone():
        max_seq = conn.execute("SELECT COALESCE(MAX(seq), 0) AS n FROM work_items").fetchone()["n"]
        conn.execute(
            "INSERT INTO migration_reports(kind, status, summary, created_at) VALUES(?,?,?,?)",
            ("work_item_numbering", "COMPLETED", dump_json({
                "rule": "WI-<project_key>-<四位补零序号>",
                "existing_untouched": True,
                "next_seq": int(max_seq) + 1,
                "source": "REQ-itera-0063",
            }), utcnow()),
        )


def _migrate_image_owner_types(conn: sqlite3.Connection) -> None:
    """把 images.owner_type 的 CHECK 约束扩展到 draft。

    1.16.0 引入 C20 附件上传：Agent 先上传到暂存归属，再在 C10/C11/C4 挂到目标对象。
    旧库的 CHECK 不允许 draft，只能重建表；新库（schema.sql 已含 draft）直接跳过。
    """
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'images'"
    ).fetchone()
    if not row or "'draft'" in (row["sql"] or ""):
        return
    conn.execute("ALTER TABLE images RENAME TO images_legacy")
    conn.execute(
        "CREATE TABLE images ("
        "  id TEXT PRIMARY KEY,"
        "  project_id INTEGER NOT NULL REFERENCES projects(id),"
        "  owner_type TEXT NOT NULL CHECK(owner_type IN ('feedback', 'work_item', 'iteration', 'report', 'draft')),"
        "  owner_no TEXT NOT NULL,"
        "  kind TEXT NOT NULL DEFAULT 'image' CHECK(kind IN ('image', 'file')),"
        "  original_name TEXT NOT NULL DEFAULT '',"
        "  file_name TEXT NOT NULL,"
        "  thumb_name TEXT NOT NULL DEFAULT '',"
        "  mime TEXT NOT NULL,"
        "  width INTEGER NOT NULL,"
        "  height INTEGER NOT NULL,"
        "  size INTEGER NOT NULL,"
        "  created_by INTEGER REFERENCES members(id),"
        "  created_at TEXT NOT NULL,"
        "  deleted_at TEXT"
        ")"
    )
    conn.execute(
        "INSERT INTO images(id, project_id, owner_type, owner_no, file_name, thumb_name, mime, width, height, "
        "size, created_by, created_at, deleted_at) "
        "SELECT id, project_id, owner_type, owner_no, file_name, thumb_name, mime, width, height, "
        "size, created_by, created_at, deleted_at FROM images_legacy"
    )
    conn.execute("DROP TABLE images_legacy")
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_images_owner ON images(project_id, owner_type, owner_no, deleted_at)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_images_project ON images(project_id, deleted_at)"
    )


def _migrate_attachment_columns(conn: sqlite3.Connection) -> None:
    """把 images 表扩展为通用附件表：新增 kind 与 original_name 两列。

    旧数据全部是图片，按默认值回填 kind='image'；不重建表，避免触碰既有数据与索引。
    """
    columns = {row["name"] for row in conn.execute("PRAGMA table_info(images)")}
    if not columns:
        return
    if "kind" not in columns:
        conn.execute("ALTER TABLE images ADD COLUMN kind TEXT NOT NULL DEFAULT 'image'")
    if "original_name" not in columns:
        conn.execute("ALTER TABLE images ADD COLUMN original_name TEXT NOT NULL DEFAULT ''")


def _backfill_iteration_responsible(conn: sqlite3.Connection) -> None:
    """按现有执行主理回填责任主理与建议 Agent，只在新增字段时执行一次。

    历史执行主理为 Agent 的，责任主理取其所属人、建议 Agent 为该 Agent；
    为自然人的，责任主理与实际执行者都是本人；未接取的迭代保持为空。
    """
    conn.execute(
        "UPDATE iterations SET responsible_member_id = COALESCE("
        "  (SELECT m.owner_member_id FROM members m WHERE m.id = iterations.executor_member_id),"
        "  executor_owner_member_id, executor_member_id),"
        "  suggested_agent_member_id = CASE WHEN executor_member_id IN "
        "    (SELECT id FROM members WHERE kind = 'agent') THEN executor_member_id ELSE NULL END"
        " WHERE executor_member_id IS NOT NULL"
    )


# 项目审计动作码 → 系统日志动作码：历史回填时按动作与对象匹配操作人。
AUDIT_SYSTEM_ACTION_ALIASES = {
    "member_dispatch": "project_member_dispatch",
    "member_remove": "project_member_remove",
}


def _account_display_name(conn: sqlite3.Connection, account_id: int | None) -> str | None:
    if not account_id:
        return None
    row = conn.execute(
        "SELECT COALESCE(NULLIF(display_name, ''), username) AS name FROM accounts WHERE id = ?",
        (account_id,),
    ).fetchone()
    return row["name"] if row else None


def _backfill_audit_actors(conn: sqlite3.Connection) -> None:
    """尽量为历史项目日志补回操作人：先用 payload 里的系统账号 ID，再按时间邻近匹配系统日志。"""
    rows = conn.execute(
        "SELECT id, action, object_id, created_at, before_value, after_value FROM audit_logs "
        "WHERE actor_member_id IS NULL AND actor_name IS NULL"
    ).fetchall()
    for row in rows:
        account_id = None
        for raw in (row["after_value"], row["before_value"]):
            if not raw:
                continue
            try:
                payload = json.loads(raw)
            except (TypeError, ValueError):
                continue
            if isinstance(payload, dict) and payload.get("by_system_account_id"):
                try:
                    account_id = int(payload["by_system_account_id"])
                except (TypeError, ValueError):
                    account_id = None
                if account_id:
                    break
        name = _account_display_name(conn, account_id)
        if not name:
            system_action = AUDIT_SYSTEM_ACTION_ALIASES.get(row["action"], row["action"])
            match = conn.execute(
                "SELECT actor_name FROM system_audit_logs WHERE action = ? AND object_id = ? "
                "AND actor_name IS NOT NULL "
                "AND ABS(julianday(created_at) - julianday(?)) * 86400 <= 5 "
                "ORDER BY id DESC LIMIT 1",
                (system_action, row["object_id"], row["created_at"]),
            ).fetchone()
            if match:
                name = match["actor_name"]
                account_id = None
        if name:
            conn.execute(
                "UPDATE audit_logs SET actor_account_id = ?, actor_name = ? WHERE id = ?",
                (account_id, name, row["id"]),
            )


@contextmanager
def session():
    """写操作用：自动提交或回滚。"""
    conn = connect()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def get_db():
    """FastAPI 依赖：每个请求一个连接，成功提交。"""
    conn = connect()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def next_seq(conn: sqlite3.Connection, table: str, project_id: int, extra: str = "") -> int:
    row = conn.execute(
        f"SELECT COALESCE(MAX(seq), 0) + 1 AS n FROM {table} WHERE project_id = ? {extra}",
        (project_id,),
    ).fetchone()
    return int(row["n"])


def clean_expired_sessions(conn: sqlite3.Connection) -> None:
    conn.execute("DELETE FROM sessions WHERE expires_at < ?", (utcnow(),))
