"""问题反馈池与需求/BUG 池的页面接口。"""

from __future__ import annotations

import sqlite3

from fastapi import APIRouter, Depends, Request

from ..auth import (
    Principal,
    Submitter,
    can_evaluate,
    can_close_feedback,
    can_promote,
    current_principal,
    current_submitter,
    entry_channel,
    has_functional_role,
    is_read_only,
    require_project,
    require_role,
    require_write_access,
)
from ..common import PAGE_SIZE_DEFAULT, ApiError, page_meta, page_params
from ..constants import (
    CLOSE_REASONS,
    DELIVERY_PROGRESS_LABELS,
    DELIVERY_PROGRESS_ORDER,
    FEEDBACK_STATUS_LABELS,
    ITEM_STATUS_LABELS,
    REJECT_TYPES,
    ROLE_ADMIN,
    ROLE_REQUIREMENT_ADMIN,
)
from ..database import get_db
from ..presenters import (
    feedback_related_items,
    feedback_row,
    strip_feedback_internal,
    strip_item_internal,
    work_item_row,
)
from ..services import images as image_service
from ..services import pools
from ..services import versions as version_service
from ..store import get_feedback, get_work_item, submit_identity

router = APIRouter()


def _ok(data):
    return {"ok": True, "data": data}


def _check_object_project(principal: Principal, project_id: int) -> None:
    if project_id != principal.project_id:
        raise ApiError("PROJECT_MISMATCH", "项目上下文不一致", 403)


_DELIVERY_PROGRESS_BY_LABEL = {label: code for code, label in DELIVERY_PROGRESS_LABELS.items()}


def _resolve_delivery_progress(value: str | None) -> str | None:
    raw = str(value or "").strip()
    if not raw or raw == "全部":
        return None
    code = raw.upper()
    if code in DELIVERY_PROGRESS_LABELS:
        return code
    if raw in _DELIVERY_PROGRESS_BY_LABEL:
        return _DELIVERY_PROGRESS_BY_LABEL[raw]
    raise ApiError(
        "INVALID_DELIVERY_PROGRESS",
        "交付进度只能是 全部 / 未开始 / 进行中 / 已完成 / 已发布 / 已中止",
        400,
        {"allowed": list(DELIVERY_PROGRESS_LABELS.values())},
    )


def _progress_options() -> list[dict]:
    return [{"value": code, "label": DELIVERY_PROGRESS_LABELS[code]}
            for code in DELIVERY_PROGRESS_ORDER]


@router.get("/api/projects/{project_key}/feedback")
def list_feedback(project_key: str, status: str | None = None, q: str | None = None,
                  progress: str | None = None, page: int = 1,
                  page_size: int = PAGE_SIZE_DEFAULT,
                  principal: Principal = Depends(current_principal),
                  conn: sqlite3.Connection = Depends(get_db)):
    require_project(principal, project_key)
    progress_code = _resolve_delivery_progress(progress)
    clauses = ["project_id = ?"]
    params: list = [principal.project_id]
    if status:
        clauses.append("status = ?")
        params.append(status)
    if q:
        clauses.append("(title LIKE ? OR description LIKE ? OR feedback_no LIKE ?)")
        like = f"%{q}%"
        params.extend([like, like, like])
    where = " AND ".join(clauses)
    page, size = page_params(page, page_size)
    readonly = is_read_only(principal)
    if progress_code:
        # 交付进度复用 feedback_downstream 的汇总结果，不在 SQL 里另写判定；
        # 先按状态/关键字取候选，再在内存中筛选并分页，保证与详情页口径完全一致。
        candidates = conn.execute(
            f"SELECT * FROM feedbacks WHERE {where} ORDER BY id DESC", params).fetchall()
        payloads = [feedback_row(conn, row, with_progress=True) for row in candidates]
        payloads = [payload for payload in payloads
                    if payload["downstream"]["delivery_status"] == progress_code]
        total = len(payloads)
        rows = payloads[(page - 1) * size: page * size]
    else:
        total = int(conn.execute(
            f"SELECT COUNT(*) FROM feedbacks WHERE {where}", params).fetchone()[0])
        raw_rows = conn.execute(
            f"SELECT * FROM feedbacks WHERE {where} ORDER BY id DESC LIMIT ? OFFSET ?",
            (*params, size, (page - 1) * size),
        ).fetchall()
        rows = [feedback_row(conn, row, with_progress=True) for row in raw_rows]
    if readonly:
        rows = [strip_feedback_internal(row) for row in rows]
    counts = {r["status"]: r["n"] for r in conn.execute(
        "SELECT status, COUNT(*) AS n FROM feedbacks WHERE project_id = ? GROUP BY status",
        (principal.project_id,)
    ).fetchall()}
    return _ok({
        "items": rows,
        "can_view_internal": not readonly,
        "counts": counts,
        "statuses": FEEDBACK_STATUS_LABELS,
        "close_reasons": CLOSE_REASONS,
        "progress": progress_code,
        "progress_options": _progress_options(),
        **page_meta(total, page, size),
    })


