"""跨模块复用的存储辅助：编号、审计、通知、对象查找。"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone
from typing import Iterable

from .common import ApiError, dump_json, load_json, utcnow
from .constants import (
    LEGACY_READONLY_ROLES,
    OPEN_ITERATION_STATUSES,
    ROLE_ADMIN,
    ROLE_REQUIREMENT_ADMIN,
    ROLE_REVIEWER,
)


def get_project(conn: sqlite3.Connection, project_id: int) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
    if not row:
        raise ApiError("PROJECT_NOT_FOUND", "项目不存在", 404)
    return row


def get_member(conn: sqlite3.Connection, member_id: int) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM members WHERE id = ?", (member_id,)).fetchone()
    if not row:
        raise ApiError("MEMBER_NOT_FOUND", "成员不存在", 404)
    return row


def get_feedback(conn: sqlite3.Connection, project_id: int, feedback_no: str) -> sqlite3.Row:
    row = conn.execute(
        "SELECT * FROM feedbacks WHERE project_id = ? AND feedback_no = ?",
        (project_id, feedback_no),
    ).fetchone()
    if not row:
        raise ApiError("FEEDBACK_NOT_FOUND", "反馈不存在", 404)
    return row


def append_scope_change(conn: sqlite3.Connection, iteration: sqlite3.Row, change_type: str,
                        item_no: str, actor_member_id: int | None, reason: str | None = None) -> None:
    """把迭代范围变更追加到 review_scope_changes，供详情与评审对照。"""
    changes = load_json(iteration["review_scope_changes"], [])
    if not isinstance(changes, list):
        changes = []
    changes.append({
        "type": change_type,
        "item_no": item_no,
        "reason": reason,
        "actor_member_id": actor_member_id,
        "at": utcnow(),
    })
    conn.execute(
        "UPDATE iterations SET review_scope_changes = ?, updated_at = ? WHERE id = ?",
        (dump_json(changes), utcnow(), iteration["id"]),
    )


def get_work_item(conn: sqlite3.Connection, project_id: int, item_no: str) -> sqlite3.Row:
    row = conn.execute(
        "SELECT * FROM work_items WHERE project_id = ? AND item_no = ?",
        (project_id, item_no),
    ).fetchone()
    if not row:
        raise ApiError("WORK_ITEM_NOT_FOUND", "需求/BUG 条目不存在", 404)
    return row


def get_iteration(conn: sqlite3.Connection, project_id: int, iteration_no: str) -> sqlite3.Row:
    row = conn.execute(
        "SELECT * FROM iterations WHERE project_id = ? AND iteration_no = ?",
        (project_id, iteration_no),
    ).fetchone()
    if not row:
        raise ApiError("ITERATION_NOT_FOUND", "迭代不存在", 404)
    return row


def get_iteration_by_no(conn: sqlite3.Connection, iteration_no: str) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM iterations WHERE iteration_no = ?", (iteration_no,)).fetchone()
    if not row:
        raise ApiError("ITERATION_NOT_FOUND", "迭代不存在", 404)
    return row


def open_iteration(conn: sqlite3.Connection, project_id: int) -> sqlite3.Row | None:
    """当前迭代展示用：优先执行中，其次待发布/已通过/待评审/草案，再按 id 倒序。"""
    marks = ",".join("?" for _ in OPEN_ITERATION_STATUSES)
    return conn.execute(
        f"SELECT * FROM iterations WHERE project_id = ? AND status IN ({marks}) "
        "ORDER BY CASE status WHEN 'IN_EXECUTION' THEN 0 WHEN 'DEV_DONE' THEN 1 "
        "WHEN 'APPROVED' THEN 2 WHEN 'PENDING_REVIEW' THEN 3 WHEN 'DRAFT' THEN 4 ELSE 5 END, "
        "id DESC LIMIT 1",
        (project_id, *OPEN_ITERATION_STATUSES),
    ).fetchone()


def audit(
    conn: sqlite3.Connection,
    project_id: int,
    actor_member_id: int | None,
    action: str,
    object_type: str,
    object_id: str,
    before: dict | None = None,
    after: dict | None = None,
    actor_account_id: int | None = None,
) -> None:
    """写项目审计。系统管理员在项目内执行动作时没有成员身份，用账号快照记录操作人。"""
    actor_name = None
    if actor_account_id:
        row = conn.execute(
            "SELECT COALESCE(NULLIF(display_name, ''), username) AS name FROM accounts WHERE id = ?",
            (actor_account_id,),
        ).fetchone()
        actor_name = row["name"] if row else None
    conn.execute(
        "INSERT INTO audit_logs(project_id, actor_member_id, actor_account_id, actor_name, action, "
        "object_type, object_id, before_value, after_value, created_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
        (
            project_id,
            actor_member_id,
            actor_account_id,
            actor_name,
            action,
            object_type,
            object_id,
            dump_json(before) if before is not None else None,
            dump_json(after) if after is not None else None,
            utcnow(),
        ),
    )


def submit_identity(principal, channel: str) -> dict:
    """按鉴权主体判定提交通道与主体类型；Agent 同时记录其所属自然人。"""
    if getattr(principal, "is_agent", False):
        return {
            "channel": channel,
            "subject_type": "AGENT",
            "subject_owner_member_id": getattr(principal, "owner_member_id", None),
        }
    if channel == "PUBLIC":
        return {"channel": channel, "subject_type": "PUBLIC", "subject_owner_member_id": None}
    return {"channel": channel, "subject_type": "HUMAN", "subject_owner_member_id": None}


def audit_create(
    conn: sqlite3.Connection,
    project_id: int,
    actor_member_id: int | None,
    action: str,
    object_type: str,
    object_id: str,
    identity: dict,
    source: str | None = None,
    extra: dict | None = None,
    actor_account_id: int | None = None,
) -> None:
    """统一的创建类审计：主体、所属自然人、通道、来源与时间由同一函数写入。"""
    payload = {
        "subject_type": identity.get("subject_type"),
        "channel": identity.get("channel"),
        "subject_owner_member_id": identity.get("subject_owner_member_id"),
    }
    if source is not None:
        payload["source"] = source
    if extra:
        payload.update(extra)
    audit(conn, project_id, actor_member_id, action, object_type, object_id, None, payload,
          actor_account_id=actor_account_id)


def _iteration_snapshot_for_members(conn: sqlite3.Connection, project_id: int,
                                    member_ids: list[int]) -> list[dict]:
    """成员离开时，名下正在承担的责任主理/实际执行快照。"""
    if not member_ids:
        return []
    marks = ",".join("?" * len(member_ids))
    rows = conn.execute(
        f"SELECT i.iteration_no, i.status, i.stage, "
        f"COALESCE(resp.name, ow.name) AS responsible_name, ex.name AS executor_name, "
        f"sa.name AS suggested_name "
        f"FROM iterations i "
        f"LEFT JOIN members ex ON ex.id = i.executor_member_id "
        f"LEFT JOIN members ow ON ow.id = i.executor_owner_member_id "
        f"LEFT JOIN members resp ON resp.id = i.responsible_member_id "
        f"LEFT JOIN members sa ON sa.id = i.suggested_agent_member_id "
        f"WHERE i.project_id = ? AND (i.executor_member_id IN ({marks}) "
        f"OR i.responsible_member_id IN ({marks}) OR i.executor_owner_member_id IN ({marks})) "
        f"ORDER BY i.id",
        (project_id, *member_ids, *member_ids, *member_ids),
    ).fetchall()
    return [
        {"iteration_no": r["iteration_no"], "status": r["status"], "stage": r["stage"],
         "responsible": r["responsible_name"], "executor": r["executor_name"],
         "suggested_agent": r["suggested_name"]}
        for r in rows
    ]


def _agent_exit_snapshot(conn: sqlite3.Connection, human_member_id: int) -> list[dict]:
    owner = conn.execute("SELECT roles FROM members WHERE id = ?", (human_member_id,)).fetchone()
    owner_roles = load_json(owner["roles"], []) if owner else []
    rows = conn.execute(
        "SELECT * FROM members WHERE kind = 'agent' AND owner_member_id = ? AND removed_at IS NULL ORDER BY id",
        (human_member_id,),
    ).fetchall()
    result = []
    for row in rows:
        stored = [r for r in load_json(row["roles"], []) if r not in LEGACY_READONLY_ROLES]
        result.append({
            "member_id": int(row["id"]),
            "name": row["name"],
            "client_id": row["client_id"],
            "created_at": row["created_at"],
            "roles": stored,
            "effective_roles": [r for r in stored
                                if r == "agent_member" or r in owner_roles],
        })
    return result


def record_member_exit(conn: sqlite3.Connection, project: sqlite3.Row, member: sqlite3.Row,
                       exit_mode: str, actor_account_id: int | None, now: str,
                       account_username: str | None = None) -> None:
    """写一条「进入 → 退出」流水：含成员、名下 Agent 与受影响迭代的快照。"""
    agents = _agent_exit_snapshot(conn, int(member["id"]))
    iterations = _iteration_snapshot_for_members(conn, int(project["id"]), [int(member["id"])])
    operator_name = None
    if actor_account_id:
        row = conn.execute(
            "SELECT COALESCE(NULLIF(display_name, ''), username) AS name FROM accounts WHERE id = ?",
            (actor_account_id,),
        ).fetchone()
        operator_name = row["name"] if row else None
    conn.execute(
        "INSERT INTO member_exit_records(project_id, member_id, account_id, account_username, name, roles, "
        "agents, iterations, exit_mode, joined_at, left_at, operator_account_id, operator_name, created_at) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (project["id"], int(member["id"]), member["account_id"], account_username, member["name"],
         dump_json(load_json(member["roles"], [])), dump_json(agents), dump_json(iterations),
         exit_mode, member["joined_at"] or member["created_at"], now, actor_account_id, operator_name, now),
    )


def effective_member_roles(conn: sqlite3.Connection, member_id: int | None) -> list[str]:
    """成员当前生效角色：Agent 取自身角色与所属自然人角色的交集。"""
    if not member_id:
        return []
    row = conn.execute("SELECT * FROM members WHERE id = ?", (member_id,)).fetchone()
    if not row:
        return []
    stored = [r for r in load_json(row["roles"], []) if r not in LEGACY_READONLY_ROLES]
    if row["kind"] != "agent" or not row["owner_member_id"]:
        return stored
    owner = conn.execute("SELECT roles FROM members WHERE id = ?", (row["owner_member_id"],)).fetchone()
    owner_roles = [r for r in (load_json(owner["roles"], []) if owner else [])
                   if r not in LEGACY_READONLY_ROLES]
    return [r for r in stored if r == "agent_member" or r in owner_roles]


def _member_unavailable_reason(conn: sqlite3.Connection, member_id: int | None) -> dict | None:
    """判断单个成员当前是否可用；不可用时返回谁、何时、原因。"""
    if not member_id:
        return None
    row = conn.execute(
        "SELECT m.*, a.active AS account_active FROM members m "
        "LEFT JOIN accounts a ON a.id = m.account_id WHERE m.id = ?",
        (member_id,),
    ).fetchone()
    if not row:
        return {"member_id": member_id, "name": "未知成员", "since": None, "reason": "成员记录不存在"}
    name = f"{row['name']}（已删除）" if row["deleted_at"] else row["name"]
    since = row["removed_at"] or row["deleted_at"]
    if row["deleted_at"]:
        return {"member_id": member_id, "name": name, "since": since, "reason": "账号已删除"}
    if row["removed_at"]:
        return {"member_id": member_id, "name": name, "since": since, "reason": "已移出项目"}
    if not row["active"] or (row["account_id"] and not row["account_active"]):
        return {"member_id": member_id, "name": name, "since": since, "reason": "已停用"}
    if "executor" not in effective_member_roles(conn, member_id):
        return {"member_id": member_id, "name": name, "since": None, "reason": "已失去执行角色"}
    return None


def iteration_availability(conn: sqlite3.Connection, iteration: sqlite3.Row) -> list[dict]:
    """迭代执行主理可用性：责任主理与实际执行者都检查，只作提醒，不做状态约束。"""
    result = []
    seen: set[int] = set()
    for key in ("responsible_member_id", "executor_member_id", "executor_owner_member_id"):
        try:
            member_id = iteration[key]
        except (IndexError, KeyError):
            member_id = None
        if not member_id or member_id in seen:
            continue
        seen.add(member_id)
        warning = _member_unavailable_reason(conn, member_id)
        if warning:
            result.append(warning)
    return result


def notify(
    conn: sqlite3.Connection,
    project_id: int,
    member_ids: Iterable[int | None],
    ntype: str,
    message: str,
    object_type: str | None = None,
    object_id: str | None = None,
) -> None:
    seen: set[int] = set()
    for member_id in member_ids:
        if not member_id or member_id in seen:
            continue
        seen.add(member_id)
        conn.execute(
            "INSERT INTO notifications(project_id, member_id, type, message, object_type, object_id, created_at) "
            "VALUES(?,?,?,?,?,?,?)",
            (project_id, member_id, ntype, message, object_type, object_id, utcnow()),
        )


def project_human_members(conn: sqlite3.Connection, project_id: int, roles: list[str] | None = None) -> list[sqlite3.Row]:
    rows = conn.execute(
        "SELECT * FROM members WHERE project_id = ? AND kind = 'human' AND active = 1",
        (project_id,),
    ).fetchall()
    if not roles:
        return list(rows)
    wanted = set(roles)
    return [r for r in rows if wanted & set(load_json(r["roles"], []))]


def notify_project(conn: sqlite3.Connection, project_id: int, ntype: str, message: str,
                   object_type: str | None = None, object_id: str | None = None) -> None:
    notify(
        conn,
        project_id,
        [r["id"] for r in project_human_members(conn, project_id)],
        ntype,
        message,
        object_type,
        object_id,
    )


def notify_role(conn: sqlite3.Connection, project_id: int, role: str, ntype: str, message: str,
                object_type: str | None = None, object_id: str | None = None) -> None:
    notify(
        conn,
        project_id,
        [r["id"] for r in project_human_members(conn, project_id, [role])],
        ntype,
        message,
        object_type,
        object_id,
    )


def notify_executor(conn: sqlite3.Connection, iteration: sqlite3.Row, ntype: str, message: str) -> None:
    targets: list[int | None] = [iteration["executor_member_id"]]
    if iteration["executor_owner_member_id"]:
        targets.append(iteration["executor_owner_member_id"])
    notify(conn, iteration["project_id"], targets, ntype, message, "iteration", iteration["iteration_no"])


def notify_admins(conn: sqlite3.Connection, project_id: int, ntype: str, message: str,
                  object_type: str | None = None, object_id: str | None = None) -> None:
    notify_role(conn, project_id, ROLE_ADMIN, ntype, message, object_type, object_id)


def requirement_admin_ids(conn: sqlite3.Connection, project_id: int) -> list[int]:
    return [r["id"] for r in project_human_members(conn, project_id, [ROLE_REQUIREMENT_ADMIN])]


def scan_reminders(conn: sqlite3.Connection) -> None:
    """按需扫描超时提醒：反馈 24 小时未处理、评审 48/72 小时未完成、研发完成 7 天未发布。"""
    now = datetime.now(timezone.utc)
    feedback_cutoff = (now - timedelta(hours=24)).isoformat(timespec="seconds").replace("+00:00", "Z")
    feedbacks = conn.execute(
        "SELECT * FROM feedbacks WHERE status = 'RECEIVED' AND created_at <= ?", (feedback_cutoff,)
    ).fetchall()
    for fb in feedbacks:
        exists = conn.execute(
            "SELECT 1 FROM notifications WHERE type = 'feedback_unhandled' AND object_id = ? LIMIT 1",
            (fb["feedback_no"],),
        ).fetchone()
        if exists:
            continue
        notify(conn, fb["project_id"], requirement_admin_ids(conn, fb["project_id"]),
               "feedback_unhandled", f"反馈 {fb['feedback_no']} 超过 24 小时未处理：{fb['title']}",
               "feedback", fb["feedback_no"])

    review_cutoff = (now - timedelta(hours=48)).isoformat(timespec="seconds").replace("+00:00", "Z")
    reviewing = conn.execute(
        "SELECT * FROM iterations WHERE status = 'PENDING_REVIEW' AND updated_at <= ?", (review_cutoff,)
    ).fetchall()
    for it in reviewing:
        exists = conn.execute(
            "SELECT 1 FROM notifications WHERE type = 'iteration_review_reminder' AND object_id = ? LIMIT 1",
            (it["iteration_no"],),
        ).fetchone()
        if exists:
            continue
        notify_role(conn, it["project_id"], ROLE_REVIEWER, "iteration_review_reminder",
                    f"迭代 {it['iteration_no']} 提交评审已超过 48 小时，仍待评审",
                    "iteration", it["iteration_no"])

    overdue_cutoff = (now - timedelta(hours=72)).isoformat(timespec="seconds").replace("+00:00", "Z")
    overdue = conn.execute(
        "SELECT * FROM iterations WHERE status = 'PENDING_REVIEW' AND updated_at <= ?", (overdue_cutoff,)
    ).fetchall()
    for it in overdue:
        exists = conn.execute(
            "SELECT 1 FROM notifications WHERE type = 'iteration_review_overdue' AND object_id = ? LIMIT 1",
            (it["iteration_no"],),
        ).fetchone()
        if exists:
            continue
        notify_admins(conn, it["project_id"], "iteration_review_overdue",
                      f"迭代 {it['iteration_no']} 提交评审已超过 72 小时，仍未评审",
                      "iteration", it["iteration_no"])

    release_cutoff = (now - timedelta(days=7)).isoformat(timespec="seconds").replace("+00:00", "Z")
    iterations = conn.execute(
        "SELECT * FROM iterations WHERE status = 'DEV_DONE' AND ended_at <= ?", (release_cutoff,)
    ).fetchall()
    for it in iterations:
        exists = conn.execute(
            "SELECT 1 FROM notifications WHERE type = 'iteration_release_overdue' AND object_id = ? LIMIT 1",
            (it["iteration_no"],),
        ).fetchone()
        if exists:
            continue
        notify_admins(conn, it["project_id"], "iteration_release_overdue",
                      f"迭代 {it['iteration_no']} 研发完成已超过 7 天，仍未发布",
                      "iteration", it["iteration_no"])
