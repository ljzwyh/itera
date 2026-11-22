"""认证、项目、成员与项目配置。"""

from __future__ import annotations

import json
import re
import secrets
import sqlite3

from fastapi import APIRouter, Depends, Header, Request
from fastapi.responses import JSONResponse

from ..auth import (
    Principal,
    can_manage_project,
    current_principal,
    hash_password,
    hash_secret,
    new_session,
    require_project,
    require_human,
    verify_password,
)
from ..common import ApiError, dump_json, load_json, utcnow
from ..config import PUBLIC_URL, PUBLIC_URL_ENV, SESSION_TTL_HOURS, public_url_issue
from ..constants import (
    ROLE_ADMIN,
    ROLE_AGENT,
    ROLE_EXECUTOR,
    ROLE_LABELS,
    ROLE_OBSERVER,
    ROLE_REQUIREMENT_ADMIN,
    ROLE_REVIEWER,
)
from ..database import get_db
from ..presenters import iteration_row, member_row, project_row, work_item_row, feedback_row
from ..store import get_member, scan_reminders, audit, open_iteration

router = APIRouter()

VALID_ROLES = {ROLE_ADMIN, ROLE_REQUIREMENT_ADMIN, ROLE_REVIEWER, ROLE_EXECUTOR, ROLE_AGENT, ROLE_OBSERVER}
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
    return row


