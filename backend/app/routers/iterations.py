"""迭代页面接口：创建、评审、接取、进展、完成、发布、中止与迭代反馈页。"""

from __future__ import annotations

import sqlite3

from fastapi import APIRouter, Depends, Request, Response

from ..auth import (
    Principal,
    can_create_iteration,
    can_take,
    current_principal,
    entry_channel,
    require_human,
    require_write_access,
    require_project,
    require_role,
)
from ..common import PAGE_SIZE_DEFAULT, ApiError, page_meta, page_params
from ..constants import ITERATION_STATUS_LABELS, ITERATION_STATUS_ORDER, ROLE_ADMIN
from ..database import get_db
from ..presenters import available_actions, iteration_row, work_item_row
from ..services import iterations
from ..store import get_iteration, get_work_item, submit_identity

router = APIRouter()


def _ok(data):
    return {"ok": True, "data": data}


@router.get("/api/projects/{project_key}/iterations")
def list_iterations(project_key: str, page: int = 1, page_size: int = PAGE_SIZE_DEFAULT,
                    status: str = "ALL",
                    principal: Principal = Depends(current_principal),
                    conn: sqlite3.Connection = Depends(get_db)):
    require_project(principal, project_key)
    page, size = page_params(page, page_size)
    status = (status or "ALL").upper()
    if status != "ALL" and status not in ITERATION_STATUS_LABELS:
        raise ApiError("INVALID_ITERATION_STATUS", "迭代状态筛选值不合法", 400,
                       {"allowed": ["ALL", *ITERATION_STATUS_ORDER]})
    status_clause = "" if status == "ALL" else " AND status = ?"
    status_params = () if status == "ALL" else (status,)
    total = int(conn.execute(
        "SELECT COUNT(*) FROM iterations WHERE project_id = ?" + status_clause,
        (principal.project_id, *status_params),
    ).fetchone()[0])
    # 排序口径：活跃态（草案/待评审/已通过/执行中/研发完成）整体排在已发布、已中止之前，
    # 同状态内再按“实际研发时间”倒序（各状态使用自己的时间字段），最后以创建时间与 id 兜底保证稳定；
    # 编号仅作标识，不参与排序。前端不做二次排序，接口顺序即最终顺序。
    rows = conn.execute(
        "SELECT * FROM iterations WHERE project_id = ?" + status_clause + " ORDER BY "
        "CASE status "
        "  WHEN 'DRAFT' THEN 0 "
        "  WHEN 'PENDING_REVIEW' THEN 1 "
        "  WHEN 'APPROVED' THEN 2 "
        "  WHEN 'IN_EXECUTION' THEN 3 "
        "  WHEN 'DEV_DONE' THEN 4 "
        "  WHEN 'RELEASED' THEN 5 "
        "  WHEN 'ABORTED' THEN 6 "
        "  ELSE 7 "
        "END ASC, "
        "CASE status "
        "  WHEN 'RELEASED' THEN COALESCE(released_at, updated_at, created_at) "
        "  WHEN 'DEV_DONE' THEN COALESCE(completion_confirmed_at, updated_at, created_at) "
        "  WHEN 'ABORTED' THEN COALESCE(aborted_at, updated_at, created_at) "
        "  WHEN 'IN_EXECUTION' THEN COALESCE(progress_updated_at, started_at, updated_at, created_at) "
        "  ELSE COALESCE(created_at, updated_at) "
        "END DESC, created_at DESC, id DESC LIMIT ? OFFSET ?",
        (principal.project_id, *status_params, size, (page - 1) * size),
    ).fetchall()
    running = conn.execute(
        "SELECT 1 FROM iterations WHERE project_id = ? AND status = 'IN_EXECUTION' LIMIT 1",
        (principal.project_id,),
    ).fetchone()
    items = []
    for row in rows:
        data = iteration_row(conn, row, with_items=False)
        data["available_actions"] = available_actions(principal, data)
        data["takeable"] = (data["status"] == "APPROVED" and not running
                            and can_take(principal))
        items.append(data)
    count_rows = conn.execute(
        "SELECT status, COUNT(*) AS n FROM iterations WHERE project_id = ? GROUP BY status",
        (principal.project_id,),
    ).fetchall()
    counts = {row["status"]: int(row["n"]) for row in count_rows}
    tabs = [{"status": "ALL", "label": "全部", "count": sum(counts.values())}]
    tabs.extend({"status": code, "label": ITERATION_STATUS_LABELS[code],
                 "count": counts.get(code, 0)} for code in ITERATION_STATUS_ORDER)
    return _ok({**page_meta(total, page, size), "items": items,
                "status": status, "tabs": tabs})


