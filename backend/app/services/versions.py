"""条目与反馈正文的受限修改、版本快照与回退。

规则来源：0020（修改权限与版本历史）、0013 / 0016（C12 代改）。
- 管理员（需求管理员、项目负责人）可改本项目全部内容；其他人只能改自己创建的。
- Agent 代提的条目视为所属自然人创建；Agent 代改时审计记录 Agent 与自然人。
- 保留最近 5 次历史版本，并始终保留创建时的初始版本。
"""

from __future__ import annotations

import sqlite3
from typing import Any

from ..auth import Principal, is_read_only, member_summary
from ..common import ApiError, dump_json, load_json, utcnow
from ..constants import CONTENT_MAX_CHARS, ROLE_ADMIN, ROLE_REQUIREMENT_ADMIN, TITLE_MAX_CHARS
from ..store import audit

TARGET_WORK_ITEM = "work_item"
TARGET_FEEDBACK = "feedback"

_TARGET_SCHEMA = {
    TARGET_WORK_ITEM: ("work_items", "item_no"),
    TARGET_FEEDBACK: ("feedbacks", "feedback_no"),
}

EDITABLE_FIELDS: dict[str, list[str]] = {
    TARGET_WORK_ITEM: [
        "title", "description", "type", "domain", "impact", "severity",
        "acceptance", "prereq_note", "importance", "urgency",
    ],
    TARGET_FEEDBACK: ["title", "description", "contact", "environment"],
}

_NON_EMPTY_FIELDS = {
    TARGET_WORK_ITEM: {"title", "description", "type", "domain", "impact", "severity"},
    TARGET_FEEDBACK: {"title", "description"},
}

KEEP_RECENT = 5

# 已完成/已关闭条目锁定：正文、评估与版本回退一律只读，避免历史验收结果被改写。
LOCKED_ITEM_STATUSES = ("DONE", "CLOSED")


def ensure_item_unlocked(row: sqlite3.Row) -> None:
    if row["status"] in LOCKED_ITEM_STATUSES:
        raise ApiError(
            "WORK_ITEM_LOCKED",
            "条目已完成或已关闭，内容、评估与版本回退均已锁定；确需更正请补充说明或新建条目",
            409,
            {"item_no": row["item_no"], "status": row["status"]},
        )


def target_no_of(row: sqlite3.Row, target_type: str) -> str:
    return row[_TARGET_SCHEMA[target_type][1]]


def load_target(conn: sqlite3.Connection, project_id: int, target_type: str, target_no: str) -> sqlite3.Row:
    table, column = _TARGET_SCHEMA[target_type]
    row = conn.execute(
        f"SELECT * FROM {table} WHERE project_id = ? AND {column} = ?", (project_id, target_no)
    ).fetchone()
    if not row:
        raise ApiError("ITEM_NOT_FOUND", "条目不存在", 404, {"target_no": target_no})
    return row


def snapshot_of(row: sqlite3.Row, target_type: str) -> dict[str, Any]:
    data: dict[str, Any] = {}
    for field in EDITABLE_FIELDS[target_type]:
        value = row[field]
        if field in ("importance", "urgency"):
            value = 1 if value else 0
        data[field] = value
    return data


def ensure_initial_version(conn: sqlite3.Connection, row: sqlite3.Row, target_type: str) -> None:
    """创建时写入初始版本；存量数据在首次修改时补录。"""
    project_id = int(row["project_id"])
    target_no = target_no_of(row, target_type)
    exists = conn.execute(
        "SELECT 1 FROM content_versions WHERE project_id = ? AND target_type = ? AND target_no = ? LIMIT 1",
        (project_id, target_type, target_no),
    ).fetchone()
    if exists:
        return
    conn.execute(
        "INSERT INTO content_versions(project_id, target_type, target_no, version_no, snapshot, "
        "editor_member_id, note, created_at) VALUES(?,?,?,?,?,?,?,?)",
        (project_id, target_type, target_no, 1, dump_json(snapshot_of(row, target_type)),
         row["creator_member_id"], "创建初始版本", row["created_at"]),
    )


