"""系统管理接口：统一账号、组织架构、子管理员与存量迁移报告。

这些接口只处理系统级人事与项目分配权，不涉及任何项目内角色与内容。
"""

from __future__ import annotations

import re
import sqlite3

from fastapi import APIRouter, Depends

from ..auth import (
    SystemPrincipal,
    current_system_principal,
    hash_password,
    require_super_admin,
)
from ..common import PAGE_SIZE_DEFAULT, ApiError, load_json, page_meta, page_params, utcnow
from ..database import get_db
from ..presenters import iteration_row
from ..services import iterations as iterations_service
from ..store import get_iteration
from ..services.projects_admin import (
    change_owner,
    create_project,
    delete_archived_project,
    dispatch_members,
    get_project_by_key,
    project_members,
    project_summary,
    remove_member,
    set_project_status,
)
from ..services.system import (
    account_deletion_impact,
    delete_account,
    latest_migration_report,
    run_account_model_migration,
    system_audit,
)

router = APIRouter()

USERNAME_PATTERN = re.compile(r"^[A-Za-z0-9_.-]{2,32}$")
SYSTEM_ROLE_LABELS = {"super_admin": "超级管理员", "sub_admin": "子管理员"}


def _ok(data):
    return {"ok": True, "data": data}


def _memberships(conn: sqlite3.Connection, account_id: int) -> list[dict]:
    rows = conn.execute(
        "SELECT m.*, p.project_key, p.name AS project_name FROM members m "
        "JOIN projects p ON p.id = m.project_id "
        "WHERE m.account_id = ? AND m.kind = 'human' AND m.removed_at IS NULL ORDER BY m.id",
        (account_id,),
    ).fetchall()
    return [
        {
            "project_key": r["project_key"],
            "project_name": r["project_name"],
            "member_id": int(r["id"]),
            "roles": load_json(r["roles"], []),
            "active": bool(r["active"]),
        }
        for r in rows
    ]


def _account_dict(conn: sqlite3.Connection, row: sqlite3.Row) -> dict:
    org_name = None
    if row["org_unit_id"]:
        org = conn.execute("SELECT name FROM org_units WHERE id = ?", (row["org_unit_id"],)).fetchone()
        org_name = org["name"] if org else None
    return {
        "account_id": int(row["id"]),
        "username": row["username"],
        "display_name": row["display_name"],
        "system_role": row["system_role"],
        "system_role_label": SYSTEM_ROLE_LABELS.get(row["system_role"], "普通账号"),
        "org_unit_id": int(row["org_unit_id"]) if row["org_unit_id"] else None,
        "org_unit_name": org_name,
        "active": bool(row["active"]),
        "created_at": row["created_at"],
        "memberships": _memberships(conn, int(row["id"])),
    }


def _get_account(conn: sqlite3.Connection, account_id: int) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM accounts WHERE id = ?", (account_id,)).fetchone()
    if not row:
        raise ApiError("ACCOUNT_NOT_FOUND", "账号不存在", 404)
    return row


def _validate_username(username: str) -> None:
    if not USERNAME_PATTERN.match(username):
        raise ApiError("INVALID_USERNAME", "账号需为 2-32 位字母、数字、下划线、点或连字符", 400)


def _validate_password(password: str) -> None:
    if len(password) < 6:
        raise ApiError("INVALID_PASSWORD", "密码至少 6 位", 400)


def _validate_org(conn: sqlite3.Connection, org_unit_id: int | None) -> None:
    if org_unit_id in (None, ""):
        return
    if not conn.execute("SELECT 1 FROM org_units WHERE id = ?", (org_unit_id,)).fetchone():
        raise ApiError("ORG_UNIT_NOT_FOUND", "组织节点不存在", 404)


def _ensure_can_manage(actor: SystemPrincipal, target: sqlite3.Row) -> None:
    """超管账号受保护；子管理员可编辑任意非超管账号的资料（删除、系统角色与敏感操作另行校验）。"""
    if target["system_role"] == "super_admin":
        raise ApiError("ACCOUNT_PROTECTED", "超管账号受保护，不能在此修改", 403)


