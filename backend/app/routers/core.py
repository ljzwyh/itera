"""认证、项目、成员与项目配置。"""

from __future__ import annotations

import json
import re
import secrets
import sqlite3
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, Header, Request
from fastapi.responses import JSONResponse

from ..auth import (
    Principal,
    can_manage_project,
    current_principal,
    entry_channel,
    hash_password,
    hash_secret,
    is_read_only,
    new_session,
    require_project,
    require_human,
    verify_password,
)
from ..common import (
    PAGE_SIZE_DEFAULT,
    ApiError,
    dump_json,
    load_json,
    page_meta,
    page_params,
    parse_time,
    utcnow,
)
from ..config import PUBLIC_URL, PUBLIC_URL_ENV, SESSION_TTL_HOURS, public_url_issue
from ..constants import (
    AGENT_GRANTABLE_ROLES,
    LEGACY_READONLY_ROLES,
    ROLE_ADMIN,
    ROLE_AGENT,
    ROLE_CONTRIBUTOR,
    ROLE_EXECUTOR,
    ROLE_LABELS,
    ROLE_REQUIREMENT_ADMIN,
    ROLE_REVIEWER,
)
from ..credential_store import decrypt_secret, encrypt_secret
from ..database import get_db
from ..presenters import iteration_row, member_row, project_row, work_item_row, feedback_row
from ..store import (
    audit,
    audit_create,
    get_member,
    notify,
    open_iteration,
    scan_reminders,
    submit_identity,
)
from ..services.projects_admin import create_project as admin_create_project
from ..services.projects_admin import set_project_status as admin_set_project_status
from ..services.system import system_audit

router = APIRouter()

VALID_ROLES = {ROLE_ADMIN, ROLE_REQUIREMENT_ADMIN, ROLE_REVIEWER, ROLE_EXECUTOR, ROLE_AGENT,
               ROLE_CONTRIBUTOR}
# 自然人可以授予名下 Agent 的项目角色；名单与 constants 同源，负责人身份现在也可授予。
AGENT_GRANTABLE_ROLES = set(AGENT_GRANTABLE_ROLES)
SYSTEM_ROLES = {"super_admin", "sub_admin"}
PROJECT_KEY_PATTERN = re.compile(r"^[a-z0-9-]{2,32}$")
DEFAULT_ITEM_LIMIT = 16
DEFAULT_MIN_FILL = 5


def _mcp_configs(request: Request, token: str) -> dict:
    """签发/轮换时生成可直接粘贴的配置：优先对外基址，未配置时用当前请求的 scheme + host。"""
    base = PUBLIC_URL if PUBLIC_URL_ENV else str(request.base_url).rstrip("/")
    remote = {
        "mcpServers": {
            "itera": {
                "type": "streamable-http",
                "url": f"{base}/mcp",
                "headers": {"Authorization": f"Bearer {token}"},
            }
        }
    }
    local = {
        "mcpServers": {
            "itera": {
                "command": "python",
                "args": ["<ITERA_ROOT>/mcp_adapter/server.py"],
                "env": {"ITERA_SERVER_URL": base, "ITERA_AGENT_TOKEN": token},
            }
        }
    }
    return {
        "remote": remote,
        "remote_text": json.dumps(remote, ensure_ascii=False, indent=2) + "\n",
        "local": local,
        "local_text": json.dumps(local, ensure_ascii=False, indent=2) + "\n",
        "base_url": base,
        "base_url_source": "env" if PUBLIC_URL_ENV else "request",
        "base_url_warning": public_url_issue(PUBLIC_URL_ENV, base),
    }


def _attach_credential_config(data: dict, request: Request, token: str, client_id: str) -> dict:
    """把可直接粘贴的配置文本与地址来源一起挂到签发/轮换响应上。"""
    configs = _mcp_configs(request, token)
    data["mcp_config"] = configs["remote"]
    data["mcp_config_text"] = configs["remote_text"]
    data["mcp_local_config"] = configs["local"]
    data["mcp_local_config_text"] = configs["local_text"]
    data["mcp_config_filename"] = f"mcp-config-{client_id}.json"
    data["public_base_url"] = configs["base_url"]
    data["public_base_url_source"] = configs["base_url_source"]
    data["public_url_warning"] = configs["base_url_warning"]
    return data


def _display_roles(values) -> list[str]:
    """展示用角色：忽略升级前的 observer 历史值，统一呈现为无功能角色。"""
    return [r for r in values if r not in LEGACY_READONLY_ROLES]


def _ok(data):
    return {"ok": True, "data": data}


def _account_from_token(conn: sqlite3.Connection, authorization: str | None) -> sqlite3.Row:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise ApiError("UNAUTHENTICATED", "缺少 Bearer 凭据", 401)
    token = authorization[7:].strip()
    row = conn.execute(
        "SELECT s.token, s.expires_at, a.* FROM sessions s JOIN accounts a ON a.id = s.account_id WHERE s.token = ?",
        (token,),
    ).fetchone()
    if not row or row["expires_at"] < utcnow():
        raise ApiError("UNAUTHENTICATED", "会话已失效，请重新登录", 401)
    if not row["active"]:
        raise ApiError("ACCOUNT_DISABLED", "账号已停用，请联系系统管理员", 403)
    return row


def _account_brief(account: sqlite3.Row) -> dict:
    return {
        "id": account["id"],
        "username": account["username"],
        "display_name": account["display_name"],
        "system_role": account["system_role"],
        "org_unit_id": account["org_unit_id"],
    }


@router.post("/api/auth/login")
def login(payload: dict, conn: sqlite3.Connection = Depends(get_db)):
    username = str(payload.get("username") or "").strip()
    password = str(payload.get("password") or "")
    account = conn.execute("SELECT * FROM accounts WHERE username = ?", (username,)).fetchone()
    if not account or not verify_password(password, account["password_hash"]):
        raise ApiError("INVALID_CREDENTIALS", "账号或密码错误", 401)
    if not account["active"]:
        raise ApiError("ACCOUNT_DISABLED", "账号已停用，请联系系统管理员", 403)
    session = new_session(conn, account["id"])
    memberships = conn.execute(
        "SELECT m.*, p.project_key, p.name AS project_name, p.status AS project_status "
        "FROM members m JOIN projects p ON p.id = m.project_id "
        "WHERE m.account_id = ? AND m.kind = 'human' AND m.active = 1 ORDER BY m.id",
        (account["id"],),
    ).fetchall()
    data = _ok({
        "token": session["token"],
        "expires_at": session["expires_at"],
        "account": _account_brief(account),
        "memberships": [
            {
                "project_key": m["project_key"],
                "project_name": m["project_name"],
                "status": m["project_status"],
                "member_id": m["id"],
                "roles": _display_roles(load_json(m["roles"], [])),
                "role_labels": [ROLE_LABELS.get(r, r) for r in _display_roles(load_json(m["roles"], []))],
            }
            for m in memberships
        ],
    })
    # 登录响应返回即代表会话可用：在依赖收尾提交之前显式提交，避免紧随其后的请求读不到新会话。
    conn.commit()
    return data