@router.post("/api/projects/{project_key}/feedback")
def create_feedback(project_key: str, payload: dict, request: Request,
                    principal: Submitter = Depends(current_submitter),
                    conn: sqlite3.Connection = Depends(get_db)):
    """反馈提交不受角色限制：项目成员无论有无功能角色均可提交；开放项目下非成员账号也可提交。"""
    if principal.is_agent:
        raise ApiError("AGENT_CREDENTIAL_NOT_ALLOWED", "Agent 请使用命令通道提交", 403,
                       {"use": ["C1–C20", "/commands/*", "/mcp"]})
    source = "MEMBER" if principal.member else "ACCOUNT"
    extra = {"submitter_account_id": principal.account_id}
    if principal.account:
        extra["submitter_account"] = principal.account["username"]
    identity = submit_identity(principal, entry_channel(request, principal))
    fb = pools.create_feedback(conn, principal.project, payload, source=source,
                               actor_member_id=principal.member_id,
                               submitter_account_id=principal.account_id,
                               audit_extra=extra, identity=identity)
    image_service.attach_content_attachments(
        conn, principal.project_id, "feedback", fb["feedback_no"],
        [str(payload.get("description") or "")],
        actor_member_id=principal.member_id,
        explicit_ids=payload.get("attachment_ids"),
    )
    return _ok(feedback_row(conn, get_feedback(conn, principal.project_id, fb["feedback_no"])))


@router.get("/api/feedback/{feedback_no}")
def feedback_detail(feedback_no: str, principal: Principal = Depends(current_principal),
                    conn: sqlite3.Connection = Depends(get_db)):
    fb = get_feedback(conn, principal.project_id, feedback_no)
    _check_object_project(principal, fb["project_id"])
    data = feedback_row(conn, fb, with_progress=True)
    readonly = is_read_only(principal)
    data["related_items"] = [
        work_item_row(conn, r, with_evaluations=False)
        for r in feedback_related_items(conn, principal.project_id, feedback_no)
    ]
    data["can_view_internal"] = not readonly
    if readonly:
        strip_feedback_internal(data)
        data["related_items"] = [strip_item_internal(item) for item in data["related_items"]]
    data["can_edit"] = version_service.can_edit(conn, principal, version_service.TARGET_FEEDBACK, fb)
    return _ok(data)


@router.post("/api/feedback/{feedback_no}/status")
def change_feedback_status(feedback_no: str, payload: dict,
                           principal: Principal = Depends(current_principal),
                           conn: sqlite3.Connection = Depends(get_db)):
    fb = get_feedback(conn, principal.project_id, feedback_no)
    _check_object_project(principal, fb["project_id"])
    require_write_access(principal)
    fb = pools.transition_feedback(conn, principal, fb, str(payload.get("status") or ""))
    return _ok(feedback_row(conn, fb))