def _ensure_can_manage_sensitive(principal: SystemPrincipal, target: sqlite3.Row) -> None:
    """重置密码与账号级启停：同级子管理员之间不可操作，仅超管可执行。"""
    if principal.system_role != "super_admin" and target["system_role"] == "sub_admin":
        raise ApiError("ACCOUNT_PROTECTED", "子管理员不能重置密码或停用/启用其他子管理员", 403)


# ============================== 账号 ==============================

@router.get("/api/system/accounts")
def list_accounts(q: str | None = None, org_unit_id: int | None = None, role: str | None = None,
                  page: int | None = None, page_size: int | None = None,
                  principal: SystemPrincipal = Depends(current_system_principal),
                  conn: sqlite3.Connection = Depends(get_db)):
    clauses: list[str] = []
    params: list = []
    if q:
        clauses.append("(username LIKE ? OR display_name LIKE ?)")
        term = f"%{q.strip()}%"
        params.extend([term, term])
    if org_unit_id:
        clauses.append("org_unit_id = ?")
        params.append(org_unit_id)
    if role == "admin":
        clauses.append("system_role IS NOT NULL")
    elif role == "super_admin":
        clauses.append("system_role = 'super_admin'")
    elif role == "sub_admin":
        clauses.append("system_role = 'sub_admin'")
    elif role == "normal":
        clauses.append("system_role IS NULL")
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    order = "ORDER BY system_role IS NULL, system_role, id"
    # 不带分页参数时返回全量，供项目管理里的派遣、改派负责人等选择器复用。
    if page is None and page_size is None:
        rows = conn.execute(f"SELECT * FROM accounts {where} {order}", params).fetchall()
        return _ok([_account_dict(conn, r) for r in rows])
    page, size = page_params(page, page_size)
    total = int(conn.execute(f"SELECT COUNT(*) FROM accounts {where}", params).fetchone()[0])
    rows = conn.execute(
        f"SELECT * FROM accounts {where} {order} LIMIT ? OFFSET ?",
        (*params, size, (page - 1) * size),
    ).fetchall()
    return _ok({"items": [_account_dict(conn, r) for r in rows], **page_meta(total, page, size)})


@router.post("/api/system/accounts")
def create_account(payload: dict, principal: SystemPrincipal = Depends(current_system_principal),
                   conn: sqlite3.Connection = Depends(get_db)):
    username = str(payload.get("username") or "").strip()
    password = str(payload.get("password") or "")
    display_name = str(payload.get("display_name") or username).strip()
    system_role = payload.get("system_role") or None
    org_unit_id = payload.get("org_unit_id") or None
    _validate_username(username)
    _validate_password(password)
    if system_role == "super_admin":
        raise ApiError("SYSTEM_ROLE_NOT_ALLOWED", "系统内只能有一个超级管理员，不能新建", 403)
    if system_role not in (None, "sub_admin"):
        raise ApiError("INVALID_SYSTEM_ROLE", "系统角色只能选择子管理员", 400)
    if system_role == "sub_admin":
        require_super_admin(principal)
    _validate_org(conn, org_unit_id)
    if conn.execute("SELECT 1 FROM accounts WHERE username = ?", (username,)).fetchone():
        raise ApiError("ACCOUNT_EXISTS", "账号已存在", 409, {"username": username})

    now = utcnow()
    cur = conn.execute(
        "INSERT INTO accounts(username, password_hash, display_name, system_role, org_unit_id, active, created_at) "
        "VALUES(?,?,?,?,?,1,?)",
        (username, hash_password(password), display_name, system_role, org_unit_id, now),
    )
    account_id = int(cur.lastrowid)
    system_audit(conn, principal.account_id, "account_create", "account", str(account_id), None,
                 {"username": username, "system_role": system_role, "org_unit_id": org_unit_id})
    conn.commit()
    return _ok(_account_dict(conn, _get_account(conn, account_id)))


