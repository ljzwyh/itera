"""两级池：反馈、工作项、评估、转正、结案、合并。"""

from __future__ import annotations

import sqlite3
from typing import Any

from ..common import ApiError, dump_json, load_json, utcnow
from ..constants import (
    CLOSE_REASONS,
    CONTENT_MAX_CHARS,
    FEEDBACK_STATUS_LABELS,
    FEEDBACK_TERMINAL,
    FEEDBACK_TRANSITIONS,
    ITEM_STATUS_LABELS,
    ROLE_REQUIREMENT_ADMIN,
    TITLE_MAX_CHARS,
)
from ..database import next_seq
from ..store import (
    append_scope_change,
    audit,
    audit_create,
    get_feedback,
    get_work_item,
    notify,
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


def _check_lengths(title: str, **bodies: str) -> None:
    """标题与正文（描述、验收口径）长度上限，创建与修改共用同一口径。"""
    if len(title) > TITLE_MAX_CHARS:
        raise ApiError("TITLE_TOO_LONG", f"标题不能超过 {TITLE_MAX_CHARS} 字符", 400,
                       {"field": "title", "max_chars": TITLE_MAX_CHARS, "actual": len(title)})
    for field, value in bodies.items():
        if len(value) > CONTENT_MAX_CHARS:
            raise ApiError("CONTENT_TOO_LONG", f"正文不能超过 {CONTENT_MAX_CHARS} 字符", 400,
                           {"field": field, "max_chars": CONTENT_MAX_CHARS, "actual": len(value)})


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
    _check_lengths(title, description=description)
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


def close_feedback(conn: sqlite3.Connection, principal, feedback: sqlite3.Row, reason: str,
                   payload: dict | None = None) -> sqlite3.Row:
    payload = payload or {}
    if feedback["status"] in FEEDBACK_TERMINAL:
        raise ApiError("FEEDBACK_CLOSED", "反馈已处于终态", 409)
    if reason not in CLOSE_REASONS:
        raise ApiError("INVALID_CLOSE_REASON", "结案原因不合法", 400, {"allowed": CLOSE_REASONS})
    extra = {"mode": "HUMAN"}
    if getattr(principal, "is_agent", False):
        project = conn.execute("SELECT * FROM projects WHERE id = ?",
                               (feedback["project_id"],)).fetchone()
        if not project["allow_agent_feedback_close"]:
            raise ApiError(
                "AGENT_FEEDBACK_CLOSE_DISABLED",
                "本项目未允许 Agent 代结案反馈，请由具备结案权限的自然人在页面操作",
                403,
                {"setting": "allow_agent_feedback_close"},
            )
        if payload.get("owner_confirmed") is not True:
            raise ApiError(
                "FEEDBACK_CLOSE_CONFIRMATION_REQUIRED",
                "须所属自然人在会话中明确表示可以结案后，Agent 才能代为结案",
                409,
            )
        note = str(payload.get("owner_confirmation_note") or "").strip()
        if not note:
            raise ApiError("FEEDBACK_CLOSE_CONFIRMATION_REQUIRED",
                           "代结案须记录所属自然人的明确确认表述", 400)
        extra = {
            "mode": "AGENT_PROXY",
            "agent_member_id": principal.member_id,
            "owner_member_id": principal.owner_member_id,
            "owner_confirmation_note": note,
            "setting": "allow_agent_feedback_close",
        }
    now = utcnow()
    before = {"status": feedback["status"]}
    conn.execute(
        "UPDATE feedbacks SET status = 'CLOSED', close_reason = ?, closed_by = ?, closed_at = ?, updated_at = ? "
        "WHERE id = ?",
        (reason, principal.member_id, now, now, feedback["id"]),
    )
    audit(conn, feedback["project_id"], principal.member_id, "feedback_close", "feedback",
          feedback["feedback_no"], before, {"status": "CLOSED", "reason": reason, **extra})
    return get_feedback(conn, feedback["project_id"], feedback["feedback_no"])


def next_item_no(conn: sqlite3.Connection, project: sqlite3.Row, item_type: str) -> tuple[str, int]:
    """分配池内统一编号 WI-<project_key>-<四位补零序号>。

    编号不再携带类型语义：序号在项目内跨类型统一递增，类型只作为可变属性。
    存量 REQ-/BUG- 编号保持不变，新旧编号并存；四位仅用于显示，超过 9999 自然扩位。
    """
    if item_type not in ("REQ", "BUG"):
        raise ApiError("INVALID_ITEM_TYPE", "类型只能是需求（REQ）或缺陷（BUG）", 400)
    seq = next_seq(conn, "work_items", project["id"])
    return f"WI-{project['project_key']}-{seq:04d}", seq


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
    title = str(payload.get("title") or "").strip()
    description = str(payload.get("description") or "").strip()
    domain = str(payload.get("domain") or "").strip()
    acceptance = str(payload.get("acceptance") or "").strip()
    if not title or not description:
        raise ApiError("MISSING_FIELDS", "标题与描述必填", 400)
    _check_lengths(title, description=description, acceptance=acceptance)
    if source == "FEEDBACK":
        if not domain or not acceptance:
            raise ApiError("MISSING_FIELDS", "转正需确定功能域与验收口径", 400)
    identity = identity or _default_identity(source)
    owner_for_identity = identity.get("subject_owner_member_id")
    if identity["subject_type"] == "AGENT" and not owner_for_identity:
        owner_for_identity = owner_member_id
    now = utcnow()
    # 并发创建时唯一约束可能命中同一序号：冲突方重新取号后重试，最终编号连续且唯一。
    for _ in range(5):
        item_no, seq = next_item_no(conn, project, item_type)
        try:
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
            break
        except sqlite3.IntegrityError:
            continue
    else:
        raise ApiError("ITEM_NO_CONFLICT", "条目编号分配冲突，请重试", 409)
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
          feedback["feedback_no"], before,
          {"status": "PROMOTED", "promoted_to": item["item_no"],
           **({"mode": "AGENT_PROXY", "agent_member_id": principal.member_id,
               "owner_member_id": principal.owner_member_id} if getattr(principal, "is_agent", False) else {})})
    return item