@router.get("/api/auth/me")
def me(authorization: str | None = Header(default=None), conn: sqlite3.Connection = Depends(get_db)):
    account = _account_from_token(conn, authorization)
    memberships = conn.execute(
        "SELECT m.*, p.project_key, p.name AS project_name, p.status AS project_status "
        "FROM members m JOIN projects p ON p.id = m.project_id "
        "WHERE m.account_id = ? AND m.kind = 'human' AND m.active = 1 ORDER BY m.id",
        (account["id"],),
    ).fetchall()
    return _ok({
        "account": _account_brief(account),
        "memberships": [
            {
                "project_key": m["project_key"],
                "project_name": m["project_name"],
                "status": m["project_status"],
                "member_id": m["id"],
                "roles": _display_roles(load_json(m["roles"], [])),
                "role_labels": [ROLE_LABELS.get(r, r) for r in _display_roles(load_json(m["roles"], []))],
            }
            for m in memberships
        ],
    })


@router.post("/api/auth/logout")
def logout(authorization: str | None = Header(default=None), conn: sqlite3.Connection = Depends(get_db)):
    if authorization and authorization.lower().startswith("bearer "):
        conn.execute("DELETE FROM sessions WHERE token = ?", (authorization[7:].strip(),))
    # 退出响应返回即代表会话已失效：显式提交后再返回，避免旧 token 短暂仍可用。
    conn.commit()
    return _ok({"logged_out": True})


@router.post("/api/auth/change-password")
def change_password(payload: dict, request: Request,
                    authorization: str | None = Header(default=None),
                    conn: sqlite3.Connection = Depends(get_db)):
    """自助改密（BUG-itera-0010）：校验原密码，保留当前会话并让其他设备会话失效。"""
    token = authorization[7:].strip() if authorization and authorization.lower().startswith("bearer ") else ""
    if not token.startswith("sess_"):
        raise ApiError("UNAUTHENTICATED", "请先登录后再修改密码", 401)
    row = conn.execute(
        "SELECT s.expires_at, a.* FROM sessions s JOIN accounts a ON a.id = s.account_id WHERE s.token = ?",
        (token,),
    ).fetchone()
    if not row or row["expires_at"] < utcnow():
        raise ApiError("UNAUTHENTICATED", "会话已失效，请重新登录", 401)
    if not row["active"]:
        raise ApiError("ACCOUNT_DISABLED", "账号已停用，请联系系统管理员", 403)
    now = utcnow()
    locked_until = row["password_locked_until"]
    locked_dt = parse_time(locked_until)
    if locked_dt and locked_dt > datetime.now(timezone.utc):
        raise ApiError("ACCOUNT_TEMPORARILY_LOCKED", "连续输错原密码 5 次，账号已锁定 15 分钟",
                       429, {"locked_until": locked_until})
    old_password = str(payload.get("old_password") or "")
    new_password = str(payload.get("new_password") or "")
    if not old_password or not new_password:
        raise ApiError("MISSING_FIELDS", "原密码与新密码均必填", 400,
                       {"missing": [k for k, v in (("old_password", old_password), ("new_password", new_password)) if not v]})
    if len(new_password) < 6:
        raise ApiError("WEAK_PASSWORD", "新密码至少 6 位", 400)
    if new_password == old_password:
        raise ApiError("PASSWORD_UNCHANGED", "新密码不能与当前密码相同", 400)
    source = {"source": "SELF_SERVICE", "channel": "WEB",
              "client": request.client.host if request.client else None, "at": now}
    if not verify_password(old_password, row["password_hash"]):
        attempts = int(row["failed_password_attempts"] or 0) + 1
        if attempts >= 5:
            until = (datetime.now(timezone.utc) + timedelta(minutes=15)).isoformat(
                timespec="seconds").replace("+00:00", "Z")
            conn.execute(
                "UPDATE accounts SET failed_password_attempts = 0, password_locked_until = ? WHERE id = ?",
                (until, row["id"]),
            )
            system_audit(conn, int(row["id"]), "account_password_locked", "account", str(row["id"]),
                         None, {**source, "locked_until": until, "reason": "5 次原密码错误"})
            conn.commit()
            raise ApiError("ACCOUNT_TEMPORARILY_LOCKED", "连续输错原密码 5 次，账号已锁定 15 分钟",
                           429, {"locked_until": until})
        conn.execute("UPDATE accounts SET failed_password_attempts = ? WHERE id = ?", (attempts, row["id"]))
        system_audit(conn, int(row["id"]), "account_password_change_failed", "account", str(row["id"]),
                     None, {**source, "attempts": attempts})
        conn.commit()
        raise ApiError("INVALID_OLD_PASSWORD", "原密码错误", 400,
                       {"remaining_attempts": 5 - attempts})
    conn.execute(
        "UPDATE accounts SET password_hash = ?, failed_password_attempts = 0, password_locked_until = NULL "
        "WHERE id = ?",
        (hash_password(new_password), row["id"]),
    )
    # 保留当前会话，其他设备上的会话全部失效。
    conn.execute("DELETE FROM sessions WHERE account_id = ? AND token <> ?", (row["id"], token))
    system_audit(conn, int(row["id"]), "account_password_change", "account", str(row["id"]),
                 None, {**source, "other_sessions_revoked": True})
    conn.commit()
    return _ok({"changed": True, "other_sessions_revoked": True})


@router.get("/api/projects")
def list_projects(archived: bool = False, authorization: str | None = Header(default=None),
                  conn: sqlite3.Connection = Depends(get_db)):
    """默认只返回进行中的项目；archived=true 时显式查看已归档项目（只读）。"""
    account = _account_from_token(conn, authorization)
    rows = conn.execute(
        "SELECT p.*, m.id AS member_id, m.roles FROM projects p JOIN members m ON m.project_id = p.id "
        "WHERE m.account_id = ? AND m.kind = 'human' AND m.active = 1 AND p.status = ? ORDER BY p.id",
        (account["id"], "ARCHIVED" if archived else "ACTIVE"),
    ).fetchall()
    return _ok([
        {**project_row(r), "member_id": r["member_id"], "roles": _display_roles(load_json(r["roles"], []))}
        for r in rows
    ])


