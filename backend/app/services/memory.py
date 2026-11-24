"""项目记忆与项目进度概览：分条记忆、分权生效、取代关系与快照派生。"""

from __future__ import annotations

import sqlite3

from ..common import ApiError, dump_json, load_json, utcnow
from ..constants import (
    MEMORY_AUTO_ACTIVE_KINDS,
    MEMORY_KIND_LABELS,
    MEMORY_KINDS,
    MEMORY_STATUS_LABELS,
    OPEN_ITERATION_STATUSES,
    STAGE_LABELS,
    ITERATION_STATUS_LABELS,
)
from ..database import next_seq
from ..store import audit, get_iteration, get_work_item, notify, notify_admins, open_iteration

MAX_MEMORY_ITEMS = 50
MAX_CONTENT = 500
MAX_TAGS = 10
MAX_TAG_LEN = 24


def _memory_no(conn: sqlite3.Connection, project_id: int, project_key: str) -> tuple[str, int]:
    seq = next_seq(conn, "project_memories", project_id)
    return f"MEM-{project_key}-{seq:04d}", seq


def get_memory(conn: sqlite3.Connection, project_id: int, memory_no: str) -> sqlite3.Row:
    row = conn.execute(
        "SELECT * FROM project_memories WHERE project_id = ? AND memory_no = ?",
        (project_id, memory_no),
    ).fetchone()
    if not row:
        raise ApiError("MEMORY_NOT_FOUND", "记忆条目不存在", 404)
    return row


def _normalize_tags(tags) -> list[str]:
    if tags is None:
        return []
    if not isinstance(tags, list):
        raise ApiError("INVALID_MEMORY", "标签须为字符串数组", 400, {"field": "tags"})
    result: list[str] = []
    for tag in tags:
        text = str(tag).strip()
        if not text:
            continue
        if len(text) > MAX_TAG_LEN:
            raise ApiError("INVALID_MEMORY", f"单个标签不能超过 {MAX_TAG_LEN} 个字符", 400,
                           {"field": "tags"})
        if text not in result:
            result.append(text)
    if len(result) > MAX_TAGS:
        raise ApiError("INVALID_MEMORY", f"标签最多 {MAX_TAGS} 个", 400, {"field": "tags"})
    return result


def _resolve_sources(conn: sqlite3.Connection, project_id: int, payload: dict) -> tuple[int | None, int | None]:
    iteration_id = None
    item_id = None
    iteration_no = (payload.get("source_iteration") or "").strip()
    if iteration_no:
        iteration = get_iteration(conn, project_id, iteration_no)
        iteration_id = int(iteration["id"])
    item_no = (payload.get("source_item") or "").strip()
    if item_no:
        item_id = int(get_work_item(conn, project_id, item_no)["id"])
    return iteration_id, item_id


def memory_row(conn: sqlite3.Connection, row: sqlite3.Row) -> dict:
    from ..auth import member_summary

    iteration_no = None
    if row["source_iteration_id"]:
        it = conn.execute("SELECT iteration_no FROM iterations WHERE id = ?", (row["source_iteration_id"],)).fetchone()
        iteration_no = it["iteration_no"] if it else None
    item_no = None
    if row["source_item_id"]:
        item = conn.execute("SELECT item_no FROM work_items WHERE id = ?", (row["source_item_id"],)).fetchone()
        item_no = item["item_no"] if item else None
    supersedes_no = None
    if row["supersedes_id"]:
        old = conn.execute("SELECT memory_no FROM project_memories WHERE id = ?", (row["supersedes_id"],)).fetchone()
        supersedes_no = old["memory_no"] if old else None
    superseded_by_no = None
    if row["superseded_by_id"]:
        new = conn.execute("SELECT memory_no FROM project_memories WHERE id = ?", (row["superseded_by_id"],)).fetchone()
        superseded_by_no = new["memory_no"] if new else None
    return {
        "memory_no": row["memory_no"],
        "kind": row["kind"],
        "kind_label": MEMORY_KIND_LABELS.get(row["kind"], row["kind"]),
        "content": row["content"],
        "tags": load_json(row["tags"], []),
        "status": row["status"],
        "status_label": MEMORY_STATUS_LABELS.get(row["status"], row["status"]),
        "source_iteration_no": iteration_no,
        "source_item_no": item_no,
        "author": member_summary(conn, row["author_member_id"]),
        "owner": member_summary(conn, row["author_owner_member_id"]),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "supersedes_no": supersedes_no,
        "superseded_by_no": superseded_by_no,
        "confirmed_by": member_summary(conn, row["confirmed_by_member_id"]),
        "confirmed_at": row["confirmed_at"],
        "reject_reason": row["reject_reason"],
    }