def close_work_item(conn: sqlite3.Connection, principal, item: sqlite3.Row, reason: str | None) -> sqlite3.Row:
    """关闭未交付条目；已完成/已合并/进入验收的条目拒绝关闭（REQ-itera-0065）。"""
    if item["merged_into"]:
        raise ApiError("WORK_ITEM_MERGED", "条目已合并到其他条目，不能单独关闭", 409,
                       {"item_no": item["item_no"], "merged_into": item["merged_into"]})
    if item["status"] == "CLOSED":
        raise ApiError("WORK_ITEM_CLOSED", "条目已关闭", 409)
    if item["status"] == "DONE":
        raise ApiError("WORK_ITEM_LOCKED", "已完成条目不允许关闭，结果随迭代结项固定", 409,
                       {"item_no": item["item_no"], "status": item["status"]})
    iteration = None
    if item["iteration_id"]:
        iteration = conn.execute("SELECT * FROM iterations WHERE id = ?",
                                 (item["iteration_id"],)).fetchone()
        if iteration:
            if iteration["status"] in ("DEV_DONE", "RELEASED"):
                raise ApiError("ITERATION_CLOSED", "迭代已研发完成或已发布，条目不可关闭", 409,
                               {"status": iteration["status"]})
            if iteration["status"] == "IN_EXECUTION" and iteration["completion_report"]:
                raise ApiError("ITEM_DELIVERED", "条目已提交完成报告，进入验收阶段，不能关闭", 409,
                               {"item_no": item["item_no"]})
            conn.execute("DELETE FROM iteration_items WHERE iteration_id = ? AND item_no = ?",
                         (item["iteration_id"], item["item_no"]))
            if iteration["status"] == "IN_EXECUTION":
                append_scope_change(conn, iteration, "CLOSE", item["item_no"], principal.member_id, reason)
        conn.execute("UPDATE iterations SET updated_at = ? WHERE id = ?", (utcnow(), item["iteration_id"]))
    conn.execute(
        "UPDATE work_items SET status = 'CLOSED', iteration_id = NULL, updated_at = ? WHERE id = ?",
        (utcnow(), item["id"]),
    )
    audit(conn, item["project_id"], principal.member_id, "work_item_close", "work_item",
          item["item_no"], {"status": item["status"]}, {"status": "CLOSED", "reason": reason})
    return get_work_item(conn, item["project_id"], item["item_no"])


