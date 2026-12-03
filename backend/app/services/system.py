"""系统级账号、组织架构与存量数据迁移。

系统级角色只承载人事与项目分配权，与项目内角色完全独立：
- super_admin：系统内唯一，由部署环境变量承接。
- sub_admin：由超管分配与收回，不能管理其他子管理员。
"""

from __future__ import annotations

import sqlite3

from ..auth import hash_password, verify_password
from ..common import ApiError, dump_json, load_json, utcnow
from ..config import SUPER_ADMIN_DISPLAY_NAME, SUPER_ADMIN_PASSWORD, SUPER_ADMIN_USERNAME
from ..constants import ROLE_ADMIN
from ..store import record_member_exit

SYSTEM_ROLES = ("super_admin", "sub_admin")


def system_audit(
    conn: sqlite3.Connection,
    actor_account_id: int | None,
    action: str,
    object_type: str,
    object_id: str,
    before: dict | None = None,
    after: dict | None = None,
) -> None:
    actor_name = None
    if actor_account_id:
        actor = conn.execute("SELECT display_name FROM accounts WHERE id = ?", (actor_account_id,)).fetchone()
        actor_name = actor["display_name"] if actor else None
    conn.execute(
        "INSERT INTO system_audit_logs(actor_account_id, actor_name, action, object_type, object_id, "
        "before_value, after_value, created_at) VALUES(?,?,?,?,?,?,?,?)",
        (
            actor_account_id,
            actor_name,
            action,
            object_type,
            object_id,
            dump_json(before) if before is not None else None,
            dump_json(after) if after is not None else None,
            utcnow(),
        ),
    )


def _normalize_super_admin_display_name(conn: sqlite3.Connection, account_id: int, before_name: str) -> None:
    """超管显示名固定为「超管」：账号与既有项目成员快照一并归一。"""
    if before_name != SUPER_ADMIN_DISPLAY_NAME:
        conn.execute("UPDATE accounts SET display_name = ? WHERE id = ?",
                     (SUPER_ADMIN_DISPLAY_NAME, account_id))
        system_audit(conn, account_id, "super_admin_rename", "account", str(account_id),
                     {"display_name": before_name}, {"display_name": SUPER_ADMIN_DISPLAY_NAME})
    conn.execute("UPDATE members SET name = ? WHERE account_id = ? AND kind = 'human'",
                 (SUPER_ADMIN_DISPLAY_NAME, account_id))


def bootstrap_super_admin(conn: sqlite3.Connection) -> dict:
    """按环境变量承接并同步超管：账号、密码与显示名都以环境变量为准，不重复建号。

    部署时数据卷里已有旧库也会在每次启动时同步，解决“改了环境变量密码却不生效”的问题。
    """
    existing = conn.execute("SELECT * FROM accounts WHERE system_role = 'super_admin'").fetchone()

    if not SUPER_ADMIN_USERNAME or not SUPER_ADMIN_PASSWORD:
        if existing:
            _normalize_super_admin_display_name(conn, int(existing["id"]), existing["display_name"])
            return {"status": "exists", "account_id": int(existing["id"]), "username": existing["username"]}
        return {
            "status": "missing_config",
            "message": "未配置 ITERA_SUPER_ADMIN_USERNAME / ITERA_SUPER_ADMIN_PASSWORD，当前没有可用的系统超管",
        }

    if len(SUPER_ADMIN_PASSWORD) < 6:
        return {"status": "invalid_password", "message": "ITERA_SUPER_ADMIN_PASSWORD 至少 6 位"}

    action = "super_admin_sync"
    if existing:
        target = existing
    else:
        account = conn.execute("SELECT * FROM accounts WHERE username = ?", (SUPER_ADMIN_USERNAME,)).fetchone()
        if account:
            # 存量账号升级为超管：沿用同一账号，凭据按环境变量同步。
            target = account
            action = "super_admin_promote"
        else:
            cur = conn.execute(
                "INSERT INTO accounts(username, password_hash, display_name, system_role, active, created_at) "
                "VALUES(?,?,?,'super_admin',1,?)",
                (SUPER_ADMIN_USERNAME, hash_password(SUPER_ADMIN_PASSWORD),
                 SUPER_ADMIN_DISPLAY_NAME, utcnow()),
            )
            target = conn.execute("SELECT * FROM accounts WHERE id = ?", (cur.lastrowid,)).fetchone()
            action = "super_admin_create"

    username = target["username"]
    username_conflict = False
    if username != SUPER_ADMIN_USERNAME:
        clash = conn.execute(
            "SELECT 1 FROM accounts WHERE username = ? AND id <> ?", (SUPER_ADMIN_USERNAME, target["id"])
        ).fetchone()
        if clash:
            # 目标用户名已被其他账号占用：保留原用户名，其余凭据照常同步，避免误伤他人账号。
            username_conflict = True
        else:
            username = SUPER_ADMIN_USERNAME

    password_changed = not verify_password(SUPER_ADMIN_PASSWORD, target["password_hash"])
    before = {"username": target["username"], "display_name": target["display_name"]}
    conn.execute(
        "UPDATE accounts SET username = ?, password_hash = ?, display_name = ?, system_role = 'super_admin', active = 1 "
        "WHERE id = ?",
        (username, hash_password(SUPER_ADMIN_PASSWORD), SUPER_ADMIN_DISPLAY_NAME, target["id"]),
    )
    conn.execute("UPDATE members SET name = ? WHERE account_id = ? AND kind = 'human'",
                 (SUPER_ADMIN_DISPLAY_NAME, target["id"]))
    after = {"username": username, "display_name": SUPER_ADMIN_DISPLAY_NAME,
             "password_synced": password_changed, "username_conflict": username_conflict}
    if before != {"username": after["username"], "display_name": after["display_name"]} or password_changed:
        system_audit(conn, int(target["id"]), action, "account", str(int(target["id"])), before, after)

    status = action.replace("super_admin_", "")
    if action == "super_admin_sync" and not password_changed and not username_conflict \
            and target["username"] == SUPER_ADMIN_USERNAME and target["display_name"] == SUPER_ADMIN_DISPLAY_NAME:
        status = "exists"
    return {
        "status": status,
        "account_id": int(target["id"]),
        "username": username,
        "username_conflict": username_conflict,
        "password_synced": password_changed,
    }