@router.post("/api/feedback/{feedback_no}/evaluate")
def evaluate_feedback(feedback_no: str, payload: dict,
                      principal: Principal = Depends(current_principal),
                      conn: sqlite3.Connection = Depends(get_db)):
    if not can_evaluate(principal):
        raise ApiError("FORBIDDEN", "项目成员无功能角色，不能评估", 403)
    data = pools.evaluate(conn, principal, "feedback", feedback_no, payload.get("evaluation") or {})
    return _ok({"evaluations": data})


@router.post("/api/feedback/{feedback_no}/promote")
def promote_feedback(feedback_no: str, payload: dict, request: Request,
                     principal: Principal = Depends(current_principal),
                     conn: sqlite3.Connection = Depends(get_db)):
    if not can_promote(principal):
        raise ApiError("FORBIDDEN", "该成员无权转正反馈", 403)
    fb = get_feedback(conn, principal.project_id, feedback_no)
    _check_object_project(principal, fb["project_id"])
    identity = submit_identity(principal, entry_channel(request, principal))
    item = pools.promote_feedback(conn, principal, fb, payload, identity=identity)
    return _ok({"feedback": feedback_row(conn, get_feedback(conn, principal.project_id, feedback_no)),
                "work_item": work_item_row(conn, item)})


@router.post("/api/feedback/{feedback_no}/close")
def close_feedback(feedback_no: str, payload: dict,
                   principal: Principal = Depends(current_principal),
                   conn: sqlite3.Connection = Depends(get_db)):
    if not can_close_feedback(principal):
        raise ApiError("FORBIDDEN", "该成员无权结案反馈", 403)
    fb = get_feedback(conn, principal.project_id, feedback_no)
    _check_object_project(principal, fb["project_id"])
    reason = payload.get("reason")
    if not reason:
        raise ApiError("MISSING_FIELDS", "结案须选择原因", 400)
    fb = pools.close_feedback(conn, principal, fb, reason, payload)
    return _ok(feedback_row(conn, fb))


@router.get("/api/projects/{project_key}/work-items")
def list_work_items(project_key: str, status: str | None = None, type: str | None = None,
                    q: str | None = None, iteration_no: str | None = None,
                    page: int = 1, page_size: int = PAGE_SIZE_DEFAULT,
                    principal: Principal = Depends(current_principal),
                    conn: sqlite3.Connection = Depends(get_db)):
    require_project(principal, project_key)
    clauses = ["project_id = ?"]
    params: list = [principal.project_id]
    if status:
        clauses.append("status = ?")
        params.append(status)
    if type:
        clauses.append("type = ?")
        params.append(type)
    if q:
        clauses.append("(title LIKE ? OR description LIKE ? OR item_no LIKE ?)")
        like = f"%{q}%"
        params.extend([like, like, like])
    if iteration_no:
        it = conn.execute("SELECT id FROM iterations WHERE project_id = ? AND iteration_no = ?",
                          (principal.project_id, iteration_no)).fetchone()
        if not it:
            raise ApiError("ITERATION_NOT_FOUND", "迭代不存在", 404)
        clauses.append("iteration_id = ?")
        params.append(it["id"])
    where = " AND ".join(clauses)
    page, size = page_params(page, page_size)
    total = int(conn.execute(
        f"SELECT COUNT(*) FROM work_items WHERE {where}", params).fetchone()[0])
    rows = conn.execute(
        f"SELECT * FROM work_items WHERE {where} "
        "ORDER BY CASE status WHEN 'PENDING' THEN 0 WHEN 'SCHEDULED' THEN 1 ELSE 2 END, id DESC "
        "LIMIT ? OFFSET ?",
        (*params, size, (page - 1) * size),
    ).fetchall()
    counts = {r["status"]: r["n"] for r in conn.execute(
        "SELECT status, COUNT(*) AS n FROM work_items WHERE project_id = ? GROUP BY status",
        (principal.project_id,)
    ).fetchall()}
    return _ok({
        "items": [work_item_row(conn, r) for r in rows],
        "counts": counts,
        "statuses": ITEM_STATUS_LABELS,
        **page_meta(total, page, size),
    })