def pending_count(conn: sqlite3.Connection, project_id: int) -> int:
    row = conn.execute(
        "SELECT COUNT(*) AS n FROM project_memories WHERE project_id = ? AND status = 'pending'",
        (project_id,),
    ).fetchone()
    return int(row["n"])


def _apply_supersede(conn: sqlite3.Connection, row: sqlite3.Row) -> str | None:
    old_id = row["supersedes_id"]
    if not old_id:
        return None
    old = conn.execute("SELECT * FROM project_memories WHERE id = ?", (old_id,)).fetchone()
    if not old or old["status"] == "superseded":
        return None
    now = utcnow()
    conn.execute(
        "UPDATE project_memories SET status = 'superseded', superseded_by_id = ?, updated_at = ? WHERE id = ?",
        (row["id"], now, old_id),
    )
    audit(
        conn,
        row["project_id"],
        row["author_member_id"],
        "memory_supersede",
        "project_memory",
        old["memory_no"],
        {"status": old["status"]},
        {"status": "superseded", "superseded_by": row["memory_no"]},
    )
    return old["memory_no"]


def propose(conn: sqlite3.Connection, principal, payload: dict) -> dict:
    """C7 / 界面共用入口：教训与背景立即生效，约束与规则进入待确认。"""
    kind = (payload.get("kind") or "").strip()
    if kind not in MEMORY_KINDS:
        raise ApiError("INVALID_MEMORY", "记忆类型只能是约束、规则、教训或背景", 400,
                       {"field": "kind", "allowed": list(MEMORY_KINDS)})
    content = (payload.get("content") or "").strip()
    if not content:
        raise ApiError("INVALID_MEMORY", "需要一句话正文", 400, {"field": "content"})
    if len(content) > MAX_CONTENT:
        raise ApiError("INVALID_MEMORY", f"正文不能超过 {MAX_CONTENT} 个字符", 400,
                       {"field": "content", "max": MAX_CONTENT})
    tags = _normalize_tags(payload.get("tags"))
    source_iteration_id, source_item_id = _resolve_sources(conn, principal.project_id, payload)

    supersedes_id = None
    supersedes_old = None
    supersedes_no = (payload.get("supersedes") or "").strip()
    if supersedes_no:
        supersedes_old = get_memory(conn, principal.project_id, supersedes_no)
        if supersedes_old["status"] == "superseded":
            raise ApiError("MEMORY_ALREADY_SUPERSEDED", "该记忆已被其它条目取代", 409,
                           {"memory_no": supersedes_no})
        supersedes_id = int(supersedes_old["id"])

    project = conn.execute("SELECT * FROM projects WHERE id = ?", (principal.project_id,)).fetchone()
    memory_no, seq = _memory_no(conn, principal.project_id, project["project_key"])
    effective = kind in MEMORY_AUTO_ACTIVE_KINDS
    status = "active" if effective else "pending"
    now = utcnow()
    owner_member_id = principal.owner_member_id if principal.is_agent else None
    conn.execute(
        "INSERT INTO project_memories(project_id, memory_no, seq, kind, content, tags, source_iteration_id, "
        "source_item_id, author_member_id, author_owner_member_id, status, supersedes_id, created_at, updated_at) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            principal.project_id, memory_no, seq, kind, content, dump_json(tags),
            source_iteration_id, source_item_id, principal.member_id, owner_member_id,
            status, supersedes_id, now, now,
        ),
    )
    row = get_memory(conn, principal.project_id, memory_no)
    superseded_applied = None
    if effective and supersedes_id:
        superseded_applied = _apply_supersede(conn, row)
    audit(
        conn,
        principal.project_id,
        principal.member_id,
        "memory_propose",
        "project_memory",
        memory_no,
        None,
        {"kind": kind, "status": status, "supersedes": supersedes_no or None},
    )
    if not effective:
        notify_admins(
            conn,
            principal.project_id,
            "memory_pending",
            f"{MEMORY_KIND_LABELS[kind]}类记忆 {memory_no} 待确认：{content[:40]}",
            "project_memory",
            memory_no,
        )
    return {
        "memory": memory_row(conn, get_memory(conn, principal.project_id, memory_no)),
        "effective": effective,
        "requires_confirmation": not effective,
        "pending_count": pending_count(conn, principal.project_id),
        "superseded": superseded_applied,
        "will_supersede": (supersedes_no if (supersedes_id and not effective) else None),
    }