def _agent_rows_of(conn: sqlite3.Connection, human_member_ids: list[int]) -> list[sqlite3.Row]:
    if not human_member_ids:
        return []
    marks = ",".join("?" * len(human_member_ids))
    return conn.execute(
        f"SELECT m.*, p.project_key FROM members m JOIN projects p ON p.id = m.project_id "
        f"WHERE m.kind = 'agent' AND m.owner_member_id IN ({marks}) ORDER BY m.id",
        human_member_ids,
    ).fetchall()


def account_deletion_impact(conn: sqlite3.Connection, account_id: int) -> dict:
    """删除账号前的影响范围：项目成员关系、名下 Agent、需要接管的项目。"""
    target = conn.execute("SELECT * FROM accounts WHERE id = ?", (account_id,)).fetchone()
    if not target:
        raise ApiError("ACCOUNT_NOT_FOUND", "账号不存在", 404, {"account_id": account_id})
    humans = conn.execute(
        "SELECT m.*, p.project_key, p.name AS project_name, p.status AS project_status "
        "FROM members m JOIN projects p ON p.id = m.project_id "
        "WHERE m.account_id = ? AND m.kind = 'human' AND m.removed_at IS NULL ORDER BY m.id",
        (account_id,),
    ).fetchall()
    all_human_rows = conn.execute(
        "SELECT id FROM members WHERE account_id = ? AND kind = 'human'", (account_id,)
    ).fetchall()
    # 已移出的成员关系不作为“所属项目”展示，但其名下 Agent 仍会随账号删除，需一并列出。
    agents = _agent_rows_of(conn, [int(r["id"]) for r in all_human_rows])
    # 前置检测：名下 Agent 若正在执行未结束迭代，删除会让迭代停在无执行主理的状态，仅供提示，不阻断删除。
    agent_iterations: list[dict] = []
    if agents:
        marks = ",".join("?" * len(agents))
        agent_iterations = [
            {"iteration_no": r["iteration_no"], "project_key": r["project_key"],
             "status": r["status"], "executor": r["executor_name"]}
            for r in conn.execute(
                f"SELECT i.iteration_no, i.status, p.project_key, m.name AS executor_name "
                f"FROM iterations i JOIN projects p ON p.id = i.project_id "
                f"JOIN members m ON m.id = i.executor_member_id "
                f"WHERE i.executor_member_id IN ({marks}) AND i.status NOT IN ('RELEASED', 'ABORTED') "
                f"ORDER BY i.id",
                [int(r["id"]) for r in agents],
            ).fetchall()
        ]
    lead_projects = [
        {"project_key": r["project_key"], "project_name": r["project_name"]}
        for r in humans if ROLE_ADMIN in load_json(r["roles"], [])
    ]
    return {
        "account": {
            "account_id": int(target["id"]),
            "username": target["username"],
            "display_name": target["display_name"],
            "system_role": target["system_role"],
        },
        "memberships": [
            {
                "project_key": r["project_key"],
                "project_name": r["project_name"],
                "member_id": int(r["id"]),
                "roles": load_json(r["roles"], []),
                "active": bool(r["active"]),
            }
            for r in humans
        ],
        "lead_projects": lead_projects,
        "agents": [
            {
                "member_id": int(r["id"]),
                "name": r["name"],
                "client_id": r["client_id"],
                "project_key": r["project_key"],
                "active": bool(r["active"]),
            }
            for r in agents
        ],
        "agent_count": len(agents),
        "membership_count": len(humans),
        "agent_active_iterations": agent_iterations,
    }