@router.post("/api/projects/{project_key}/work-items")
def create_work_item(project_key: str, payload: dict, request: Request,
                     principal: Submitter = Depends(current_submitter),
                     conn: sqlite3.Connection = Depends(get_db)):
    """需求/BUG 仅限有效项目成员且具备功能角色（含提交者）；非成员一律拒绝。"""
    if principal.is_agent:
        raise ApiError("AGENT_CREDENTIAL_NOT_ALLOWED", "Agent 请使用命令通道提交", 403,
                       {"use": ["C1–C20", "/commands/*", "/mcp"]})
    if not principal.member:
        raise ApiError("NOT_MEMBER_OF_PROJECT", "只有项目成员可以提交需求/BUG", 403,
                       {"project_key": project_key})
    if not has_functional_role(principal.roles):
        raise ApiError(
            "FORBIDDEN",
            "项目成员无功能角色，仅可查看；如需提交需求/BUG，请联系项目负责人分配功能角色（含提交者）",
            403,
            {"required_role": "功能角色（含提交者）"},
        )
    source = "MEMBER"
    identity = submit_identity(principal, entry_channel(request, principal))
    item = pools.create_work_item(conn, principal.project, principal, payload, source=source,
                                  submitter_account_id=principal.account_id, identity=identity)
    image_service.attach_content_attachments(
        conn, principal.project_id, "work_item", item["item_no"],
        [str(payload.get("description") or ""), str(payload.get("acceptance") or "")],
        actor_member_id=principal.member_id,
        explicit_ids=payload.get("attachment_ids"),
    )
    return _ok(work_item_row(conn, get_work_item(conn, principal.project_id, item["item_no"])))


@router.get("/api/work-items/{item_no}")
def work_item_detail(item_no: str, principal: Principal = Depends(current_principal),
                     conn: sqlite3.Connection = Depends(get_db)):
    item = get_work_item(conn, principal.project_id, item_no)
    _check_object_project(principal, item["project_id"])
    data = work_item_row(conn, item)
    data["locked"] = item["status"] in ("DONE", "CLOSED")
    data["can_edit"] = (not data["locked"]) and version_service.can_edit(
        conn, principal, version_service.TARGET_WORK_ITEM, item)
    return _ok(data)


def _assert_can_edit(conn: sqlite3.Connection, principal: Principal, target_type: str, row: sqlite3.Row) -> None:
    if not version_service.can_edit(conn, principal, target_type, row):
        raise ApiError("FORBIDDEN", "只能修改自己创建的内容；管理角色可修改本项目全部内容", 403,
                       {"required": "创建人或需求管理员/项目负责人"})


@router.patch("/api/work-items/{item_no}")
def update_work_item(item_no: str, payload: dict,
                     principal: Principal = Depends(current_principal),
                     conn: sqlite3.Connection = Depends(get_db)):
    item = get_work_item(conn, principal.project_id, item_no)
    _check_object_project(principal, item["project_id"])
    _assert_can_edit(conn, principal, version_service.TARGET_WORK_ITEM, item)
    item, version_no, changed = version_service.apply_update(
        conn, principal, version_service.TARGET_WORK_ITEM, item, payload)
    image_service.attach_content_attachments(
        conn, principal.project_id, "work_item", item["item_no"],
        [item["description"] or "", item["acceptance"] or ""],
        actor_member_id=principal.member_id,
        explicit_ids=payload.get("attachment_ids"),
    )
    data = work_item_row(conn, item)
    data["version_no"] = version_no
    data["changed_fields"] = changed
    return _ok(data)


@router.get("/api/work-items/{item_no}/versions")
def work_item_versions(item_no: str, principal: Principal = Depends(current_principal),
                       conn: sqlite3.Connection = Depends(get_db)):
    item = get_work_item(conn, principal.project_id, item_no)
    return _ok(version_service.list_versions(conn, item["project_id"], version_service.TARGET_WORK_ITEM, item_no))