@router.get("/api/projects/open")
def list_open_projects(authorization: str | None = Header(default=None),
                       conn: sqlite3.Connection = Depends(get_db)):
    """开放项目列表：任意已登录账号都可查看并提交反馈/需求，无需成为成员。"""
    account = _account_from_token(conn, authorization)
    rows = conn.execute(
        "SELECT * FROM projects WHERE status = 'ACTIVE' AND access_mode = 'OPEN' ORDER BY id"
    ).fetchall()
    member_keys = {
        r["project_key"] for r in conn.execute(
            "SELECT p.project_key FROM projects p JOIN members m ON m.project_id = p.id "
            "WHERE m.account_id = ? AND m.kind = 'human' AND m.active = 1",
            (account["id"],),
        )
    }
    return _ok([
        {**project_row(r), "is_member": r["project_key"] in member_keys}
        for r in rows
    ])


@router.post("/api/projects")
def create_project(payload: dict, request: Request,
                   authorization: str | None = Header(default=None),
                   conn: sqlite3.Connection = Depends(get_db)):
    """仅系统管理员可创建项目；必须指定项目负责人，可同时派遣无功能角色成员参与。"""
    account = _account_from_token(conn, authorization)
    if not account["system_role"]:
        raise ApiError("FORBIDDEN", "只有系统管理员可以创建项目", 403, {"required_role": ["super_admin", "sub_admin"]})
    result = admin_create_project(conn, int(account["id"]), payload)
    project_key = result["project"]["project_key"]
    feedback_path = f"/f/{project_key}"
    conn.commit()
    return _ok({
        **result,
        "feedback_path": feedback_path,
        "feedback_url": str(request.base_url).rstrip("/") + feedback_path,
        "next_steps": [
            "由项目负责人为参与成员分配项目角色",
            "项目负责人可为成员签发 Agent 凭据（仅能授予自己拥有的角色）",
            "需要让非成员提交时，在项目设置中把项目改为开放",
        ],
    })


@router.get("/api/projects/{project_key}/agent-executions")
def agent_executions(project_key: str, principal: Principal = Depends(current_principal),
                     conn: sqlite3.Connection = Depends(get_db)):
    """负责人查看名下所有 Agent 正在执行的迭代；项目管理员可查看全部 Agent。"""
    require_project(principal, project_key)
    if principal.is_agent:
        agents = [get_member(conn, principal.member_id)]
    elif principal.is_admin:
        agents = conn.execute(
            "SELECT * FROM members WHERE project_id = ? AND kind = 'agent' ORDER BY id",
            (principal.project_id,),
        ).fetchall()
    else:
        agents = conn.execute(
            "SELECT * FROM members WHERE project_id = ? AND kind = 'agent' AND owner_member_id = ? ORDER BY id",
            (principal.project_id, principal.member_id),
        ).fetchall()
    result = []
    executing = 0
    for agent in agents:
        rows = conn.execute(
            "SELECT * FROM iterations WHERE project_id = ? AND executor_member_id = ? AND status = 'IN_EXECUTION' "
            "ORDER BY id DESC",
            (principal.project_id, agent["id"]),
        ).fetchall()
        executing += len(rows)
        result.append({
            "agent": member_row(conn, agent),
            "executions": [iteration_row(conn, r, with_items=False) for r in rows],
            "executing_count": len(rows),
        })
    return _ok({
        "agents": result,
        "agent_count": len(result),
        "executing_count": executing,
        "can_view_all": principal.is_admin,
    })


@router.get("/api/projects/{project_key}/overview")
def overview(project_key: str, principal: Principal = Depends(current_principal),
             conn: sqlite3.Connection = Depends(get_db)):
    require_project(principal, project_key)
    project_id = principal.project_id
    scan_reminders(conn)
    current = open_iteration(conn, project_id)
    feedback_counts = {r["status"]: r["n"] for r in conn.execute(
        "SELECT status, COUNT(*) AS n FROM feedbacks WHERE project_id = ? GROUP BY status", (project_id,)
    ).fetchall()}
    item_counts = {r["status"]: r["n"] for r in conn.execute(
        "SELECT status, COUNT(*) AS n FROM work_items WHERE project_id = ? GROUP BY status", (project_id,)
    ).fetchall()}
    type_counts = {r["type"]: r["n"] for r in conn.execute(
        "SELECT type, COUNT(*) AS n FROM work_items WHERE project_id = ? AND status = 'PENDING' GROUP BY type",
        (project_id,)
    ).fetchall()}
    recent_feedback = [
        feedback_row(conn, r, with_evaluations=False) for r in conn.execute(
            "SELECT * FROM feedbacks WHERE project_id = ? ORDER BY id DESC LIMIT 5", (project_id,)
        ).fetchall()
    ]
    recent_iterations = [
        iteration_row(conn, r, with_items=False) for r in conn.execute(
            "SELECT * FROM iterations WHERE project_id = ? ORDER BY id DESC LIMIT 5", (project_id,)
        ).fetchall()
    ]
    pending_items = [
        work_item_row(conn, r, with_evaluations=False) for r in conn.execute(
            "SELECT * FROM work_items WHERE project_id = ? AND status = 'PENDING' ORDER BY id DESC LIMIT 8",
            (project_id,)
        ).fetchall()
    ]
    return _ok({
        "project": project_row(principal.project),
        "current_iteration": iteration_row(conn, current) if current else None,
        "feedback_counts": feedback_counts,
        "item_counts": item_counts,
        "pending_type_counts": type_counts,
        "recent_feedback": recent_feedback,
        "recent_iterations": recent_iterations,
        "pending_items": pending_items,
    })


def _set_project_status(project_key: str, principal: Principal,
                        conn: sqlite3.Connection, *, archive: bool) -> dict:
    """归档/恢复只允许系统管理员：负责人在此接口会得到明确拒绝码。"""
    require_project(principal, project_key)
    require_human(principal)
    account = conn.execute("SELECT system_role FROM accounts WHERE id = ?", (principal.account_id,)).fetchone()
    if not account or not account["system_role"]:
        raise ApiError("NOT_SYSTEM_ADMIN", "只有系统管理员可以归档或恢复项目", 403,
                       {"required_role": ["super_admin", "sub_admin"]})
    project = principal.project
    archived = project["status"] == "ARCHIVED"
    if archive and archived:
        raise ApiError("PROJECT_ALREADY_ARCHIVED", "项目已归档", 409)
    if not archive and not archived:
        raise ApiError("PROJECT_NOT_ARCHIVED", "项目未归档，无需恢复", 409)
    result = admin_set_project_status(conn, int(principal.account_id), project, archive)
    conn.commit()
    return {"project_key": project_key, **result}


@router.post("/api/projects/{project_key}/archive")
def archive_project(project_key: str, principal: Principal = Depends(current_principal),
                    conn: sqlite3.Connection = Depends(get_db)):
    return _ok(_set_project_status(project_key, principal, conn, archive=True))


