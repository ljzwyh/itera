"""认证与权限：自然人会话 token、Agent 凭据 token，权限只在核内判定。"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from fastapi import Depends, Header, Request

from .common import ApiError, load_json, utcnow
from .config import SESSION_TTL_HOURS
from .constants import (
    ROLE_ADMIN,
    ROLE_AGENT,
    ROLE_CONTRIBUTOR,
    ROLE_EXECUTOR,
    ROLE_REQUIREMENT_ADMIN,
    ROLE_REVIEWER,
)
from .database import get_db

PBKDF2_ROUNDS = 120_000

# 管理类角色：Agent 行使该类角色时不得超出所属自然人的角色范围。
MANAGEMENT_ROLES = {ROLE_ADMIN, ROLE_REQUIREMENT_ADMIN}
WRITE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}


def hash_password(password: str, salt: str | None = None) -> str:
    salt = salt or secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), PBKDF2_ROUNDS).hex()
    return f"pbkdf2_sha256${PBKDF2_ROUNDS}${salt}${digest}"


def verify_password(password: str, encoded: str) -> bool:
    try:
        _, rounds, salt, digest = encoded.split("$", 3)
        calc = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), int(rounds)).hex()
        return hmac.compare_digest(calc, digest)
    except (ValueError, TypeError):
        return False


def hash_secret(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


def new_session(conn: sqlite3.Connection, account_id: int) -> dict:
    token = "sess_" + secrets.token_urlsafe(32)
    created = datetime.now(timezone.utc)
    expires = created + timedelta(hours=SESSION_TTL_HOURS)
    conn.execute(
        "INSERT INTO sessions(token, account_id, created_at, expires_at) VALUES(?,?,?,?)",
        (token, account_id, created.isoformat(timespec="seconds"), expires.isoformat(timespec="seconds")),
    )
    return {"token": token, "expires_at": expires.isoformat(timespec="seconds")}


@dataclass
class Principal:
    member: sqlite3.Row
    project: sqlite3.Row
    account_id: int | None = None
    is_agent: bool = False
    # Agent 所属自然人的角色；用于权限叠加判定（Agent 的行为视为负责人的行为）。
    owner_roles: tuple[str, ...] = ()

    @property
    def member_id(self) -> int:
        return int(self.member["id"])

    @property
    def project_id(self) -> int:
        return int(self.project["id"])

    @property
    def stored_roles(self) -> list[str]:
        """成员记录上保存的角色（Agent 为签发与授权得到的角色集合）。"""
        return load_json(self.member["roles"], [])

    @property
    def roles(self) -> list[str]:
        """Agent 的有效角色是自身角色与所属自然人当前角色的交集，自然人失权后即时收敛。"""
        stored = load_json(self.member["roles"], [])
        if not self.is_agent:
            return stored
        owned = set(self.owner_roles)
        return [r for r in stored if r == ROLE_AGENT or r in owned]

    @property
    def is_admin(self) -> bool:
        return self.has_authority(ROLE_ADMIN)

    def has_authority(self, role: str) -> bool:
        """管理类角色需与所属自然人角色取交集；执行类角色同样受交集约束。"""
        if role not in self.roles:
            return False
        if self.is_agent and role in MANAGEMENT_ROLES:
            return role in self.owner_roles
        return True

    @property
    def effective_roles(self) -> list[str]:
        """本人角色与所属自然人角色的并集，用于展示与提交场景的兼容判断。"""
        seen: dict[str, None] = {}
        for role in (*self.roles, *self.owner_roles):
            seen.setdefault(role, None)
        return list(seen)

    def has(self, role: str) -> bool:
        return role in self.roles

    @property
    def display_name(self) -> str:
        return self.member["name"]

    @property
    def owner_member_id(self) -> int | None:
        value = self.member["owner_member_id"]
        return int(value) if value else None


def _parse_bearer(authorization: str | None) -> str:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise ApiError("UNAUTHENTICATED", "缺少 Bearer 凭据", 401)
    return authorization[7:].strip()


def entry_channel(request: Request, principal) -> str:
    """按入口判定提交通道：Agent 命令固定 MCP，内置页面按固定标记记为网页，其余自然人接口记为接口。"""
    if getattr(principal, "is_agent", False):
        return "MCP"
    if str(request.headers.get("x-itera-client") or "").strip().lower() == "web":
        return "WEB"
    return "NATURAL_API"


def resolve_principal(conn: sqlite3.Connection, token: str, project_key: str | None) -> Principal:
    if "." in token and not token.startswith("sess_"):
        client_id, secret = token.split(".", 1)
        row = conn.execute(
            "SELECT * FROM members WHERE client_id = ? AND kind = 'agent'",
            (client_id,),
        ).fetchone()
        if not row or not row["active"] or not hmac.compare_digest(row["secret_hash"] or "", hash_secret(secret)):
            raise ApiError("UNAUTHENTICATED", "Agent 凭据无效或已停用", 401)
        project = conn.execute("SELECT * FROM projects WHERE id = ?", (row["project_id"],)).fetchone()
        if project_key and project["project_key"] != project_key:
            raise ApiError("NOT_MEMBER_OF_PROJECT", "Agent 不属于该项目", 403)
        owner_roles: tuple[str, ...] = ()
        if row["owner_member_id"]:
            owner = conn.execute(
                "SELECT m.*, a.active AS account_active FROM members m "
                "LEFT JOIN accounts a ON a.id = m.account_id WHERE m.id = ?",
                (row["owner_member_id"],),
            ).fetchone()
            # 所属自然人被停用、移出项目或与 Agent 不在同一项目时，其 Agent 凭据同步失效。
            if (not owner or not owner["active"] or owner["removed_at"]
                    or int(owner["project_id"]) != int(row["project_id"])
                    or (owner["account_id"] and not owner["account_active"])):
                raise ApiError("AGENT_OWNER_INACTIVE", "所属自然人已停用或移出项目，Agent 凭据同步失效", 403)
            owner_roles = tuple(load_json(owner["roles"], []))
        return Principal(member=row, project=project, is_agent=True, owner_roles=owner_roles)

    row = conn.execute(
        "SELECT s.token, s.expires_at, s.account_id, a.active AS account_active "
        "FROM sessions s JOIN accounts a ON a.id = s.account_id WHERE s.token = ?",
        (token,),
    ).fetchone()
    if not row or row["expires_at"] < utcnow():
        raise ApiError("UNAUTHENTICATED", "会话已失效，请重新登录", 401)
    if not row["account_active"]:
        raise ApiError("ACCOUNT_DISABLED", "账号已停用，请联系系统管理员", 403)
    if not project_key:
        raise ApiError("PROJECT_REQUIRED", "缺少 X-Project-Key 请求头", 400)
    project = conn.execute("SELECT * FROM projects WHERE project_key = ?", (project_key,)).fetchone()
    if not project:
        raise ApiError("PROJECT_NOT_FOUND", "项目不存在", 404)
    member = conn.execute(
        "SELECT * FROM members WHERE project_id = ? AND account_id = ? AND kind = 'human' AND active = 1",
        (project["id"], row["account_id"]),
    ).fetchone()
    if not member:
        raise ApiError("NOT_MEMBER_OF_PROJECT", "当前账号不是该项目成员", 403)
    return Principal(member=member, project=project, account_id=int(row["account_id"]))


def enforce_project_status(p: Principal, request: Request) -> None:
    """归档项目只读：写请求与 Agent 命令一律拒绝，归档/恢复接口交由处理器给出明确拒绝码。"""
    if p.project["status"] != "ARCHIVED":
        return
    path = request.url.path
    if path.endswith(("/archive", "/restore")):
        return
    if request.method in WRITE_METHODS or path.startswith(("/commands/", "/api/commands/")):
        raise ApiError("PROJECT_ARCHIVED", "项目已归档，仅可查看历史数据", 403,
                       {"project_key": p.project["project_key"], "status": "ARCHIVED"})


def current_principal(
    request: Request,
    authorization: str | None = Header(default=None),
    x_project_key: str | None = Header(default=None),
    conn: sqlite3.Connection = Depends(get_db),
) -> Principal:
    token = _parse_bearer(authorization)
    principal = resolve_principal(conn, token, x_project_key)
    enforce_project_status(principal, request)
    return principal


@dataclass
class SystemPrincipal:
    """系统级管理员身份：只承载账号与人事/项目分配权，不带任何项目内角色。"""

    account: sqlite3.Row

    @property
    def account_id(self) -> int:
        return int(self.account["id"])

    @property
    def system_role(self) -> str | None:
        return self.account["system_role"]

    @property
    def is_super_admin(self) -> bool:
        return self.account["system_role"] == "super_admin"

    @property
    def display_name(self) -> str:
        return self.account["display_name"]


def current_system_principal(
    authorization: str | None = Header(default=None),
    conn: sqlite3.Connection = Depends(get_db),
) -> SystemPrincipal:
    """系统管理接口的鉴权：必须是已启用的超管或子管理员。"""
    token = _parse_bearer(authorization)
    row = conn.execute(
        "SELECT a.* FROM sessions s JOIN accounts a ON a.id = s.account_id WHERE s.token = ?",
        (token,),
    ).fetchone()
    if not row:
        raise ApiError("UNAUTHENTICATED", "会话已失效，请重新登录", 401)
    session = conn.execute("SELECT expires_at FROM sessions WHERE token = ?", (token,)).fetchone()
    if not session or session["expires_at"] < utcnow():
        raise ApiError("UNAUTHENTICATED", "会话已失效，请重新登录", 401)
    if not row["active"]:
        raise ApiError("ACCOUNT_DISABLED", "账号已停用，请联系系统管理员", 403)
    if row["system_role"] not in ("super_admin", "sub_admin"):
        raise ApiError("FORBIDDEN", "需要系统管理员权限", 403, {"required_role": ["super_admin", "sub_admin"]})
    return SystemPrincipal(account=row)


def require_super_admin(p: SystemPrincipal) -> None:
    if not p.is_super_admin:
        raise ApiError("FORBIDDEN", "该操作仅限超级管理员", 403, {"required_role": "super_admin"})


FUNCTIONAL_ROLES = frozenset({ROLE_ADMIN, ROLE_REQUIREMENT_ADMIN, ROLE_REVIEWER, ROLE_EXECUTOR,
                              ROLE_CONTRIBUTOR})


def has_functional_role(roles) -> bool:
    """是否具备任一功能角色。

    「提交者」属于功能角色：可提交反馈与需求/BUG，并可编辑自己创建的内容。
    无功能角色的项目成员只读。
    """
    return bool(set(roles) & FUNCTIONAL_ROLES)


def is_read_only(p: Principal) -> bool:
    """项目成员没有功能角色即只读；Agent 以自身与所属自然人的角色交集为准。"""
    return not has_functional_role(p.roles)


def require_write_access(p: Principal, message: str | None = None) -> None:
    if is_read_only(p):
        raise ApiError(
            "FORBIDDEN",
            message or "项目成员无功能角色，仅可查看；如需提交需求/BUG，请联系项目负责人分配功能角色（含提交者）",
            403,
            {"required_role": "功能角色（含提交者）"},
        )


@dataclass
class Submitter:
    """提交场景的主体：项目成员、开放项目下的非成员账号，或 Agent。"""

    account: sqlite3.Row | None
    project: sqlite3.Row
    member: sqlite3.Row | None
    is_agent: bool = False
    effective_roles: tuple[str, ...] | None = None

    @property
    def project_id(self) -> int:
        return int(self.project["id"])

    @property
    def account_id(self) -> int | None:
        return int(self.account["id"]) if self.account else None

    @property
    def member_id(self) -> int | None:
        return int(self.member["id"]) if self.member else None

    @property
    def roles(self) -> list[str]:
        if self.effective_roles is not None:
            return list(self.effective_roles)
        return load_json(self.member["roles"], []) if self.member else []


def current_submitter(
    request: Request,
    project_key: str,
    authorization: str | None = Header(default=None),
    conn: sqlite3.Connection = Depends(get_db),
) -> Submitter:
    """提交入口鉴权：成员可用；开放项目下任意已启用账号可用；封闭项目拒绝非成员。"""
    token = _parse_bearer(authorization)
    if "." in token and not token.startswith("sess_"):
        principal = resolve_principal(conn, token, project_key)
        enforce_project_status(principal, request)
        return Submitter(account=None, project=principal.project, member=principal.member,
                         is_agent=True, effective_roles=tuple(principal.effective_roles))

    row = conn.execute(
        "SELECT s.expires_at, a.* FROM sessions s JOIN accounts a ON a.id = s.account_id WHERE s.token = ?",
        (token,),
    ).fetchone()
    if not row or row["expires_at"] < utcnow():
        raise ApiError("UNAUTHENTICATED", "会话已失效，请重新登录", 401)
    if not row["active"]:
        raise ApiError("ACCOUNT_DISABLED", "账号已停用，请联系系统管理员", 403)
    project = conn.execute("SELECT * FROM projects WHERE project_key = ?", (project_key,)).fetchone()
    if not project:
        raise ApiError("PROJECT_NOT_FOUND", "项目不存在", 404)
    member = conn.execute(
        "SELECT * FROM members WHERE project_id = ? AND account_id = ? AND kind = 'human' AND active = 1",
        (project["id"], row["id"]),
    ).fetchone()
    if not member and project["access_mode"] != "OPEN":
        raise ApiError("NOT_MEMBER_OF_PROJECT", "该项目未开放，仅项目成员可以提交", 403,
                       {"project_key": project_key, "access_mode": project["access_mode"]})
    if project["status"] == "ARCHIVED":
        raise ApiError("PROJECT_ARCHIVED", "项目已归档，不能提交", 403)
    return Submitter(account=row, project=project, member=member)


def require_project(p: Principal, project_key: str) -> None:
    if p.project["project_key"] != project_key:
        raise ApiError("PROJECT_MISMATCH", "项目上下文不一致", 403)


def can_evaluate(p: Principal) -> bool:
    return not is_read_only(p)


def require_human(p: Principal) -> None:
    if p.is_agent:
        raise ApiError("FORBIDDEN", "该操作仅限自然人成员", 403)


def require_role(p: Principal, *roles: str, allow_admin: bool = True) -> None:
    require_write_access(p)
    if allow_admin and p.is_admin:
        return
    if any(p.has_authority(r) for r in roles):
        return
    raise ApiError("FORBIDDEN", "权限不足", 403, {"required_role": list(roles)})


def require_human_role(p: Principal, *roles: str) -> None:
    require_human(p)
    require_role(p, *roles)


def can_promote(p: Principal) -> bool:
    """反馈转正属于管理动作：仅负责人或需求管理员可以执行，无功能角色成员不可。"""
    return (not p.is_agent) and (not is_read_only(p)) and (p.is_admin or p.has_authority(ROLE_REQUIREMENT_ADMIN))


def can_close_feedback(p: Principal) -> bool:
    """反馈结案属于管理动作：负责人或需求管理员可执行，无功能角色成员不可。

    Agent 与自然人同口径：Agent 需同时满足自身角色与所属自然人当前角色的交集；
    额外的项目开关与本人确认条件在服务层校验。
    """
    return (not is_read_only(p)) and (p.is_admin or p.has_authority(ROLE_REQUIREMENT_ADMIN))


def can_create_iteration(p: Principal) -> bool:
    if is_read_only(p):
        return False
    return p.has(ROLE_EXECUTOR) or p.has_authority(ROLE_ADMIN) or p.has_authority(ROLE_REQUIREMENT_ADMIN)


def can_review(p: Principal) -> bool:
    return (not is_read_only(p)) and (p.is_admin or p.has(ROLE_REVIEWER))


def can_take(p: Principal) -> bool:
    return (not is_read_only(p)) and (p.is_admin or p.has(ROLE_EXECUTOR))


def can_manage_project(p: Principal) -> bool:
    """项目负责人拥有本项目最大管理权；角色集合里叠加历史只读标记不削弱其管理权。"""
    return p.is_admin


def can_submit_iteration_item(p: Principal) -> bool:
    return not is_read_only(p)


def member_summary(conn: sqlite3.Connection, member_id: int | None) -> dict | None:
    if not member_id:
        return None
    row = conn.execute("SELECT * FROM members WHERE id = ?", (member_id,)).fetchone()
    if not row:
        return None
    owner = None
    owner_deleted = False
    if row["owner_member_id"]:
        owner_row = conn.execute("SELECT name, deleted_at FROM members WHERE id = ?",
                                 (row["owner_member_id"],)).fetchone()
        owner = owner_row["name"] if owner_row else None
        owner_deleted = bool(owner_row["deleted_at"]) if owner_row else False
    account_username = None
    if row["account_id"]:
        account_row = conn.execute("SELECT username FROM accounts WHERE id = ?", (row["account_id"],)).fetchone()
        account_username = account_row["username"] if account_row else None
    # 账号已彻底删除：历史位置显示「原名称（已删除）」，不再关联账号或成员。
    deleted = bool(row["deleted_at"])
    return {
        "member_id": int(row["id"]),
        "name": f"{row['name']}（已删除）" if deleted else row["name"],
        "kind": row["kind"],
        "deleted": deleted,
        "account_id": int(row["account_id"]) if row["account_id"] else None,
        "account_username": account_username,
        "owner_member_id": int(row["owner_member_id"]) if row["owner_member_id"] else None,
        "owner_name": f"{owner}（已删除）" if owner and owner_deleted else owner,
        "roles": load_json(row["roles"], []),
    }


def agent_member_id_of(p: Principal) -> int:
    if not p.is_agent:
        raise ApiError("FORBIDDEN", "该命令仅限 Agent 凭据调用", 403)
    return p.member_id


def ensure_agent_role(p: Principal, role: str) -> None:
    if p.is_agent and ROLE_AGENT not in p.roles:
        raise ApiError("FORBIDDEN", "Agent 缺少必要角色", 403, {"required_role": role})