@router.put("/api/system/accounts/{account_id}")
def update_account(account_id: int, payload: dict,
                   principal: SystemPrincipal = Depends(current_system_principal),
                   conn: sqlite3.Connection = Depends(get_db)):
    target = _get_account(conn, account_id)
    _ensure_can_manage(principal, target)
    before = _account_dict(conn, target)

    display_name = payload.get("display_name", target["display_name"])
    display_name = str(display_name or "").strip()
    if not display_name:
        raise ApiError("MISSING_FIELDS", "显示名不能为空", 400)
    org_unit_id = payload.get("org_unit_id", target["org_unit_id"])
    _validate_org(conn, org_unit_id)

    system_role = target["system_role"]
    if "system_role" in payload:
        requested = payload.get("system_role") or None
        if requested == "super_admin":
            raise ApiError("SYSTEM_ROLE_NOT_ALLOWED", "不能把账号设为超级管理员", 403)
        if requested not in (None, "sub_admin"):
            raise ApiError("INVALID_SYSTEM_ROLE", "系统角色只能选择子管理员", 400)
        if requested != target["system_role"]:
            # 分配或移除子管理员身份仅超管可操作。
            require_super_admin(principal)
        system_role = requested

    if target["active"] and payload.get("active") is False:
        raise ApiError("USE_TOGGLE_ENDPOINT", "停用账号请使用启停接口", 400)

    conn.execute(
        "UPDATE accounts SET display_name = ?, org_unit_id = ?, system_role = ? WHERE id = ?",
        (display_name, org_unit_id, system_role, account_id),
    )
    after = _account_dict(conn, _get_account(conn, account_id))
    system_audit(conn, principal.account_id, "account_update", "account", str(account_id), before, after)
    conn.commit()
    return _ok(after)


@router.post("/api/system/accounts/{account_id}/reset-password")
def reset_password(account_id: int, payload: dict,
                   principal: SystemPrincipal = Depends(current_system_principal),
                   conn: sqlite3.Connection = Depends(get_db)):
    target = _get_account(conn, account_id)
    if target["system_role"] == "super_admin":
        # 超管账号受保护：只允许超管本人修改自己的密码，子管理员不可触碰。
        if principal.account_id != int(target["id"]):
            raise ApiError("ACCOUNT_PROTECTED", "超管账号受保护，仅本人可修改自己的密码", 403)
    else:
        _ensure_can_manage_sensitive(principal, target)
    password = str(payload.get("password") or "")
    _validate_password(password)
    conn.execute(
        "UPDATE accounts SET password_hash = ?, failed_password_attempts = 0, password_locked_until = NULL "
        "WHERE id = ?",
        (hash_password(password), account_id),
    )
    conn.execute("DELETE FROM sessions WHERE account_id = ?", (account_id,))
    system_audit(conn, principal.account_id, "account_password_reset", "account", str(account_id),
                 None, {"username": target["username"]})
    conn.commit()
    return _ok({"account_id": account_id, "reset": True})


@router.post("/api/system/accounts/{account_id}/toggle")
def toggle_account(account_id: int, principal: SystemPrincipal = Depends(current_system_principal),
                   conn: sqlite3.Connection = Depends(get_db)):
    # 账号级停用/启用：超管可操作任意非超管账号；子管理员仅能操作普通账号。
    target = _get_account(conn, account_id)
    _ensure_can_manage(principal, target)
    _ensure_can_manage_sensitive(principal, target)
    if account_id == principal.account_id:
        raise ApiError("CANNOT_DISABLE_SELF", "不能停用自己的账号", 400)
    new_value = 0 if target["active"] else 1
    conn.execute("UPDATE accounts SET active = ? WHERE id = ?", (new_value, account_id))
    if not new_value:
        conn.execute("DELETE FROM sessions WHERE account_id = ?", (account_id,))
    system_audit(conn, principal.account_id, "account_toggle", "account", str(account_id),
                 {"active": bool(target["active"])},
                 {"username": target["username"], "active": bool(new_value)})
    conn.commit()
    return _ok(_account_dict(conn, _get_account(conn, account_id)))


@router.get("/api/system/accounts/{account_id}/deletion-impact")
def account_delete_impact(account_id: int, principal: SystemPrincipal = Depends(current_system_principal),
                          conn: sqlite3.Connection = Depends(get_db)):
    """删除确认弹窗的数据来源：成员关系、名下 Agent、需接管项目与正在执行的迭代。"""
    require_super_admin(principal)
    return _ok(account_deletion_impact(conn, account_id))


