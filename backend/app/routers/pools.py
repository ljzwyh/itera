"""问题反馈池与需求/BUG 池的页面接口。"""

from __future__ import annotations

import sqlite3

from fastapi import APIRouter, Depends

from ..auth import (
    Principal,
    can_evaluate,
    can_promote,
    current_principal,
    require_not_observer,
    require_project,
    require_role,
)
from ..common import ApiError
from ..constants import (
    CLOSE_REASONS,
    FEEDBACK_STATUS_LABELS,
    ITEM_STATUS_LABELS,
    REJECT_TYPES,
    ROLE_ADMIN,
    ROLE_REQUIREMENT_ADMIN,
)
from ..database import get_db
from ..presenters import feedback_row, work_item_row
from ..services import pools
from ..store import get_feedback, get_work_item

router = APIRouter()


def _ok(data):
    return {"ok": True, "data": data}


def _check_object_project(principal: Principal, project_id: int) -> None:
    if project_id != principal.project_id:
        raise ApiError("PROJECT_MISMATCH", "项目上下文不一致", 403)


@router.get("/api/projects/{project_key}/feedback")
def list_feedback(project_key: str, status: str | None = None, q: str | None = None,
                  principal: Principal = Depends(current_principal),
                  conn: sqlite3.Connection = Depends(get_db)):
    require_project(principal, project_key)
    sql = "SELECT * FROM feedbacks WHERE project_id = ?"
    params: list = [principal.project_id]
    if status:
        sql += " AND status = ?"
        params.append(status)
    if q:
        sql += " AND (title LIKE ? OR description LIKE ? OR feedback_no LIKE ?)"
        like = f"%{q}%"
        params.extend([like, like, like])
    sql += " ORDER BY id DESC LIMIT 300"
    rows = conn.execute(sql, params).fetchall()
    counts = {r["status"]: r["n"] for r in conn.execute(
        "SELECT status, COUNT(*) AS n FROM feedbacks WHERE project_id = ? GROUP BY status",
        (principal.project_id,)
    ).fetchall()}
    return _ok({
        "items": [feedback_row(conn, r) for r in rows],
        "counts": counts,
        "statuses": FEEDBACK_STATUS_LABELS,
        "close_reasons": CLOSE_REASONS,
    })


@router.post("/api/projects/{project_key}/feedback")
def create_feedback(project_key: str, payload: dict, principal: Principal = Depends(current_principal),
                    conn: sqlite3.Connection = Depends(get_db)):
    require_project(principal, project_key)
    require_not_observer(principal)
    fb = pools.create_feedback(conn, principal.project, payload, source="MEMBER",
                               actor_member_id=principal.member_id)
    return _ok(feedback_row(conn, fb))


@router.get("/api/feedback/{feedback_no}")
def feedback_detail(feedback_no: str, principal: Principal = Depends(current_principal),
                    conn: sqlite3.Connection = Depends(get_db)):
    fb = get_feedback(conn, principal.project_id, feedback_no)
    _check_object_project(principal, fb["project_id"])
    data = feedback_row(conn, fb)
    data["related_items"] = [
        work_item_row(conn, r, with_evaluations=False) for r in conn.execute(
            "SELECT * FROM work_items WHERE project_id = ? AND (source_feedback = ? OR merged_feedback LIKE ?)",
            (principal.project_id, feedback_no, f'%"{feedback_no}"%')
        ).fetchall()
    ]
    return _ok(data)


@router.post("/api/feedback/{feedback_no}/status")
def change_feedback_status(feedback_no: str, payload: dict,
                           principal: Principal = Depends(current_principal),
                           conn: sqlite3.Connection = Depends(get_db)):
    fb = get_feedback(conn, principal.project_id, feedback_no)
    _check_object_project(principal, fb["project_id"])
    require_not_observer(principal)
    fb = pools.transition_feedback(conn, principal, fb, str(payload.get("status") or ""))
    return _ok(feedback_row(conn, fb))


@router.post("/api/feedback/{feedback_no}/evaluate")
def evaluate_feedback(feedback_no: str, payload: dict,
                      principal: Principal = Depends(current_principal),
                      conn: sqlite3.Connection = Depends(get_db)):
    if not can_evaluate(principal):
        raise ApiError("FORBIDDEN", "观察者不能评估", 403)
    data = pools.evaluate(conn, principal, "feedback", feedback_no, payload.get("evaluation") or {})
    return _ok({"evaluations": data})


@router.post("/api/feedback/{feedback_no}/promote")
def promote_feedback(feedback_no: str, payload: dict,
                     principal: Principal = Depends(current_principal),
                     conn: sqlite3.Connection = Depends(get_db)):
    if not can_promote(principal):
        raise ApiError("FORBIDDEN", "该成员无权转正反馈", 403)
    fb = get_feedback(conn, principal.project_id, feedback_no)
    _check_object_project(principal, fb["project_id"])
    item = pools.promote_feedback(conn, principal, fb, payload)
    return _ok({"feedback": feedback_row(conn, get_feedback(conn, principal.project_id, feedback_no)),
                "work_item": work_item_row(conn, item)})


@router.post("/api/feedback/{feedback_no}/close")
def close_feedback(feedback_no: str, payload: dict,
                   principal: Principal = Depends(current_principal),
                   conn: sqlite3.Connection = Depends(get_db)):
    if not can_promote(principal):
        raise ApiError("FORBIDDEN", "该成员无权结案反馈", 403)
    fb = get_feedback(conn, principal.project_id, feedback_no)
    _check_object_project(principal, fb["project_id"])
    reason = payload.get("reason")
    if not reason:
        raise ApiError("MISSING_FIELDS", "结案须选择原因", 400)
    fb = pools.close_feedback(conn, principal, fb, reason)
    return _ok(feedback_row(conn, fb))