@router.post("/api/projects/{project_key}/restore")
def restore_project(project_key: str, principal: Principal = Depends(current_principal),
                    conn: sqlite3.Connection = Depends(get_db)):
    return _ok(_set_project_status(project_key, principal, conn, archive=False))


@router.get("/api/projects/{project_key}/members")
def list_members(project_key: str, page: int | None = None, page_size: int | None = None,
                 kind: str | None = None,
                 principal: Principal = Depends(current_principal),
                 conn: sqlite3.Connection = Depends(get_db)):
    require_project(principal, project_key)
    # 已移出的成员不再出现在项目成员列表；停用成员仍需展示，便于后续启用或移出。
    # kind 可选 human / agent，供成员管理页按「自然人成员」「Agent 成员」两个 tab 分别取数。
    # 不带分页参数时返回全量花名册，供角色分配、主理下拉等选择器复用；成员管理页显式带 page 分页。
    kind = (kind or "").strip().lower() or None
    if kind not in (None, "human", "agent"):
        raise ApiError("INVALID_MEMBER_KIND", "成员类型筛选值不合法", 400,
                       {"allowed": ["human", "agent"]})
    base = "FROM members WHERE project_id = ? AND removed_at IS NULL"
    values: list = [principal.project_id]
    if kind:
        base += " AND kind = ?"
        values.append(kind)
    if page is None and page_size is None:
        rows = conn.execute(f"SELECT * {base} ORDER BY kind, id", values).fetchall()
        return _ok([member_row(conn, r) for r in rows])
    page, size = page_params(page, page_size)
    total = int(conn.execute(f"SELECT COUNT(*) {base}", values).fetchone()[0])
    rows = conn.execute(
        f"SELECT * {base} ORDER BY kind, id LIMIT ? OFFSET ?",
        (*values, size, (page - 1) * size),
    ).fetchall()
    return _ok({"items": [member_row(conn, r) for r in rows], **page_meta(total, page, size)})


@router.get("/api/projects/{project_key}/member-exits")
def list_member_exits(project_key: str, page: int = 1, page_size: int = PAGE_SIZE_DEFAULT,
                      principal: Principal = Depends(current_principal),
                      conn: sqlite3.Connection = Depends(get_db)):
    """历史成员：一次进入→退出一条流水，仅项目负责人及以上可只读查看。"""
    require_project(principal, project_key)
    # 历史成员属于负责人专属的只读管理视图：Agent 代持 project_admin 不得静默查看。
    require_human(principal)
    if not can_manage_project(principal):
        raise ApiError("FORBIDDEN", "只有项目负责人可以查看历史成员", 403)
    page, size = page_params(page, page_size)
    total = int(conn.execute(
        "SELECT COUNT(*) FROM member_exit_records WHERE project_id = ?",
        (principal.project_id,),
    ).fetchone()[0])
    rows = conn.execute(
        "SELECT * FROM member_exit_records WHERE project_id = ? "
        "ORDER BY left_at DESC, id DESC LIMIT ? OFFSET ?",
        (principal.project_id, size, (page - 1) * size),
    ).fetchall()
    items = [
        {
            "id": r["id"],
            "name": r["name"],
            "account_id": r["account_id"],
            "account_username": r["account_username"],
            "roles": load_json(r["roles"], []),
            "role_labels": [ROLE_LABELS.get(x, x) for x in load_json(r["roles"], [])],
            "agents": load_json(r["agents"], []),
            "iterations": load_json(r["iterations"], []),
            "exit_mode": r["exit_mode"],
            "exit_mode_label": "移出项目" if r["exit_mode"] == "REMOVED" else "账号删除",
            "joined_at": r["joined_at"],
            "left_at": r["left_at"],
            "operator_name": r["operator_name"],
        }
        for r in rows
    ]
    return _ok({"items": items, **page_meta(total, page, size)})


@router.post("/api/projects/{project_key}/members/human")
def add_human_member(project_key: str, payload: dict, principal: Principal = Depends(current_principal),
                     conn: sqlite3.Connection = Depends(get_db)):
    """成员派遣只由系统管理员（超管或子管理员）执行，且不携带任何项目角色；项目负责人不能加人。"""
    actor = conn.execute("SELECT system_role FROM accounts WHERE id = ?", (principal.account_id,)).fetchone()
    if not actor or not actor["system_role"]:
        raise ApiError("FORBIDDEN", "项目成员的派遣与移出由系统管理员负责，项目负责人只能分配角色与停用/启用", 403)
    require_project(principal, project_key)
    username = str(payload.get("username") or "").strip()
    if not username:
        raise ApiError("MISSING_FIELDS", "请提供要派遣的登录账号", 400)
    account = conn.execute("SELECT * FROM accounts WHERE username = ?", (username,)).fetchone()
    if not account:
        raise ApiError("ACCOUNT_NOT_FOUND", "账号不存在，请先在系统管理中创建账号", 404, {"username": username})
    if not account["active"]:
        raise ApiError("ACCOUNT_DISABLED", "账号已停用，不能派遣", 400)
    existing = conn.execute(
        "SELECT * FROM members WHERE project_id = ? AND account_id = ? AND kind = 'human' ORDER BY id LIMIT 1",
        (principal.project_id, account["id"]),
    ).fetchone()
    if existing and existing["active"] and not existing["removed_at"]:
        raise ApiError("MEMBER_EXISTS", "该账号已是本项目成员", 409)
    now = utcnow()
    if existing:
        # 停用或已移出的记录可重新派遣：恢复启用、清空角色并撤销移出标记。
        conn.execute(
            "UPDATE members SET active = 1, roles = ?, name = ?, removed_at = NULL, joined_at = ? WHERE id = ?",
            (dump_json([]), account["display_name"] or account["username"], now, existing["id"]),
        )
        member_id = int(existing["id"])
    else:
        cur = conn.execute(
            "INSERT INTO members(project_id, kind, name, account_id, roles, active, created_at) VALUES(?,?,?,?,?,1,?)",
            (principal.project_id, "human", account["display_name"] or account["username"], account["id"],
             dump_json([]), now),
        )
        member_id = int(cur.lastrowid)
    audit(conn, principal.project_id, principal.member_id, "member_dispatch", "member", str(member_id),
          None, {"kind": "human", "username": username, "roles": []})
    data = member_row(conn, get_member(conn, member_id))
    conn.commit()
    return _ok(data)


