"""项目记忆与项目进度概览：分条记忆、分权生效、取代关系与快照派生。"""

from __future__ import annotations

import sqlite3

from ..common import ApiError, dump_json, load_json, page_meta, page_params, utcnow
from ..constants import (
    CHANNEL_LABELS,
    CHANNEL_UNKNOWN_LABEL,
    MEMORY_AUTO_ACTIVE_KINDS,
    MEMORY_KIND_LABELS,
    MEMORY_KINDS,
    MEMORY_REVIEW_DECISIONS,
    MEMORY_REVIEW_STATUS_LABELS,
    MEMORY_STATUS_LABELS,
    OPEN_ITERATION_STATUSES,
    PROJECT_INTRO_MAX_CHARS,
    PROJECT_INTRO_TAG,
    ROLE_ADMIN,
    ROLE_REQUIREMENT_ADMIN,
    STAGE_LABELS,
    SUBJECT_TYPE_LABELS,
    ITERATION_STATUS_LABELS,
)
from ..database import next_seq
from ..store import (
    audit,
    audit_create,
    get_iteration,
    get_work_item,
    notify,
    notify_admins,
    open_iteration,
    submit_identity,
)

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


def _normalize_content(text: str) -> str:
    """忽略大小写与连续空白后比较，用于拦截完全重复的记忆正文。"""
    return " ".join(str(text or "").split()).casefold()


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
        "confirm_mode": (row["confirm_mode"]
                         or ("HUMAN" if row["confirmed_by_member_id"] else None)),
        "is_agent_proxy": row["confirm_mode"] == "AGENT_PROXY",
        "confirm_agent": member_summary(conn, row["confirm_agent_member_id"]),
        "confirm_owner": member_summary(conn, row["confirm_owner_member_id"]),
        "confirm_note": row["confirm_note"],
        "reject_reason": row["reject_reason"],
        "submit_channel": row["submit_channel"],
        "submit_channel_label": (CHANNEL_LABELS.get(row["submit_channel"], CHANNEL_UNKNOWN_LABEL)
                                 if row["submit_channel"] else CHANNEL_UNKNOWN_LABEL),
        "subject_type": row["subject_type"],
        "subject_type_label": (SUBJECT_TYPE_LABELS.get(row["subject_type"], CHANNEL_UNKNOWN_LABEL)
                               if row["subject_type"] else CHANNEL_UNKNOWN_LABEL),
        "subject_owner": member_summary(conn, row["subject_owner_member_id"]),
    }


def pending_count(conn: sqlite3.Connection, project_id: int) -> int:
    row = conn.execute(
        "SELECT COUNT(*) AS n FROM project_memories WHERE project_id = ? AND status = 'pending'",
        (project_id,),
    ).fetchone()
    return int(row["n"])


def _pending_rows(conn: sqlite3.Connection, project_id: int) -> list[dict]:
    rows = conn.execute(
        "SELECT * FROM project_memories WHERE project_id = ? AND status = 'pending' "
        "ORDER BY created_at ASC, id ASC",
        (project_id,),
    ).fetchall()
    return [memory_row(conn, row) for row in rows]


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
    """C6 / 界面共用入口：教训与背景立即生效，约束与规则进入待确认。"""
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

    # 去重：同项目里内容完全一致的生效中/待确认记忆不重复入库，避免每轮迭代堆积同义条目。
    normalized = _normalize_content(content)
    for existing in conn.execute(
        "SELECT memory_no, content FROM project_memories "
        "WHERE project_id = ? AND status IN ('active', 'pending')",
        (principal.project_id,),
    ):
        if _normalize_content(existing["content"]) == normalized:
            raise ApiError(
                "MEMORY_DUPLICATE",
                f"已存在相同内容的记忆 {existing['memory_no']}，请直接复用；如需替换旧口径请用 supersedes",
                409,
                {"memory_no": existing["memory_no"]},
            )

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
    identity = submit_identity(principal, "MCP" if principal.is_agent else "NATURAL_API")
    conn.execute(
        "INSERT INTO project_memories(project_id, memory_no, seq, kind, content, tags, source_iteration_id, "
        "source_item_id, author_member_id, author_owner_member_id, submit_channel, subject_type, "
        "subject_owner_member_id, status, supersedes_id, created_at, updated_at) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            principal.project_id, memory_no, seq, kind, content, dump_json(tags),
            source_iteration_id, source_item_id, principal.member_id, owner_member_id,
            identity["channel"], identity["subject_type"], identity["subject_owner_member_id"],
            status, supersedes_id, now, now,
        ),
    )
    row = get_memory(conn, principal.project_id, memory_no)
    superseded_applied = None
    if effective and supersedes_id:
        superseded_applied = _apply_supersede(conn, row)
    audit_create(conn, principal.project_id, principal.member_id, "memory_propose", "project_memory",
                 memory_no, identity,
                 extra={"kind": kind, "status": status, "supersedes": supersedes_no or None})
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