def delete_account(conn: sqlite3.Connection, actor_account_id: int, account_id: int) -> dict:
    """彻底删除账号：成员关系与名下 Agent 一并失效，负责人项目由超管接管，历史保留。"""
    target = conn.execute("SELECT * FROM accounts WHERE id = ?", (account_id,)).fetchone()
    if not target:
        raise ApiError("ACCOUNT_NOT_FOUND", "账号不存在", 404, {"account_id": account_id})
    if target["system_role"] == "super_admin":
        raise ApiError("ACCOUNT_PROTECTED", "超管账号不能删除", 403)
    if int(target["id"]) == int(actor_account_id):
        raise ApiError("CANNOT_DELETE_SELF", "不能删除自己的账号", 400)

    impact = account_deletion_impact(conn, account_id)
    now = utcnow()
    # 删除范围覆盖该账号全部成员关系（含已移出的历史记录），展示范围才排除已移出。
    human_ids = [int(r["id"]) for r in conn.execute(
        "SELECT id FROM members WHERE account_id = ? AND kind = 'human'", (account_id,)
    ).fetchall()]
    agents = _agent_rows_of(conn, human_ids)

    # 负责人项目由超管接管：确保超管在该项目有可用的负责人成员记录。
    taken_over: list[str] = []
    for project in impact["lead_projects"]:
        row = conn.execute("SELECT * FROM projects WHERE project_key = ?", (project["project_key"],)).fetchone()
        if not row:
            continue
        sup = conn.execute(
            "SELECT * FROM members WHERE project_id = ? AND account_id = ? AND kind = 'human' ORDER BY id LIMIT 1",
            (row["id"], actor_account_id),
        ).fetchone()
        if sup:
            roles = load_json(sup["roles"], [])
            if ROLE_ADMIN not in roles:
                roles.append(ROLE_ADMIN)
            conn.execute(
                "UPDATE members SET roles = ?, active = 1, removed_at = NULL, name = ? WHERE id = ?",
                (dump_json(roles), SUPER_ADMIN_DISPLAY_NAME, sup["id"]),
            )
        else:
            conn.execute(
                "INSERT INTO members(project_id, kind, name, account_id, roles, active, created_at) "
                "VALUES(?,?,?,?,?,1,?)",
                (row["id"], "human", SUPER_ADMIN_DISPLAY_NAME, actor_account_id,
                 dump_json([ROLE_ADMIN]), now),
            )
        taken_over.append(project["project_key"])

    # 成员关系退化为历史墓碑：从成员列表隐藏、角色清空、解除账号关联，历史记录仍可追溯。
    for member_id in human_ids:
        member_row = conn.execute("SELECT * FROM members WHERE id = ?", (member_id,)).fetchone()
        project_row = conn.execute(
            "SELECT * FROM projects WHERE id = ?", (member_row["project_id"],)
        ).fetchone() if member_row else None
        if member_row and project_row:
            # 账号删除同样记为一次完整「进入 → 退出」，含名下 Agent 与受影响迭代快照。
            record_member_exit(conn, project_row, member_row, "ACCOUNT_DELETED",
                               actor_account_id, now, target["username"])
        conn.execute(
            "UPDATE members SET account_id = NULL, active = 0, roles = '[]', removed_at = ?, deleted_at = ? "
            "WHERE id = ?",
            (now, now, member_id),
        )
    # 名下 Agent 一并删除：凭据立即失效、从列表隐藏，成员记录保留用于历史追溯，不转交他人。
    for agent in agents:
        conn.execute(
            "UPDATE members SET client_id = NULL, secret_hash = NULL, active = 0, roles = '[]', "
            "removed_at = ?, deleted_at = ? WHERE id = ?",
            (now, now, agent["id"]),
        )
    # 正在执行的迭代不改变状态，只打上「执行主理已缺失」标记，等待超管指派或中止。
    missing_reason = "所属账号被删除，执行主理 Agent 一并删除"
    if agents:
        marks = ",".join("?" * len(agents))
        conn.execute(
            f"UPDATE iterations SET executor_missing_at = ?, executor_missing_reason = ?, updated_at = ? "
            f"WHERE executor_member_id IN ({marks}) AND status NOT IN ('RELEASED', 'ABORTED')",
            (now, missing_reason, now, *[int(agent["id"]) for agent in agents]),
        )

    conn.execute("UPDATE feedbacks SET submitter_account_id = NULL WHERE submitter_account_id = ?", (account_id,))
    conn.execute("UPDATE work_items SET submitter_account_id = NULL WHERE submitter_account_id = ?", (account_id,))
    conn.execute("DELETE FROM sessions WHERE account_id = ?", (account_id,))
    conn.execute("DELETE FROM accounts WHERE id = ?", (account_id,))
    result = {
        "account_id": account_id,
        "username": target["username"],
        "deleted": True,
        "agents_deleted": [agent["name"] for agent in agents],
        "agent_count": len(agents),
        "memberships_removed": len(impact["memberships"]),
        "projects_taken_over": taken_over,
        "executor_missing_iterations": [
            {"iteration_no": item["iteration_no"], "project_key": item["project_key"]}
            for item in impact["agent_active_iterations"]
        ],
    }
    system_audit(conn, actor_account_id, "account_delete", "account", str(account_id),
                 {"username": target["username"], "display_name": target["display_name"],
                  "system_role": target["system_role"], "agents": [
                      {"name": a["name"], "client_id": a["client_id"]} for a in agents],
                  "lead_projects": [p["project_key"] for p in impact["lead_projects"]]},
                 result)
    return result