def reopen_work_item(conn: sqlite3.Connection, principal, item: sqlite3.Row) -> sqlite3.Row:
    """重开已关闭条目：仅需求管理员/项目负责人，且必须写审计（REQ-itera-0065）。"""
    if item["merged_into"]:
        raise ApiError("WORK_ITEM_MERGED", "已合并条目不能重开", 409,
                       {"item_no": item["item_no"], "merged_into": item["merged_into"]})
    if item["status"] != "CLOSED":
        raise ApiError("WORK_ITEM_NOT_CLOSED", "只有已关闭条目可以重开", 409,
                       {"item_no": item["item_no"], "status": item["status"]})
    allowed = principal.is_admin or principal.has_authority(ROLE_REQUIREMENT_ADMIN)
    if not allowed:
        audit(conn, item["project_id"], principal.member_id, "work_item_reopen_denied", "work_item",
              item["item_no"], {"status": item["status"]}, {"status": item["status"], "reason": "forbidden"})
        raise ApiError("FORBIDDEN", "只有需求管理员或项目负责人可以重开条目", 403,
                       {"required_role": [ROLE_REQUIREMENT_ADMIN, "project_admin"]})
    conn.execute("UPDATE work_items SET status = 'PENDING', updated_at = ? WHERE id = ?",
                 (utcnow(), item["id"]))
    audit(conn, item["project_id"], principal.member_id, "work_item_reopen", "work_item",
          item["item_no"], {"status": item["status"]}, {"status": "PENDING"})
    return get_work_item(conn, item["project_id"], item["item_no"])