@router.delete("/api/system/accounts/{account_id}")
def delete_account_endpoint(account_id: int, principal: SystemPrincipal = Depends(current_system_principal),
                            conn: sqlite3.Connection = Depends(get_db)):
    """彻底删除账号（不可恢复）：成员关系与名下 Agent 一并失效，负责人项目由超管接管。"""
    require_super_admin(principal)
    result = delete_account(conn, principal.account_id, account_id)
    conn.commit()
    return _ok(result)


# ============================== 组织架构 ==============================

def _org_rows(conn: sqlite3.Connection) -> list[dict]:
    rows = conn.execute("SELECT * FROM org_units ORDER BY parent_id IS NOT NULL, parent_id, id").fetchall()
    counts = {
        int(r["org_unit_id"]): int(r["n"])
        for r in conn.execute(
            "SELECT org_unit_id, COUNT(*) AS n FROM accounts WHERE org_unit_id IS NOT NULL GROUP BY org_unit_id"
        )
    }
    return [
        {
            "org_unit_id": int(r["id"]),
            "name": r["name"],
            "parent_id": int(r["parent_id"]) if r["parent_id"] else None,
            "account_count": counts.get(int(r["id"]), 0),
            "created_at": r["created_at"],
        }
        for r in rows
    ]


def _org_name_taken(conn: sqlite3.Connection, name: str, parent_id: int | None,
                    exclude_id: int | None = None) -> bool:
    if parent_id is None:
        sql = "SELECT 1 FROM org_units WHERE parent_id IS NULL AND name = ?"
        params: list = [name]
    else:
        sql = "SELECT 1 FROM org_units WHERE parent_id = ? AND name = ?"
        params = [parent_id, name]
    if exclude_id is not None:
        sql += " AND id <> ?"
        params.append(exclude_id)
    return bool(conn.execute(f"{sql} LIMIT 1", params).fetchone())


@router.get("/api/system/org-units")
def list_org_units(principal: SystemPrincipal = Depends(current_system_principal),
                   conn: sqlite3.Connection = Depends(get_db)):
    return _ok(_org_rows(conn))


@router.post("/api/system/org-units")
def create_org_unit(payload: dict, principal: SystemPrincipal = Depends(current_system_principal),
                    conn: sqlite3.Connection = Depends(get_db)):
    name = str(payload.get("name") or "").strip()
    parent_id = payload.get("parent_id") or None
    if not name:
        raise ApiError("MISSING_FIELDS", "组织名称必填", 400)
    if len(name) > 40:
        raise ApiError("INVALID_ORG_NAME", "组织名称不得超过 40 字", 400)
    if parent_id is not None and not conn.execute("SELECT 1 FROM org_units WHERE id = ?", (parent_id,)).fetchone():
        raise ApiError("ORG_UNIT_NOT_FOUND", "上级组织不存在", 404)
    if _org_name_taken(conn, name, parent_id):
        raise ApiError("ORG_NAME_TAKEN", "同级下已存在同名组织", 409)
    cur = conn.execute(
        "INSERT INTO org_units(name, parent_id, created_at) VALUES(?,?,?)",
        (name, parent_id, utcnow()),
    )
    org_id = int(cur.lastrowid)
    system_audit(conn, principal.account_id, "org_unit_create", "org_unit", str(org_id), None,
                 {"name": name, "parent_id": parent_id})
    conn.commit()
    return _ok(next(r for r in _org_rows(conn) if r["org_unit_id"] == org_id))


