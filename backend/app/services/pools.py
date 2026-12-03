"""两级池：反馈、工作项、评估、转正、结案、合并。"""

from __future__ import annotations

import sqlite3
from typing import Any

from ..common import ApiError, dump_json, load_json, utcnow
from ..constants import (
    CLOSE_REASONS,
    FEEDBACK_STATUS_LABELS,
    FEEDBACK_TERMINAL,
    FEEDBACK_TRANSITIONS,
    ITEM_STATUS_LABELS,
    ROLE_REQUIREMENT_ADMIN,
)
from ..database import next_seq
from ..store import (
    audit,
    audit_create,
    get_feedback,
    get_work_item,
    notify_role,
    submit_identity,
)


def _default_identity(source: str) -> dict:
    """未显式传入身份时按来源回退，保证所有创建路径都落通道与主体类型。"""
    if source == "AGENT":
        return {"channel": "MCP", "subject_type": "AGENT", "subject_owner_member_id": None}
    if source == "PUBLIC":
        return {"channel": "PUBLIC", "subject_type": "PUBLIC", "subject_owner_member_id": None}
    return {"channel": "WEB", "subject_type": "HUMAN", "subject_owner_member_id": None}


def _require(payload: dict, *fields: str) -> None:
    missing = [f for f in fields if not str(payload.get(f) or "").strip()]
    if missing:
        raise ApiError("MISSING_FIELDS", "缺少必填字段", 400, {"missing": missing})


def create_feedback(
    conn: sqlite3.Connection,
    project: sqlite3.Row,
    payload: dict,
    source: str = "PUBLIC",
    screenshots: list[dict] | None = None,
    fingerprint: str | None = None,
    actor_member_id: int | None = None,
    submitter_account_id: int | None = None,
    audit_extra: dict | None = None,
    identity: dict | None = None,
) -> sqlite3.Row:
    title = str(payload.get("title") or "").strip()
    description = str(payload.get("description") or "").strip()
    if not title or not description:
        missing = [name for name, value in (("标题", title), ("描述", description)) if not value]
        raise ApiError("MISSING_FIELDS", "标题与描述必填", 400, {"missing": missing})
    identity = identity or _default_identity(source)
    seq = next_seq(conn, "feedbacks", project["id"])
    feedback_no = f"FB-{project['project_key']}-{seq:04d}"
    now = utcnow()
    conn.execute(
        "INSERT INTO feedbacks(project_id, feedback_no, seq, title, description, screenshots, contact, environment, "
        "source, submitter_account_id, creator_member_id, submit_channel, subject_type, subject_owner_member_id, "
        "status, fingerprint, created_at, updated_at) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            project["id"], feedback_no, seq, title, description,
            dump_json(screenshots or []), payload.get("contact"), payload.get("environment"),
            source, submitter_account_id, actor_member_id,
            identity["channel"], identity["subject_type"], identity["subject_owner_member_id"],
            "RECEIVED", fingerprint, now, now,
        ),
    )
    audit_create(conn, project["id"], actor_member_id, "feedback_create", "feedback", feedback_no,
                 identity, source=source, extra={"title": title, **(audit_extra or {})})
    notify_role(
        conn, project["id"], ROLE_REQUIREMENT_ADMIN, "feedback_new",
        f"新反馈 {feedback_no}：{title}", "feedback", feedback_no,
    )
    row = get_feedback(conn, project["id"], feedback_no)
    from . import versions
    versions.ensure_initial_version(conn, row, versions.TARGET_FEEDBACK)
    return row


def transition_feedback(conn: sqlite3.Connection, principal, feedback: sqlite3.Row, target_status: str) -> sqlite3.Row:
    if target_status not in FEEDBACK_TRANSITIONS:
        raise ApiError("INVALID_STATUS", "未知的反馈状态", 400)
    if feedback["status"] in FEEDBACK_TERMINAL:
        raise ApiError("FEEDBACK_CLOSED", "反馈已处于终态，不可再迁移", 409)
    if target_status not in FEEDBACK_TRANSITIONS[feedback["status"]]:
        raise ApiError(
            "INVALID_TRANSITION",
            f"不能从「{FEEDBACK_STATUS_LABELS.get(feedback['status'])}」迁移到「"
            f"{FEEDBACK_STATUS_LABELS.get(target_status)}」",
            409,
        )
    if target_status in ("PROMOTED", "CLOSED"):
        raise ApiError("USE_DEDICATED_ACTION", "转正与结案请使用对应操作", 400)
    before = {"status": feedback["status"]}
    conn.execute(
        "UPDATE feedbacks SET status = ?, updated_at = ? WHERE id = ?",
        (target_status, utcnow(), feedback["id"]),
    )
    audit(conn, feedback["project_id"], principal.member_id, "feedback_status_change",
          "feedback", feedback["feedback_no"], before, {"status": target_status})
    return get_feedback(conn, feedback["project_id"], feedback["feedback_no"])