def _prune(conn: sqlite3.Connection, project_id: int, target_type: str, target_no: str) -> None:
    rows = conn.execute(
        "SELECT version_no FROM content_versions WHERE project_id = ? AND target_type = ? AND target_no = ? "
        "AND version_no > 1 ORDER BY version_no DESC LIMIT ?",
        (project_id, target_type, target_no, KEEP_RECENT),
    ).fetchall()
    keep = {1, *[int(r["version_no"]) for r in rows]}
    marks = ",".join("?" for _ in keep)
    conn.execute(
        f"DELETE FROM content_versions WHERE project_id = ? AND target_type = ? AND target_no = ? "
        f"AND version_no NOT IN ({marks})",
        (project_id, target_type, target_no, *sorted(keep)),
    )


def record_version(conn: sqlite3.Connection, row: sqlite3.Row, target_type: str,
                   editor_member_id: int | None, note: str = "") -> int:
    project_id = int(row["project_id"])
    target_no = target_no_of(row, target_type)
    last = conn.execute(
        "SELECT COALESCE(MAX(version_no), 0) AS n FROM content_versions "
        "WHERE project_id = ? AND target_type = ? AND target_no = ?",
        (project_id, target_type, target_no),
    ).fetchone()["n"]
    version_no = int(last) + 1
    conn.execute(
        "INSERT INTO content_versions(project_id, target_type, target_no, version_no, snapshot, "
        "editor_member_id, note, created_at) VALUES(?,?,?,?,?,?,?,?)",
        (project_id, target_type, target_no, version_no, dump_json(snapshot_of(row, target_type)),
         editor_member_id, note, utcnow()),
    )
    _prune(conn, project_id, target_type, target_no)
    return version_no


def version_row(conn: sqlite3.Connection, row: sqlite3.Row) -> dict:
    editor = member_summary(conn, row["editor_member_id"])
    owner = None
    if editor and editor["kind"] == "agent" and editor["owner_member_id"]:
        owner = {"member_id": editor["owner_member_id"], "name": editor["owner_name"]}
    return {
        "version_no": int(row["version_no"]),
        "snapshot": load_json(row["snapshot"], {}),
        "editor": editor,
        "editor_owner": owner,
        "note": row["note"],
        "created_at": row["created_at"],
    }


def list_versions(conn: sqlite3.Connection, project_id: int, target_type: str, target_no: str) -> list[dict]:
    rows = conn.execute(
        "SELECT * FROM content_versions WHERE project_id = ? AND target_type = ? AND target_no = ? "
        "ORDER BY version_no ASC",
        (project_id, target_type, target_no),
    ).fetchall()
    return [version_row(conn, r) for r in rows]


def can_edit(conn: sqlite3.Connection, principal: Principal, target_type: str, row: sqlite3.Row) -> bool:
    """管理角色可改全部；其他人只能改自己创建（含自己 Agent 代提）的内容；无功能角色成员只读。"""
    if is_read_only(principal):
        return False
    if principal.is_admin or principal.has_authority(ROLE_REQUIREMENT_ADMIN):
        return True
    return _created_by(conn, principal, row)


def _created_by(conn: sqlite3.Connection, principal: Principal, row: sqlite3.Row) -> bool:
    creator_id = row["creator_member_id"]
    submitter = row["submitter_account_id"]
    if not creator_id:
        return bool(submitter and principal.account_id and int(submitter) == int(principal.account_id))
    if principal.is_agent:
        if creator_id == principal.owner_member_id:
            return True
    elif creator_id == principal.member_id:
        return True
    creator = conn.execute("SELECT kind, owner_member_id FROM members WHERE id = ?", (creator_id,)).fetchone()
    if not creator or creator["kind"] != "agent" or not creator["owner_member_id"]:
        return False
    if principal.is_agent:
        return creator["owner_member_id"] == principal.owner_member_id
    return creator["owner_member_id"] == principal.member_id


def _actor_extra(conn: sqlite3.Connection, principal: Principal) -> dict:
    if not principal.is_agent:
        return {}
    owner = conn.execute("SELECT name FROM members WHERE id = ?", (principal.owner_member_id,)).fetchone()
    return {"agent": principal.display_name, "owner": owner["name"] if owner else None}


def _merge_actor(conn: sqlite3.Connection, principal: Principal, after: dict) -> dict:
    """审计的 actor 列已记录 Agent 成员，这里再显式补一份 Agent 名称与所属自然人。"""
    merged = dict(after)
    extra = _actor_extra(conn, principal)
    if extra:
        merged.update(extra)
    return merged