@router.put("/api/system/org-units/{org_unit_id}")
def update_org_unit(org_unit_id: int, payload: dict,
                    principal: SystemPrincipal = Depends(current_system_principal),
                    conn: sqlite3.Connection = Depends(get_db)):
    row = conn.execute("SELECT * FROM org_units WHERE id = ?", (org_unit_id,)).fetchone()
    if not row:
        raise ApiError("ORG_UNIT_NOT_FOUND", "组织不存在", 404)
    name = str(payload.get("name", row["name"]) or "").strip()
    parent_id = payload.get("parent_id", row["parent_id"]) or None
    if not name:
        raise ApiError("MISSING_FIELDS", "组织名称必填", 400)
    if parent_id is not None:
        if parent_id == org_unit_id:
            raise ApiError("ORG_CYCLE", "组织不能挂在自己下面", 400)
        if not conn.execute("SELECT 1 FROM org_units WHERE id = ?", (parent_id,)).fetchone():
            raise ApiError("ORG_UNIT_NOT_FOUND", "上级组织不存在", 404)
        # 逐级向上检查，避免把父节点挂到自己的子孙下面形成环。
        cursor = parent_id
        seen: set[int] = set()
        while cursor is not None:
            if cursor == org_unit_id:
                raise ApiError("ORG_CYCLE", "不能把组织挂到自己的下级", 400)
            if cursor in seen:
                break
            seen.add(cursor)
            parent = conn.execute("SELECT parent_id FROM org_units WHERE id = ?", (cursor,)).fetchone()
            cursor = parent["parent_id"] if parent else None
    if _org_name_taken(conn, name, parent_id, exclude_id=org_unit_id):
        raise ApiError("ORG_NAME_TAKEN", "同级下已存在同名组织", 409)

    before = {"name": row["name"], "parent_id": int(row["parent_id"]) if row["parent_id"] else None}
    conn.execute("UPDATE org_units SET name = ?, parent_id = ? WHERE id = ?", (name, parent_id, org_unit_id))
    after = {"name": name, "parent_id": parent_id}
    system_audit(conn, principal.account_id, "org_unit_update", "org_unit", str(org_unit_id), before, after)
    conn.commit()
    return _ok(next(r for r in _org_rows(conn) if r["org_unit_id"] == org_unit_id))


@router.delete("/api/system/org-units/{org_unit_id}")
def delete_org_unit(org_unit_id: int, principal: SystemPrincipal = Depends(current_system_principal),
                    conn: sqlite3.Connection = Depends(get_db)):
    row = conn.execute("SELECT * FROM org_units WHERE id = ?", (org_unit_id,)).fetchone()
    if not row:
        raise ApiError("ORG_UNIT_NOT_FOUND", "组织不存在", 404)
    if conn.execute("SELECT 1 FROM org_units WHERE parent_id = ? LIMIT 1", (org_unit_id,)).fetchone():
        raise ApiError("ORG_HAS_CHILDREN", "组织下还有子节点，请先移除或调整子节点", 409)
    if conn.execute("SELECT 1 FROM accounts WHERE org_unit_id = ? LIMIT 1", (org_unit_id,)).fetchone():
        raise ApiError("ORG_HAS_ACCOUNTS", "组织下还有账号，请先迁移或解绑账号", 409)
    conn.execute("DELETE FROM org_units WHERE id = ?", (org_unit_id,))
    system_audit(conn, principal.account_id, "org_unit_delete", "org_unit", str(org_unit_id),
                 {"name": row["name"], "parent_id": int(row["parent_id"]) if row["parent_id"] else None}, None)
    conn.commit()
    return _ok({"org_unit_id": org_unit_id, "deleted": True})


# ============================== 项目分配 ==============================

@router.get("/api/system/projects")
def list_all_projects(page: int = 1, page_size: int = PAGE_SIZE_DEFAULT,
                      principal: SystemPrincipal = Depends(current_system_principal),
                      conn: sqlite3.Connection = Depends(get_db)):
    page, size = page_params(page, page_size)
    total = int(conn.execute("SELECT COUNT(*) FROM projects").fetchone()[0])
    rows = conn.execute(
        "SELECT * FROM projects ORDER BY status, id LIMIT ? OFFSET ?",
        (size, (page - 1) * size),
    ).fetchall()
    return _ok({"items": [project_summary(conn, r) for r in rows], **page_meta(total, page, size)})


@router.post("/api/system/projects")
def create_project_endpoint(payload: dict,
                            principal: SystemPrincipal = Depends(current_system_principal),
                            conn: sqlite3.Connection = Depends(get_db)):
    result = create_project(conn, principal.account_id, payload)
    conn.commit()
    return _ok(result)


