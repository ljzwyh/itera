"""迭代页面接口：创建、评审、接取、进展、完成、发布、中止与迭代反馈页。"""

from __future__ import annotations

import sqlite3

from fastapi import APIRouter, Depends, Response

from ..auth import (
    Principal,
    can_create_iteration,
    can_take,
    current_principal,
    is_observer,
    require_human,
    require_not_observer,
    require_project,
    require_role,
)
from ..common import ApiError
from ..constants import ROLE_ADMIN
from ..database import get_db
from ..presenters import available_actions, iteration_row, work_item_row
from ..services import iterations
from ..store import get_iteration, get_work_item

router = APIRouter()


def _ok(data):
    return {"ok": True, "data": data}


@router.get("/api/projects/{project_key}/iterations")
def list_iterations(project_key: str, principal: Principal = Depends(current_principal),
                    conn: sqlite3.Connection = Depends(get_db)):
    require_project(principal, project_key)
    rows = conn.execute(
        "SELECT * FROM iterations WHERE project_id = ? ORDER BY id DESC LIMIT 100",
        (principal.project_id,),
    ).fetchall()
    running = conn.execute(
        "SELECT 1 FROM iterations WHERE project_id = ? AND status = 'IN_EXECUTION' LIMIT 1",
        (principal.project_id,),
    ).fetchone()
    items = []
    for row in rows:
        data = iteration_row(conn, row)
        data["available_actions"] = available_actions(principal, data)
        data["takeable"] = data["status"] == "APPROVED" and not running
        items.append(data)
    return _ok(items)


@router.post("/api/projects/{project_key}/iterations")
def create_iteration(project_key: str, payload: dict,
                     principal: Principal = Depends(current_principal),
                     conn: sqlite3.Connection = Depends(get_db)):
    require_project(principal, project_key)
    require_human(principal)
    if not can_create_iteration(principal):
        raise ApiError("FORBIDDEN", "该成员无权创建迭代", 403)
    iteration = iterations.create_manual_iteration(conn, principal, principal.project, payload)
    data = iteration_row(conn, iteration)
    data["available_actions"] = available_actions(principal, data)
    return _ok(data)


@router.get("/api/iterations/{iteration_no}")
def iteration_detail(iteration_no: str, principal: Principal = Depends(current_principal),
                     conn: sqlite3.Connection = Depends(get_db)):
    iteration = get_iteration(conn, principal.project_id, iteration_no)
    data = iteration_row(conn, iteration)
    data["available_actions"] = available_actions(principal, data)
    data["unassigned_pool"] = [
        work_item_row(conn, r, with_evaluations=False) for r in conn.execute(
            "SELECT * FROM work_items WHERE project_id = ? AND status = 'PENDING' AND iteration_id IS NULL "
            "ORDER BY id DESC LIMIT 100",
            (principal.project_id,)
        ).fetchall()
    ]
    return _ok(data)


@router.post("/api/iterations/{iteration_no}/submit-review")
def submit_review(iteration_no: str, payload: dict | None = None,
                  principal: Principal = Depends(current_principal),
                  conn: sqlite3.Connection = Depends(get_db)):
    require_not_observer(principal)
    iteration = get_iteration(conn, principal.project_id, iteration_no)
    iteration = iterations.submit_review(conn, principal, iteration)
    data = iteration_row(conn, iteration)
    data["available_actions"] = available_actions(principal, data)
    return _ok(data)


@router.post("/api/iterations/{iteration_no}/review")
def review(iteration_no: str, payload: dict,
           principal: Principal = Depends(current_principal),
           conn: sqlite3.Connection = Depends(get_db)):
    require_human(principal)
    iteration = get_iteration(conn, principal.project_id, iteration_no)
    iteration = iterations.review_iteration(
        conn, principal, iteration,
        str(payload.get("decision") or ""), payload.get("comment") or "", payload.get("reject_type"),
    )
    data = iteration_row(conn, iteration)
    data["available_actions"] = available_actions(principal, data)
    return _ok(data)


@router.post("/api/iterations/{iteration_no}/take")
def take(iteration_no: str, principal: Principal = Depends(current_principal),
         conn: sqlite3.Connection = Depends(get_db)):
    if not can_take(principal):
        raise ApiError("FORBIDDEN", "该成员无权接取迭代", 403)
    iteration = get_iteration(conn, principal.project_id, iteration_no)
    pack = iterations.take_iteration(conn, principal, iteration)
    return _ok(pack)


@router.post("/api/iterations/{iteration_no}/stage")
def switch_stage(iteration_no: str, payload: dict,
                 principal: Principal = Depends(current_principal),
                 conn: sqlite3.Connection = Depends(get_db)):
    iteration = get_iteration(conn, principal.project_id, iteration_no)
    iteration = iterations.switch_stage(conn, principal, iteration, str(payload.get("stage") or ""))
    data = iteration_row(conn, iteration)
    data["available_actions"] = available_actions(principal, data)
    return _ok(data)


@router.post("/api/iterations/{iteration_no}/progress")
def update_progress(iteration_no: str, payload: dict,
                    principal: Principal = Depends(current_principal),
                    conn: sqlite3.Connection = Depends(get_db)):
    require_not_observer(principal)
    iteration = get_iteration(conn, principal.project_id, iteration_no)
    result = iterations.update_progress(conn, principal, iteration, payload.get("text") or "")
    result["available_actions"] = available_actions(principal, iteration_row(conn, get_iteration(
        conn, principal.project_id, iteration_no)))
    return _ok(result)