@router.post("/api/projects/{project_key}/iterations")
def create_iteration(project_key: str, payload: dict, request: Request,
                     principal: Principal = Depends(current_principal),
                     conn: sqlite3.Connection = Depends(get_db)):
    require_project(principal, project_key)
    require_human(principal)
    if not can_create_iteration(principal):
        raise ApiError("FORBIDDEN", "该成员无权创建迭代", 403)
    identity = submit_identity(principal, entry_channel(request, principal))
    iteration = iterations.create_manual_iteration(conn, principal, principal.project, payload,
                                                   identity=identity)
    data = iteration_row(conn, iteration)
    data["available_actions"] = available_actions(principal, data)
    conn.commit()
    return _ok(data)


@router.get("/api/iterations/{iteration_no}")
def iteration_detail(iteration_no: str, item_page: int = 1,
                     item_page_size: int = PAGE_SIZE_DEFAULT,
                     principal: Principal = Depends(current_principal),
                     conn: sqlite3.Connection = Depends(get_db)):
    iteration = get_iteration(conn, principal.project_id, iteration_no)
    data = iteration_row(conn, iteration)
    data["available_actions"] = available_actions(principal, data)
    item_page, item_size = page_params(item_page, item_page_size)
    items = data.get("items") or []
    data["items"] = items[(item_page - 1) * item_size:item_page * item_size]
    data["items_meta"] = page_meta(len(items), item_page, item_size)
    pool_total = int(conn.execute(
        "SELECT COUNT(*) FROM work_items WHERE project_id = ? AND status = 'PENDING' AND iteration_id IS NULL",
        (principal.project_id,),
    ).fetchone()[0])
    data["unassigned_pool"] = [
        work_item_row(conn, r, with_evaluations=False) for r in conn.execute(
            "SELECT * FROM work_items WHERE project_id = ? AND status = 'PENDING' AND iteration_id IS NULL "
            "ORDER BY id DESC LIMIT 100",
            (principal.project_id,)
        ).fetchall()
    ]
    data["unassigned_pool_total"] = pool_total
    data["goal_history"] = iterations.list_goal_versions(conn, iteration)
    return _ok(data)


@router.post("/api/iterations/{iteration_no}/goal")
def update_goal(iteration_no: str, payload: dict,
                principal: Principal = Depends(current_principal),
                conn: sqlite3.Connection = Depends(get_db)):
    """人工侧修改迭代目标描述：权限、审计、版本与通知与 C15 完全一致。"""
    iteration = get_iteration(conn, principal.project_id, iteration_no)
    iterations.update_goal_period(conn, principal, iteration, payload.get("goal_period") or "", source="HUMAN")
    iteration = get_iteration(conn, principal.project_id, iteration_no)
    data = iteration_row(conn, iteration)
    data["available_actions"] = available_actions(principal, data)
    data["goal_history"] = iterations.list_goal_versions(conn, iteration)
    conn.commit()
    return _ok(data)


@router.post("/api/iterations/{iteration_no}/submit-review")
def submit_review(iteration_no: str, payload: dict | None = None,
                  principal: Principal = Depends(current_principal),
                  conn: sqlite3.Connection = Depends(get_db)):
    require_write_access(principal)
    iteration = get_iteration(conn, principal.project_id, iteration_no)
    iteration = iterations.submit_review(conn, principal, iteration)
    data = iteration_row(conn, iteration)
    data["available_actions"] = available_actions(principal, data)
    conn.commit()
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
    conn.commit()
    return _ok(data)


@router.post("/api/iterations/{iteration_no}/take")
def take(iteration_no: str, principal: Principal = Depends(current_principal),
         conn: sqlite3.Connection = Depends(get_db)):
    if not can_take(principal):
        raise ApiError("FORBIDDEN", "该成员无权接取迭代", 403)
    iteration = get_iteration(conn, principal.project_id, iteration_no)
    pack = iterations.take_iteration(conn, principal, iteration)
    conn.commit()
    return _ok(pack)