@router.get("/api/system/projects/{project_key}/members")
def list_project_members(project_key: str,
                         principal: SystemPrincipal = Depends(current_system_principal),
                         conn: sqlite3.Connection = Depends(get_db)):
    project = get_project_by_key(conn, project_key)
    return _ok({"project": project_summary(conn, project), "members": project_members(conn, int(project["id"]))})


@router.post("/api/system/projects/{project_key}/members/dispatch")
def dispatch_project_members(project_key: str, payload: dict,
                             principal: SystemPrincipal = Depends(current_system_principal),
                             conn: sqlite3.Connection = Depends(get_db)):
    # 项目成员的派遣由系统管理员（超管或子管理员）执行，项目负责人无此权限。
    project = get_project_by_key(conn, project_key)
    account_ids = payload.get("account_ids") or []
    if not isinstance(account_ids, list):
        raise ApiError("INVALID_FIELD", "account_ids 需为账号 ID 列表", 400)
    members = dispatch_members(conn, principal.account_id, project, account_ids)
    conn.commit()
    return _ok({"project_key": project_key, "members": members})


@router.delete("/api/system/projects/{project_key}/members/{member_id}")
def remove_project_member(project_key: str, member_id: int,
                          principal: SystemPrincipal = Depends(current_system_principal),
                          conn: sqlite3.Connection = Depends(get_db)):
    # 移出项目由系统管理员（超管或子管理员）执行；移出后项目负责人对其不能再做任何操作。
    project = get_project_by_key(conn, project_key)
    member = remove_member(conn, principal.account_id, project, member_id)
    conn.commit()
    return _ok({"project_key": project_key, "member": member})


@router.put("/api/system/projects/{project_key}/owner")
def change_project_owner(project_key: str, payload: dict,
                         principal: SystemPrincipal = Depends(current_system_principal),
                         conn: sqlite3.Connection = Depends(get_db)):
    project = get_project_by_key(conn, project_key)
    account_id = payload.get("account_id")
    if not account_id:
        raise ApiError("OWNER_REQUIRED", "请选择新的项目负责人", 400)
    members = change_owner(conn, principal.account_id, project, int(account_id))
    conn.commit()
    return _ok({"project_key": project_key, "members": members})


@router.post("/api/system/projects/{project_key}/archive")
def archive_project_endpoint(project_key: str,
                             principal: SystemPrincipal = Depends(current_system_principal),
                             conn: sqlite3.Connection = Depends(get_db)):
    project = get_project_by_key(conn, project_key)
    result = set_project_status(conn, principal.account_id, project, True)
    conn.commit()
    return _ok(result)


@router.post("/api/system/projects/{project_key}/restore")
def restore_project_endpoint(project_key: str,
                             principal: SystemPrincipal = Depends(current_system_principal),
                             conn: sqlite3.Connection = Depends(get_db)):
    project = get_project_by_key(conn, project_key)
    result = set_project_status(conn, principal.account_id, project, False)
    conn.commit()
    return _ok(result)


@router.delete("/api/system/projects/{project_key}")
def delete_project_endpoint(project_key: str,
                            principal: SystemPrincipal = Depends(current_system_principal),
                            conn: sqlite3.Connection = Depends(get_db)):
    """彻底删除已归档项目（不可恢复）：项目内全部数据与图片文件一并清除。"""
    require_super_admin(principal)
    project = get_project_by_key(conn, project_key)
    result = delete_archived_project(conn, principal.account_id, project)
    conn.commit()
    return _ok(result)


@router.get("/api/system/executor-missing")
def executor_missing_iterations(page: int = 1, page_size: int = PAGE_SIZE_DEFAULT,
                                principal: SystemPrincipal = Depends(current_system_principal),
                                conn: sqlite3.Connection = Depends(get_db)):
    """全系统执行主理缺失的迭代列表，供系统管理员指派新主理或中止。"""
    items = iterations_service.missing_executor_iterations(conn)
    page, size = page_params(page, page_size)
    total = len(items)
    return _ok({"items": items[(page - 1) * size:page * size], **page_meta(total, page, size)})


@router.get("/api/system/projects/{project_key}/executor-candidates")
def executor_candidates(project_key: str, principal: SystemPrincipal = Depends(current_system_principal),
                        conn: sqlite3.Connection = Depends(get_db)):
    project = get_project_by_key(conn, project_key)
    return _ok(iterations_service.executor_candidates(conn, int(project["id"])))