@router.post("/api/iterations/{iteration_no}/confirm-completion")
def confirm_completion(iteration_no: str, payload: dict | None = None,
                       principal: Principal = Depends(current_principal),
                       conn: sqlite3.Connection = Depends(get_db)):
    iteration = get_iteration(conn, principal.project_id, iteration_no)
    iteration = iterations.confirm_completion(conn, principal, iteration, payload or {})
    data = iteration_row(conn, iteration)
    data["available_actions"] = available_actions(principal, data)
    return _ok(data)


@router.get("/api/iterations/{iteration_no}/report")
def iteration_report(iteration_no: str, principal: Principal = Depends(current_principal),
                     conn: sqlite3.Connection = Depends(get_db)):
    iteration = get_iteration(conn, principal.project_id, iteration_no)
    return _ok(iterations.report_payload(conn, iteration))


@router.get("/api/iterations/{iteration_no}/report/raw")
def download_iteration_report(iteration_no: str, principal: Principal = Depends(current_principal),
                              conn: sqlite3.Connection = Depends(get_db)):
    iteration = get_iteration(conn, principal.project_id, iteration_no)
    data = iterations.report_payload(conn, iteration)
    if not data["has_report"]:
        raise ApiError("REPORT_NOT_FOUND", "该迭代还没有完成报告", 404)
    return Response(
        content=data["markdown"],
        media_type="text/markdown; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{iteration["iteration_no"]}-completion-report.md"'},
    )


@router.post("/api/iterations/{iteration_no}/report/revisions")
def add_iteration_report_revision(iteration_no: str, payload: dict,
                                  principal: Principal = Depends(current_principal),
                                  conn: sqlite3.Connection = Depends(get_db)):
    require_human(principal)
    require_not_observer(principal)
    iteration = get_iteration(conn, principal.project_id, iteration_no)
    return _ok(iterations.append_report_revision(conn, principal, iteration, payload))


@router.post("/api/iterations/{iteration_no}/complete")
def complete(iteration_no: str, payload: dict,
             principal: Principal = Depends(current_principal),
             conn: sqlite3.Connection = Depends(get_db)):
    iteration = get_iteration(conn, principal.project_id, iteration_no)
    iteration = iterations.complete_iteration(conn, principal, iteration, payload)
    data = iteration_row(conn, iteration)
    data["available_actions"] = available_actions(principal, data)
    return _ok(data)


@router.post("/api/iterations/{iteration_no}/release")
@router.post("/iterations/{iteration_no}/release")
def release(iteration_no: str, principal: Principal = Depends(current_principal),
            conn: sqlite3.Connection = Depends(get_db)):
    require_role(principal, ROLE_ADMIN)
    iteration = get_iteration(conn, principal.project_id, iteration_no)
    iteration = iterations.release_iteration(conn, principal, iteration)
    data = iteration_row(conn, iteration)
    data["available_actions"] = available_actions(principal, data)
    return _ok(data)


@router.post("/api/iterations/{iteration_no}/abort")
@router.post("/iterations/{iteration_no}/abort")
def abort(iteration_no: str, payload: dict,
          principal: Principal = Depends(current_principal),
          conn: sqlite3.Connection = Depends(get_db)):
    require_role(principal, ROLE_ADMIN)
    iteration = get_iteration(conn, principal.project_id, iteration_no)
    iteration = iterations.abort_iteration(conn, principal, iteration, payload.get("reason") or "")
    data = iteration_row(conn, iteration)
    data["available_actions"] = available_actions(principal, data)
    return _ok(data)


@router.post("/api/iterations/{iteration_no}/items")
def add_item(iteration_no: str, payload: dict,
             principal: Principal = Depends(current_principal),
             conn: sqlite3.Connection = Depends(get_db)):
    require_human(principal)
    require_not_observer(principal)
    iteration = get_iteration(conn, principal.project_id, iteration_no)
    item = iterations.add_iteration_item(conn, principal, iteration, payload)
    return _ok(work_item_row(conn, item))


@router.post("/api/iterations/{iteration_no}/items/add")
def add_pool_items(iteration_no: str, payload: dict,
                   principal: Principal = Depends(current_principal),
                   conn: sqlite3.Connection = Depends(get_db)):
    require_not_observer(principal)
    iteration = get_iteration(conn, principal.project_id, iteration_no)
    iteration = iterations.add_items_to_iteration(conn, principal, iteration, payload.get("item_nos") or [])
    data = iteration_row(conn, iteration)
    data["available_actions"] = available_actions(principal, data)
    return _ok(data)


@router.post("/api/iterations/{iteration_no}/items/{item_no}/remove")
def remove_item(iteration_no: str, item_no: str,
                principal: Principal = Depends(current_principal),
                conn: sqlite3.Connection = Depends(get_db)):
    iteration = get_iteration(conn, principal.project_id, iteration_no)
    require_not_observer(principal)
    item = iterations.remove_iteration_item(conn, principal, iteration, item_no)
    return _ok(work_item_row(conn, item))
