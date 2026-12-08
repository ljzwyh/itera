"""项目记忆与项目进度概览的页面接口。"""

from __future__ import annotations

import sqlite3

from fastapi import APIRouter, Depends

from ..auth import (
    Principal,
    can_manage_project,
    current_principal,
    require_human,
    require_write_access,
    require_project,
)
from ..common import ApiError
from ..database import get_db
from ..services import memory

router = APIRouter()


def _ok(data):
    return {"ok": True, "data": data}


@router.get("/api/projects/{project_key}/memories")
def list_memories(project_key: str, kind: str | None = None, status: str | None = None,
                  page: int = 1, page_size: int = 20,
                  principal: Principal = Depends(current_principal),
                  conn: sqlite3.Connection = Depends(get_db)):
    require_project(principal, project_key)
    return _ok(memory.list_memories(conn, principal.project_id, kind, status, page, page_size))


@router.post("/api/projects/{project_key}/memories")
def create_memory(project_key: str, payload: dict,
                  principal: Principal = Depends(current_principal),
                  conn: sqlite3.Connection = Depends(get_db)):
    require_project(principal, project_key)
    require_human(principal)
    require_write_access(principal)
    return _ok(memory.propose(conn, principal, payload))


@router.post("/api/memories/{memory_no}/confirm")
def confirm_memory(memory_no: str, principal: Principal = Depends(current_principal),
                   conn: sqlite3.Connection = Depends(get_db)):
    require_human(principal)
    row = memory.get_memory(conn, principal.project_id, memory_no)
    # 约束与规则的确认权属于提案 Agent 的所属自然人；项目负责人可确认全部。
    if not can_manage_project(principal) and row["author_owner_member_id"] != principal.member_id:
        raise ApiError("FORBIDDEN", "只有项目负责人或该记忆提案的所属自然人本人可以确认", 403,
                       {"required_role": "项目管理员或提案所属自然人"})
    return _ok(memory.confirm(conn, principal, row))


@router.post("/api/memories/{memory_no}/reject")
def reject_memory(memory_no: str, payload: dict | None = None,
                  principal: Principal = Depends(current_principal),
                  conn: sqlite3.Connection = Depends(get_db)):
    require_human(principal)
    row = memory.get_memory(conn, principal.project_id, memory_no)
    if not can_manage_project(principal) and row["author_owner_member_id"] != principal.member_id:
        raise ApiError("FORBIDDEN", "只有项目负责人或该记忆提案的所属自然人本人可以驳回", 403,
                       {"required_role": "项目管理员或提案所属自然人"})
    return _ok(memory.reject(conn, principal, row, str((payload or {}).get("reason") or "")))


@router.get("/api/projects/{project_key}/intro")
def get_project_intro(project_key: str, principal: Principal = Depends(current_principal),
                      conn: sqlite3.Connection = Depends(get_db)):
    """项目介绍：任何项目成员可读；返回生效版本与历史版本。"""
    require_project(principal, project_key)
    return _ok(memory.intro_payload(conn, principal.project_id))


@router.put("/api/projects/{project_key}/intro")
def update_project_intro(project_key: str, payload: dict,
                         principal: Principal = Depends(current_principal),
                         conn: sqlite3.Connection = Depends(get_db)):
    """编辑项目介绍：负责人或需求管理员本人操作；历史版本与审计自动保留。"""
    require_project(principal, project_key)
    require_human(principal)
    result = memory.set_project_intro(conn, principal, payload.get("content"), payload.get("note"))
    return _ok({**result, "history": memory.intro_payload(conn, principal.project_id)["history"]})


@router.get("/api/projects/{project_key}/progress-overview")
def get_progress_overview(project_key: str, principal: Principal = Depends(current_principal),
                          conn: sqlite3.Connection = Depends(get_db)):
    require_project(principal, project_key)
    return _ok(memory.overview_payload(conn, principal.project_id))


@router.put("/api/projects/{project_key}/progress-overview")
def update_progress_overview(project_key: str, payload: dict,
                             principal: Principal = Depends(current_principal),
                             conn: sqlite3.Connection = Depends(get_db)):
    require_project(principal, project_key)
    require_human(principal)
    return _ok(memory.update_overview(conn, principal, payload))