def close_feedback(conn: sqlite3.Connection, principal, feedback: sqlite3.Row, reason: str) -> sqlite3.Row:
    if feedback["status"] in FEEDBACK_TERMINAL:
        raise ApiError("FEEDBACK_CLOSED", "反馈已处于终态", 409)
    if reason not in CLOSE_REASONS:
        raise ApiError("INVALID_CLOSE_REASON", "结案原因不合法", 400, {"allowed": CLOSE_REASONS})
    now = utcnow()
    before = {"status": feedback["status"]}
    conn.execute(
        "UPDATE feedbacks SET status = 'CLOSED', close_reason = ?, closed_by = ?, closed_at = ?, updated_at = ? "
        "WHERE id = ?",
        (reason, principal.member_id, now, now, feedback["id"]),
    )
    audit(conn, feedback["project_id"], principal.member_id, "feedback_close", "feedback",
          feedback["feedback_no"], before, {"status": "CLOSED", "reason": reason})
    return get_feedback(conn, feedback["project_id"], feedback["feedback_no"])


def next_item_no(conn: sqlite3.Connection, project: sqlite3.Row, item_type: str) -> tuple[str, int]:
    if item_type not in ("REQ", "BUG"):
        raise ApiError("INVALID_ITEM_TYPE", "类型只能是需求（REQ）或缺陷（BUG）", 400)
    seq = next_seq(conn, "work_items", project["id"], f" AND type = '{item_type}'")
    return f"{item_type}-{project['project_key']}-{seq:04d}", seq


def create_work_item(
    conn: sqlite3.Connection,
    project: sqlite3.Row,
    principal,
    payload: dict,
    source: str,
    status: str = "PENDING",
    iteration_id: int | None = None,
    source_feedback: str | None = None,
    owner_member_id: int | None = None,
    submitter_account_id: int | None = None,
    identity: dict | None = None,
    audit_extra: dict | None = None,
) -> sqlite3.Row:
    item_type = str(payload.get("type") or "").upper()
    if item_type == "需求":
        item_type = "REQ"
    if item_type == "缺陷":
        item_type = "BUG"
    item_no, seq = next_item_no(conn, project, item_type)
    title = str(payload.get("title") or "").strip()
    description = str(payload.get("description") or "").strip()
    domain = str(payload.get("domain") or "").strip()
    acceptance = str(payload.get("acceptance") or "").strip()
    if not title or not description:
        raise ApiError("MISSING_FIELDS", "标题与描述必填", 400)
    if source == "FEEDBACK":
        if not domain or not acceptance:
            raise ApiError("MISSING_FIELDS", "转正需确定功能域与验收口径", 400)
    identity = identity or _default_identity(source)
    owner_for_identity = identity.get("subject_owner_member_id")
    if identity["subject_type"] == "AGENT" and not owner_for_identity:
        owner_for_identity = owner_member_id
    now = utcnow()
    conn.execute(
        "INSERT INTO work_items(project_id, item_no, seq, type, title, description, domain, impact, severity, "
        "importance, urgency, acceptance, prereq_note, agent_summary, status, source, source_feedback, "
        "submitter_account_id, iteration_id, creator_member_id, owner_member_id, submit_channel, subject_type, "
        "subject_owner_member_id, created_at, updated_at) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            project["id"], item_no, seq, item_type, title, description, domain,
            payload.get("impact") or "SOME", payload.get("severity") or "MEDIUM",
            1 if payload.get("importance") else 0, 1 if payload.get("urgency") else 0,
            acceptance, payload.get("prereq_note"), payload.get("agent_summary"), status, source,
            source_feedback, submitter_account_id, iteration_id,
            getattr(principal, "member_id", None), owner_member_id,
            identity["channel"], identity["subject_type"], owner_for_identity, now, now,
        ),
    )
    item = get_work_item(conn, project["id"], item_no)
    audit_create(conn, project["id"], getattr(principal, "member_id", None), "work_item_create",
                 "work_item", item_no,
                 {**identity, "subject_owner_member_id": owner_for_identity},
                 source=source, extra={"title": title, **(audit_extra or {})})
    from . import versions
    versions.ensure_initial_version(conn, item, versions.TARGET_WORK_ITEM)
    return item