def _normalize(target_type: str, payload: dict, current: sqlite3.Row) -> dict[str, Any]:
    fields = EDITABLE_FIELDS[target_type]
    changes: dict[str, Any] = {}
    for key in fields:
        if key not in payload:
            continue
        value = payload[key]
        if key == "type":
            value = str(value or "").upper()
            if value == "需求":
                value = "REQ"
            if value == "缺陷":
                value = "BUG"
            if value not in ("REQ", "BUG"):
                raise ApiError("INVALID_ITEM_TYPE", "类型只能是 REQ 或 BUG", 400)
        if key in ("importance", "urgency"):
            value = 1 if value else 0
        if key in _NON_EMPTY_FIELDS[target_type] and not str(value or "").strip():
            raise ApiError("MISSING_FIELDS", "以下字段不能为空", 400, {"missing": [key]})
        if key in ("title", "description", "domain", "acceptance", "contact", "environment", "prereq_note"):
            value = str(value or "").strip() or (None if key in ("prereq_note", "contact", "environment") else "")
        if key == "title" and len(value or "") > TITLE_MAX_CHARS:
            raise ApiError("TITLE_TOO_LONG", f"标题不能超过 {TITLE_MAX_CHARS} 字符", 400,
                           {"field": "title", "max_chars": TITLE_MAX_CHARS, "actual": len(value or "")})
        if key in ("description", "acceptance") and len(value or "") > CONTENT_MAX_CHARS:
            raise ApiError("CONTENT_TOO_LONG", f"正文不能超过 {CONTENT_MAX_CHARS} 字符", 400,
                           {"field": key, "max_chars": CONTENT_MAX_CHARS, "actual": len(value or "")})
        if current[key] == value:
            continue
        changes[key] = value
    if not changes:
        raise ApiError("MISSING_FIELDS", "没有需要修改的字段", 400,
                       {"editable_fields": fields})
    return changes


def apply_update(conn: sqlite3.Connection, principal: Principal, target_type: str, row: sqlite3.Row,
                 payload: dict, note: str = "") -> tuple[sqlite3.Row, int | None, list[str]]:
    """按白名单修改正文并生成版本；返回最新行、版本号与变更字段。"""
    if target_type == TARGET_WORK_ITEM:
        ensure_item_unlocked(row)
    changes = _normalize(target_type, payload, row)
    ensure_initial_version(conn, row, target_type)
    table, _ = _TARGET_SCHEMA[target_type]
    sets = ", ".join(f"{key} = ?" for key in changes)
    conn.execute(
        f"UPDATE {table} SET {sets}, updated_at = ? WHERE id = ?",
        (*changes.values(), utcnow(), row["id"]),
    )
    fresh = load_target(conn, int(row["project_id"]), target_type, target_no_of(row, target_type))
    version_no = record_version(conn, fresh, target_type, principal.member_id, note)
    audit(conn, int(row["project_id"]), principal.member_id, f"{target_type}_update", target_type,
          target_no_of(row, target_type),
          {key: row[key] for key in changes}, _merge_actor(conn, principal, changes))
    return fresh, version_no, list(changes)


def restore_version(conn: sqlite3.Connection, principal: Principal, target_type: str,
                    row: sqlite3.Row, version_no: int) -> tuple[sqlite3.Row, int, list[str]]:
    stored = conn.execute(
        "SELECT * FROM content_versions WHERE project_id = ? AND target_type = ? AND target_no = ? "
        "AND version_no = ?",
        (int(row["project_id"]), target_type, target_no_of(row, target_type), version_no),
    ).fetchone()
    if not stored:
        raise ApiError("VERSION_NOT_FOUND", "该历史版本已不在保留范围内", 404,
                       {"version_no": version_no})
    snapshot = load_json(stored["snapshot"], {})
    fresh, new_no, changed = apply_update(conn, principal, target_type, row, snapshot,
                                          note=f"回退至 v{version_no}")
    audit(conn, int(row["project_id"]), principal.member_id, f"{target_type}_restore", target_type,
          target_no_of(row, target_type), {"version_no": version_no},
          _merge_actor(conn, principal, {"version_no": new_no, "fields": changed}))
    return fresh, new_no, changed