@router.post("/api/auth/login")
def login(payload: dict, conn: sqlite3.Connection = Depends(get_db)):
    username = str(payload.get("username") or "").strip()
    password = str(payload.get("password") or "")
    account = conn.execute("SELECT * FROM accounts WHERE username = ?", (username,)).fetchone()
    if not account or not verify_password(password, account["password_hash"]):
        raise ApiError("INVALID_CREDENTIALS", "账号或密码错误", 401)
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
        "account": {"id": account["id"], "username": account["username"], "display_name": account["display_name"]},
        "memberships": [
            {
                "project_key": m["project_key"],
                "project_name": m["project_name"],
                "status": m["project_status"],
                "member_id": m["id"],
                "roles": load_json(m["roles"], []),
                "role_labels": [ROLE_LABELS.get(r, r) for r in load_json(m["roles"], [])],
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
        "account": {"id": account["id"], "username": account["username"], "display_name": account["display_name"]},
        "memberships": [
            {
                "project_key": m["project_key"],
                "project_name": m["project_name"],
                "status": m["project_status"],
                "member_id": m["id"],
                "roles": load_json(m["roles"], []),
                "role_labels": [ROLE_LABELS.get(r, r) for r in load_json(m["roles"], [])],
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
        {**project_row(r), "member_id": r["member_id"], "roles": load_json(r["roles"], [])}
        for r in rows
    ])


@router.post("/api/projects")
def create_project(payload: dict, request: Request,
                   authorization: str | None = Header(default=None),
                   conn: sqlite3.Connection = Depends(get_db)):
    """项目管理员创建新项目：自动生成公开反馈页地址与默认权限设置。"""
    account = _account_from_token(conn, authorization)
    memberships = conn.execute(
        "SELECT roles FROM members WHERE account_id = ? AND kind = 'human' AND active = 1",
        (account["id"],),
    ).fetchall()
    if not any(ROLE_ADMIN in load_json(m["roles"], []) for m in memberships):
        raise ApiError("FORBIDDEN", "只有项目管理员可以创建新项目", 403)

    name = str(payload.get("name") or "").strip()
    raw_key = str(payload.get("project_key") or "").strip()
    if not name:
        raise ApiError("MISSING_FIELDS", "项目名称必填", 400)
    if len(name) > 60:
        raise ApiError("INVALID_NAME", "项目名称不得超过 60 字", 400)
    if not PROJECT_KEY_PATTERN.match(raw_key):
        raise ApiError("INVALID_PROJECT_KEY", "项目标识需为 2-32 位小写字母、数字或连字符", 400)
    project_key = raw_key
    if conn.execute("SELECT 1 FROM projects WHERE LOWER(project_key) = LOWER(?)", (project_key,)).fetchone():
        raise ApiError("PROJECT_KEY_TAKEN", "项目标识已被占用，请换一个", 409, {"project_key": project_key})

    now = utcnow()
    cur = conn.execute(
        "INSERT INTO projects(project_key, name, timezone, item_limit, min_fill, strategy_version, created_at) "
        "VALUES(?,?,?,?,?,1,?)",
        (project_key, name, "Asia/Shanghai", DEFAULT_ITEM_LIMIT, DEFAULT_MIN_FILL, now),
    )
    project_id = int(cur.lastrowid)
    conn.execute(
        "INSERT INTO strategy_versions(project_id, version, item_limit, min_fill, changed_by, created_at) "
        "VALUES(?,?,?,?,?,?)",
        (project_id, 1, DEFAULT_ITEM_LIMIT, DEFAULT_MIN_FILL, None, now),
    )
    display_name = account["display_name"] or account["username"]
    member = conn.execute(
        "INSERT INTO members(project_id, kind, name, account_id, roles, active, created_at) VALUES(?,?,?,?,?,1,?)",
        (project_id, "human", display_name, account["id"], dump_json([ROLE_ADMIN]), now),
    )
    member_id = int(member.lastrowid)
    project = conn.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
    audit(conn, project_id, member_id, "project_create", "project", project_key, None,
          {"name": name, "project_key": project_key, "item_limit": DEFAULT_ITEM_LIMIT,
           "min_fill": DEFAULT_MIN_FILL})
    feedback_path = f"/f/{project_key}"
    return _ok({
        "project": project_row(project),
        "member_id": member_id,
        "roles": [ROLE_ADMIN],
        "role_labels": [ROLE_LABELS.get(ROLE_ADMIN, ROLE_ADMIN)],
        "feedback_path": feedback_path,
        "feedback_url": str(request.base_url).rstrip("/") + feedback_path,
        "settings": {
            "item_limit": DEFAULT_ITEM_LIMIT,
            "min_fill": DEFAULT_MIN_FILL,
            "strategy_version": 1,
            "timezone": "Asia/Shanghai",
        },
        "next_steps": [
            "添加自然人成员并分配角色",
            "为成员签发 Agent 凭据（同一负责人可绑定多个 Agent）",
            "把公开反馈页地址发给客户，或由成员录入反馈",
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


def _status_snapshot(project: sqlite3.Row, member_count: int) -> dict:
    return {"status": project["status"], "name": project["name"], "member_count": member_count}


def _set_project_status(project_key: str, principal: Principal,
                        conn: sqlite3.Connection, *, archive: bool) -> dict:
    """归档/恢复：仅项目管理员、仅自然人；二次确认由前端弹窗完成，接口不再校验项目标识。"""
    require_project(principal, project_key)
    require_human(principal)
    if not can_manage_project(principal):
        raise ApiError("FORBIDDEN", "只有项目管理员可以归档或恢复项目", 403)
    project = principal.project
    archived = project["status"] == "ARCHIVED"
    if archive and archived:
        raise ApiError("PROJECT_ALREADY_ARCHIVED", "项目已归档", 409)
    if not archive and not archived:
        raise ApiError("PROJECT_NOT_ARCHIVED", "项目未归档，无需恢复", 409)
    member_count = int(conn.execute(
        "SELECT COUNT(*) FROM members WHERE project_id = ?", (principal.project_id,)
    ).fetchone()[0])
    before = _status_snapshot(project, member_count)
    new_status = "ARCHIVED" if archive else "ACTIVE"
    conn.execute("UPDATE projects SET status = ? WHERE id = ?", (new_status, principal.project_id))
    after = {**before, "status": new_status}
    audit(conn, principal.project_id, principal.member_id,
          "project_archive" if archive else "project_restore",
          "project", project_key, before, after)
    # 响应返回即代表归档/恢复已生效：在依赖收尾提交前显式提交，避免紧随其后的请求读到旧状态。
    conn.commit()
    return {"project_key": project_key, **after}


@router.post("/api/projects/{project_key}/archive")
def archive_project(project_key: str, principal: Principal = Depends(current_principal),
                    conn: sqlite3.Connection = Depends(get_db)):
    return _ok(_set_project_status(project_key, principal, conn, archive=True))


@router.post("/api/projects/{project_key}/restore")
def restore_project(project_key: str, principal: Principal = Depends(current_principal),
                    conn: sqlite3.Connection = Depends(get_db)):
    return _ok(_set_project_status(project_key, principal, conn, archive=False))


@router.get("/api/projects/{project_key}/members")
def list_members(project_key: str, principal: Principal = Depends(current_principal),
                 conn: sqlite3.Connection = Depends(get_db)):
    require_project(principal, project_key)
    rows = conn.execute("SELECT * FROM members WHERE project_id = ? ORDER BY kind, id",
                        (principal.project_id,)).fetchall()
    return _ok([member_row(conn, r) for r in rows])


@router.post("/api/projects/{project_key}/members/human")
def add_human_member(project_key: str, payload: dict, principal: Principal = Depends(current_principal),
                     conn: sqlite3.Connection = Depends(get_db)):
    if not can_manage_project(principal):
        raise ApiError("FORBIDDEN", "只有项目管理员可以管理成员", 403)
    require_project(principal, project_key)
    username = str(payload.get("username") or "").strip()
    password = str(payload.get("password") or "")
    display_name = str(payload.get("display_name") or username).strip()
    roles = [r for r in (payload.get("roles") or []) if r in VALID_ROLES and r != ROLE_AGENT]
    if not username or len(password) < 6:
        raise ApiError("MISSING_FIELDS", "用户名必填，密码至少 6 位", 400)
    if not roles:
        roles = [ROLE_OBSERVER]
    account = conn.execute("SELECT * FROM accounts WHERE username = ?", (username,)).fetchone()
    now = utcnow()
    if not account:
        cur = conn.execute(
            "INSERT INTO accounts(username, password_hash, display_name, created_at) VALUES(?,?,?,?)",
            (username, hash_password(password), display_name, now),
        )
        account_id = cur.lastrowid
    else:
        account_id = account["id"]
        if conn.execute("SELECT 1 FROM members WHERE project_id = ? AND account_id = ?",
                        (principal.project_id, account_id)).fetchone():
            raise ApiError("MEMBER_EXISTS", "该账号已是本项目成员", 409)
    cur = conn.execute(
        "INSERT INTO members(project_id, kind, name, account_id, roles, active, created_at) VALUES(?,?,?,?,?,1,?)",
        (principal.project_id, "human", display_name, account_id, dump_json(roles), now),
    )
    audit(conn, principal.project_id, principal.member_id, "member_create", "member", str(cur.lastrowid),
          None, {"kind": "human", "username": username, "roles": roles})
    data = member_row(conn, get_member(conn, cur.lastrowid))
    # 新账号与初始密码属于凭据：响应返回前提交，确保对方拿到账号后可立即登录。
    conn.commit()
    return _ok(data)


@router.post("/api/projects/{project_key}/members/agent")
def add_agent_member(project_key: str, payload: dict, request: Request,
                     principal: Principal = Depends(current_principal),
                     conn: sqlite3.Connection = Depends(get_db)):
    if not can_manage_project(principal):
        raise ApiError("FORBIDDEN", "只有项目管理员可以签发 Agent 凭据", 403)
    require_project(principal, project_key)
    name = str(payload.get("name") or "").strip()
    owner_id = payload.get("owner_member_id")
    roles = [r for r in (payload.get("roles") or []) if r in VALID_ROLES]
    if not name:
        raise ApiError("MISSING_FIELDS", "Agent 名称必填", 400)
    owner = conn.execute("SELECT * FROM members WHERE id = ? AND project_id = ? AND kind = 'human' AND active = 1",
                         (owner_id, principal.project_id)).fetchone()
    if not owner:
        raise ApiError("INVALID_OWNER", "Agent 必须绑定本项目的自然人负责人", 400)
    roles = sorted(set(roles) | {ROLE_AGENT})
    client_id = "agt_" + secrets.token_hex(8)
    secret = secrets.token_urlsafe(24)
    now = utcnow()
    cur = conn.execute(
        "INSERT INTO members(project_id, kind, name, owner_member_id, client_id, secret_hash, roles, active, created_at) "
        "VALUES(?,?,?,?,?,?,?,1,?)",
        (principal.project_id, "agent", name, owner_id, client_id, hash_secret(secret),
         dump_json(roles), now),
    )
    audit(conn, principal.project_id, principal.member_id, "agent_credential_issue", "member",
          str(cur.lastrowid), None, {"name": name, "owner_member_id": owner_id, "client_id": client_id})
    data = member_row(conn, get_member(conn, cur.lastrowid))
    credential = f"{client_id}.{secret}"
    data["credential"] = credential
    _attach_credential_config(data, request, credential, client_id)
    data["notice"] = "密钥与专属配置只在此刻展示一次，请立即保存"
    # 响应返回即代表凭据已生效：在依赖收尾提交之前显式提交，避免紧随其后的请求读到旧状态。
    conn.commit()
    return _ok(data)


@router.post("/api/projects/{project_key}/members/{member_id}/rotate-secret")
def rotate_secret(project_key: str, member_id: int, request: Request,
                  principal: Principal = Depends(current_principal),
                  conn: sqlite3.Connection = Depends(get_db)):
    if not can_manage_project(principal):
        raise ApiError("FORBIDDEN", "只有项目管理员可以轮换凭据", 403)
    require_project(principal, project_key)
    member = get_member(conn, member_id)
    if member["project_id"] != principal.project_id or member["kind"] != "agent":
        raise ApiError("MEMBER_NOT_FOUND", "Agent 成员不存在", 404)
    secret = secrets.token_urlsafe(24)
    conn.execute("UPDATE members SET secret_hash = ? WHERE id = ?", (hash_secret(secret), member_id))
    audit(conn, principal.project_id, principal.member_id, "agent_credential_rotate", "member",
          str(member_id), None, {"client_id": member["client_id"]})
    data = {"name": member["name"], "client_id": member["client_id"],
            "credential": f"{member['client_id']}.{secret}",
            "notice": "新密钥与专属配置只在此刻展示一次"}
    _attach_credential_config(data, request, data["credential"], member["client_id"])
    # 轮换响应一旦返回，新凭据必须立即可用、旧凭据必须立即失效。
    conn.commit()
    return _ok(data)


@router.post("/api/projects/{project_key}/members/{member_id}/toggle")
def toggle_member(project_key: str, member_id: int, principal: Principal = Depends(current_principal),
                  conn: sqlite3.Connection = Depends(get_db)):
    if not can_manage_project(principal):
        raise ApiError("FORBIDDEN", "只有项目管理员可以停用成员", 403)
    require_project(principal, project_key)
    member = get_member(conn, member_id)
    if member["project_id"] != principal.project_id:
        raise ApiError("MEMBER_NOT_FOUND", "成员不存在", 404)
    if member["account_id"] and member["account_id"] == principal.account_id:
        raise ApiError("CANNOT_DISABLE_SELF", "不能停用自己", 400)
    new_value = 0 if member["active"] else 1
    conn.execute("UPDATE members SET active = ? WHERE id = ?", (new_value, member_id))
    audit(conn, principal.project_id, principal.member_id, "member_toggle", "member", str(member_id),
          {"active": bool(member["active"])}, {"active": bool(new_value)})
    # 停用/启用同样属于凭据生命周期：响应返回前提交，避免停用后旧凭据仍短暂可用。
    conn.commit()
    return _ok(member_row(conn, get_member(conn, member_id)))


@router.put("/api/projects/{project_key}/settings")
def update_settings(project_key: str, payload: dict, principal: Principal = Depends(current_principal),
                    conn: sqlite3.Connection = Depends(get_db)):
    if not can_manage_project(principal):
        raise ApiError("FORBIDDEN", "只有项目管理员可以修改项目配置", 403)
    require_project(principal, project_key)
    item_limit = int(payload.get("item_limit", principal.project["item_limit"]))
    min_fill = int(payload.get("min_fill", principal.project["min_fill"]))
    if item_limit < 1 or min_fill < 1:
        raise ApiError("INVALID_SETTINGS", "条目数上限与最小填充必须大于 0", 400)
    if min_fill > item_limit:
        raise ApiError("INVALID_SETTINGS", "最小填充不能大于条目数上限", 400)
    feedback_secret = payload.get("feedback_secret", principal.project["feedback_secret"])
    next_version = int(principal.project["strategy_version"]) + 1
    now = utcnow()
    conn.execute(
        "UPDATE projects SET item_limit = ?, min_fill = ?, feedback_secret = ?, strategy_version = ? WHERE id = ?",
        (item_limit, min_fill, feedback_secret, next_version, principal.project_id),
    )
    conn.execute(
        "INSERT INTO strategy_versions(project_id, version, item_limit, min_fill, changed_by, created_at) "
        "VALUES(?,?,?,?,?,?)",
        (principal.project_id, next_version, item_limit, min_fill, principal.member_id, now),
    )
    project = conn.execute("SELECT * FROM projects WHERE id = ?", (principal.project_id,)).fetchone()
    audit(conn, principal.project_id, principal.member_id, "project_settings_update", "project",
          principal.project["project_key"],
          {"item_limit": principal.project["item_limit"], "min_fill": principal.project["min_fill"],
           "strategy_version": principal.project["strategy_version"]},
          {"item_limit": item_limit, "min_fill": min_fill, "strategy_version": next_version})
    return _ok(project_row(project))


@router.get("/api/projects/{project_key}/audit")
def audit_list(project_key: str, principal: Principal = Depends(current_principal),
               conn: sqlite3.Connection = Depends(get_db)):
    require_project(principal, project_key)
    rows = conn.execute(
        "SELECT a.*, m.name AS actor_name FROM audit_logs a LEFT JOIN members m ON m.id = a.actor_member_id "
        "WHERE a.project_id = ? ORDER BY a.id DESC LIMIT 100",
        (principal.project_id,),
    ).fetchall()
    return _ok([
        {
            "action": r["action"],
            "object_type": r["object_type"],
            "object_id": r["object_id"],
            "actor_name": r["actor_name"],
            "before": load_json(r["before_value"], None),
            "after": load_json(r["after_value"], None),
            "created_at": r["created_at"],
        }
        for r in rows
    ])


@router.get("/api/notifications")
def notifications(principal: Principal = Depends(current_principal), conn: sqlite3.Connection = Depends(get_db)):
    scan_reminders(conn)
    rows = conn.execute(
        "SELECT * FROM notifications WHERE project_id = ? AND member_id = ? ORDER BY id DESC LIMIT 50",
        (principal.project_id, principal.member_id),
    ).fetchall()
    return _ok([
        {
            "id": r["id"], "type": r["type"], "message": r["message"],
            "object_type": r["object_type"], "object_id": r["object_id"],
            "created_at": r["created_at"], "read": bool(r["read_at"]),
        }
        for r in rows
    ])


@router.post("/api/notifications/read")
def mark_notifications_read(principal: Principal = Depends(current_principal),
                            conn: sqlite3.Connection = Depends(get_db)):
    conn.execute("UPDATE notifications SET read_at = ? WHERE project_id = ? AND member_id = ? AND read_at IS NULL",
                 (utcnow(), principal.project_id, principal.member_id))
    return _ok({"read": True})
