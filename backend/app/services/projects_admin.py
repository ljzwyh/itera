"""系统管理员的项目分配：建项目、指派负责人、派遣/移出成员、归档恢复。

这些动作只处理项目归属与人事，不参与项目内角色分配与内容管理。
"""

from __future__ import annotations

import shutil
import sqlite3

from ..common import ApiError, dump_json, load_json, utcnow
from ..config import UPLOAD_DIR
from ..constants import ROLE_ADMIN
from ..presenters import member_row, project_row
from ..store import audit, audit_create, record_member_exit
from .system import system_audit

DEFAULT_ITEM_LIMIT = 16
DEFAULT_MIN_FILL = 5


def get_project_by_key(conn: sqlite3.Connection, project_key: str) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM projects WHERE project_key = ?", (project_key,)).fetchone()
    if not row:
        raise ApiError("PROJECT_NOT_FOUND", "项目不存在", 404)
    return row


def _get_active_account(conn: sqlite3.Connection, account_id: int) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM accounts WHERE id = ?", (account_id,)).fetchone()
    if not row:
        raise ApiError("ACCOUNT_NOT_FOUND", "账号不存在", 404, {"account_id": account_id})
    if not row["active"]:
        raise ApiError("ACCOUNT_DISABLED", "账号已停用，不能分配项目", 400, {"account_id": account_id})
    return row


def delete_archived_project(conn: sqlite3.Connection, actor_account_id: int, project: sqlite3.Row) -> dict:
    """彻底删除已归档项目：清空项目内全部数据与图片文件，不可恢复。"""
    if project["status"] != "ARCHIVED":
        raise ApiError("PROJECT_NOT_ARCHIVED", "只能彻底删除已归档的项目，请先归档", 409,
                       {"project_key": project["project_key"], "status": project["status"]})
    project_id = int(project["id"])
    project_key = project["project_key"]
    counts: dict[str, int] = {}

    # 项目记忆通过 source_iteration_id / source_item_id 外键引用迭代与条目，必须最先清理，
    # 否则删除迭代或条目时会触发 FOREIGN KEY constraint failed；同时解除记忆之间的自引用。
    conn.execute(
        "UPDATE project_memories SET supersedes_id = NULL, superseded_by_id = NULL WHERE project_id = ?",
        (project_id,),
    )
    counts["project_memories"] = conn.execute(
        "DELETE FROM project_memories WHERE project_id = ?", (project_id,)).rowcount

    iteration_ids = [int(r["id"]) for r in conn.execute(
        "SELECT id FROM iterations WHERE project_id = ?", (project_id,)).fetchall()]
    if iteration_ids:
        marks = ",".join("?" * len(iteration_ids))
        for table, column in (("iteration_report_revisions", "iteration_id"), ("iteration_items", "iteration_id")):
            counts[table] = conn.execute(
                f"DELETE FROM {table} WHERE {column} IN ({marks})", iteration_ids).rowcount

    for table in ("iterations", "feedbacks", "work_items", "evaluations", "images", "content_versions",
                  "notifications", "idempotency_keys", "project_overviews", "member_exit_records",
                  "audit_logs", "strategy_versions", "members"):
        counts[table] = conn.execute(f"DELETE FROM {table} WHERE project_id = ?", (project_id,)).rowcount

    conn.execute("DELETE FROM projects WHERE id = ?", (project_id,))
    # 图片文件按项目目录存放，随项目一并清理。
    shutil.rmtree(UPLOAD_DIR / project_key, ignore_errors=True)

    system_audit(conn, actor_account_id, "project_delete", "project", project_key,
                 {"name": project["name"], "status": project["status"], "rows": counts},
                 {"deleted": True})
    return {"project_key": project_key, "name": project["name"], "deleted": True, "rows": counts}


def _human_member(conn: sqlite3.Connection, project_id: int, account_id: int) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM members WHERE project_id = ? AND account_id = ? AND kind = 'human' ORDER BY id LIMIT 1",
        (project_id, account_id),
    ).fetchone()


def project_members(conn: sqlite3.Connection, project_id: int) -> list[dict]:
    """项目成员列表只展示仍在项目内的人：已移出的记录不再出现（停用仍保留）。"""
    rows = conn.execute(
        "SELECT * FROM members WHERE project_id = ? AND kind = 'human' AND removed_at IS NULL "
        "ORDER BY active DESC, id",
        (project_id,),
    ).fetchall()
    return [member_row(conn, r) for r in rows]