@router.post("/api/projects/{project_key}/members/agent")
def add_agent_member(project_key: str, payload: dict, request: Request,
                     principal: Principal = Depends(current_principal),
                     conn: sqlite3.Connection = Depends(get_db)):
    """Agent 只归所属自然人管理：本人只能为自己签发，授予角色须是本人角色的子集。"""
    if principal.is_agent:
        raise ApiError("FORBIDDEN", "Agent 不能签发 Agent", 403)
    if is_read_only(principal):
        raise ApiError("FORBIDDEN", "项目成员无功能角色，仅可查看，不能签发 Agent", 403,
                       {"required_role": "功能角色（含提交者）"})
    require_project(principal, project_key)
    name = str(payload.get("name") or "").strip()
    if not name:
        raise ApiError("MISSING_FIELDS", "Agent 名称必填", 400)
    owned = set(principal.roles)
    granted: list[str] = []
    for role in payload.get("roles") or []:
        if role in SYSTEM_ROLES:
            raise ApiError("SYSTEM_ROLE_NOT_GRANTABLE", "系统级管理员身份不可授予 Agent", 403,
                           {"role": role})
        if role == ROLE_AGENT:
            continue
        if role not in AGENT_GRANTABLE_ROLES:
            raise ApiError("INVALID_ROLE", f"不可授予的项目角色：{role}", 400,
                           {"allowed_roles": sorted(AGENT_GRANTABLE_ROLES)})
        if role not in owned:
            raise ApiError("ROLE_NOT_OWNED", f"你当前没有「{ROLE_LABELS.get(role, role)}」权限，不能授予 Agent",
                           403, {"role": role, "owned_roles": sorted(owned)})
        if role not in granted:
            granted.append(role)
    roles = sorted(set(granted) | {ROLE_AGENT})
    client_id = "agt_" + secrets.token_hex(8)
    secret = secrets.token_urlsafe(24)
    now = utcnow()
    cur = conn.execute(
        "INSERT INTO members(project_id, kind, name, owner_member_id, client_id, secret_hash, secret_encrypted, "
        "roles, active, created_at) VALUES(?,?,?,?,?,?,?,?,1,?)",
        (principal.project_id, "agent", name, principal.member_id, client_id, hash_secret(secret),
         encrypt_secret(secret), dump_json(roles), now),
    )
    audit_create(conn, principal.project_id, principal.member_id, "agent_credential_issue", "member",
                 str(cur.lastrowid),
                 submit_identity(principal, entry_channel(request, principal)),
                 extra={"name": name, "owner_member_id": principal.member_id, "client_id": client_id,
                        "roles": roles})
    data = member_row(conn, get_member(conn, cur.lastrowid))
    credential = f"{client_id}.{secret}"
    data["credential"] = credential
    _attach_credential_config(data, request, credential, client_id)
    data["notice"] = "凭据已生效，可随时在操作栏点「查看凭据」再次查看与复制"
    # 响应返回即代表凭据已生效：在依赖收尾提交之前显式提交，避免紧随其后的请求读到旧状态。
    conn.commit()
    return _ok(data)


@router.post("/api/projects/{project_key}/members/{member_id}/rotate-secret")
def rotate_secret(project_key: str, member_id: int, request: Request,
                  principal: Principal = Depends(current_principal),
                  conn: sqlite3.Connection = Depends(get_db)):
    require_project(principal, project_key)
    member = get_member(conn, member_id)
    if member["project_id"] != principal.project_id or member["kind"] != "agent":
        raise ApiError("MEMBER_NOT_FOUND", "Agent 成员不存在", 404)
    if principal.is_agent or member["owner_member_id"] != principal.member_id:
        raise ApiError("NOT_AGENT_OWNER", "只能轮换自己名下 Agent 的密钥", 403)
    secret = secrets.token_urlsafe(24)
    conn.execute("UPDATE members SET secret_hash = ?, secret_encrypted = ? WHERE id = ?",
                 (hash_secret(secret), encrypt_secret(secret), member_id))
    audit(conn, principal.project_id, principal.member_id, "agent_credential_rotate", "member",
          str(member_id), None, {"client_id": member["client_id"]})
    data = {"name": member["name"], "client_id": member["client_id"],
            "credential": f"{member['client_id']}.{secret}",
            "notice": "新密钥已生效，旧 token 立即失效；可随时在操作栏点「查看凭据」再次查看"}
    _attach_credential_config(data, request, data["credential"], member["client_id"])
    # 轮换响应一旦返回，新凭据必须立即可用、旧凭据必须立即失效。
    conn.commit()
    return _ok(data)


@router.get("/api/projects/{project_key}/members/{member_id}/credential")
def view_agent_credential(project_key: str, member_id: int, request: Request,
                          principal: Principal = Depends(current_principal),
                          conn: sqlite3.Connection = Depends(get_db)):
    """所属自然人再次查看名下 Agent 的当前生效凭据；只返回明文给本人，不向负责人或其他人开放。"""
    require_project(principal, project_key)
    member = get_member(conn, member_id)
    if member["project_id"] != principal.project_id or member["kind"] != "agent" or member["removed_at"]:
        raise ApiError("MEMBER_NOT_FOUND", "Agent 成员不存在", 404)
    if principal.is_agent or member["owner_member_id"] != principal.member_id:
        raise ApiError("NOT_AGENT_OWNER", "只能查看自己名下 Agent 的凭据", 403)
    secret = decrypt_secret(member["secret_encrypted"])
    if not secret:
        raise ApiError("CREDENTIAL_NOT_RECOVERABLE",
                       "该 Agent 的旧凭据只保存了哈希，无法回读；请轮换密钥后查看新凭据", 409)
    data = {"name": member["name"], "client_id": member["client_id"],
            "credential": f"{member['client_id']}.{secret}",
            "notice": "当前生效凭据；轮换密钥后旧 token 立即失效"}
    _attach_credential_config(data, request, data["credential"], member["client_id"])
    audit(conn, principal.project_id, principal.member_id, "agent_credential_view", "member",
          str(member_id), None, {"client_id": member["client_id"]})
    return _ok(data)