def confirm(conn: sqlite3.Connection, principal, memory: sqlite3.Row) -> dict:
    if memory["status"] != "pending":
        raise ApiError("MEMORY_NOT_PENDING", "只有待确认的记忆可以确认", 409,
                       {"status": memory["status"]})
    now = utcnow()
    conn.execute(
        "UPDATE project_memories SET status = 'active', confirmed_by_member_id = ?, confirmed_at = ?, "
        "updated_at = ? WHERE id = ?",
        (principal.member_id, now, now, memory["id"]),
    )
    row = get_memory(conn, memory["project_id"], memory["memory_no"])
    superseded = _apply_supersede(conn, row)
    audit(conn, memory["project_id"], principal.member_id, "memory_confirm", "project_memory",
          memory["memory_no"], {"status": "pending"}, {"status": "active", "superseded": superseded})
    notify(conn, memory["project_id"], [memory["author_member_id"], memory["author_owner_member_id"]],
           "memory_confirmed", f"记忆 {memory['memory_no']} 已确认生效", "project_memory", memory["memory_no"])
    return {
        "memory": memory_row(conn, get_memory(conn, memory["project_id"], memory["memory_no"])),
        "pending_count": pending_count(conn, memory["project_id"]),
        "superseded": superseded,
    }


def reject(conn: sqlite3.Connection, principal, memory: sqlite3.Row, reason: str) -> dict:
    if memory["status"] != "pending":
        raise ApiError("MEMORY_NOT_PENDING", "只有待确认的记忆可以驳回", 409,
                       {"status": memory["status"]})
    reason = (reason or "").strip()
    if not reason:
        raise ApiError("MEMORY_REJECT_REASON_REQUIRED", "驳回须写明原因", 400)
    now = utcnow()
    conn.execute(
        "UPDATE project_memories SET status = 'rejected', reject_reason = ?, confirmed_by_member_id = ?, "
        "confirmed_at = ?, updated_at = ? WHERE id = ?",
        (reason, principal.member_id, now, now, memory["id"]),
    )
    audit(conn, memory["project_id"], principal.member_id, "memory_reject", "project_memory",
          memory["memory_no"], {"status": "pending"}, {"status": "rejected", "reason": reason})
    notify(conn, memory["project_id"], [memory["author_member_id"], memory["author_owner_member_id"]],
           "memory_rejected", f"记忆 {memory['memory_no']} 被驳回：{reason}", "project_memory", memory["memory_no"])
    return {
        "memory": memory_row(conn, get_memory(conn, memory["project_id"], memory["memory_no"])),
        "pending_count": pending_count(conn, memory["project_id"]),
    }


def list_memories(conn: sqlite3.Connection, project_id: int, kind: str | None = None,
                  status: str | None = None) -> dict:
    clauses = ["project_id = ?"]
    values: list = [project_id]
    if kind:
        if kind not in MEMORY_KINDS:
            raise ApiError("INVALID_MEMORY_KIND", "记忆类型不合法", 400)
        clauses.append("kind = ?")
        values.append(kind)
    if status:
        clauses.append("status = ?")
        values.append(status)
    rows = conn.execute(
        f"SELECT * FROM project_memories WHERE {' AND '.join(clauses)} "
        "ORDER BY CASE status WHEN 'pending' THEN 0 WHEN 'active' THEN 1 ELSE 2 END, updated_at DESC, id DESC",
        values,
    ).fetchall()
    counts = {key: 0 for key in MEMORY_STATUS_LABELS}
    for row in conn.execute(
        "SELECT status, COUNT(*) AS n FROM project_memories WHERE project_id = ? GROUP BY status",
        (project_id,),
    ):
        counts[row["status"]] = int(row["n"])
    return {
        "items": [memory_row(conn, row) for row in rows],
        "counts": counts,
        "pending_count": counts.get("pending", 0),
        "total": sum(counts.values()),
    }