@router.post("/api/work-items/{item_no}/versions/{version_no}/restore")
def restore_work_item(item_no: str, version_no: int, principal: Principal = Depends(current_principal),
                      conn: sqlite3.Connection = Depends(get_db)):
    item = get_work_item(conn, principal.project_id, item_no)
    _assert_can_edit(conn, principal, version_service.TARGET_WORK_ITEM, item)
    item, new_no, changed = version_service.restore_version(
        conn, principal, version_service.TARGET_WORK_ITEM, item, version_no)
    conn.commit()
    data = work_item_row(conn, item)
    data["version_no"] = new_no
    data["changed_fields"] = changed
    return _ok(data)


@router.patch("/api/feedback/{feedback_no}")
def update_feedback(feedback_no: str, payload: dict,
                    principal: Principal = Depends(current_principal),
                    conn: sqlite3.Connection = Depends(get_db)):
    feedback = get_feedback(conn, principal.project_id, feedback_no)
    _check_object_project(principal, feedback["project_id"])
    _assert_can_edit(conn, principal, version_service.TARGET_FEEDBACK, feedback)
    feedback, version_no, changed = version_service.apply_update(
        conn, principal, version_service.TARGET_FEEDBACK, feedback, payload)
    image_service.attach_content_attachments(
        conn, principal.project_id, "feedback", feedback["feedback_no"],
        [feedback["description"] or ""],
        actor_member_id=principal.member_id,
        explicit_ids=payload.get("attachment_ids"),
    )
    data = feedback_row(conn, feedback)
    data["version_no"] = version_no
    data["changed_fields"] = changed
    return _ok(data)


@router.get("/api/feedback/{feedback_no}/versions")
def feedback_versions(feedback_no: str, principal: Principal = Depends(current_principal),
                      conn: sqlite3.Connection = Depends(get_db)):
    feedback = get_feedback(conn, principal.project_id, feedback_no)
    return _ok(version_service.list_versions(
        conn, feedback["project_id"], version_service.TARGET_FEEDBACK, feedback_no))


@router.post("/api/feedback/{feedback_no}/versions/{version_no}/restore")
def restore_feedback(feedback_no: str, version_no: int, principal: Principal = Depends(current_principal),
                     conn: sqlite3.Connection = Depends(get_db)):
    feedback = get_feedback(conn, principal.project_id, feedback_no)
    _assert_can_edit(conn, principal, version_service.TARGET_FEEDBACK, feedback)
    feedback, new_no, changed = version_service.restore_version(
        conn, principal, version_service.TARGET_FEEDBACK, feedback, version_no)
    conn.commit()
    data = feedback_row(conn, feedback)
    data["version_no"] = new_no
    data["changed_fields"] = changed
    return _ok(data)


@router.post("/api/work-items/{item_no}/evaluate")
def evaluate_work_item(item_no: str, payload: dict,
                       principal: Principal = Depends(current_principal),
                       conn: sqlite3.Connection = Depends(get_db)):
    if not can_evaluate(principal):
        raise ApiError("FORBIDDEN", "项目成员无功能角色，不能评估", 403)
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


@router.post("/api/work-items/{item_no}/reopen")
def reopen_work_item(item_no: str, principal: Principal = Depends(current_principal),
                     conn: sqlite3.Connection = Depends(get_db)):
    """重开已关闭条目：仅需求管理员/项目负责人，写入项目审计。"""
    require_role(principal, ROLE_REQUIREMENT_ADMIN, ROLE_ADMIN)
    item = get_work_item(conn, principal.project_id, item_no)
    _check_object_project(principal, item["project_id"])
    item = pools.reopen_work_item(conn, principal, item)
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
        "roles": ["project_admin", "requirement_admin", "reviewer", "executor", "contributor"],
    })