@router.post("/api/projects/{project_key}/members/{member_id}/toggle")
def toggle_member(project_key: str, member_id: int, principal: Principal = Depends(current_principal),
                  conn: sqlite3.Connection = Depends(get_db)):
    require_project(principal, project_key)
    # 启停成员是负责人专属管理动作：Agent 一律拒绝，需由所属自然人在界面操作。
    require_human(principal)
    member = get_member(conn, member_id)
    if member["project_id"] != principal.project_id:
        raise ApiError("MEMBER_NOT_FOUND", "成员不存在", 404)
    if member["removed_at"]:
        raise ApiError("MEMBER_NOT_FOUND", "该成员已移出项目", 404)
    if member["kind"] == "agent":
        # 停用/启用自己名下 Agent 是本人权利，项目负责人不代管他人 Agent。
        if principal.is_agent or member["owner_member_id"] != principal.member_id:
            raise ApiError("NOT_AGENT_OWNER", "只能停用或启用自己名下的 Agent", 403)
    elif not can_manage_project(principal):
        raise ApiError("FORBIDDEN", "只有项目负责人可以禁用或恢复成员", 403)
    if member["kind"] == "human" and ROLE_ADMIN in load_json(member["roles"], []):
        raise ApiError("LEAD_PROTECTED", "项目负责人不能禁用自己，请先在系统管理中改派负责人", 409)
    if member["account_id"] and member["account_id"] == principal.account_id:
        raise ApiError("CANNOT_DISABLE_SELF", "不能停用自己", 400)
    new_value = 0 if member["active"] else 1
    conn.execute("UPDATE members SET active = ? WHERE id = ?", (new_value, member_id))
    audit(conn, principal.project_id, principal.member_id, "member_toggle", "member", str(member_id),
          {"active": bool(member["active"])},
          {"name": member["name"], "active": bool(new_value)})
    # 停用/启用同样属于凭据生命周期：响应返回前提交，避免停用后旧凭据仍短暂可用。
    conn.commit()
    return _ok(member_row(conn, get_member(conn, member_id)))


@router.put("/api/projects/{project_key}/members/{member_id}/agent-roles")
def set_agent_roles(project_key: str, member_id: int, payload: dict,
                    principal: Principal = Depends(current_principal),
                    conn: sqlite3.Connection = Depends(get_db)):
    """自然人只能把自己在当前项目的角色授予名下 Agent；系统级身份不可授予。"""
    if principal.is_agent:
        raise ApiError("FORBIDDEN", "Agent 不能给 Agent 授权", 403)
    if is_read_only(principal):
        raise ApiError("FORBIDDEN", "项目成员无功能角色，仅可查看，不能授予或收回权限", 403,
                       {"required_role": "功能角色（含提交者）"})
    require_project(principal, project_key)
    member = get_member(conn, member_id)
    if member["project_id"] != principal.project_id or member["kind"] != "agent":
        raise ApiError("MEMBER_NOT_FOUND", "Agent 成员不存在", 404)
    if member["owner_member_id"] != principal.member_id:
        raise ApiError("NOT_AGENT_OWNER", "只能给自己名下的 Agent 授权", 403)
    raw_roles = payload.get("roles")
    if not isinstance(raw_roles, list):
        raise ApiError("INVALID_FIELD", "roles 需为角色列表", 400)
    owned = set(principal.roles)
    granted: list[str] = []
    for role in raw_roles:
        if role in SYSTEM_ROLES:
            raise ApiError("SYSTEM_ROLE_NOT_GRANTABLE", "系统级管理员身份不可授予 Agent", 403,
                           {"role": role})
        if role == ROLE_AGENT:
            continue
        if role not in AGENT_GRANTABLE_ROLES:
            raise ApiError("INVALID_ROLE", f"不可授予的项目角色：{role}", 400,
                           {"allowed_roles": sorted(AGENT_GRANTABLE_ROLES)})
        if role not in owned:
            raise ApiError("ROLE_NOT_OWNED", f"你当前没有「{ROLE_LABELS.get(role, role)}」权限，不能授予 Agent",
                           403, {"role": role, "owned_roles": sorted(owned)})
        if role not in granted:
            granted.append(role)
    before = load_json(member["roles"], [])
    after = sorted(set(granted) | {ROLE_AGENT})
    conn.execute("UPDATE members SET roles = ? WHERE id = ?", (dump_json(after), member_id))
    audit(conn, principal.project_id, principal.member_id, "agent_role_update", "member", str(member_id),
          {"roles": before}, {"roles": after, "applies_to": "effective_intersection"})
    conn.commit()
    return _ok(member_row(conn, get_member(conn, member_id)))


ASSIGNABLE_ROLES = {ROLE_REQUIREMENT_ADMIN, ROLE_REVIEWER, ROLE_EXECUTOR, ROLE_CONTRIBUTOR}


@router.put("/api/projects/{project_key}/members/{member_id}/roles")
def set_member_roles(project_key: str, member_id: int, payload: dict,
                     principal: Principal = Depends(current_principal),
                     conn: sqlite3.Connection = Depends(get_db)):
    """项目负责人分配本项目成员角色；负责人可叠加其他角色，但负责人身份不能在此移除。"""
    require_human(principal)
    if not can_manage_project(principal):
        raise ApiError("FORBIDDEN", "只有项目负责人可以分配成员角色", 403)
    require_project(principal, project_key)
    member = get_member(conn, member_id)
    if member["project_id"] != principal.project_id or member["kind"] != "human":
        raise ApiError("MEMBER_NOT_FOUND", "成员不存在", 404)
    if member["removed_at"]:
        raise ApiError("MEMBER_NOT_FOUND", "该成员已移出项目", 404)
    is_lead = ROLE_ADMIN in load_json(member["roles"], [])
    raw_roles = payload.get("roles")
    if not isinstance(raw_roles, list):
        raise ApiError("INVALID_FIELD", "roles 需为角色列表", 400)
    roles: list[str] = []
    for role in raw_roles:
        if role not in ASSIGNABLE_ROLES:
            raise ApiError("INVALID_ROLE", f"不可分配的项目角色：{role}", 400,
                           {"allowed_roles": sorted(ASSIGNABLE_ROLES)})
        if role not in roles:
            roles.append(role)
    if is_lead:
        # 负责人可以叠加需求管理员等角色，但负责人身份本身只能在系统管理中改派。
        roles = [ROLE_ADMIN, *[r for r in roles if r != ROLE_ADMIN]]
    before = load_json(member["roles"], [])
    conn.execute("UPDATE members SET roles = ? WHERE id = ?", (dump_json(roles), member_id))
    audit(conn, principal.project_id, principal.member_id, "member_roles_update", "member", str(member_id),
          {"roles": before}, {"roles": roles})
    removed = [r for r in before if r not in roles]
    if removed:
        _notify_role_removed(conn, principal, member, removed)
    conn.commit()
    return _ok(member_row(conn, get_member(conn, member_id)))


def _notify_role_removed(conn: sqlite3.Connection, principal: Principal, member: sqlite3.Row,
                         removed: list[str]) -> None:
    """角色被收回时通知本人：角色、时间、操作人与名下受影响 Agent 名称。"""
    agents = conn.execute(
        "SELECT name FROM members WHERE project_id = ? AND kind = 'agent' AND owner_member_id = ? "
        "AND removed_at IS NULL ORDER BY id",
        (principal.project_id, member["id"]),
    ).fetchall()
    role_names = "、".join(ROLE_LABELS.get(r, r) for r in removed)
    agent_names = "、".join(a["name"] for a in agents) if agents else "无"
    notify(conn, principal.project_id, [int(member["id"])], "role_removed",
           f"你的「{role_names}」角色已于 {utcnow()[:16].replace('T', ' ')} 被 {principal.display_name} 收回；"
           f"名下受影响 Agent：{agent_names}",
           "member", str(member["id"]))


