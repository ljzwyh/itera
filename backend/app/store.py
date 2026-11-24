"""跨模块复用的存储辅助：编号、审计、通知、对象查找。"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone
from typing import Iterable

from .common import ApiError, dump_json, load_json, utcnow
from .constants import (
    OPEN_ITERATION_STATUSES,
    ROLE_ADMIN,
    ROLE_REQUIREMENT_ADMIN,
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
    marks = ",".join("?" for _ in OPEN_ITERATION_STATUSES)
    return conn.execute(
        f"SELECT * FROM iterations WHERE project_id = ? AND status IN ({marks}) "
        "ORDER BY id DESC LIMIT 1",
        (project_id, *OPEN_ITERATION_STATUSES),
    ).fetchone()


def ensure_no_open_iteration(conn: sqlite3.Connection, project_id: int) -> None:
    row = open_iteration(conn, project_id)
    if row:
        raise ApiError(
            "PROJECT_HAS_OPEN_ITERATION",
            "本项目已有未闭环迭代，不能创建或接取新的迭代",
            409,
            {"iteration_no": row["iteration_no"], "status": row["status"]},
        )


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
        if not it["reviewer_member_id"]:
            continue
        exists = conn.execute(
            "SELECT 1 FROM notifications WHERE type = 'iteration_review_reminder' AND object_id = ? LIMIT 1",
            (it["iteration_no"],),
        ).fetchone()
        if exists:
            continue
        notify(conn, it["project_id"], [it["reviewer_member_id"]], "iteration_review_reminder",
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