# ============================== 项目介绍（单例背景记忆） ==============================

def _intro_rows(conn: sqlite3.Connection, project_id: int) -> list[sqlite3.Row]:
    """项目介绍使用 context 类记忆 + 固定标签承载；按写入顺序返回，历史版本一并保留。"""
    rows = conn.execute(
        "SELECT * FROM project_memories WHERE project_id = ? AND kind = 'context' ORDER BY id",
        (project_id,),
    ).fetchall()
    return [row for row in rows if PROJECT_INTRO_TAG in load_json(row["tags"], [])]


def get_project_intro(conn: sqlite3.Connection, project_id: int) -> sqlite3.Row | None:
    for row in reversed(_intro_rows(conn, project_id)):
        if row["status"] == "active":
            return row
    return None


def _can_edit_intro(principal) -> bool:
    from ..auth import is_read_only

    if is_read_only(principal):
        return False
    # 负责人或需求管理员本人；Agent 需在这两个角色上与所属自然人取交集后具备权限。
    return principal.has_authority(ROLE_ADMIN) or principal.has_authority(ROLE_REQUIREMENT_ADMIN)


def intro_payload(conn: sqlite3.Connection, project_id: int) -> dict:
    from ..auth import member_summary

    current = get_project_intro(conn, project_id)
    history = [
        {
            "memory_no": row["memory_no"],
            "content": row["content"],
            "status": row["status"],
            "status_label": MEMORY_STATUS_LABELS.get(row["status"], row["status"]),
            "author": member_summary(conn, row["author_member_id"]),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }
        for row in _intro_rows(conn, project_id)
    ]
    return {
        "intro": memory_row(conn, current) if current else None,
        "history": list(reversed(history)),
        "has_content": bool(current),
        "editable_roles": [ROLE_ADMIN, ROLE_REQUIREMENT_ADMIN],
    }


def set_project_intro(conn: sqlite3.Connection, principal, content: str,
                      note: str | None = None) -> dict:
    """新增或编辑项目介绍：写入审计并保留历史版本；空内容与无权限编辑均拒绝。"""
    text = str(content or "").strip()
    if not text:
        raise ApiError("INVALID_PROJECT_INTRO", "项目介绍正文不能为空", 400, {"field": "content"})
    if len(text) > PROJECT_INTRO_MAX_CHARS:
        raise ApiError("INVALID_PROJECT_INTRO", f"项目介绍不能超过 {PROJECT_INTRO_MAX_CHARS} 个字符", 400,
                       {"field": "content", "max": PROJECT_INTRO_MAX_CHARS})
    if not _can_edit_intro(principal):
        raise ApiError("FORBIDDEN", "只有项目负责人或需求管理员可以编辑项目介绍", 403,
                       {"required_role": [ROLE_ADMIN, ROLE_REQUIREMENT_ADMIN]})
    previous = get_project_intro(conn, principal.project_id)
    project = conn.execute("SELECT * FROM projects WHERE id = ?", (principal.project_id,)).fetchone()
    memory_no, seq = _memory_no(conn, principal.project_id, project["project_key"])
    now = utcnow()
    owner_member_id = principal.owner_member_id if principal.is_agent else None
    identity = submit_identity(principal, "MCP" if principal.is_agent else "NATURAL_API")
    conn.execute(
        "INSERT INTO project_memories(project_id, memory_no, seq, kind, content, tags, source_iteration_id, "
        "source_item_id, author_member_id, author_owner_member_id, submit_channel, subject_type, "
        "subject_owner_member_id, status, supersedes_id, created_at, updated_at) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,'active',?,?,?)",
        (
            principal.project_id, memory_no, seq, "context", text, dump_json([PROJECT_INTRO_TAG]),
            None, None, principal.member_id, owner_member_id,
            identity["channel"], identity["subject_type"], identity["subject_owner_member_id"],
            int(previous["id"]) if previous else None, now, now,
        ),
    )
    row = get_memory(conn, principal.project_id, memory_no)
    superseded = _apply_supersede(conn, row) if previous else None
    audit_create(
        conn, principal.project_id, principal.member_id, "project_intro_update", "project_memory",
        memory_no, identity,
        extra={"previous": superseded, "chars": len(text), "note": (note or "").strip() or None},
    )
    return {
        "memory": memory_row(conn, row),
        "previous": superseded,
        "history": intro_payload(conn, principal.project_id)["history"],
    }