def _proxy_flag(value, default) -> int:
    """项目开关：缺省沿用当前值；兼容布尔与常见的 0/1、true/false 字符串。"""
    if value is None:
        return 1 if default else 0
    if isinstance(value, str):
        return 0 if value.strip().lower() in ("", "0", "false", "no", "off") else 1
    return 1 if value else 0


@router.put("/api/projects/{project_key}/settings")
def update_settings(project_key: str, payload: dict, principal: Principal = Depends(current_principal),
                    conn: sqlite3.Connection = Depends(get_db)):
    # 项目设置属于负责人专属管理动作：Agent 不得代改，需由所属自然人本人操作。
    require_human(principal)
    if not can_manage_project(principal):
        raise ApiError("FORBIDDEN", "只有项目管理员可以修改项目配置", 403)
    require_project(principal, project_key)
    access_mode = str(payload.get("access_mode", principal.project["access_mode"]) or "CLOSED").upper()
    if access_mode not in ("OPEN", "CLOSED"):
        raise ApiError("INVALID_SETTINGS", "项目开放模式只能为 OPEN 或 CLOSED", 400)
    feedback_secret = payload.get("feedback_secret", principal.project["feedback_secret"])
    review_proxy = _proxy_flag(payload.get("allow_iteration_review_proxy"),
                               principal.project["allow_iteration_review_proxy"])
    confirm_proxy = _proxy_flag(payload.get("allow_completion_confirm_proxy"),
                                principal.project["allow_completion_confirm_proxy"])
    release_proxy = _proxy_flag(payload.get("allow_release_proxy"),
                                principal.project["allow_release_proxy"])
    self_review = _proxy_flag(payload.get("allow_self_review"),
                              principal.project["allow_self_review"])
    abort_proxy = _proxy_flag(payload.get("allow_abort_proxy"),
                              principal.project["allow_abort_proxy"])
    agent_feedback_promote = _proxy_flag(payload.get("allow_agent_feedback_promote"),
                                         principal.project["allow_agent_feedback_promote"])
    agent_feedback_close = _proxy_flag(payload.get("allow_agent_feedback_close"),
                                       principal.project["allow_agent_feedback_close"])
    release_version_fix_proxy = _proxy_flag(
        payload.get("allow_release_version_fix_proxy"),
        principal.project["allow_release_version_fix_proxy"],
    )
    public_attachment_upload = _proxy_flag(
        payload.get("allow_public_attachment_upload"),
        principal.project["allow_public_attachment_upload"],
    )
    next_version = int(principal.project["strategy_version"]) + 1
    now = utcnow()
    conn.execute(
        "UPDATE projects SET feedback_secret = ?, strategy_version = ?, "
        "access_mode = ?, allow_iteration_review_proxy = ?, allow_completion_confirm_proxy = ?, "
        "allow_release_proxy = ?, allow_self_review = ?, allow_abort_proxy = ?, "
        "allow_agent_feedback_promote = ?, allow_agent_feedback_close = ?, "
        "allow_release_version_fix_proxy = ?, "
        "allow_public_attachment_upload = ? WHERE id = ?",
        (feedback_secret, next_version, access_mode, review_proxy, confirm_proxy, release_proxy,
         self_review, abort_proxy, agent_feedback_promote, agent_feedback_close,
         release_version_fix_proxy, public_attachment_upload, principal.project_id),
    )
    conn.execute(
        "INSERT INTO strategy_versions(project_id, version, item_limit, min_fill, changed_by, created_at) "
        "VALUES(?,?,?,?,?,?)",
        (principal.project_id, next_version, principal.project["item_limit"],
         principal.project["min_fill"], principal.member_id, now),
    )
    project = conn.execute("SELECT * FROM projects WHERE id = ?", (principal.project_id,)).fetchone()
    audit(conn, principal.project_id, principal.member_id, "project_settings_update", "project",
          principal.project["project_key"],
          {"strategy_version": principal.project["strategy_version"],
           "access_mode": principal.project["access_mode"],
           "allow_iteration_review_proxy": bool(principal.project["allow_iteration_review_proxy"]),
           "allow_completion_confirm_proxy": bool(principal.project["allow_completion_confirm_proxy"]),
           "allow_release_proxy": bool(principal.project["allow_release_proxy"]),
           "allow_self_review": bool(principal.project["allow_self_review"]),
           "allow_abort_proxy": bool(principal.project["allow_abort_proxy"]),
           "allow_agent_feedback_promote": bool(principal.project["allow_agent_feedback_promote"]),
           "allow_agent_feedback_close": bool(principal.project["allow_agent_feedback_close"]),
           "allow_release_version_fix_proxy": bool(principal.project["allow_release_version_fix_proxy"]),
           "allow_public_attachment_upload": bool(principal.project["allow_public_attachment_upload"])},
          {"strategy_version": next_version,
           "access_mode": access_mode,
           "allow_iteration_review_proxy": bool(review_proxy),
           "allow_completion_confirm_proxy": bool(confirm_proxy),
           "allow_release_proxy": bool(release_proxy),
           "allow_self_review": bool(self_review),
           "allow_abort_proxy": bool(abort_proxy),
           "allow_agent_feedback_promote": bool(agent_feedback_promote),
           "allow_agent_feedback_close": bool(agent_feedback_close),
           "allow_release_version_fix_proxy": bool(release_version_fix_proxy),
           "allow_public_attachment_upload": bool(public_attachment_upload)})
    conn.commit()
    return _ok(project_row(project))


AUDIT_ACTION_TO_SYSTEM = {
    "member_dispatch": "project_member_dispatch",
    "member_remove": "project_member_remove",
}
AUDIT_ACTOR_UNKNOWN = "系统管理员（账号不可考）"


def _account_name(conn: sqlite3.Connection, account_id) -> tuple[str | None, bool]:
    if not account_id:
        return None, False
    row = conn.execute(
        "SELECT COALESCE(NULLIF(display_name, ''), username) AS name FROM accounts WHERE id = ?",
        (account_id,),
    ).fetchone()
    return (row["name"], True) if row else (None, False)