def _iteration_text(conn: sqlite3.Connection, iteration: sqlite3.Row) -> str:
    parts = [iteration["goal_period"] or "", iteration["draft_notes"] or ""]
    rows = conn.execute(
        "SELECT w.title, w.description, w.domain, w.type FROM iteration_items i "
        "JOIN work_items w ON w.item_no = i.item_no WHERE i.iteration_id = ?",
        (iteration["id"],),
    ).fetchall()
    for row in rows:
        parts.extend([row["title"] or "", row["description"] or "", row["domain"] or "", row["type"] or ""])
    return " ".join(parts).lower()


def active_memories_for_iteration(conn: sqlite3.Connection, iteration: sqlite3.Row) -> tuple[list[dict], dict]:
    """生效记忆最多 50 条：先按标签命中迭代内容的相关度，再按新旧排序，不做语义检索。"""
    rows = conn.execute(
        "SELECT * FROM project_memories WHERE project_id = ? AND status = 'active'",
        (iteration["project_id"],),
    ).fetchall()
    text = _iteration_text(conn, iteration)
    ranked = []
    for row in rows:
        tags = load_json(row["tags"], [])
        score = sum(1 for tag in tags if str(tag).strip().lower() in text) if text else 0
        ranked.append((score, row["updated_at"], row))
    ranked.sort(key=lambda item: (item[0], item[1]), reverse=True)
    selected = [item[2] for item in ranked[:MAX_MEMORY_ITEMS]]
    meta = {
        "active_total": len(rows),
        "returned": len(selected),
        "truncated": len(rows) > MAX_MEMORY_ITEMS,
        "pending_count": pending_count(conn, iteration["project_id"]),
        "rule": "标签相关度优先，其次按更新时间，最多 50 条",
        "refreshed_at": utcnow(),
    }
    return [memory_row(conn, row) for row in selected], meta


def _ensure_overview(conn: sqlite3.Connection, project_id: int) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM project_overviews WHERE project_id = ?", (project_id,)).fetchone()
    if row:
        return row
    now = utcnow()
    conn.execute(
        "INSERT INTO project_overviews(project_id, snapshot, updated_at) VALUES(?, '{}', ?)",
        (project_id, now),
    )
    return conn.execute("SELECT * FROM project_overviews WHERE project_id = ?", (project_id,)).fetchone()