@router.post("/api/iterations/{iteration_no}/stage")
def switch_stage(iteration_no: str, payload: dict,
                 principal: Principal = Depends(current_principal),
                 conn: sqlite3.Connection = Depends(get_db)):
    iteration = get_iteration(conn, principal.project_id, iteration_no)
    iteration = iterations.switch_stage(conn, principal, iteration, str(payload.get("stage") or ""))
    data = iteration_row(conn, iteration)
    data["available_actions"] = available_actions(principal, data)
    conn.commit()
    return _ok(data)


@router.post("/api/iterations/{iteration_no}/progress")
def update_progress(iteration_no: str, payload: dict,
                    principal: Principal = Depends(current_principal),
                    conn: sqlite3.Connection = Depends(get_db)):
    require_write_access(principal)
    iteration = get_iteration(conn, principal.project_id, iteration_no)
    result = iterations.update_progress(conn, principal, iteration, payload.get("text") or "")
    result["available_actions"] = available_actions(principal, iteration_row(conn, get_iteration(
        conn, principal.project_id, iteration_no)))
    conn.commit()
    return _ok(result)


@router.post("/api/iterations/{iteration_no}/confirm-completion")
def confirm_completion(iteration_no: str, payload: dict | None = None,
                       principal: Principal = Depends(current_principal),
                       conn: sqlite3.Connection = Depends(get_db)):
    iteration = get_iteration(conn, principal.project_id, iteration_no)
    iteration = iterations.confirm_completion(conn, principal, iteration, payload or {})
    data = iteration_row(conn, iteration)
    data["available_actions"] = available_actions(principal, data)
    conn.commit()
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
    require_write_access(principal)
    iteration = get_iteration(conn, principal.project_id, iteration_no)
    result = iterations.append_report_revision(conn, principal, iteration, payload)
    conn.commit()
    return _ok(result)


@router.post("/api/iterations/{iteration_no}/submit-report")
def submit_report(iteration_no: str, payload: dict,
                  principal: Principal = Depends(current_principal),
                  conn: sqlite3.Connection = Depends(get_db)):
    """执行侧提交完成报告草稿：不改状态，等待责任主理确认。"""
    require_write_access(principal)
    iteration = get_iteration(conn, principal.project_id, iteration_no)
    iteration = iterations.submit_completion_report(conn, principal, iteration, payload)
    data = iteration_row(conn, iteration)
    data["available_actions"] = available_actions(principal, data)
    conn.commit()
    return _ok(data)


@router.post("/api/iterations/{iteration_no}/release")
@router.post("/iterations/{iteration_no}/release")
def release(iteration_no: str, payload: dict | None = None,
            principal: Principal = Depends(current_principal),
            conn: sqlite3.Connection = Depends(get_db)):
    require_role(principal, ROLE_ADMIN)
    iteration = get_iteration(conn, principal.project_id, iteration_no)
    iteration = iterations.release_iteration(conn, principal, iteration, payload or {})
    data = iteration_row(conn, iteration)
    data["available_actions"] = available_actions(principal, data)
    conn.commit()
    return _ok(data)


@router.post("/api/iterations/{iteration_no}/release-version")
@router.post("/iterations/{iteration_no}/release-version")
def fix_release_version(iteration_no: str, payload: dict,
                        principal: Principal = Depends(current_principal),
                        conn: sqlite3.Connection = Depends(get_db)):
    """人工侧修正已发布迭代的发布版本号：仅项目负责人，须填写原因并完整留痕。"""
    require_human(principal)
    require_role(principal, ROLE_ADMIN)
    iteration = get_iteration(conn, principal.project_id, iteration_no)
    iteration = iterations.fix_release_version(conn, principal, iteration, payload or {})
    data = iteration_row(conn, iteration)
    data["available_actions"] = available_actions(principal, data)
    conn.commit()
    return _ok(data)


@router.post("/api/iterations/{iteration_no}/release-note")
@router.post("/iterations/{iteration_no}/release-note")
def update_release_note(iteration_no: str, payload: dict,
                        principal: Principal = Depends(current_principal),
                        conn: sqlite3.Connection = Depends(get_db)):
    """人工侧订正已发布迭代的更新说明：项目负责人或需求管理员，须填写原因并完整留痕。"""
    require_human(principal)
    iteration = get_iteration(conn, principal.project_id, iteration_no)
    try:
        iteration = iterations.update_release_note(conn, principal, iteration, payload or {})
    except ApiError as exc:
        iterations.audit_release_note_failure(
            conn, principal, iteration_no, exc,
            reason=str((payload or {}).get("reason") or "").strip() or None,
        )
        conn.commit()
        raise
    data = iteration_row(conn, iteration)
    data["available_actions"] = available_actions(principal, data)
    conn.commit()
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
    conn.commit()
    return _ok(data)