@router.post("/api/system/iterations/reassign-executor")
def reassign_executor(payload: dict, principal: SystemPrincipal = Depends(current_system_principal),
                      conn: sqlite3.Connection = Depends(get_db)):
    """系统管理员为执行主理缺失的迭代指派本项目内具备执行权限的 Agent。"""
    project_key = str(payload.get("project_key") or "")
    iteration_no = str(payload.get("iteration_no") or "")
    member_id = int(payload.get("member_id") or 0)
    project = get_project_by_key(conn, project_key)
    iteration = get_iteration(conn, int(project["id"]), iteration_no)
    row = iterations_service.reassign_missing_executor(conn, principal.account_id, iteration, member_id)
    conn.commit()
    return _ok(iteration_row(row))


@router.post("/api/system/iterations/abort")
def abort_missing_executor_iteration(payload: dict,
                                     principal: SystemPrincipal = Depends(current_system_principal),
                                     conn: sqlite3.Connection = Depends(get_db)):
    """系统管理员中止执行主理缺失的迭代，释放项目的同时执行名额。"""
    project_key = str(payload.get("project_key") or "")
    iteration_no = str(payload.get("iteration_no") or "")
    project = get_project_by_key(conn, project_key)
    iteration = get_iteration(conn, int(project["id"]), iteration_no)
    row = iterations_service.system_abort_iteration(
        conn, principal.account_id, iteration, str(payload.get("reason") or ""))
    conn.commit()
    return _ok(iteration_row(row))


# ============================== 迁移报告与审计 ==============================

@router.get("/api/system/migrations/account-model")
def migration_report(principal: SystemPrincipal = Depends(current_system_principal),
                     conn: sqlite3.Connection = Depends(get_db)):
    return _ok(latest_migration_report(conn))


@router.post("/api/system/migrations/account-model/run")
def rerun_migration(principal: SystemPrincipal = Depends(current_system_principal),
                    conn: sqlite3.Connection = Depends(get_db)):
    report = run_account_model_migration(conn)
    system_audit(conn, principal.account_id, "migration_run", "migration", str(report["id"]),
                 None, {"status": report["status"]})
    conn.commit()
    return _ok(report)


@router.get("/api/system/audit")
def system_audit_list(page: int = 1, page_size: int = 20, start: str | None = None,
                      end: str | None = None,
                      principal: SystemPrincipal = Depends(current_system_principal),
                      conn: sqlite3.Connection = Depends(get_db)):
    page = max(1, page)
    page_size = min(max(1, page_size), 100)
    clauses: list[str] = []
    params: list = []
    if start:
        clauses.append("l.created_at >= ?")
        params.append(start)
    if end:
        clauses.append("l.created_at <= ?")
        params.append(end)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    total = int(conn.execute(
        f"SELECT COUNT(*) FROM system_audit_logs l {where}", params).fetchone()[0])
    rows = conn.execute(
        f"SELECT l.*, a.id AS actor_account_exists, a.username AS actor_username, "
        f"a.display_name AS actor_display_name "
        f"FROM system_audit_logs l LEFT JOIN accounts a ON a.id = l.actor_account_id "
        f"{where} ORDER BY l.id DESC LIMIT ? OFFSET ?",
        (*params, page_size, (page - 1) * page_size),
    ).fetchall()
    items = []
    for r in rows:
        snapshot = r["actor_name"] or r["actor_display_name"]
        deleted = bool(r["actor_name"]) and not r["actor_account_exists"]
        items.append({
            "id": int(r["id"]),
            "actor_username": r["actor_username"],
            "actor_name": f"{snapshot}（已删除）" if deleted and snapshot else snapshot,
            "actor_deleted": deleted,
            "action": r["action"],
            "object_type": r["object_type"],
            "object_id": r["object_id"],
            "before": load_json(r["before_value"], None),
            "after": load_json(r["after_value"], None),
            "created_at": r["created_at"],
        })
    return _ok({"items": items, "total": total, "page": page, "page_size": page_size})