def _audit_actor(conn: sqlite3.Connection, row: sqlite3.Row) -> dict:
    """解析项目日志操作人：成员 → 账号快照 → 历史回填 → 可读兜底，保证不出现空名。"""
    if row["actor_member_id"] and row["member_actor_name"]:
        name = row["member_actor_name"]
        if row["actor_deleted_at"]:
            name = f"{name}（已删除）"
        return {"name": name, "account_id": None, "source": "member"}

    if row["actor_name"]:
        name = row["actor_name"]
        if row["actor_account_id"]:
            _, exists = _account_name(conn, row["actor_account_id"])
            if not exists:
                name = f"{name}（账号已删除）"
        return {"name": name, "account_id": row["actor_account_id"], "source": "snapshot"}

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
    name, _ = _account_name(conn, account_id)
    if name:
        return {"name": name, "account_id": account_id, "source": "backfill"}

    system_action = AUDIT_ACTION_TO_SYSTEM.get(row["action"], row["action"])
    match = conn.execute(
        "SELECT actor_name FROM system_audit_logs WHERE action = ? AND object_id = ? "
        "AND actor_name IS NOT NULL "
        "AND ABS(julianday(created_at) - julianday(?)) * 86400 <= 5 "
        "ORDER BY id DESC LIMIT 1",
        (system_action, row["object_id"], row["created_at"]),
    ).fetchone()
    if match:
        return {"name": match["actor_name"], "account_id": None, "source": "backfill"}
    return {"name": AUDIT_ACTOR_UNKNOWN, "account_id": None, "source": "unknown"}


@router.get("/api/projects/{project_key}/audit")
def audit_list(project_key: str, page: int = 1, page_size: int = 20,
               start: str | None = None, end: str | None = None,
               principal: Principal = Depends(current_principal),
               conn: sqlite3.Connection = Depends(get_db)):
    require_project(principal, project_key)
    page = max(1, page)
    page_size = min(max(1, page_size), 100)
    clauses = ["a.project_id = ?"]
    params: list = [principal.project_id]
    if start:
        clauses.append("a.created_at >= ?")
        params.append(start)
    if end:
        clauses.append("a.created_at <= ?")
        params.append(end)
    where = " AND ".join(clauses)
    total = int(conn.execute(
        f"SELECT COUNT(*) FROM audit_logs a WHERE {where}", params).fetchone()[0])
    rows = conn.execute(
        f"SELECT a.*, m.name AS member_actor_name, m.kind AS actor_kind, "
        f"m.deleted_at AS actor_deleted_at, o.name AS actor_owner_name "
        f"FROM audit_logs a LEFT JOIN members m ON m.id = a.actor_member_id "
        f"LEFT JOIN members o ON o.id = m.owner_member_id "
        f"WHERE {where} ORDER BY a.id DESC LIMIT ? OFFSET ?",
        (*params, page_size, (page - 1) * page_size),
    ).fetchall()
    items = []
    for r in rows:
        actor = _audit_actor(conn, r)
        items.append({
            "action": r["action"],
            "object_type": r["object_type"],
            "object_id": r["object_id"],
            "actor_name": actor["name"],
            "actor_account_id": actor["account_id"],
            "actor_source": actor["source"],
            "actor_kind": r["actor_kind"],
            "actor_deleted": bool(r["actor_deleted_at"]),
            "actor_owner_name": r["actor_owner_name"],
            "before": load_json(r["before_value"], None),
            "after": load_json(r["after_value"], None),
            "created_at": r["created_at"],
        })
    return _ok({"items": items, "total": total, "page": page, "page_size": page_size})


@router.get("/api/notifications")
def notifications(before_id: int | None = None, limit: int = 20,
                  principal: Principal = Depends(current_principal),
                  conn: sqlite3.Connection = Depends(get_db)):
    """游标分页：按 id 向前翻页；未读数独立统计，不受列表条数限制。"""
    scan_reminders(conn)
    size = max(1, min(50, int(limit or 20)))
    clauses = ["project_id = ?", "member_id = ?"]
    params: list = [principal.project_id, principal.member_id]
    if before_id:
        clauses.append("id < ?")
        params.append(int(before_id))
    where = " AND ".join(clauses)
    rows = conn.execute(
        f"SELECT * FROM notifications WHERE {where} ORDER BY id DESC LIMIT ?",
        (*params, size + 1),
    ).fetchall()
    has_more = len(rows) > size
    rows = rows[:size]
    unread = conn.execute(
        "SELECT COUNT(*) AS n FROM notifications WHERE project_id = ? AND member_id = ? AND read_at IS NULL",
        (principal.project_id, principal.member_id),
    ).fetchone()["n"]
    return _ok({
        "items": [
            {
                "id": r["id"], "type": r["type"], "message": r["message"],
                "object_type": r["object_type"], "object_id": r["object_id"],
                "created_at": r["created_at"], "read": bool(r["read_at"]),
            }
            for r in rows
        ],
        "unread_count": int(unread),
        "has_more": has_more,
        "next_before_id": rows[-1]["id"] if rows and has_more else None,
    })


@router.delete("/api/notifications/{notification_id}")
def delete_notification(notification_id: int, principal: Principal = Depends(current_principal),
                        conn: sqlite3.Connection = Depends(get_db)):
    row = conn.execute(
        "SELECT * FROM notifications WHERE id = ? AND project_id = ? AND member_id = ?",
        (notification_id, principal.project_id, principal.member_id),
    ).fetchone()
    if not row:
        raise ApiError("NOTIFICATION_NOT_FOUND", "通知不存在", 404)
    conn.execute("DELETE FROM notifications WHERE id = ?", (notification_id,))
    audit(conn, principal.project_id, principal.member_id, "notification_delete", "notification",
          str(notification_id), {"type": row["type"], "object_id": row["object_id"]},
          {"deleted": True, "scope": "single"})
    return _ok({"deleted": True, "id": notification_id})


@router.post("/api/notifications/clear-read")
def clear_read_notifications(principal: Principal = Depends(current_principal),
                             conn: sqlite3.Connection = Depends(get_db)):
    row = conn.execute(
        "SELECT COUNT(*) AS n, MIN(id) AS first_id, MAX(id) AS last_id FROM notifications "
        "WHERE project_id = ? AND member_id = ? AND read_at IS NOT NULL",
        (principal.project_id, principal.member_id),
    ).fetchone()
    count = int(row["n"] or 0)
    if count:
        conn.execute(
            "DELETE FROM notifications WHERE project_id = ? AND member_id = ? AND read_at IS NOT NULL",
            (principal.project_id, principal.member_id),
        )
    audit(conn, principal.project_id, principal.member_id, "notification_clear_read", "notification",
          str(principal.member_id),
          {"count": count},
          {"deleted_count": count, "scope": "read", "first_id": row["first_id"],
           "last_id": row["last_id"]})
    return _ok({"deleted_count": count})


@router.post("/api/notifications/read")
def mark_notifications_read(principal: Principal = Depends(current_principal),
                            conn: sqlite3.Connection = Depends(get_db)):
    conn.execute("UPDATE notifications SET read_at = ? WHERE project_id = ? AND member_id = ? AND read_at IS NULL",
                 (utcnow(), principal.project_id, principal.member_id))
    return _ok({"read": True})