def project_summary(conn: sqlite3.Connection, project: sqlite3.Row) -> dict:
    lead = conn.execute(
        "SELECT * FROM members WHERE project_id = ? AND kind = 'human' AND active = 1",
        (project["id"],),
    ).fetchall()
    lead_member = next((m for m in lead if ROLE_ADMIN in load_json(m["roles"], [])), None)
    counts = conn.execute(
        "SELECT kind, COUNT(*) AS n FROM members WHERE project_id = ? AND active = 1 GROUP BY kind",
        (project["id"],),
    ).fetchall()
    by_kind = {r["kind"]: int(r["n"]) for r in counts}
    data = project_row(project)
    data.update({
        "owner_member_id": int(lead_member["id"]) if lead_member else None,
        "owner_name": lead_member["name"] if lead_member else None,
        "owner_account_id": int(lead_member["account_id"]) if lead_member and lead_member["account_id"] else None,
        "human_members": by_kind.get("human", 0),
        "agent_members": by_kind.get("agent", 0),
    })
    return data


def create_project(conn: sqlite3.Connection, actor_account_id: int, payload: dict) -> dict:
    name = str(payload.get("name") or "").strip()
    project_key = str(payload.get("project_key") or "").strip()
    owner_account_id = payload.get("owner_account_id")
    participant_ids = payload.get("participant_account_ids") or []
    if not name:
        raise ApiError("MISSING_FIELDS", "项目名称必填", 400)
    if len(name) > 60:
        raise ApiError("INVALID_NAME", "项目名称不得超过 60 字", 400)
    if not project_key:
        raise ApiError("MISSING_FIELDS", "项目标识必填", 400)
    if not isinstance(participant_ids, list):
        raise ApiError("INVALID_FIELD", "参与成员需为账号 ID 列表", 400)
    if not owner_account_id:
        raise ApiError("OWNER_REQUIRED", "创建项目必须指定项目负责人", 400)
    owner = _get_active_account(conn, int(owner_account_id))
    if conn.execute("SELECT 1 FROM projects WHERE LOWER(project_key) = LOWER(?)", (project_key,)).fetchone():
        raise ApiError("PROJECT_KEY_TAKEN", "项目标识已被占用，请换一个", 409, {"project_key": project_key})

    now = utcnow()
    cur = conn.execute(
        "INSERT INTO projects(project_key, name, timezone, item_limit, min_fill, strategy_version, access_mode, created_at) "
        "VALUES(?,?,?,?,?,1,'CLOSED',?)",
        (project_key, name, "Asia/Shanghai", DEFAULT_ITEM_LIMIT, DEFAULT_MIN_FILL, now),
    )
    project_id = int(cur.lastrowid)
    conn.execute(
        "INSERT INTO strategy_versions(project_id, version, item_limit, min_fill, changed_by, created_at) "
        "VALUES(?,?,?,?,?,?)",
        (project_id, 1, DEFAULT_ITEM_LIMIT, DEFAULT_MIN_FILL, None, now),
    )
    owner_member = conn.execute(
        "INSERT INTO members(project_id, kind, name, account_id, roles, active, created_at) VALUES(?,?,?,?,?,1,?)",
        (project_id, "human", owner["display_name"] or owner["username"], owner["id"], dump_json([ROLE_ADMIN]), now),
    )
    owner_member_id = int(owner_member.lastrowid)

    added: list[int] = []
    for raw in participant_ids:
        try:
            account = _get_active_account(conn, int(raw))
        except (TypeError, ValueError):
            raise ApiError("INVALID_FIELD", "参与成员账号 ID 无效", 400) from None
        if int(account["id"]) == int(owner["id"]):
            continue
        if _human_member(conn, project_id, int(account["id"])):
            continue
        # 派遣时不带任何项目角色，由项目负责人后续分配。
        conn.execute(
            "INSERT INTO members(project_id, kind, name, account_id, roles, active, created_at) VALUES(?,?,?,?,?,1,?)",
            (project_id, "human", account["display_name"] or account["username"], account["id"], dump_json([]), now),
        )
        added.append(int(account["id"]))

    project = conn.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
    audit_create(conn, project_id, None, "project_create", "project", project_key,
                 {"channel": "SYSTEM", "subject_type": "HUMAN", "subject_owner_member_id": None},
                 extra={
                     "name": name, "project_key": project_key, "owner_account_id": int(owner["id"]),
                     "owner_member_id": owner_member_id, "participant_account_ids": added,
                     "by_system_account_id": actor_account_id,
                 }, actor_account_id=actor_account_id)
    system_audit(conn, actor_account_id, "project_create", "project", project_key, None, {
        "name": name, "owner_account_id": int(owner["id"]), "participant_account_ids": added,
    })
    return {
        "project": project_row(project),
        "owner": member_row(conn, conn.execute("SELECT * FROM members WHERE id = ?", (owner_member_id,)).fetchone()),
        "members": project_members(conn, project_id),
    }