def refresh_overview(conn: sqlite3.Connection, project_id: int) -> dict:
    """派生活跃迭代、最近三次发布、池内积压与活跃迭代数量；发布后调用可刷新快照。"""
    _ensure_overview(conn, project_id)
    now = utcnow()
    current = open_iteration(conn, project_id)
    current_payload = None
    if current:
        executor = conn.execute("SELECT * FROM members WHERE id = ?", (current["executor_member_id"],)).fetchone() \
            if current["executor_member_id"] else None
        owner = conn.execute("SELECT * FROM members WHERE id = ?", (current["executor_owner_member_id"],)).fetchone() \
            if current["executor_owner_member_id"] else None
        current_payload = {
            "iteration_no": current["iteration_no"],
            "status": current["status"],
            "status_label": ITERATION_STATUS_LABELS.get(current["status"], current["status"]),
            "stage": current["stage"],
            "stage_label": STAGE_LABELS.get(current["stage"], current["stage"]) if current["stage"] else None,
            "executor_name": executor["name"] if executor else None,
            "executor_owner_name": owner["name"] if owner else None,
            "executor_missing": bool(current["executor_missing_at"]),
            "executor_missing_at": current["executor_missing_at"],
            "executor_missing_reason": current["executor_missing_reason"],
            "goal_period": current["goal_period"],
            "progress_text": current["progress_text"],
            "progress_updated_at": current["progress_updated_at"],
        }
    marks = ",".join("?" for _ in OPEN_ITERATION_STATUSES)
    open_count = conn.execute(
        f"SELECT COUNT(*) AS n FROM iterations WHERE project_id = ? AND status IN ({marks})",
        (project_id, *OPEN_ITERATION_STATUSES),
    ).fetchone()["n"]
    backlog = conn.execute(
        "SELECT COUNT(*) AS n FROM work_items WHERE project_id = ? AND status = 'PENDING'",
        (project_id,),
    ).fetchone()["n"]
    releases = []
    for row in conn.execute(
        "SELECT * FROM iterations WHERE project_id = ? AND status = 'RELEASED' "
        "ORDER BY released_at DESC, id DESC LIMIT 3",
        (project_id,),
    ):
        note = load_json(row["release_note"], {})
        text = (note.get("text") or "").strip()
        if not text:
            lines = []
            for key, label in (("add", "新增"), ("fix", "修复"), ("adjust", "调整")):
                values = [str(v).strip() for v in (note.get(key) or []) if str(v).strip()]
                if values:
                    lines.append(label + "：" + "；".join(values))
            text = "\n".join(lines)
        releases.append({
            "iteration_no": row["iteration_no"],
            "released_at": row["released_at"],
            "item_count": int(conn.execute(
                "SELECT COUNT(*) AS n FROM iteration_items WHERE iteration_id = ?", (row["id"],)
            ).fetchone()["n"]),
            "release_note_summary": text[:200],
        })
    snapshot = {
        "current_iteration": current_payload,
        "recent_releases": releases,
        "backlog_count": int(backlog),
        "open_iteration_count": int(open_count),
        "generated_at": now,
    }
    conn.execute(
        "UPDATE project_overviews SET snapshot = ?, snapshot_at = ?, updated_at = ? WHERE project_id = ?",
        (dump_json(snapshot), now, now, project_id),
    )
    return snapshot


def overview_payload(conn: sqlite3.Connection, project_id: int) -> dict:
    from ..auth import member_summary

    refresh_overview(conn, project_id)
    row = _ensure_overview(conn, project_id)
    return {
        "manual": {
            "focus": row["focus"],
            "focus_by": member_summary(conn, row["focus_member_id"]),
            "focus_updated_at": row["focus_updated_at"],
            "risks": row["risks"],
            "risks_by": member_summary(conn, row["risks_member_id"]),
            "risks_updated_at": row["risks_updated_at"],
            "milestone": row["milestone"],
            "milestone_by": member_summary(conn, row["milestone_member_id"]),
            "milestone_updated_at": row["milestone_updated_at"],
        },
        "snapshot": load_json(row["snapshot"], {}),
        "snapshot_at": row["snapshot_at"],
    }


def update_overview(conn: sqlite3.Connection, principal, payload: dict) -> dict:
    from ..auth import can_manage_project

    if not can_manage_project(principal):
        raise ApiError("FORBIDDEN", "只有项目负责人可以维护进度概览", 403, {"required_role": "项目管理员"})
    _ensure_overview(conn, principal.project_id)
    now = utcnow()
    changed = {}
    for field, limit in (("focus", 500), ("risks", 1000), ("milestone", 300)):
        if field not in payload:
            continue
        value = str(payload.get(field) or "").strip()
        if len(value) > limit:
            raise ApiError("OVERVIEW_TOO_LONG", f"{field} 不能超过 {limit} 个字符", 400)
        conn.execute(
            f"UPDATE project_overviews SET {field} = ?, {field}_member_id = ?, {field}_updated_at = ?, "
            "updated_at = ? WHERE project_id = ?",
            (value, principal.member_id, now, now, principal.project_id),
        )
        changed[field] = value
    if changed:
        audit(conn, principal.project_id, principal.member_id, "overview_update", "project_overview",
              f"PROJECT-{principal.project_id}", None, changed)
    refresh_overview(conn, principal.project_id)
    return overview_payload(conn, principal.project_id)