def _lead_sort_key(member: sqlite3.Row) -> tuple[int, int]:
    """优先保留启用中的负责人，其次按成员创建顺序。"""
    return (0 if member["active"] else 1, int(member["id"]))


def run_account_model_migration(conn: sqlite3.Connection) -> dict:
    """把存量项目管理员收敛为每项目唯一负责人；可重复执行，不产生重复负责人。

    每个项目保留一名项目负责人（优先启用中、最早加入者），其余成员的
    project_admin 角色被移除，保留其其他角色，并在报告中列出，由管理员重新分配。
    """
    now = utcnow()
    accounts_total = int(conn.execute("SELECT COUNT(*) FROM accounts").fetchone()[0])
    projects = conn.execute("SELECT * FROM projects ORDER BY id").fetchall()

    leads: list[dict] = []
    exceptions: list[dict] = []
    demoted_total = 0

    for project in projects:
        humans = conn.execute(
            "SELECT * FROM members WHERE project_id = ? AND kind = 'human' ORDER BY id",
            (project["id"],),
        ).fetchall()
        admins = [m for m in humans if ROLE_ADMIN in load_json(m["roles"], [])]
        if not admins:
            exceptions.append({
                "type": "NO_PROJECT_LEAD",
                "project_key": project["project_key"],
                "project_name": project["name"],
                "message": "项目没有项目负责人，需由系统管理员指定后才能继续管理",
            })
            continue

        admins.sort(key=_lead_sort_key)
        keep = admins[0]
        demoted: list[dict] = []
        for member in admins[1:]:
            roles = [r for r in load_json(member["roles"], []) if r != ROLE_ADMIN]
            conn.execute("UPDATE members SET roles = ? WHERE id = ?", (dump_json(roles), member["id"]))
            demoted.append({
                "member_id": int(member["id"]),
                "name": member["name"],
                "account_id": int(member["account_id"]) if member["account_id"] else None,
                "roles_after": roles,
            })
            demoted_total += 1
        if not keep["active"]:
            exceptions.append({
                "type": "INACTIVE_PROJECT_LEAD",
                "project_key": project["project_key"],
                "project_name": project["name"],
                "message": f"唯一负责人「{keep['name']}」处于停用状态，需由系统管理员恢复或改派",
            })
        leads.append({
            "project_key": project["project_key"],
            "project_name": project["name"],
            "lead_member_id": int(keep["id"]),
            "lead_name": keep["name"],
            "lead_active": bool(keep["active"]),
            "demoted": demoted,
        })

    summary = {
        "accounts_total": accounts_total,
        "projects_total": len(projects),
        "leads": leads,
        "exceptions": exceptions,
        "demoted_total": demoted_total,
        "generated_at": now,
    }
    status = "NEEDS_ACTION" if exceptions else "COMPLETED"
    cur = conn.execute(
        "INSERT INTO migration_reports(kind, status, summary, created_at) VALUES('account_model',?,?,?)",
        (status, dump_json(summary), now),
    )
    return {
        "id": int(cur.lastrowid),
        "kind": "account_model",
        "status": status,
        "summary": summary,
        "created_at": now,
    }


def latest_migration_report(conn: sqlite3.Connection, kind: str = "account_model") -> dict | None:
    row = conn.execute(
        "SELECT * FROM migration_reports WHERE kind = ? ORDER BY id DESC LIMIT 1", (kind,)
    ).fetchone()
    if not row:
        return None
    return {
        "id": int(row["id"]),
        "kind": row["kind"],
        "status": row["status"],
        "summary": load_json(row["summary"], {}),
        "created_at": row["created_at"],
    }


def has_migration_report(conn: sqlite3.Connection, kind: str = "account_model") -> bool:
    return bool(conn.execute("SELECT 1 FROM migration_reports WHERE kind = ? LIMIT 1", (kind,)).fetchone())