def confirm(conn: sqlite3.Connection, principal, memory: sqlite3.Row, *,
            mode: str = "HUMAN", confirmed_by_member_id: int | None = None,
            agent_member_id: int | None = None, owner_member_id: int | None = None,
            note: str | None = None) -> dict:
    if memory["status"] != "pending":
        raise ApiError("MEMORY_NOT_PENDING", "只有待确认的记忆可以确认", 409,
                       {"status": memory["status"]})
    now = utcnow()
    confirmed_by = confirmed_by_member_id or principal.member_id
    conn.execute(
        "UPDATE project_memories SET status = 'active', confirmed_by_member_id = ?, confirmed_at = ?, "
        "confirm_mode = ?, confirm_agent_member_id = ?, confirm_owner_member_id = ?, confirm_note = ?, "
        "updated_at = ? WHERE id = ?",
        (confirmed_by, now, mode, agent_member_id, owner_member_id, note, now, memory["id"]),
    )
    row = get_memory(conn, memory["project_id"], memory["memory_no"])
    superseded = _apply_supersede(conn, row)
    audit(conn, memory["project_id"], principal.member_id, "memory_confirm", "project_memory",
          memory["memory_no"], {"status": "pending"},
          {"status": "active", "superseded": superseded, "mode": mode,
           "confirmed_by": confirmed_by, "agent_member_id": agent_member_id,
           "owner_member_id": owner_member_id, "note": note})
    notify(conn, memory["project_id"], [memory["author_member_id"], memory["author_owner_member_id"]],
           "memory_confirmed", f"记忆 {memory['memory_no']} 已确认生效", "project_memory", memory["memory_no"])
    return {
        "memory": memory_row(conn, get_memory(conn, memory["project_id"], memory["memory_no"])),
        "pending_count": pending_count(conn, memory["project_id"]),
        "superseded": superseded,
    }


def confirm_via_agent(conn: sqlite3.Connection, principal, memory: sqlite3.Row,
                      payload: dict) -> dict:
    """Agent 代所属自然人确认待确认记忆：必须带明确确认证据，审计记为 AGENT_PROXY。"""
    if not principal.is_agent or not principal.owner_member_id:
        raise ApiError("FORBIDDEN", "只有 Agent 可代其所属自然人确认记忆", 403)
    if memory["author_owner_member_id"] != principal.owner_member_id:
        raise ApiError("FORBIDDEN", "只能代本 Agent 所属自然人确认其名下的记忆提案", 403,
                       {"memory_no": memory["memory_no"]})
    if payload.get("owner_confirmed") is not True:
        raise ApiError("MEMORY_CONFIRMATION_REQUIRED",
                       "须所属自然人在会话中明确表示确认后，Agent 才能代为确认", 409)
    note = str(payload.get("owner_confirmation_note") or "").strip()
    if not note:
        raise ApiError("MEMORY_CONFIRMATION_REQUIRED", "代确认须记录所属自然人的明确确认表述", 400)
    result = confirm(
        conn, principal, memory,
        mode="AGENT_PROXY",
        confirmed_by_member_id=principal.owner_member_id,
        agent_member_id=principal.member_id,
        owner_member_id=principal.owner_member_id,
        note=note,
    )
    result["pending_memories"] = _pending_rows(conn, principal.project_id)
    return result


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


def _intro_exclusion() -> tuple[str, str]:
    """项目介绍（固定标签）不进入记忆条目列表、总数与状态计数；下发给 Agent 的生效记忆不受影响。"""
    return "NOT (kind = 'context' AND tags LIKE ?)", f'%"{PROJECT_INTRO_TAG}"%'


def memory_status_counts(conn: sqlite3.Connection, project_id: int) -> dict:
    """记忆状态计数：与记忆条目列表使用同一排除口径，剔除项目介绍当前版与全部历史版本。"""
    exclude_sql, exclude_value = _intro_exclusion()
    counts = {key: 0 for key in MEMORY_STATUS_LABELS}
    for row in conn.execute(
        f"SELECT status, COUNT(*) AS n FROM project_memories WHERE project_id = ? AND {exclude_sql} "
        "GROUP BY status",
        (project_id, exclude_value),
    ):
        counts[row["status"]] = int(row["n"])
    return counts