def promote_feedback(conn: sqlite3.Connection, principal, feedback: sqlite3.Row, payload: dict,
                     identity: dict | None = None) -> sqlite3.Row:
    if feedback["status"] == "PROMOTED":
        raise ApiError("FEEDBACK_ALREADY_PROMOTED", "该反馈已转正", 409,
                       {"promoted_to": feedback["promoted_to"]})
    if feedback["status"] == "CLOSED":
        raise ApiError("FEEDBACK_CLOSED", "已结案的反馈不能转正", 409)
    _require(payload, "type", "domain", "acceptance")
    project = conn.execute("SELECT * FROM projects WHERE id = ?", (feedback["project_id"],)).fetchone()
    merged = dict(payload)
    merged.setdefault("title", feedback["title"])
    merged.setdefault("description", feedback["description"])
    item = create_work_item(
        conn, project, principal, merged, source="FEEDBACK",
        source_feedback=feedback["feedback_no"], identity=identity,
    )
    now = utcnow()
    before = {"status": feedback["status"]}
    conn.execute(
        "UPDATE feedbacks SET status = 'PROMOTED', promoted_to = ?, promoted_by = ?, promoted_at = ?, "
        "updated_at = ? WHERE id = ?",
        (item["item_no"], principal.member_id, now, now, feedback["id"]),
    )
    audit(conn, feedback["project_id"], principal.member_id, "feedback_promote", "feedback",
          feedback["feedback_no"], before, {"status": "PROMOTED", "promoted_to": item["item_no"]})
    return item


def close_work_item(conn: sqlite3.Connection, principal, item: sqlite3.Row, reason: str | None) -> sqlite3.Row:
    if item["status"] == "CLOSED":
        raise ApiError("WORK_ITEM_CLOSED", "条目已关闭", 409)
    if item["iteration_id"]:
        iteration = conn.execute("SELECT status, iteration_no FROM iterations WHERE id = ?",
                                 (item["iteration_id"],)).fetchone()
        if iteration and iteration["status"] not in ("DRAFT", "PENDING_REVIEW"):
            raise ApiError("ITERATION_IN_PROGRESS", "条目已进入迭代，请先在迭代内移出", 409)
        conn.execute("DELETE FROM iteration_items WHERE iteration_id = ? AND item_no = ?",
                     (item["iteration_id"], item["item_no"]))
    conn.execute(
        "UPDATE work_items SET status = 'CLOSED', iteration_id = NULL, updated_at = ? WHERE id = ?",
        (utcnow(), item["id"]),
    )
    audit(conn, item["project_id"], principal.member_id, "work_item_close", "work_item",
          item["item_no"], {"status": item["status"]}, {"status": "CLOSED", "reason": reason})
    return get_work_item(conn, item["project_id"], item["item_no"])


def mark_duplicate(conn: sqlite3.Connection, principal, item: sqlite3.Row, target_no: str) -> sqlite3.Row:
    if target_no == item["item_no"]:
        raise ApiError("INVALID_TARGET", "不能标记为自身重复", 400)
    target = get_work_item(conn, item["project_id"], target_no)
    if target["status"] == "CLOSED":
        raise ApiError("INVALID_TARGET", "主条目已关闭", 409)
    merged = load_json(target["merged_feedback"], [])
    for ref in [item["source_feedback"], *load_json(item["merged_feedback"], [])]:
        if ref and ref not in merged:
            merged.append(ref)
    if item["iteration_id"]:
        conn.execute("DELETE FROM iteration_items WHERE iteration_id = ? AND item_no = ?",
                     (item["iteration_id"], item["item_no"]))
    conn.execute(
        "UPDATE work_items SET status = 'CLOSED', merged_into = ?, iteration_id = NULL, updated_at = ? WHERE id = ?",
        (target_no, utcnow(), item["id"]),
    )
    conn.execute(
        "UPDATE work_items SET merged_feedback = ?, updated_at = ? WHERE id = ?",
        (dump_json(merged), utcnow(), target["id"]),
    )
    audit(conn, item["project_id"], principal.member_id, "work_item_mark_duplicate", "work_item",
          item["item_no"], {"status": item["status"]}, {"status": "CLOSED", "merged_into": target_no})
    return get_work_item(conn, item["project_id"], item["item_no"])