def mark_duplicate(conn: sqlite3.Connection, principal, item: sqlite3.Row, target_no: str) -> sqlite3.Row:
    """把源条目合并到目标条目：一次完成关闭、写 merged_into、解除迭代关联并迁移关联数据。"""
    if target_no == item["item_no"]:
        raise ApiError("INVALID_TARGET", "不能标记为自身重复", 400)
    if item["merged_into"]:
        raise ApiError("WORK_ITEM_ALREADY_MERGED", "条目已合并到其他条目，不能重复合并", 409,
                       {"item_no": item["item_no"], "merged_into": item["merged_into"]})
    if item["status"] == "CLOSED":
        raise ApiError("WORK_ITEM_CLOSED", "条目已关闭，不能再次合并", 409)
    if item["status"] == "DONE":
        raise ApiError("WORK_ITEM_LOCKED", "已完成条目不允许合并", 409,
                       {"item_no": item["item_no"], "status": item["status"]})
    target = get_work_item(conn, item["project_id"], target_no)
    if target["status"] == "CLOSED" or target["merged_into"]:
        raise ApiError("INVALID_TARGET", "目标条目已关闭或已合并，不能作为合并目标", 409,
                       {"target_no": target_no, "status": target["status"]})
    now = utcnow()
    merged = load_json(target["merged_feedback"], [])
    for ref in [item["source_feedback"], *load_json(item["merged_feedback"], [])]:
        if ref and ref not in merged:
            merged.append(ref)
    # 图片、反馈关联迁移到目标；源条目保留只读历史。
    conn.execute(
        "UPDATE images SET owner_no = ? WHERE project_id = ? AND owner_type = 'work_item' AND owner_no = ?",
        (target_no, item["project_id"], item["item_no"]),
    )
    conn.execute(
        "UPDATE feedbacks SET promoted_to = ? WHERE project_id = ? AND promoted_to = ?",
        (target_no, item["project_id"], item["item_no"]),
    )
    # 评估意见迁移：目标已有同一评估人时保留目标意见并删除源记录，避免唯一约束冲突。
    for row in conn.execute(
        "SELECT id, evaluator_member_id FROM evaluations WHERE project_id = ? AND target_type = 'work_item' "
        "AND target_no = ?",
        (item["project_id"], item["item_no"]),
    ).fetchall():
        exists = conn.execute(
            "SELECT id FROM evaluations WHERE project_id = ? AND target_type = 'work_item' "
            "AND target_no = ? AND evaluator_member_id = ?",
            (item["project_id"], target_no, row["evaluator_member_id"]),
        ).fetchone()
        if exists:
            conn.execute("DELETE FROM evaluations WHERE id = ?", (row["id"],))
        else:
            conn.execute(
                "UPDATE evaluations SET target_no = ?, updated_at = ? WHERE id = ?",
                (target_no, now, row["id"]),
            )
    if item["iteration_id"]:
        conn.execute("DELETE FROM iteration_items WHERE iteration_id = ? AND item_no = ?",
                     (item["iteration_id"], item["item_no"]))
        conn.execute("UPDATE iterations SET updated_at = ? WHERE id = ?", (now, item["iteration_id"]))
    conn.execute(
        "UPDATE work_items SET status = 'CLOSED', merged_into = ?, iteration_id = NULL, updated_at = ? WHERE id = ?",
        (target_no, now, item["id"]),
    )
    conn.execute(
        "UPDATE work_items SET merged_feedback = ?, updated_at = ? WHERE id = ?",
        (dump_json(merged), now, target["id"]),
    )
    audit(conn, item["project_id"], principal.member_id, "work_item_mark_duplicate", "work_item",
          item["item_no"], {"status": item["status"], "iteration_id": item["iteration_id"]},
          {"status": "CLOSED", "merged_into": target_no})
    notify(
        conn, item["project_id"],
        [item["owner_member_id"], item["creator_member_id"],
         target["owner_member_id"], target["creator_member_id"]],
        "work_item_merge",
        f"条目 {item['item_no']} 已合并到 {target_no}，原条目仅保留只读快照",
        "work_item", item["item_no"],
    )
    return get_work_item(conn, item["project_id"], item["item_no"])


def evaluate(conn: sqlite3.Connection, principal, target_type: str, target_no: str, data: dict) -> list[dict]:
    if target_type == "feedback":
        get_feedback(conn, principal.project_id, target_no)
    elif target_type == "work_item":
        item = get_work_item(conn, principal.project_id, target_no)
        from .versions import ensure_item_unlocked
        ensure_item_unlocked(item)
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

# 人工页面保持非必填，Agent 经命令通道提交需求/BUG 时这两项必填。
AGENT_WORK_ITEM_FIELDS = (("domain", "功能域"), ("acceptance", "验收口径"))


def _agent_work_item_required_error(missing: list[tuple[str, str]]) -> ApiError:
    labels = "、".join(label for _, label in missing)
    return ApiError(
        "MISSING_FIELDS",
        f"{labels}为 Agent 通道必填",
        400,
        {
            "missing": [key for key, _ in missing],
            "fields": [{"field": key, "label": label, "required_for": "AGENT"} for key, label in missing],
        },
    )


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
    missing_item_fields = [
        (key, label) for key, label in AGENT_WORK_ITEM_FIELDS
        if not str(payload.get(key) or "").strip()
    ]
    if missing_item_fields:
        raise _agent_work_item_required_error(missing_item_fields)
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