def list_memories(conn: sqlite3.Connection, project_id: int, kind: str | None = None,
                  status: str | None = None, page: int = 1,
                  page_size: int = 20) -> dict:
    exclude_sql, exclude_value = _intro_exclusion()
    clauses = ["project_id = ?", exclude_sql]
    values: list = [project_id, exclude_value]
    if kind:
        if kind not in MEMORY_KINDS:
            raise ApiError("INVALID_MEMORY_KIND", "记忆类型不合法", 400)
        clauses.append("kind = ?")
        values.append(kind)
    if status:
        clauses.append("status = ?")
        values.append(status)
    where = " AND ".join(clauses)
    page, size = page_params(page, page_size)
    total = int(conn.execute(
        f"SELECT COUNT(*) FROM project_memories WHERE {where}", values).fetchone()[0])
    rows = conn.execute(
        f"SELECT * FROM project_memories WHERE {where} "
        "ORDER BY CASE status WHEN 'pending' THEN 0 WHEN 'active' THEN 1 ELSE 2 END, "
        "updated_at DESC, id DESC LIMIT ? OFFSET ?",
        (*values, size, (page - 1) * size),
    ).fetchall()
    counts = memory_status_counts(conn, project_id)
    return {
        "items": [memory_row(conn, row) for row in rows],
        "counts": counts,
        "pending_count": counts.get("pending", 0),
        "total": total,
        **page_meta(total, page, size),
    }


def get_iteration_review(conn: sqlite3.Connection, iteration_id: int) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM iteration_memory_reviews WHERE iteration_id = ?", (iteration_id,)
    ).fetchone()


def _review_row(conn: sqlite3.Connection, row: sqlite3.Row) -> dict:
    from ..auth import member_summary

    return {
        "decision": row["decision"],
        "decision_label": MEMORY_REVIEW_STATUS_LABELS.get(row["decision"], row["decision"]),
        "reason": row["reason"],
        "memory_nos": load_json(row["memory_nos"], []),
        "actor": member_summary(conn, row["actor_member_id"]),
        "actor_owner": member_summary(conn, row["actor_owner_member_id"]),
        "at": row["updated_at"],
    }


def iteration_review_summary(conn: sqlite3.Connection, iteration: sqlite3.Row) -> dict:
    """迭代维度的记忆评估状态：没有留痕记录即视为待评估。"""
    row = get_iteration_review(conn, iteration["id"])
    decision = row["decision"] if row else "PENDING"
    return {
        "status": decision,
        "status_label": MEMORY_REVIEW_STATUS_LABELS.get(decision, decision),
        "required": row is None,
        "last_review": _review_row(conn, row) if row else None,
        "pending_count": pending_count(conn, iteration["project_id"]),
    }


def submission_memory_review(payload: dict) -> tuple[str, str, list]:
    """解析提交完成报告时必带的记忆评估结论，缺失时拒绝提交。"""
    review = payload.get("memory_review")
    if not isinstance(review, dict):
        raise ApiError(
            "MEMORY_REVIEW_REQUIRED",
            "提交完成报告时必须同时提交记忆评估结论：UPDATED 列出关联记忆编号，"
            "或 SKIPPED 写明无需更新的理由",
            400,
            {
                "missing": ["memory_review"],
                "expected": {
                    "memory_review": {
                        "decision": "UPDATED|SKIPPED",
                        "memory_nos": ["MEM-XXX-0001"],
                        "reason": "SKIPPED 时必填",
                    }
                },
            },
        )
    decision = str(review.get("decision") or "").strip().upper()
    if not decision:
        raise ApiError(
            "MEMORY_REVIEW_REQUIRED",
            "记忆评估结论缺少 decision：UPDATED 列出关联记忆编号，或 SKIPPED 写明无需更新的理由",
            400,
            {"missing": ["memory_review.decision"], "allowed": list(MEMORY_REVIEW_DECISIONS)},
        )
    memory_nos = review.get("memory_nos") or []
    if not isinstance(memory_nos, list):
        raise ApiError("MEMORY_REVIEW_EMPTY", "memory_nos 须为记忆编号数组", 400)
    return decision, str(review.get("reason") or ""), memory_nos


