"""把数据库行转换为前端与 MCP 共用的 JSON 结构。"""

from __future__ import annotations

import sqlite3

from .auth import Principal, member_summary
from .common import load_json
from .constants import (
    FEEDBACK_STATUS_LABELS,
    ITEM_STATUS_LABELS,
    ITEM_TYPE_LABELS,
    ITERATION_STATUS_LABELS,
    PRIORITY_BY_QUADRANT,
    QUADRANT_LABELS,
    REASON_LABELS,
    ROLE_LABELS,
    ROLE_REQUIREMENT_ADMIN,
    ROLE_REVIEWER,
    SOURCE_LABELS,
    STAGE_LABELS,
    quadrant_of,
)
from .services import images as image_service
from .services import memory as memory_service


def evaluation_row(conn: sqlite3.Connection, row: sqlite3.Row) -> dict:
    return {
        "evaluator": member_summary(conn, row["evaluator_member_id"]),
        "data": load_json(row["data"], {}),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def evaluations_for(conn: sqlite3.Connection, project_id: int, target_type: str, target_no: str) -> list[dict]:
    rows = conn.execute(
        "SELECT * FROM evaluations WHERE project_id = ? AND target_type = ? AND target_no = ? "
        "ORDER BY updated_at ASC",
        (project_id, target_type, target_no),
    ).fetchall()
    return [evaluation_row(conn, r) for r in rows]


def submitter_summary(conn: sqlite3.Connection, account_id: int | None,
                      creator_member_id: int | None = None) -> dict | None:
    if account_id:
        row = conn.execute(
            "SELECT id, username, display_name FROM accounts WHERE id = ?", (account_id,)
        ).fetchone()
        if row:
            return {"account_id": int(row["id"]), "username": row["username"],
                    "display_name": row["display_name"], "deleted": False}
    # 账号已删除：回落到当时的创建人成员快照，显示「原名称（已删除）」。
    if creator_member_id:
        member = member_summary(conn, creator_member_id)
        if member:
            return {"account_id": None, "username": None, "display_name": member["name"],
                    "deleted": True}
    return None


def feedback_row(conn: sqlite3.Connection, row: sqlite3.Row, with_evaluations: bool = True) -> dict:
    data = {
        "feedback_no": row["feedback_no"],
        "title": row["title"],
        "description": row["description"],
        "screenshots": load_json(row["screenshots"], []),
        "images": image_service.images_for(conn, row["project_id"], "feedback", row["feedback_no"]),
        "contact": row["contact"],
        "environment": row["environment"],
        "source": row["source"],
        "source_label": SOURCE_LABELS.get(row["source"], row["source"]),
        "submitter": submitter_summary(conn, row["submitter_account_id"], row["creator_member_id"]),
        "status": row["status"],
        "status_label": FEEDBACK_STATUS_LABELS.get(row["status"], row["status"]),
        "close_reason": row["close_reason"],
        "closed_by": member_summary(conn, row["closed_by"]),
        "closed_at": row["closed_at"],
        "promoted_to": row["promoted_to"],
        "promoted_by": member_summary(conn, row["promoted_by"]),
        "promoted_at": row["promoted_at"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }
    if with_evaluations:
        data["evaluations"] = evaluations_for(conn, row["project_id"], "feedback", row["feedback_no"])
    return data


def work_item_row(conn: sqlite3.Connection, row: sqlite3.Row, with_evaluations: bool = True) -> dict:
    quadrant = quadrant_of(bool(row["importance"]), bool(row["urgency"]))
    iteration_no = None
    if row["iteration_id"]:
        it = conn.execute("SELECT iteration_no FROM iterations WHERE id = ?", (row["iteration_id"],)).fetchone()
        iteration_no = it["iteration_no"] if it else None
    data = {
        "item_no": row["item_no"],
        "type": row["type"],
        "type_label": ITEM_TYPE_LABELS.get(row["type"], row["type"]),
        "title": row["title"],
        "description": row["description"],
        "images": image_service.images_for(conn, row["project_id"], "work_item", row["item_no"]),
        "domain": row["domain"],
        "impact": row["impact"],
        "severity": row["severity"],
        "importance": bool(row["importance"]),
        "urgency": bool(row["urgency"]),
        "quadrant": quadrant,
        "quadrant_label": QUADRANT_LABELS[quadrant],
        "priority": PRIORITY_BY_QUADRANT[quadrant],
        "acceptance": row["acceptance"],
        "prereq_note": row["prereq_note"],
        "agent_summary": row["agent_summary"],
        "status": row["status"],
        "status_label": ITEM_STATUS_LABELS.get(row["status"], row["status"]),
        "source": row["source"],
        "source_label": SOURCE_LABELS.get(row["source"], row["source"]),
        "source_feedback": row["source_feedback"],
        "submitter": submitter_summary(conn, row["submitter_account_id"], row["creator_member_id"]),
        "merged_feedback": load_json(row["merged_feedback"], []),
        "merged_into": row["merged_into"],
        "iteration_no": iteration_no,
        "creator": member_summary(conn, row["creator_member_id"]),
        "owner": member_summary(conn, row["owner_member_id"]),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }
    if with_evaluations:
        data["evaluations"] = evaluations_for(conn, row["project_id"], "work_item", row["item_no"])
    return data


def iteration_items(conn: sqlite3.Connection, iteration_id: int) -> list[dict]:
    rows = conn.execute(
        "SELECT * FROM iteration_items WHERE iteration_id = ? ORDER BY position ASC, id ASC",
        (iteration_id,),
    ).fetchall()
    result = []
    for join in rows:
        item = conn.execute(
            "SELECT * FROM work_items WHERE project_id = "
            "(SELECT project_id FROM iterations WHERE id = ?) AND item_no = ?",
            (iteration_id, join["item_no"]),
        ).fetchone()
        if not item:
            continue
        payload = work_item_row(conn, item, with_evaluations=False)
        payload["reason_code"] = join["reason_code"]
        payload["reason_label"] = REASON_LABELS.get(join["reason_code"], join["reason_code"])
        payload["is_extra"] = bool(join["is_extra"])
        payload["added_at"] = join["added_at"]
        result.append(payload)
    return result


def iteration_row(conn: sqlite3.Connection, row: sqlite3.Row, with_items: bool = True) -> dict:
    project = conn.execute("SELECT * FROM projects WHERE id = ?", (row["project_id"],)).fetchone()
    items = iteration_items(conn, row["id"]) if with_items else []
    # 条数统计独立于是否加载明细，避免列表接口（with_items=False）显示为 0。
    count_row = conn.execute(
        "SELECT COUNT(*) AS total, "
        "COALESCE(SUM(CASE WHEN is_extra = 0 THEN 1 ELSE 0 END), 0) AS planned, "
        "COALESCE(SUM(CASE WHEN is_extra = 1 THEN 1 ELSE 0 END), 0) AS extra "
        "FROM iteration_items WHERE iteration_id = ?",
        (row["id"],),
    ).fetchone()
    reviewer = member_summary(conn, row["reviewer_member_id"])
    reviewed_by = member_summary(conn, row["reviewed_by_member_id"] or row["reviewer_member_id"])
    executor = member_summary(conn, row["executor_member_id"])
    owner = member_summary(conn, row["executor_owner_member_id"])
    progress_by = member_summary(conn, row["progress_by_member_id"])
    completion_report = load_json(row["completion_report"], None)
    release_note = load_json(row["release_note"], None)
    report_markdown = ""
    if isinstance(completion_report, str):
        report_markdown = completion_report
    elif isinstance(completion_report, dict):
        report_markdown = completion_report.get("markdown") or completion_report.get("summary") or ""
    report_missing = completion_report.get("missing_sections") if isinstance(completion_report, dict) else []
    return {
        "iteration_no": row["iteration_no"],
        "project_key": project["project_key"] if project else None,
        "project_name": project["name"] if project else None,
        "images": (
            image_service.images_for(conn, row["project_id"], "iteration", row["iteration_no"])
            + image_service.images_for(conn, row["project_id"], "report", row["iteration_no"])
        ),
        "revision": row["revision"],
        "status": row["status"],
        "status_label": ITERATION_STATUS_LABELS.get(row["status"], row["status"]),
        "creation_path": row["creation_path"],
        "strategy_version": row["strategy_version"],
        "goal_period": row["goal_period"],
        "draft_notes": load_json(row["draft_notes"], []),
        "reviewer": reviewer,
        "review": {
            "conclusion": row["review_conclusion"],
            "comment": row["review_comment"],
            "reject_type": row["review_reject_type"],
            "at": row["review_at"],
            "mode": row["review_mode"] or ("HUMAN" if row["review_at"] else None),
            "agent": member_summary(conn, row["review_agent_member_id"]),
            "owner": member_summary(conn, row["review_owner_member_id"]),
            "reviewed_by": reviewed_by,
            "confirmation_note": row["review_confirmation_note"],
            "scope_changes": load_json(row["review_scope_changes"], []),
            "self_review": bool(
                row["review_at"] and reviewed_by and row["created_by"]
                and reviewed_by["member_id"] == row["created_by"]
            ),
        },
        "executor": executor,
        "executor_owner": owner,
        "executor_missing": bool(row["executor_missing_at"]),
        "executor_missing_at": row["executor_missing_at"],
        "executor_missing_reason": row["executor_missing_reason"],
        "started_at": row["started_at"],
        "ended_at": row["ended_at"],
        "stage": row["stage"],
        "stage_label": STAGE_LABELS.get(row["stage"], row["stage"]) if row["stage"] else None,
        "progress": {
            "text": row["progress_text"],
            "updated_at": row["progress_updated_at"],
            "by": progress_by,
        },
        "completion": {
            "report": completion_report,
            "confirmed_by": member_summary(conn, row["completion_confirmed_by"]),
            "confirmed_at": row["completion_confirmed_at"],
            "confirm_mode": (row["completion_confirm_mode"]
                             or ("HUMAN" if row["completion_confirmed_by"] else None)),
            "is_agent_proxy": row["completion_confirm_mode"] == "AGENT_PROXY",
            "confirmed_agent": member_summary(conn, row["completion_confirm_agent_member_id"]),
            "confirmed_owner": member_summary(
                conn, row["completion_confirm_owner_member_id"] or row["executor_owner_member_id"]
            ),
            "confirm_note": row["completion_confirm_note"],
        },
        "has_report": bool(completion_report),
        "report_meta": {
            "has_report": bool(completion_report),
            "chars": len(report_markdown or ""),
            "missing_sections": report_missing or [],
        },
        "memory_review": memory_service.iteration_review_summary(conn, row),
        "release_note": {
            "content": release_note,
            "generated_by": member_summary(conn, row["release_note_generated_by"]),
            "generated_at": row["release_note_generated_at"],
            "adopted": bool(row["release_note_adopted"]),
        } if release_note else None,
        "release": {
            "released_by": member_summary(conn, row["released_by"]),
            "released_at": row["released_at"],
        },
        "abort": {
            "reason": row["abort_reason"],
            "aborted_by": member_summary(conn, row["aborted_by"]),
            "aborted_at": row["aborted_at"],
        },
        "created_by": member_summary(conn, row["created_by"]),
        "created_at": row["created_at"],
        "counts": {
            "total": int(count_row["total"]),
            "planned": int(count_row["planned"]),
            "extra": int(count_row["extra"]),
        },
        "items": items,
        "takeable": row["status"] == "APPROVED",
    }


def project_row(row: sqlite3.Row) -> dict:
    return {
        "project_key": row["project_key"],
        "name": row["name"],
        "timezone": row["timezone"],
        "strategy_version": row["strategy_version"],
        "status": row["status"],
        "access_mode": row["access_mode"],
        "allow_iteration_review_proxy": bool(row["allow_iteration_review_proxy"]),
        "allow_completion_confirm_proxy": bool(row["allow_completion_confirm_proxy"]),
        "allow_self_review": bool(row["allow_self_review"]),
        "has_feedback_secret": bool(row["feedback_secret"]),
        "created_at": row["created_at"],
    }


def member_row(conn: sqlite3.Connection, row: sqlite3.Row) -> dict:
    data = member_summary(conn, row["id"]) or {}
    data["active"] = bool(row["active"])
    data["client_id"] = row["client_id"]
    data["roles"] = load_json(row["roles"], [])
    data["role_labels"] = [ROLE_LABELS.get(r, r) for r in data["roles"]]
    data["created_at"] = row["created_at"]
    return data


def available_actions(principal: Principal, iteration: dict) -> list[str]:
    status = iteration["status"]
    actions: list[str] = []
    if iteration.get("executor_missing"):
        # 执行主理缺失期间只允许超管通过系统接口指派新主理或中止，项目内写命令全部关闭。
        return actions
    is_executor = iteration.get("executor") and iteration["executor"]["member_id"] == principal.member_id
    is_owner = iteration.get("executor_owner") and iteration["executor_owner"]["member_id"] == principal.member_id
    is_creator = iteration.get("created_by") and iteration["created_by"]["member_id"] == principal.member_id
    if status == "DRAFT":
        if is_creator or principal.is_admin or principal.has(ROLE_REQUIREMENT_ADMIN):
            actions.append("SUBMIT_REVIEW")
            actions.append("ADD_ITEMS")
    if status == "PENDING_REVIEW":
        if principal.is_admin or principal.has(ROLE_REVIEWER):
            actions.append("REVIEW")
        if is_creator or principal.is_admin or principal.has(ROLE_REQUIREMENT_ADMIN):
            actions.append("ADD_ITEMS")
    if status == "APPROVED" and (principal.is_admin or principal.has("executor")):
        actions.append("TAKE")
    if status == "IN_EXECUTION":
        if is_executor or is_owner:
            actions.append("SWITCH_STAGE")
            actions.append("CONFIRM_COMPLETION")
        actions.append("WRITE_PROGRESS")
        actions.append("ADD_ITEM")
        if is_executor:
            actions.append("COMPLETE")
    if status == "DEV_DONE" and principal.is_admin:
        actions.append("RELEASE")
    if (status in ("DEV_DONE", "RELEASED") and iteration.get("has_report")
            and not principal.is_agent and (principal.is_admin or is_executor or is_owner)):
        actions.append("REVISE_REPORT")
    if status in ("DRAFT", "PENDING_REVIEW", "APPROVED", "IN_EXECUTION", "DEV_DONE") and principal.is_admin:
        actions.append("ABORT")
    return actions