def evaluate(conn: sqlite3.Connection, principal, target_type: str, target_no: str, data: dict) -> list[dict]:
    if target_type == "feedback":
        get_feedback(conn, principal.project_id, target_no)
    elif target_type == "work_item":
        get_work_item(conn, principal.project_id, target_no)
    else:
        raise ApiError("INVALID_TARGET_TYPE", "未知评估对象类型", 400)
    if not isinstance(data, dict):
        raise ApiError("INVALID_EVALUATION", "评估内容必须是对象", 400)
    now = utcnow()
    existing = conn.execute(
        "SELECT * FROM evaluations WHERE project_id = ? AND target_type = ? AND target_no = ? "
        "AND evaluator_member_id = ?",
        (principal.project_id, target_type, target_no, principal.member_id),
    ).fetchone()
    if existing:
        conn.execute(
            "UPDATE evaluations SET data = ?, updated_at = ? WHERE id = ?",
            (dump_json(data), now, existing["id"]),
        )
    else:
        conn.execute(
            "INSERT INTO evaluations(project_id, target_type, target_no, evaluator_member_id, data, "
            "created_at, updated_at) VALUES(?,?,?,?,?,?,?)",
            (principal.project_id, target_type, target_no, principal.member_id, dump_json(data), now, now),
        )
    audit(conn, principal.project_id, principal.member_id, "evaluation_write", target_type, target_no,
          None, {"evaluator": principal.display_name, "data": data})
    rows = conn.execute(
        "SELECT * FROM evaluations WHERE project_id = ? AND target_type = ? AND target_no = ? "
        "ORDER BY updated_at ASC",
        (principal.project_id, target_type, target_no),
    ).fetchall()
    from ..presenters import evaluation_row
    return [evaluation_row(conn, r) for r in rows]


# ---------------------------------------------------------------- 成员经 Agent 录入

INTAKE_FIELDS = (("user_role", "用户是谁"), ("scenario", "什么场景"), ("expectation", "要解决什么"))


def _intake_missing(payload: dict) -> list[str]:
    labels = [("title", "标题"), ("description", "描述"), *INTAKE_FIELDS]
    return [label for key, label in labels if not str(payload.get(key) or "").strip()]


def _intake_required_error(missing: list[str]) -> ApiError:
    return ApiError(
        "MISSING_FIELDS",
        "请先补齐必填信息：用户是谁、什么场景、要解决什么",
        400,
        {"missing": missing, "intake_required": [label for _, label in INTAKE_FIELDS]},
    )


def _with_intake(payload: dict) -> str:
    """把三要素整理成规范表述，附在原始描述之后。"""
    return (
        f"{str(payload.get('description') or '').strip()}\n\n【补齐信息】\n"
        f"- 用户：{str(payload.get('user_role') or '').strip()}\n"
        f"- 场景：{str(payload.get('scenario') or '').strip()}\n"
        f"- 期望：{str(payload.get('expectation') or '').strip()}"
    )


def _intake_values(payload: dict) -> dict:
    return {key: str(payload.get(key) or "").strip() for key, _ in INTAKE_FIELDS}


def _owner_of(conn: sqlite3.Connection, principal) -> dict | None:
    if not principal.owner_member_id:
        return None
    row = conn.execute("SELECT id, name FROM members WHERE id = ?",
                       (principal.owner_member_id,)).fetchone()
    return {"member_id": int(row["id"]), "name": row["name"]} if row else None


def agent_submit_feedback(conn: sqlite3.Connection, project: sqlite3.Row, principal,
                          payload: dict) -> tuple[sqlite3.Row, dict | None]:
    """成员经 Agent 提交反馈：来源记为 Agent 与其所属自然人，状态固定为已接收。"""
    missing = _intake_missing(payload)
    if missing:
        raise _intake_required_error(missing)
    owner = _owner_of(conn, principal)
    identity = submit_identity(principal, "MCP")
    data = dict(payload)
    data["description"] = _with_intake(payload)
    row = create_feedback(
        conn, project, data, source="AGENT", actor_member_id=principal.member_id,
        identity=identity,
        audit_extra={"agent": principal.display_name, "owner": (owner or {}).get("name"),
                     "intake": _intake_values(payload)},
    )
    return row, owner


def agent_submit_work_item(conn: sqlite3.Connection, project: sqlite3.Row, principal,
                           payload: dict) -> tuple[sqlite3.Row, dict | None]:
    """成员经 Agent 提交需求/BUG：状态待处理，三要素写入描述与 agent_summary。"""
    if not str(payload.get("type") or "").strip():
        raise _intake_required_error(["类型"])
    missing = _intake_missing(payload)
    if missing:
        raise _intake_required_error(missing)
    owner = _owner_of(conn, principal)
    data = dict(payload)
    data["description"] = _with_intake(payload)
    intake = _intake_values(payload)
    data["agent_summary"] = (
        f"用户：{intake['user_role']}；场景：{intake['scenario']}；期望：{intake['expectation']}"
    )
    identity = submit_identity(principal, "MCP")
    item = create_work_item(conn, project, principal, data, source="AGENT", identity=identity,
                            audit_extra={"agent": principal.display_name,
                                         "owner": (owner or {}).get("name"), "intake": intake})
    return item, owner