def record_iteration_review(conn: sqlite3.Connection, principal, iteration: sqlite3.Row,
                            decision: str, reason: str, memory_nos: list[str]) -> dict:
    """记录迭代的记忆评估结论，未更新的原因也留痕。"""
    if iteration["status"] not in ("IN_EXECUTION", "DEV_DONE", "RELEASED"):
        raise ApiError("MEMORY_REVIEW_NOT_AVAILABLE", "只有执行中、研发完成或已发布的迭代可以记录记忆评估", 409,
                       {"status": iteration["status"]})
    allowed = (
        principal.is_admin
        or principal.member_id in (iteration["executor_member_id"], iteration["executor_owner_member_id"])
        or (principal.owner_member_id
            and principal.owner_member_id == iteration["executor_owner_member_id"])
    )
    if not allowed:
        raise ApiError("FORBIDDEN", "只有本迭代执行主理、其所属自然人或项目负责人可以记录记忆评估", 403)
    decision = str(decision or "").upper()
    if decision not in MEMORY_REVIEW_DECISIONS:
        raise ApiError("INVALID_MEMORY_REVIEW", "评估结论只能是 UPDATED 或 SKIPPED", 400,
                       {"allowed": list(MEMORY_REVIEW_DECISIONS)})
    reason = str(reason or "").strip()
    if len(reason) > 300:
        raise ApiError("INVALID_MEMORY_REVIEW", "评估说明不能超过 300 个字符", 400)
    memory_nos = [str(no).strip() for no in (memory_nos or []) if str(no).strip()]
    if decision == "UPDATED":
        if not memory_nos:
            raise ApiError("MEMORY_REVIEW_EMPTY", "决定更新记忆时须列出本轮新增或更新的记忆编号", 400)
        if len(set(memory_nos)) != len(memory_nos):
            raise ApiError("MEMORY_REVIEW_EMPTY", "记忆编号不能重复", 400)
        verified: list[str] = []
        for no in memory_nos:
            memory = get_memory(conn, iteration["project_id"], no)
            if memory["status"] == "rejected":
                raise ApiError("MEMORY_REVIEW_INVALID_MEMORY", f"记忆 {no} 已被驳回，不能计入本轮评估", 409,
                               {"memory_no": no})
            related = (
                memory["source_iteration_id"] == iteration["id"]
                or memory["author_member_id"] == principal.member_id
                or (principal.owner_member_id
                    and memory["author_owner_member_id"] == principal.owner_member_id)
            )
            if not related:
                raise ApiError(
                    "MEMORY_REVIEW_INVALID_MEMORY",
                    f"记忆 {no} 与本轮迭代或本 Agent 无归属关系，不能计入本轮评估",
                    409,
                    {"memory_no": no},
                )
            verified.append(no)
        memory_nos = verified
        reason = reason or f"本轮新增或更新 {len(memory_nos)} 条记忆"
    elif not reason:
        raise ApiError(
            "MEMORY_REVIEW_REASON_REQUIRED",
            "决定不更新记忆时须写明原因，便于回溯本轮为何没有产生记忆",
            400,
        )
    now = utcnow()
    existing = get_iteration_review(conn, iteration["id"])
    before = None
    if existing:
        before = {"decision": existing["decision"], "reason": existing["reason"],
                  "memory_nos": load_json(existing["memory_nos"], [])}
        conn.execute(
            "UPDATE iteration_memory_reviews SET decision = ?, reason = ?, memory_nos = ?, "
            "actor_member_id = ?, actor_owner_member_id = ?, updated_at = ? WHERE id = ?",
            (decision, reason, dump_json(memory_nos), principal.member_id,
             principal.owner_member_id, now, existing["id"]),
        )
    else:
        conn.execute(
            "INSERT INTO iteration_memory_reviews(project_id, iteration_id, decision, reason, memory_nos, "
            "actor_member_id, actor_owner_member_id, created_at, updated_at) VALUES(?,?,?,?,?,?,?,?,?)",
            (iteration["project_id"], iteration["id"], decision, reason, dump_json(memory_nos),
             principal.member_id, principal.owner_member_id, now, now),
        )
    audit(conn, iteration["project_id"], principal.member_id, "iteration_memory_review", "iteration",
          iteration["iteration_no"], before,
          {"decision": decision, "reason": reason, "memory_nos": memory_nos,
           "actor_owner_member_id": principal.owner_member_id})
    return iteration_review_summary(conn, iteration)