def dispatch_members(conn: sqlite3.Connection, actor_account_id: int, project: sqlite3.Row,
                     account_ids: list[int]) -> list[dict]:
    if project["status"] == "ARCHIVED":
        raise ApiError("PROJECT_ARCHIVED", "项目已归档，不能派遣成员", 403)
    if not isinstance(account_ids, list) or not account_ids:
        raise ApiError("MISSING_FIELDS", "请选择要派遣的账号", 400)
    now = utcnow()
    added: list[int] = []
    reactivated: list[int] = []
    already: list[int] = []
    for raw in account_ids:
        account = _get_active_account(conn, int(raw))
        existing = _human_member(conn, int(project["id"]), int(account["id"]))
        if existing:
            if existing["active"] and not existing["removed_at"]:
                already.append(int(account["id"]))
                continue
            # 停用或已移出的记录都可被重新派遣：恢复启用、清空历史角色并撤销移出标记。
            conn.execute(
                "UPDATE members SET active = 1, roles = ?, name = ?, removed_at = NULL, joined_at = ? WHERE id = ?",
                (dump_json([]), account["display_name"] or account["username"], now, existing["id"]),
            )
            reactivated.append(int(account["id"]))
        else:
            conn.execute(
                "INSERT INTO members(project_id, kind, name, account_id, roles, active, created_at) VALUES(?,?,?,?,?,1,?)",
                (project["id"], "human", account["display_name"] or account["username"], account["id"], dump_json([]), now),
            )
            added.append(int(account["id"]))
    audit(conn, int(project["id"]), None, "member_dispatch", "project", project["project_key"], None, {
        "added_account_ids": added, "reactivated_account_ids": reactivated,
        "already_member_account_ids": already, "by_system_account_id": actor_account_id,
    }, actor_account_id=actor_account_id)
    system_audit(conn, actor_account_id, "project_member_dispatch", "project", project["project_key"], None, {
        "added_account_ids": added, "reactivated_account_ids": reactivated,
    })
    return project_members(conn, int(project["id"]))


def remove_member(conn: sqlite3.Connection, actor_account_id: int, project: sqlite3.Row,
                  member_id: int) -> dict:
    if project["status"] == "ARCHIVED":
        raise ApiError("PROJECT_ARCHIVED", "项目已归档，不能移出成员", 403)
    member = conn.execute(
        "SELECT * FROM members WHERE id = ? AND project_id = ?", (member_id, project["id"])
    ).fetchone()
    if not member or member["kind"] != "human":
        raise ApiError("MEMBER_NOT_FOUND", "成员不存在", 404)
    if member["removed_at"]:
        raise ApiError("MEMBER_NOT_FOUND", "该成员已移出项目", 404)
    if ROLE_ADMIN in load_json(member["roles"], []):
        raise ApiError("LEAD_PROTECTED", "项目负责人不能移出，请先改派负责人", 409)
    # 移出由系统管理员执行；只要操作者不是本项目负责人，允许把自己移出项目。
    # 移出是真正退出项目：停用并清空项目内角色，同时写入移出时间用于从成员列表隐藏。
    removed_at = utcnow()
    before_roles = load_json(member["roles"], [])
    account_username = None
    if member["account_id"]:
        acc = conn.execute("SELECT username FROM accounts WHERE id = ?", (member["account_id"],)).fetchone()
        account_username = acc["username"] if acc else None
    # 快照与 Agent 移出同时生效：先留档「进入 → 退出」流水，再一并移出名下 Agent。
    record_member_exit(conn, project, member, "REMOVED", actor_account_id, removed_at, account_username)
    conn.execute(
        "UPDATE members SET active = 0, roles = ?, removed_at = ? WHERE id = ?",
        (dump_json([]), removed_at, member_id),
    )
    conn.execute(
        "UPDATE members SET active = 0, secret_hash = NULL, secret_encrypted = NULL, removed_at = ? "
        "WHERE project_id = ? AND kind = 'agent' AND owner_member_id = ? AND removed_at IS NULL",
        (removed_at, project["id"], member_id),
    )
    audit(conn, int(project["id"]), None, "member_remove", "member", str(member_id),
          {"name": member["name"], "active": bool(member["active"]), "roles": before_roles,
           "removed_at": member["removed_at"]},
          {"active": False, "roles": [], "removed_at": removed_at, "by_system_account_id": actor_account_id},
          actor_account_id=actor_account_id)
    system_audit(conn, actor_account_id, "project_member_remove", "member", str(member_id),
                 {"project_key": project["project_key"], "name": member["name"], "roles": before_roles},
                 {"active": False, "roles": [], "removed_at": removed_at})
    return member_row(conn, conn.execute("SELECT * FROM members WHERE id = ?", (member_id,)).fetchone())