@router.get("/api/projects/{project_key}/work-items")
def list_work_items(project_key: str, status: str | None = None, type: str | None = None,
                    q: str | None = None, iteration_no: str | None = None,
                    principal: Principal = Depends(current_principal),
                    conn: sqlite3.Connection = Depends(get_db)):
    require_project(principal, project_key)
    sql = "SELECT * FROM work_items WHERE project_id = ?"
    params: list = [principal.project_id]
    if status:
        sql += " AND status = ?"
        params.append(status)
    if type:
        sql += " AND type = ?"
        params.append(type)
    if q:
        sql += " AND (title LIKE ? OR description LIKE ? OR item_no LIKE ?)"
        like = f"%{q}%"
        params.extend([like, like, like])
    if iteration_no:
        it = conn.execute("SELECT id FROM iterations WHERE project_id = ? AND iteration_no = ?",
                          (principal.project_id, iteration_no)).fetchone()
        if not it:
            raise ApiError("ITERATION_NOT_FOUND", "迭代不存在", 404)
        sql += " AND iteration_id = ?"
        params.append(it["id"])
    sql += " ORDER BY CASE status WHEN 'PENDING' THEN 0 WHEN 'SCHEDULED' THEN 1 ELSE 2 END, id DESC LIMIT 300"
    rows = conn.execute(sql, params).fetchall()
    counts = {r["status"]: r["n"] for r in conn.execute(
        "SELECT status, COUNT(*) AS n FROM work_items WHERE project_id = ? GROUP BY status",
        (principal.project_id,)
    ).fetchall()}
    return _ok({
        "items": [work_item_row(conn, r) for r in rows],
        "counts": counts,
        "statuses": ITEM_STATUS_LABELS,
    })


@router.post("/api/projects/{project_key}/work-items")
def create_work_item(project_key: str, payload: dict,
                     principal: Principal = Depends(current_principal),
                     conn: sqlite3.Connection = Depends(get_db)):
    require_project(principal, project_key)
    require_role(principal, ROLE_REQUIREMENT_ADMIN, ROLE_ADMIN)
    item = pools.create_work_item(conn, principal.project, principal, payload, source="MEMBER")
    return _ok(work_item_row(conn, item))


@router.get("/api/work-items/{item_no}")
def work_item_detail(item_no: str, principal: Principal = Depends(current_principal),
                     conn: sqlite3.Connection = Depends(get_db)):
    item = get_work_item(conn, principal.project_id, item_no)
    _check_object_project(principal, item["project_id"])
    return _ok(work_item_row(conn, item))


@router.patch("/api/work-items/{item_no}")
def update_work_item(item_no: str, payload: dict,
                     principal: Principal = Depends(current_principal),
                     conn: sqlite3.Connection = Depends(get_db)):
    require_role(principal, ROLE_REQUIREMENT_ADMIN, ROLE_ADMIN)
    item = get_work_item(conn, principal.project_id, item_no)
    _check_object_project(principal, item["project_id"])
    item = pools.update_work_item(conn, principal, item, payload)
    return _ok(work_item_row(conn, item))


@router.post("/api/work-items/{item_no}/evaluate")
def evaluate_work_item(item_no: str, payload: dict,
                       principal: Principal = Depends(current_principal),
                       conn: sqlite3.Connection = Depends(get_db)):
    if not can_evaluate(principal):
        raise ApiError("FORBIDDEN", "观察者不能评估", 403)
    data = pools.evaluate(conn, principal, "work_item", item_no, payload.get("evaluation") or {})
    return _ok({"evaluations": data})


@router.post("/api/work-items/{item_no}/close")
def close_work_item(item_no: str, payload: dict,
                    principal: Principal = Depends(current_principal),
                    conn: sqlite3.Connection = Depends(get_db)):
    require_role(principal, ROLE_REQUIREMENT_ADMIN, ROLE_ADMIN)
    item = get_work_item(conn, principal.project_id, item_no)
    _check_object_project(principal, item["project_id"])
    item = pools.close_work_item(conn, principal, item, payload.get("reason"))
    return _ok(work_item_row(conn, item))


@router.post("/api/work-items/{item_no}/mark-duplicate")
def mark_duplicate(item_no: str, payload: dict,
                   principal: Principal = Depends(current_principal),
                   conn: sqlite3.Connection = Depends(get_db)):
    item = get_work_item(conn, principal.project_id, item_no)
    _check_object_project(principal, item["project_id"])
    is_manager = principal.is_admin or principal.has(ROLE_REQUIREMENT_ADMIN)
    if not is_manager:
        raise ApiError("FORBIDDEN", "只有需求管理员或项目管理员可以合并条目", 403)
    target = str(payload.get("target_no") or "")
    if not target:
        raise ApiError("MISSING_FIELDS", "须指定主条目编号", 400)
    item = pools.mark_duplicate(conn, principal, item, target)
    return _ok(work_item_row(conn, item))


@router.get("/api/projects/{project_key}/meta")
def meta(project_key: str, principal: Principal = Depends(current_principal),
         conn: sqlite3.Connection = Depends(get_db)):
    require_project(principal, project_key)
    return _ok({
        "close_reasons": CLOSE_REASONS,
        "reject_types": REJECT_TYPES,
        "feedback_statuses": FEEDBACK_STATUS_LABELS,
        "item_statuses": ITEM_STATUS_LABELS,
        "roles": ["project_admin", "requirement_admin", "reviewer", "executor", "observer"],
    })