@router.post("/api/iterations/{iteration_no}/reassign")
def reassign(iteration_no: str, payload: dict,
             principal: Principal = Depends(current_principal),
             conn: sqlite3.Connection = Depends(get_db)):
    """换执行主理：项目负责人或现任责任主理可发起；待执行阶段用于提前指派。"""
    # 换执行主理是负责人专属管理动作：Agent 一律拒绝，需由所属自然人本人操作。
    require_human(principal)
    if not principal.is_admin:
        iteration = get_iteration(conn, principal.project_id, iteration_no)
        if principal.member_id != iteration["responsible_member_id"]:
            raise ApiError("FORBIDDEN", "只有项目负责人或现任责任主理可以更换执行主理", 403)
    iteration = get_iteration(conn, principal.project_id, iteration_no)
    responsible_id = payload.get("responsible_member_id")
    if not responsible_id:
        raise ApiError("MISSING_FIELDS", "须指定新的责任主理", 400)
    iteration = iterations.reassign_responsible(
        conn, principal, iteration, int(responsible_id),
        int(payload["executor_member_id"]) if payload.get("executor_member_id") else None,
        payload.get("reason"),
    )
    data = iteration_row(conn, iteration)
    data["available_actions"] = available_actions(principal, data)
    conn.commit()
    return _ok(data)


@router.post("/api/iterations/{iteration_no}/reset")
def reset(iteration_no: str, payload: dict | None = None,
          principal: Principal = Depends(current_principal),
          conn: sqlite3.Connection = Depends(get_db)):
    """重置回待执行：清空执行信息与完成资料，条目回到已排期。"""
    # 重置迭代是负责人专属管理动作：Agent 一律拒绝，需由所属自然人本人操作。
    require_human(principal)
    if not principal.is_admin:
        raise ApiError("FORBIDDEN", "只有项目负责人可以重置迭代", 403)
    iteration = get_iteration(conn, principal.project_id, iteration_no)
    iteration = iterations.reset_iteration(conn, principal, iteration, (payload or {}).get("reason"))
    data = iteration_row(conn, iteration)
    data["available_actions"] = available_actions(principal, data)
    conn.commit()
    return _ok(data)


@router.post("/api/iterations/{iteration_no}/items")
def add_item(iteration_no: str, payload: dict,
             principal: Principal = Depends(current_principal),
             conn: sqlite3.Connection = Depends(get_db)):
    require_human(principal)
    require_write_access(principal)
    iteration = get_iteration(conn, principal.project_id, iteration_no)
    item = iterations.add_iteration_item(conn, principal, iteration, payload)
    data = work_item_row(conn, item)
    conn.commit()
    return _ok(data)


@router.post("/api/iterations/{iteration_no}/items/add")
def add_pool_items(iteration_no: str, payload: dict,
                   principal: Principal = Depends(current_principal),
                   conn: sqlite3.Connection = Depends(get_db)):
    require_write_access(principal)
    iteration = get_iteration(conn, principal.project_id, iteration_no)
    iteration = iterations.add_items_to_iteration(conn, principal, iteration, payload.get("item_nos") or [])
    data = iteration_row(conn, iteration)
    data["available_actions"] = available_actions(principal, data)
    conn.commit()
    return _ok(data)


@router.post("/api/iterations/{iteration_no}/items/{item_no}/remove")
def remove_item(iteration_no: str, item_no: str, payload: dict | None = None,
                principal: Principal = Depends(current_principal),
                conn: sqlite3.Connection = Depends(get_db)):
    iteration = get_iteration(conn, principal.project_id, iteration_no)
    require_write_access(principal)
    iteration = iterations.remove_iteration_item(
        conn, principal, iteration, item_no, reason=(payload or {}).get("reason"))
    data = iteration_row(conn, iteration)
    data["available_actions"] = available_actions(principal, data)
    conn.commit()
    return _ok(data)