def change_owner(conn: sqlite3.Connection, actor_account_id: int, project: sqlite3.Row,
                 account_id: int) -> list[dict]:
    account = _get_active_account(conn, account_id)
    now = utcnow()
    current_leads = [
        m for m in conn.execute(
            "SELECT * FROM members WHERE project_id = ? AND kind = 'human'", (project["id"],)
        ).fetchall() if ROLE_ADMIN in load_json(m["roles"], [])
    ]
    target = _human_member(conn, int(project["id"]), int(account["id"]))
    if target and target["active"] and ROLE_ADMIN in load_json(target["roles"], []) and len(current_leads) == 1:
        return project_members(conn, int(project["id"]))

    before = [{"member_id": int(m["id"]), "name": m["name"]} for m in current_leads]
    for member in current_leads:
        roles = [r for r in load_json(member["roles"], []) if r != ROLE_ADMIN]
        conn.execute("UPDATE members SET roles = ? WHERE id = ?", (dump_json(roles), member["id"]))

    if target:
        roles = load_json(target["roles"], [])
        if ROLE_ADMIN not in roles:
            roles.append(ROLE_ADMIN)
        conn.execute("UPDATE members SET roles = ?, active = 1, name = ?, removed_at = NULL, joined_at = ? WHERE id = ?",
                     (dump_json(roles), account["display_name"] or account["username"], now, target["id"]))
    else:
        conn.execute(
            "INSERT INTO members(project_id, kind, name, account_id, roles, active, created_at) VALUES(?,?,?,?,?,1,?)",
            (project["id"], "human", account["display_name"] or account["username"], account["id"],
             dump_json([ROLE_ADMIN]), now),
        )
    owner_name = account["display_name"] or account["username"]
    audit(conn, int(project["id"]), None, "project_owner_change", "project", project["project_key"],
          {"leads": before},
          {"owner_account_id": int(account["id"]), "owner_name": owner_name,
           "by_system_account_id": actor_account_id}, actor_account_id=actor_account_id)
    system_audit(conn, actor_account_id, "project_owner_change", "project", project["project_key"],
                 {"leads": before},
                 {"owner_account_id": int(account["id"]), "owner_name": owner_name})
    return project_members(conn, int(project["id"]))


def set_project_status(conn: sqlite3.Connection, actor_account_id: int, project: sqlite3.Row,
                       archive: bool) -> dict:
    target = "ARCHIVED" if archive else "ACTIVE"
    if project["status"] == target:
        return project_row(project)
    before = project["status"]
    conn.execute("UPDATE projects SET status = ? WHERE id = ?", (target, project["id"]))
    action = "project_archive" if archive else "project_restore"
    audit(conn, int(project["id"]), None, action, "project", project["project_key"],
          {"status": before}, {"status": target, "by_system_account_id": actor_account_id},
          actor_account_id=actor_account_id)
    system_audit(conn, actor_account_id, action, "project", project["project_key"],
                 {"status": before}, {"status": target})
    return project_row(conn.execute("SELECT * FROM projects WHERE id = ?", (project["id"],)).fetchone())