def build_completion_memory_review(conn: sqlite3.Connection, iteration: sqlite3.Row,
                                   stage: str = "COMPLETE") -> dict:
    """完成动作返回的记忆评估指令与依据，避免 Agent 凭自觉决定是否沉淀。"""
    summary = iteration_review_summary(conn, iteration)
    active, meta = active_memories_for_iteration(conn, iteration)
    pending = _pending_rows(conn, iteration["project_id"])
    item_rows = conn.execute(
        "SELECT w.item_no, w.type, w.title, w.domain, i.is_extra FROM iteration_items i "
        "JOIN work_items w ON w.item_no = i.item_no AND w.iteration_id = i.iteration_id "
        "WHERE i.iteration_id = ? ORDER BY i.position ASC, i.id ASC",
        (iteration["id"],),
    ).fetchall()
    total = len(item_rows)
    extra = sum(1 for row in item_rows if row["is_extra"])
    signals = [f"本轮共 {total} 条条目（计划内 {total - extra}、临时加入 {extra}）"]
    if extra:
        signals.append("存在临时加入条目：回看是否有需求拆分、验收口径或协作约束值得沉淀")
    changes = load_json(iteration["review_scope_changes"], [])
    if changes:
        added = sum(len(entry.get("added") or []) for entry in changes if isinstance(entry, dict))
        signals.append(f"评审期间范围变更 {len(changes)} 次，追加 {added} 条")
    report = load_json(iteration["completion_report"], {}) or {}
    if isinstance(report, dict) and report.get("markdown"):
        chars = report.get("chars") or len(report["markdown"])
        missing = report.get("missing_sections") or []
        signals.append(f"完成报告 {chars} 字" + (f"，缺少小节：{'、'.join(missing)}" if missing else ""))
    if iteration["review_comment"]:
        signals.append(f"评审意见：{str(iteration['review_comment'])[:100]}")
    if iteration["progress_text"]:
        signals.append(f"最后进展：{str(iteration['progress_text'])[:100]}")
    signals.append(f"现有生效记忆 {meta['active_total']} 条，待确认 {len(pending)} 条")
    instruction = (
        f"迭代 {iteration['iteration_no']} 的记忆评估随完成报告一并提交："
        "提交 C3 SUBMIT_REPORT 时必须同时给出评估结论——"
        "UPDATED 列出本轮新增或更新的记忆编号，或 SKIPPED 写明无需更新的理由。"
        "先读 basis 中现有生效记忆、待确认项与本轮条目/报告/评审线索；"
        "新的教训(lesson)或背景(context)可直接 C6 PROPOSE 生效；"
        "新的约束(constraint)或规则(rule)提案后，须请所属自然人在会话中明确确认，"
        "再用 C6 CONFIRM 落库（owner_confirmed=true 且填写原话）；"
        "旧口径被替代时用 supersedes 取代，重复内容不要重复写入。"
    )
    return {
        "required": summary["required"],
        "stage": stage,
        "status": summary["status"],
        "status_label": summary["status_label"],
        "instruction": instruction,
        "basis": {
            "active_memories": active[:15],
            "active_total": meta["active_total"],
            "pending_memories": pending,
            "iteration_items": [
                {"item_no": row["item_no"], "type": row["type"], "title": row["title"],
                 "domain": row["domain"], "is_extra": bool(row["is_extra"])}
                for row in item_rows[:20]
            ],
            "item_count": total,
            "extra_count": extra,
            "signals": signals,
            "report": {
                "has_report": bool(isinstance(report, dict) and report.get("markdown")),
                "chars": (report.get("chars") or 0) if isinstance(report, dict) else 0,
                "missing_sections": (report.get("missing_sections") or []) if isinstance(report, dict) else [],
            },
        },
        "last_review": summary["last_review"],
        "next": {
            "evaluate": (f"C6 action=EVALUATE iteration_no={iteration['iteration_no']} "
                         "decision=UPDATED|SKIPPED reason=... memory_nos=[...]"),
            "propose": "C6 action=PROPOSE kind=lesson|context|constraint|rule content=...",
            "confirm": ("C6 action=CONFIRM memory_no=... owner_confirmed=true "
                        "owner_confirmation_note=所属自然人原话"),
        },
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
        # 概览内的记忆计数与记忆条目列表同一排除口径（剔除项目介绍当前版与全部历史版本）。
        "memory_counts": memory_status_counts(conn, project_id),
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
        "memory_counts": memory_status_counts(conn, project_id),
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
