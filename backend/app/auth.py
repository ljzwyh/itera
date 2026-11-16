"""认证与权限：自然人会话 token、Agent 凭据 token，权限只在核内判定。"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from fastapi import Depends, Header

from .common import ApiError, load_json, utcnow
from .config import SESSION_TTL_HOURS
from .constants import (
    ROLE_ADMIN,
    ROLE_AGENT,
    ROLE_EXECUTOR,
    ROLE_OBSERVER,
    ROLE_REQUIREMENT_ADMIN,
    ROLE_REVIEWER,
)
from .database import get_db

PBKDF2_ROUNDS = 120_000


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
    def roles(self) -> list[str]:
        return load_json(self.member["roles"], [])

    @property
    def is_admin(self) -> bool:
        return ROLE_ADMIN in self.roles

    @property
    def effective_roles(self) -> list[str]:
        """本人角色与所属自然人角色的并集，去重且保持稳定顺序。"""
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
            owner = conn.execute("SELECT roles FROM members WHERE id = ?", (row["owner_member_id"],)).fetchone()
            if owner:
                owner_roles = tuple(load_json(owner["roles"], []))
        return Principal(member=row, project=project, is_agent=True, owner_roles=owner_roles)

    row = conn.execute("SELECT * FROM sessions WHERE token = ?", (token,)).fetchone()
    if not row or row["expires_at"] < utcnow():
        raise ApiError("UNAUTHENTICATED", "会话已失效，请重新登录", 401)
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


def current_principal(
    authorization: str | None = Header(default=None),
    x_project_key: str | None = Header(default=None),
    conn: sqlite3.Connection = Depends(get_db),
) -> Principal:
    token = _parse_bearer(authorization)
    return resolve_principal(conn, token, x_project_key)


def is_observer(p: Principal) -> bool:
    """观察者只读：角色集合包含 observer 即成立，不要求恰好只有 observer。

    Agent 的角色还会与所属自然人的角色叠加：负责人是观察者时，其 Agent 同样只读。
    """
    return ROLE_OBSERVER in p.effective_roles


def require_project(p: Principal, project_key: str) -> None:
    if p.project["project_key"] != project_key:
        raise ApiError("PROJECT_MISMATCH", "项目上下文不一致", 403)


def can_evaluate(p: Principal) -> bool:
    return not is_observer(p)


def require_not_observer(p: Principal) -> None:
    if is_observer(p):
        raise ApiError("FORBIDDEN", "观察者只读，不能写入", 403, {"required_role": "非观察者"})


def require_human(p: Principal) -> None:
    if p.is_agent:
        raise ApiError("FORBIDDEN", "该操作仅限自然人成员", 403)


def require_role(p: Principal, *roles: str, allow_admin: bool = True) -> None:
    if allow_admin and p.is_admin:
        return
    if any(r in p.roles for r in roles):
        return
    raise ApiError("FORBIDDEN", "权限不足", 403, {"required_role": list(roles)})


def require_human_role(p: Principal, *roles: str) -> None:
    require_human(p)
    require_role(p, *roles)


def can_promote(p: Principal) -> bool:
    return (not p.is_agent) and not is_observer(p)


def can_create_iteration(p: Principal) -> bool:
    return bool({ROLE_ADMIN, ROLE_REQUIREMENT_ADMIN, ROLE_EXECUTOR} & set(p.roles))


def can_review(p: Principal) -> bool:
    return p.is_admin or p.has(ROLE_REVIEWER)


def can_take(p: Principal) -> bool:
    return p.is_admin or p.has(ROLE_EXECUTOR)


def can_manage_project(p: Principal) -> bool:
    return p.is_admin


def can_submit_iteration_item(p: Principal) -> bool:
    return not is_observer(p)


def member_summary(conn: sqlite3.Connection, member_id: int | None) -> dict | None:
    if not member_id:
        return None
    row = conn.execute("SELECT * FROM members WHERE id = ?", (member_id,)).fetchone()
    if not row:
        return None
    owner = None
    if row["owner_member_id"]:
        owner_row = conn.execute("SELECT name FROM members WHERE id = ?", (row["owner_member_id"],)).fetchone()
        owner = owner_row["name"] if owner_row else None
    return {
        "member_id": int(row["id"]),
        "name": row["name"],
        "kind": row["kind"],
        "owner_member_id": int(row["owner_member_id"]) if row["owner_member_id"] else None,
        "owner_name": owner,
        "roles": load_json(row["roles"], []),
    }


def agent_member_id_of(p: Principal) -> int:
    if not p.is_agent:
        raise ApiError("FORBIDDEN", "该命令仅限 Agent 凭据调用", 403)
    return p.member_id


def ensure_agent_role(p: Principal, role: str) -> None:
    if p.is_agent and ROLE_AGENT not in p.roles:
        raise ApiError("FORBIDDEN", "Agent 缺少必要角色", 403, {"required_role": role})
